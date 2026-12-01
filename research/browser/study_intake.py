"""Compile participant exports against the coordinator's private assignment cards."""
import argparse
from collections import Counter
from datetime import date
import json
from pathlib import Path

from pydantic import ValidationError

from research.browser.events import features
from research.browser.study import StudyRow, StudyUniqueness, load_rows, partition, write_new


def assignments(plan_directory, plan):
    offered = {}
    for card in sorted(plan_directory.glob("*.task.json")):
        data = json.loads(card.read_bytes())
        actor = data["typist"]
        for task in data["tasks"]:
            account = task["account"]
            key = task.get("assignment_id")
            if (not key or key in offered or actor not in plan["participants"]
                    or account not in plan["participants"]
                    or plan["participants"][actor] != plan["participants"][account]):
                raise ValueError("coordinator card has an invalid or duplicate assignment")
            fine = plan.get("research_groups")
            if fine and fine[actor] != fine[account]:
                raise ValueError("coordinator card crosses a research subgroup")
            offered[key] = (actor, account, task["phase"], task["condition"], task["visit"], task["attempts"])
    if not offered:
        raise ValueError("new assignment-bound cards are required")
    return offered


def compile_exports(plan_directory, exports, output, allow_incomplete=False, *, report_only=False):
    plan = json.loads((plan_directory / "split.json").read_bytes())
    scheduled = assignments(plan_directory, plan)
    completed, defects, source_names = Counter(), [], []
    visit_dates = {}
    records = []
    uniqueness = StudyUniqueness()
    for index, path in enumerate(sorted(exports.glob("*.jsonl")), 1):
        source_names.append(path.name)
        for number, raw in enumerate(path.read_bytes().splitlines(), 1):
            if not raw.strip():
                continue
            try:
                row = StudyRow.model_validate_json(raw)
                day = date.fromisoformat(row.day)
            except (ValueError, ValidationError):
                defects.append({"source": index, "line": number, "reason": "invalid_schema_or_date"})
                continue
            rule = scheduled.get(row.assignment_id)
            actual = (row.typist, row.account, row.phase, row.input, row.study_visit)
            if (rule is None or rule[:5] != actual or row.evidence != "browser-research"
                    or row.consent_version != "study-consent-v2" or row.session_id is None):
                defects.append({"source": index, "line": number, "reason": "assignment_or_consent_mismatch"})
                continue
            key, pointer = features(row.recording)
            has_key, has_pointer = bool(len(key)), bool(len(pointer))
            if ((row.input == "keyboard" and (not has_key or row.recording.pointer))
                    or (row.input == "pointer" and (not has_pointer or row.recording.keyboard))
                    or (row.input in ("desktop", "touchpad") and not (has_key and has_pointer))
                    or (row.input == "other" and not (has_key or has_pointer))):
                defects.append({"source": index, "line": number, "reason": "incomplete_or_wrong_modality"})
                continue
            date_key = (row.typist, row.study_visit)
            if visit_dates.get(date_key, day) != day:
                defects.append({"source": index, "line": number, "reason": "visit_spans_multiple_dates"})
                continue
            if completed[row.assignment_id] >= rule[-1]:
                defects.append({"source": index, "line": number, "reason": "above_assigned_repetition_count"})
                continue
            try:
                uniqueness.add(row)
            except ValueError as error:
                defects.append({"source": index, "line": number, "reason": "duplicate_or_invalid_session",
                                "detail": str(error)})
                continue
            visit_dates[date_key] = day
            completed[row.assignment_id] += 1
            records.append(row)
    for person in plan["participants"]:
        observed = sorted((visit, day) for (actor, visit), day in visit_dates.items() if actor == person)
        if any(a[1] >= b[1] for a, b in zip(observed, observed[1:])):
            defects.append({"reason": "non_increasing_visit_days",
                            "assignment": next(key for key, rule in scheduled.items() if rule[0] == person)})
    incomplete = {key: max(rule[-1] - completed[key], 0) for key, rule in scheduled.items()
                  if completed[key] < rule[-1]}
    visits = {}
    for key, (typist, _, _, _, visit, planned) in scheduled.items():
        counts = visits.setdefault(typist, {}).setdefault(visit, {"planned": 0, "received": 0, "remaining": 0})
        counts["planned"] += planned
        counts["received"] += completed[key]
        counts["remaining"] += planned - completed[key]
    output.mkdir(parents=True, exist_ok=False)
    publish = not report_only and bool(records) and not defects and (allow_incomplete or not incomplete)
    if publish:
        staging = output / ".intake"
        with staging.open("x", encoding="utf-8") as handle:
            for row in sorted(records, key=lambda item: item.attempt_id):
                handle.write(row.model_dump_json(exclude_none=True) + "\n")
        try:
            loaded, _ = load_rows(staging)
            partition(loaded, plan["participants"])
        except ValueError as exc:
            defects.append({"reason": "strict_dataset_integrity", "detail": str(exc)})
            publish = False
        if publish:
            staging.rename(output / "recordings.jsonl")
            write_new(output / "split.json", plan)
        else:
            staging.unlink()
    result = {"format": "browser-study-intake-v2", "sources": len(source_names), "rows": len(records),
              "defects": defects, "missing_by_assignment": incomplete, "progress_by_visit": visits,
              "assigned_participants": len(visits), "expected_attempts": sum(rule[-1] for rule in scheduled.values()),
              "complete_visits": sum(counts["remaining"] == 0 for plan in visits.values() for counts in plan.values()),
              "export_ready": publish}
    write_new(output / "intake-report.json", result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan-directory", type=Path, required=True)
    parser.add_argument("--exports", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--allow-incomplete", action="store_true")
    parser.add_argument("--report-only", action="store_true", help="show visit progress without publishing recordings")
    args = parser.parse_args()
    report = compile_exports(args.plan_directory, args.exports, args.output, args.allow_incomplete,
                             report_only=args.report_only)
    if report["defects"] or (not args.report_only and not report["export_ready"]):
        parser.exit(2, "Review intake-report.json before training.\n")


if __name__ == "__main__":
    main()
