"""Replay a fixed scorer with shorter and longer vote histories on the same people."""
import argparse
import json
from pathlib import Path

import torch

from research.evaluate_live_pipeline import (
    DEFAULT_CONFIG, RiskPolicy, actor_indexes, binary_metrics, build_profiles,
    groups_from_kmt, load_model, prepare, session_metrics, trial_windows, window_scores,
)


def compare(model, prepared):
    actors = actor_indexes(prepared)
    profiles, failures = build_profiles(model, prepared, actors, DEFAULT_CONFIG)
    cache = window_scores(model, prepared, profiles, DEFAULT_CONFIG)
    results = {}
    for size in (4, 5, 6):
        policy = RiskPolicy(history_size=size)
        scenarios = {}
        for spacing, include_all in [(15, False), (15, True), (18, True), (22, True)]:
            name = f"{spacing}s_" + ("all" if include_all else "enrolled")
            scores = session_metrics(cache, prepared, actors, profiles, policy,
                                     spacing=spacing, all_intruders=include_all)
            scores["detected"] = round(scores["detection_rate"] * scores["takeover_sessions"])
            scores["owners_restricted"] = round(scores["false_restriction_rate"] * len(profiles))
            scenarios[name] = scores
        results[str(size)] = scenarios
    return {"actors": len(actors), "failed_enrollment": len(failures),
            "windows": binary_metrics(cache, prepared, RiskPolicy()), "history_size": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data/raw/kmt"))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    torch.set_num_threads(1)
    path = Path("models/browser-human-kmt")
    model = load_model(path)
    splits, fingerprint = groups_from_kmt(args.data, 2026, prepare=trial_windows)
    if fingerprint != json.loads((path / "manifest.json").read_text())["dataset_sha256"]:
        raise SystemExit("KMT data does not match the frozen model.")
    report = {"dataset_sha256": fingerprint, "model_id": model.id, "seed": 2026,
              "protocol": "Same 15s windows; spacing adds idle gaps. All includes non-enrolled intruders. "
                          "Repeated identities, historical test reuse, no browser or liveness inference.",
              "policy": RiskPolicy(history_size=4).model_dump(exclude={"history_size"})}
    for name in ("calibration", "tune", "test"):
        report[name] = compare(model, prepare(model, splits[name]))
    args.output.write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
