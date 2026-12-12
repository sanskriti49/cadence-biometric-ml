"""Audit fixed-profile adaptation eligibility on published KMT partitions."""

import argparse
from collections import Counter, defaultdict
from dataclasses import replace
import json
import math
from pathlib import Path

import numpy as np
import torch

from ml.cadence.liveness import assess
from ml.cadence.model import load_model
from ml.cadence.policy import WINDOW_SECONDS, SessionTracker
from ml.cadence.scoring import DEFAULT_CONFIG, candidate
from research.evaluate_live_pipeline import actor_indexes, build_profiles, prepare, trial_windows
from research.evaluate_profile_adaptation import POLICY, window_score
from research.kmt.human_pretrain import groups_from_kmt


def summarize(scores):
    return {"scored": len(scores), "quantiles": dict(zip(("min", "p10", "p50", "p90", "p99", "max"),
            np.quantile(scores, [0, .1, .5, .9, .99, 1]).tolist())) if scores else {}}


def block_opportunities(trials, *, merge=False, timely=False):
    """Count opportunities without changing a fixed profile or assuming missing windows pass."""
    batches = [[event for trial in trials for event in trial]] if merge else trials
    counts = Counter(dict.fromkeys(("blocks", "eligible_seen", "discarded", "below_batch_minimum", "commits_possible",
                                    "candidates_used", "restrictions", "max_pending"), 0))
    minimum = DEFAULT_CONFIG.adapt_min_candidates
    maximum = DEFAULT_CONFIG.adapt_max_candidates
    for trial in batches:
        tracker = SessionTracker(POLICY)
        counts["blocks"] += 1
        pending = 0
        for step, (score, verdict, eligible) in enumerate(trial):
            effective = 0. if verdict == "suspect" else None if verdict == "doubt" else score
            state = tracker.observe(step * WINDOW_SECONDS, effective)
            if verdict == "fail" or state == "suspicious":
                counts["restrictions"] += 1
                counts["discarded"] += pending
                pending = 0
                break
            if verdict != "pass" or POLICY.observation(score) != "genuine_like":
                counts["discarded"] += pending
                pending = 0
            elif eligible:
                counts["eligible_seen"] += 1
                counts["discarded"] += pending == maximum
                pending = min(pending + 1, maximum)
                counts["max_pending"] = max(pending, counts["max_pending"])
                if timely and pending >= minimum:
                    counts["commits_possible"] += 1
                    counts["candidates_used"] += pending
                    pending = 0
                    tracker = SessionTracker(POLICY)
        if pending >= minimum:
            counts["commits_possible"] += 1
            counts["candidates_used"] += pending
        else:
            counts["below_batch_minimum"] += pending
    return counts


def audit(model, rows):
    prepared = prepare(model, rows)
    by_actor = actor_indexes(prepared)
    profiles, failures = build_profiles(model, prepared, by_actor, DEFAULT_CONFIG)
    groups = defaultdict(lambda: defaultdict(list))
    verdicts = {}
    for index, window in enumerate(prepared.windows):
        if window.trial >= 6:
            verdicts[index] = assess(window.recording).verdict
            groups[window.actor][window.trial].append(index)
    cohorts = {}
    for label in ("genuine", "impostor"):
        tallies = {name: Counter() for name in ("exposure_6_to_8", "all_post_enrollment_6_to_10")}
        values = defaultdict(list)
        schedules = defaultdict(Counter)
        example_counts = Counter()
        for actor, profile in profiles.items():
            for source in ([actor] if label == "genuine" else sorted(groups.keys() - {actor})):
                trials = []
                for trial in range(6, 11):
                    events = []
                    for index in groups[source][trial]:
                        result = window_score(model, prepared, profile, index)
                        verdict = verdicts[index]
                        score = result.score
                        # Isolate the anchor check for diagnostics even when the score is too low.
                        anchor_ok = bool(candidate(profile, result, replace(DEFAULT_CONFIG, adapt_min_score=0)))
                        eligible = bool(candidate(profile, result)) and verdict == "pass"
                        for name in ("exposure_6_to_8", "all_post_enrollment_6_to_10") if trial <= 8 else (
                                "all_post_enrollment_6_to_10",):
                            counts = tallies[name]
                            counts["total"] += 1
                            counts[f"liveness_verdict_{verdict}"] += 1
                            counts["liveness_reject_independent"] += verdict != "pass"
                            if score is not None:
                                values[name].append(score)
                                counts["anchor_reject_independent_scored"] += not anchor_ok
                            if score is None:
                                counts["abstain"] += 1
                            elif score < DEFAULT_CONFIG.adapt_min_score:
                                counts["score_reject"] += 1
                            elif not anchor_ok:
                                counts["anchor_reject_after_score"] += 1
                            elif verdict != "pass":
                                counts["liveness_reject_after_score_and_anchor"] += 1
                            else:
                                counts["eligible"] += 1
                        events.append((score, verdict, eligible))
                    trials.append(events)
                for name, batches, merge, timely in (
                    ("trial_end_6_to_8", trials[:3], False, False),
                    ("as_soon_as_ready_6_to_8", trials[:3], False, True),
                    ("carry_across_6_to_8", trials[:3], True, True),
                    ("carry_across_6_to_10", trials, True, True),
                ):
                    outcome = block_opportunities(batches, merge=merge, timely=timely)
                    example_counts[name] += outcome["commits_possible"] > 0
                    maximum = max(schedules[name]["max_pending"], outcome.pop("max_pending"))
                    schedules[name].update(outcome)
                    schedules[name]["max_pending"] = maximum
        cohorts[label] = {"windows": {name: dict(counts, **summarize(values[name])) for name, counts in tallies.items()},
                          "schedules": {name: dict(counts, pairs_with_opportunity=example_counts[name])
                                        for name, counts in schedules.items()}}
    ceilings = defaultdict(list)
    for profile in profiles.values():
        for modality, threshold in profile.thresholds.items():
            score_ceiling = .5 + .5 * math.tanh((1 - threshold) / (2 * model.calibration[modality]["spread"]))
            ceilings[modality].append(score_ceiling)
    return {"actors": len(by_actor), "enrolled": len(profiles), "failed_enrollment_count": len(failures),
            "single_modality_score_ceilings": {modality: dict(summarize(scores), below_eligibility=sum(
                score < DEFAULT_CONFIG.adapt_min_score for score in scores)) for modality, scores in ceilings.items()},
            "cohorts": cohorts}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--model", type=Path, default=Path("models/browser-human-kmt"))
    args = parser.parse_args()
    torch.set_num_threads(1)
    model = load_model(args.model)
    splits, fingerprint = groups_from_kmt(args.data, 2026, prepare=trial_windows)
    if fingerprint != json.loads((args.model / "manifest.json").read_text())["dataset_sha256"]:
        parser.error("KMT content does not match the checkpoint's recorded dataset")
    theoretical = {}
    for modality in ("keyboard", "pointer"):
        calibration = model.calibration[modality]
        floor = calibration["threshold"] - DEFAULT_CONFIG.floor_spreads * calibration["spread"]
        theoretical[modality] = .5 + .5 * math.tanh((1 - floor) / (2 * calibration["spread"]))
    report = {"model_id": model.id, "dataset_sha256": fingerprint, "split_seed": 2026,
              "theoretical_ceilings_at_personal_floor": theoretical,
              "scope": "Fixed-profile counts, per-window liveness only; timing schedules are opportunity counts.",
              **{name: audit(model, splits[name]) for name in ("calibration", "test")}}
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
