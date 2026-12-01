"""Offline study scheduling, completeness reports, and participant withdrawal."""
import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path
import random
from secrets import token_hex

from pydantic import ValidationError

from research.browser.events import features
from research.browser.study import PARTICIPANT_PATTERN, StudyRow, assign, write_new

CONSENT_VERSION = "study-consent-v2"


def study_cards(directory, count, seed):
    people = ["p-" + token_hex(10) for _ in range(count)]
    plan = assign(people, seed)
    research_groups = {}
    if all(sum(value == side for value in plan.values()) >= 4 for side in ("train", "validation")):
        for side, a, b in (("train", "fit", "fusion"), ("validation", "validation_a", "validation_b")):
            people = sorted(person for person in plan if plan[person] == side)
            random.Random(f"{seed}:{side}:phase3").shuffle(people)
            cut = min(len(people) - 2, max(2, round(len(people) * (.75 if side == "train" else .5))))
            research_groups.update(dict.fromkeys(people[:cut], a))
            research_groups.update(dict.fromkeys(people[cut:], b))
        research_groups.update(dict.fromkeys((p for p in plan if plan[p] == "test"), "test"))
    directory.mkdir(parents=True, exist_ok=False)
    manifest = {"protocol": "browser-study-split-v1", "seed": seed, "participants": plan}
    if research_groups:
        manifest["research_groups"] = research_groups
    write_new(directory / "split.json", manifest)
    pairing = research_groups or plan
    for person in sorted(plan):
        partners = sorted(peer for peer in pairing if pairing[peer] == pairing[person])
        position = partners.index(person)
        target = partners[(position + 1) % len(partners)]
        tasks = []
        for visit, accounts, phase in ((1, [person], "enrollment"), (2, [person], "enrollment"),
                                        (3, [person, target], "probe"), (4, [target, person], "probe")):
            for account in accounts:
                for condition, attempts in (("desktop", 3 if phase == "enrollment" else 2), ("keyboard", 1), ("pointer", 1)):
                    tasks.append({"visit": visit, "account": account, "phase": phase,
                                  "condition": condition, "attempts": attempts})
                if phase == "probe" and account == person and visit == 4:
                    tasks.append({"visit": visit, "account": person, "phase": phase,
                                  "condition": "autofill", "attempts": 1})
        for task in tasks:
            task["assignment_id"] = token_hex(12)
        write_new(directory / (person + ".task.json"), {
            "format": "browser-study-task-card-v1", "typist": person, "tasks": tasks,
        })


