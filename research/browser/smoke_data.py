"""Generate explicitly synthetic fixture sessions for local integration checks."""
import argparse
import json
from pathlib import Path
import random

from research.browser.study import assign, write_new


def recording_for(person, rng, mode):
    index = int(person[2:], 16)
    keys, points = [], []
    tick = 0.0
    if mode not in {"pointer", "autofill"}:
        for i in range(16):
            tick += 57 + 3.5 * index + 8 * rng.random()
            keys.append({"start_ms": tick, "end_ms": tick + 20 + index + rng.random() * 6})
    if mode not in {"keyboard", "autofill"}:
        for i in range(30):
            points.append({"at_ms": 20.0 * i + rng.random(),
                           "x": .19 + .009 * i + .001 * index * (i % 3) + .002 * rng.random(),
                           "y": .2 + .013 * i + .002 * rng.random(),
                           "kind": "press" if i % 11 == 0 else "move"})
    return {"schema_version": "browser-timing-v1", "keyboard": keys, "pointer": points}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    args.directory.mkdir(parents=True, exist_ok=False)
    people = [f"p-{i:08x}" for i in range(12)]
    plan = assign(people, args.seed)
    write_new(args.directory / "plan.json", {"protocol": "browser-study-split-v1",
                                            "seed": args.seed, "participants": plan})
    rng = random.Random(args.seed)
    index = 0
    with (args.directory / "recordings.jsonl").open("x", encoding="utf-8") as handle:
        for account in people:
            attacker = next(p for p in people if p != account and plan[p] == plan[account])
            trials = [(account, "enrollment", "desktop")] * 7
            trials += [(actor, "probe", mode) for actor in (account, attacker)
                       for mode in ("desktop", "desktop", "keyboard", "pointer", "autofill")]
            for i, (person, phase, mode) in enumerate(trials):
                index += 1
                day = 1 + i % 2 if phase == "enrollment" else 3 + i % 3
                record = {"study_schema": "browser-study-v1", "evidence": "synthetic-smoke",
                          "attempt_id": f"smoke-{index:08d}", "typist": person, "account": account,
                          "day": f"2025-01-{day:02d}", "phase": phase, "task": "practice-form-v1",
                          "practice_rounds": 2, "input": mode, "consent": True,
                          "recording": recording_for(person, rng, mode)}
                handle.write(json.dumps(record) + "\n")


if __name__ == "__main__":
    main()
