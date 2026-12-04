"""Development-only keyboard replay with warm state at simulated handovers."""
import argparse
import itertools
import math
from pathlib import Path
from collections import defaultdict

import numpy as np
import torch

from ml.cadence.model import load_model
from ml.cadence.policy import RiskPolicy, SessionTracker, WINDOW_SECONDS
from ml.cadence.scoring import personal_threshold
from research.encoder_ablation.data import audit_disjoint, file_partitions, load_protocol, read_split
from research.encoder_ablation.train import ROOT, write_json
from research.verification_lab.run import Fold


def history(values):
    prior = None
    for value in values:
        yield (prior + value) / 2 if prior is not None and value is not None else value
        prior = value


def scores(values, cutoff, spread):
    return [None if v is None else .5 + .5 * math.tanh((v - cutoff) / spread / 2) for v in values]


def first_flag(values, policy, cutoff, spread):
    tracker = SessionTracker(policy)
    for i, score in enumerate(scores(values, cutoff, spread)):
        if tracker.observe(i * WINDOW_SECONDS, score) == "suspicious":
            return i
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    protocol = load_protocol()
    files = file_partitions(args.data, protocol)
    torch.set_num_threads(2)
    torch.set_num_interop_threads(1)
    model = load_model(ROOT / "models/browser-human-kmt")
    policy = RiskPolicy()
    splits = {name: read_split(files[name], protocol) for name in ("calibration", "tune")}
    audit_disjoint(*splits.values())
    if any(s.overlapping_trial_ranges for s in splits.values()):
        raise ValueError("Overlapping source trials")
    report = {"policy": policy.model_dump(), "model": model.id, "folds": {}}
    for name, split in splits.items():
        fold = Fold(split, model)
        cosine, details = fold.score("keyboard")
        population = model.calibration["keyboard"]
        spread = population["spread"]
        cases = defaultdict(list)
        controls = defaultdict(list)
        masks, recovery, pre, coverage = 0, 0, [0, 0], [0, 0]
        exposure = 0
        genuine_lengths = []
        genuine_scored = takeover_slots = takeover_scored = 0
        threshold_masks = 0
        for j, owner in enumerate(fold.actors):
            if owner not in details:
                continue
            rows = [(i, trial) for i, trial in fold.enrollment[owner] if fold.length["keyboard"][i] > 0][:5]
            v = fold.vectors["keyboard"][[i for i, _ in rows]]
            remainder = v.sum(axis=0) - v
            loo = np.sum(v * remainder / np.linalg.norm(remainder, axis=1, keepdims=True), axis=1)
            cutoff, _ = personal_threshold(loo.tolist(), population["threshold"], spread)
            trials = defaultdict(list)
            for (actor, trial, index), value in zip(fold.keys, cosine[:, j], strict=True):
                series = trials[actor, trial]
                series.extend([None] * (index - len(series)))
                series.append(float(value) if np.isfinite(value) else None)
            genuine = list(itertools.chain.from_iterable(trials.get((owner, trial), []) for trial in range(6, 11)))
            exposure += len(genuine)
            genuine_lengths.append(len(genuine))
            genuine_scored += sum(v is not None for v in genuine)
            for strategy, seq in enumerate((genuine, list(history(genuine)))):
                controls[strategy].append(first_flag(seq, policy, cutoff, spread))
            prefix = trials.get((owner, 6), [])
            if not prefix:
                continue
            for (actor, trial), incoming in trials.items():
                if actor == owner:
                    continue
                stream = prefix + incoming
                smoothed = list(history(stream))
                marks = [first_flag(s, policy, cutoff, spread) for s in (stream, smoothed)]
                early = [mark is not None and mark < len(prefix) for mark in marks]
                pre = [x + y for x, y in zip(pre, early)]
                if any(early):
                    continue
                takeover_slots += len(incoming)
                takeover_scored += sum(v is not None for v in incoming)
                for k, mark in enumerate(marks):
                    cases[k].append(None if mark is None else (1 + mark - len(prefix)) * WINDOW_SECONDS)
                first = len(prefix)
                a, b = (scores([s[first]], cutoff, spread)[0] for s in (stream, smoothed))
                if a is not None:
                    coverage[0] += 1
                    if a < policy.suspicious_below:
                        coverage[1] += 1
                        masks += b >= policy.suspicious_below
                        recovery += (b >= policy.suspicious_below and cases[0][-1] is not None and
                                     (cases[1][-1] is None or cases[1][-1] > cases[0][-1]))
                        threshold_masks += a < .20 and b >= policy.suspicious_below
        result = {"control_slots": exposure, "control_count": len(controls[0]), "common_takeovers": len(cases[0]),
                  "pre_handover_restrictions": pre, "first_impostor_scored": coverage[0],
                  "first_impostor_baseline_low": coverage[1], "first_masked": masks,
                  "first_masked_baseline_below_point20": threshold_masks, "masked_then_delayed_or_missed": recovery,
                  "control_window_coverage": genuine_scored / exposure,
                  "takeover_window_coverage": takeover_scored / takeover_slots}
        for k, strategy in enumerate(("baseline", "history")):
            value = [i for i in cases[k] if i is not None]
            false = sum(i is not None for i in controls[k])
            hours_at_risk = sum((i + 1) if i is not None else g
                                for i, g in zip(controls[k], genuine_lengths)) * WINDOW_SECONDS / 3600
            result[strategy] = {"false_restrictions": false, "genuine_hours_at_risk": hours_at_risk,
                                "false_per_hour": false / hours_at_risk, "detected": len(value),
                                "missed": len(cases[k]) - len(value),
                                "delay_p50_p90": np.quantile(value, [.5, .9]).tolist() if value else None}
        x, y = cases[0], cases[1]
        result["paired"] = {"lost": sum(a is not None and b is None for a, b in zip(x, y)),
                            "gained": sum(a is None and b is not None for a, b in zip(x, y)),
                            "later": sum(a is not None and b is not None and b > a for a, b in zip(x, y)),
                            "earlier": sum(a is not None and b is not None and b < a for a, b in zip(x, y))}
        report["folds"][name] = result
        write_json(args.out, report)


if __name__ == "__main__":
    main()