def completeness(path, plan):
    """Return counts and line numbers without emitting biometric payloads."""
    import re

    defects = []
    entries = []
    seen, payload_keys, ordinals = set(), set(), set()
    for number, line in enumerate(path.read_bytes().splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = StudyRow.model_validate_json(line)
        except ValidationError:
            defects.append({"line": number, "reason": "schema"})
            continue
        if row.attempt_id in seen:
            defects.append({"line": number, "reason": "duplicate_attempt_id"})
            continue
        if row.recording.keyboard or row.recording.pointer:
            payload = sha256(row.recording.model_dump_json().encode()).digest()
            if payload in payload_keys:
                defects.append({"line": number, "reason": "duplicate_recording"})
                continue
            payload_keys.add(payload)
        if row.session_id is not None:
            ordinal = (row.session_id, row.window_index)
            if ordinal in ordinals:
                defects.append({"line": number, "reason": "duplicate_window_index"})
                continue
            ordinals.add(ordinal)
        seen.add(row.attempt_id)
        if (row.typist not in plan or row.account not in plan or plan[row.typist] != plan[row.account]):
            defects.append({"line": number, "reason": "missing_or_cross_partition_assignment"})
            continue
        entries.append(row)
    enroll_days = defaultdict(set)
    ineligible = Counter()
    counts = {person: Counter() for person in plan if re.fullmatch(PARTICIPANT_PATTERN, person)}
    cutoff = {}
    for row in entries:
        if row.phase == "enrollment" and row.typist == row.account:
            cutoff[row.account] = max(row.day, cutoff.get(row.account, row.day))
    for row in entries:
        if row.phase == "probe" and (row.account not in cutoff or row.day <= cutoff[row.account]):
            defects.append({"attempt_id": row.attempt_id, "reason": "no_earlier_enrollment_day"})
        if row.phase == "enrollment" and row.typist != row.account:
            defects.append({"attempt_id": row.attempt_id, "reason": "enrollment_label_mismatch"})
            continue
        key, mouse = features(row.recording)
        modality = "both" if len(key) and len(mouse) else "keyboard" if len(key) else "pointer" if len(mouse) else "insufficient"
        label = "genuine_probe" if row.typist == row.account else "targeted_probe"
        counts[row.typist][f"condition_{row.input}"] += 1
        if row.phase == "enrollment":
            enroll_days[row.account].add(row.day)
            counts[row.account]["usable_enrollment"] += modality != "insufficient"
        else:
            counts[row.account][label] += 1
        if modality == "insufficient":
            ineligible[row.input] += 1
    return {"schema_and_split_valid_rows": len(entries), "defects": defects,
            "insufficient_by_condition": dict(ineligible),
            "accounts": {owner: {**count, "enrollment_days": len(enroll_days[owner]),
                                 "split": plan[owner]} for owner, count in counts.items()}}


def filter_withdrawn_rows(content, participant):
    kept = []
    removed = 0
    for number, line in enumerate(content.splitlines(), 1):
        if not line.strip():
            continue
        try:
            assignment = json.loads(line)
            roles = (assignment["typist"], assignment["account"])
            if not all(isinstance(role, str) for role in roles):
                raise TypeError("missing assignment")
        except (ValueError, TypeError, KeyError):
            raise ValueError(f"review assignment metadata on source line {number} before withdrawal") from None
        if participant in roles:
            removed += 1
        else:
            kept.append(line)
    return kept, removed


def without_participant(manifest, participant):
    if participant not in manifest["participants"]:
        raise ValueError("participant is absent from the plan")
    return {**manifest, **{key: {person: value for person, value in manifest[key].items() if person != participant}
                           for key in ("participants", "research_groups") if key in manifest}}


def withdraw(recordings, plan, participant, output, research_groups=None):
    manifest = {"protocol": "browser-study-split-v1", "participants": plan}
    if research_groups:
        manifest["research_groups"] = research_groups
    revised = without_participant(manifest, participant)
    content = recordings.read_bytes()
    kept, removed = filter_withdrawn_rows(content, participant)
    output.mkdir(parents=True, exist_ok=False)
    with (output / "recordings.jsonl").open("xb") as handle:
        for row in kept:
            handle.write(row + b"\n")
    write_new(output / "split.json", revised)
    write_new(output / "withdrawal.json", {"input_sha256": sha256(content).hexdigest(), "removed_rows": removed})


def retire_collection(plan_directory, exports, participant, output):
    """Derive a new working collection. Existing task IDs and cohorts stay stable."""
    from research.browser.study_intake import assignments

    manifest = json.loads((plan_directory / "split.json").read_bytes())
    revised = without_participant(manifest, participant)
    issued = assignments(plan_directory, manifest)
    cards = []
    for path in sorted(plan_directory.glob("*.task.json")):
        card = json.loads(path.read_bytes())
        if card["typist"] != participant:
            cards.append((path.name, {**card, "tasks": [task for task in card["tasks"]
                                                         if task["account"] != participant]}))
    if {card["typist"] for _, card in cards} != set(revised["participants"]) or any(
            not card["tasks"] for _, card in cards):
        raise ValueError("remaining coordinator cards must match the reduced roster")
    sanitized = []
    removed = 0
    for path in sorted(exports.glob("*.jsonl")):
        kept, discarded = filter_withdrawn_rows(path.read_bytes(), participant)
        sanitized.append(kept)
        removed += discarded
    output.mkdir(parents=True, exist_ok=False)
    (output / "plan").mkdir()
    (output / "incoming").mkdir()
    write_new(output / "plan" / "split.json", revised)
    for filename, card in cards:
        write_new(output / "plan" / filename, card)
    for index, rows in enumerate(sanitized, 1):
        if rows:
            with (output / "incoming" / f"visit-export-{index:04d}.jsonl").open("xb") as handle:
                handle.write(b"\n".join(rows) + b"\n")
    write_new(output / "withdrawal.json", {
        "removed_rows": removed, "retired_blocks": sum(participant in rule[:2] for rule in issued.values()),
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    command = parser.add_subparsers(dest="command", required=True)
    cards = command.add_parser("cards")
    cards.add_argument("--directory", type=Path, required=True)
    cards.add_argument("--count", type=int, default=36)
    cards.add_argument("--seed", type=int, default=42)
    check = command.add_parser("inspect")
    remove = command.add_parser("withdraw")
    retire = command.add_parser("retire-collection")
    for name in ("plan-directory", "exports", "output"):
        retire.add_argument("--" + name, type=Path, required=True)
    retire.add_argument("--participant", required=True)
    for subparser in (check, remove):
        subparser.add_argument("--recordings", type=Path, required=True)
        subparser.add_argument("--plan", type=Path, required=True)
        subparser.add_argument("--output", type=Path, required=True)
    remove.add_argument("--participant", required=True)
    args = parser.parse_args()
    if args.command == "cards":
        study_cards(args.directory, args.count, args.seed)
        return
    if args.command == "retire-collection":
        retire_collection(args.plan_directory, args.exports, args.participant, args.output)
        return
    manifest = json.loads(args.plan.read_text(encoding="utf-8"))
    planned = manifest["participants"]
    if args.command == "inspect":
        write_new(args.output, completeness(args.recordings, planned))
    else:
        withdraw(args.recordings, planned, args.participant, args.output, manifest.get("research_groups"))


if __name__ == "__main__":
    main()
