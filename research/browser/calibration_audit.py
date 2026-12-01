"""Replay, without tuning, the inspected Phase 2 synthetic transfer split."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
from scipy.stats import beta
import torch

from research.browser.decision import outcome
from research.browser.lab import fitted_parameter_digest
from research.browser.lab_evaluation import matched_scores, point_summary, vector_scorer
from research.browser.metric_lab import Trial, fit, make_encoder, vectors
from research.browser.protocol import operating_threshold
from research.browser.representations import FeatureCache
from research.browser.study import load_rows, partition, write_new
from research.browser.transfer import import_keyboard


def support(rows, threshold, target):
    negatives = [score for _, genuine, score in rows if not genuine and np.isfinite(score)]
    n = len(negatives)
    accepted = sum(score >= threshold for score in negatives)
    upper = (1. if accepted == n else float(beta.ppf(.95, accepted + 1, n - accepted))) if n else None
    return {"n": n, "accepted": int(accepted), "nominal_far": target,
            "empirical_far_resolution": 1 / n if n else None, "iid_upper95": upper,
            "iid_only": True, "enough_for_nominal_iid_claim": upper is not None and upper <= target}


def replay(args):
    rows, digest = load_rows(args.recordings)
    if rows[0].evidence != "synthetic-smoke":
        raise ValueError("this replay is scoped to the inspected synthetic fixture")
    plan_file = args.plan.read_bytes()
    split = partition(rows, json.loads(plan_file)["participants"])
    trials = {key: [Trial(r.attempt_id, r.account, r.typist == r.account, r.phase, r.recording,
                          r.session_id or "", r.window_index) for r in group] for key, group in split.items()}
    phase2 = json.loads(args.archive.read_bytes())
    if phase2["fingerprints"] != {"recordings": digest, "plan": sha256(plan_file).hexdigest()}:
        raise ValueError("fixture bytes or participant manifest changed")
    torch.set_num_threads(2)
    torch.use_deterministic_algorithms(True)
    cache = FeatureCache([r for group in trials.values() for r in group])
    traced = []
    for arm in phase2["neural"]:
        if arm["seed"] != args.seed:
            continue
        mode = arm["transfer_mode"]
        old = next(p for p in arm["mean"] if p["draw"] == 201 and p["k"] == 5 and p["target_far"] == .05)
        torch.manual_seed(args.seed)
        model = make_encoder("bigru")
        if mode != "none":
            import_keyboard(args.transfer, model, mode)
        fit(model, trials, cache, "keyboard", args.seed, phase2["steps"], "triplet", "random", mode)
        if fitted_parameter_digest(model) != arm["weights_sha256"]:
            raise ValueError(f"exact transfer replay changed fitted weights for {mode}")
        measured = vectors(model, trials["validation"] + trials["test"], cache, "keyboard")
        measured.update(vectors(model, trials["train"], cache, "keyboard"))
        score = vector_scorer(measured, cache, "mean", "keyboard")
        usable = lambda row: measured[row.attempt_id] is not None
        scores = {name: matched_scores(group, usable, score, 5, 201) for name, group in trials.items()}
        dev_negative = [v for _, genuine, v in scores["validation"] if not genuine and np.isfinite(v)]
        cutoff = operating_threshold(dev_negative, .05)
        if cutoff.hex() != float(old["threshold"]).hex():
            raise ValueError(f"exact transfer replay changed the threshold for {mode}")
        digests = {}
        for name, comparisons in scores.items():
            point = point_summary(comparisons, cutoff)
            observed = [(g, outcome(value, cutoff)) for _, g, value in comparisons]
            assert sum(not genuine and value == "genuine_like" for genuine, value in observed) == point["false_accepts"]
            assert sum(value == "insufficient" for _, value in observed) == (
                len(comparisons) - point["genuine_scored"] - point["impostor_scored"])
            arrays = {label: [float(value) for _, g, value in comparisons if g == genuine and np.isfinite(value)]
                      for label, genuine in (("genuine", True), ("impostor", False))}
            if name in old:
                for field in ("false_accepts", "false_rejects", "genuine_scored", "impostor_scored", "auc"):
                    if point[field] != old[name][field]:
                        raise ValueError(f"replay changed {name} {field} for {mode}")
            digests[name] = {"metrics": point, "class_scores": arrays}
        traced.append({"mode": mode, "weights_sha256": arm["weights_sha256"], "threshold": cutoff,
                       "threshold_hex": cutoff.hex(), "validation_support": support(scores["validation"], cutoff, .05),
                       "partitions": digests})
    if len(traced) != 4:
        raise ValueError("the requested seed does not contain four transfer arms")
    composition = {}
    for name, group in split.items():
        composition[name] = {
            "accounts": sorted(set(r.account for r in group)), "rows": len(group),
            "probe_conditions": {type_: sum(r.phase == "probe" and r.input == type_ for r in group)
                                 for type_ in sorted(set(r.input for r in group))},
            "probe_days": sorted({r.day for r in group if r.phase == "probe"}),
            "actor_claim_pairs": sorted({(r.typist, r.account) for r in group if r.phase == "probe"}),
        }
    return {"evidence": "inspected-synthetic-diagnostic", "seed": args.seed, "draw": 201, "k": 5,
            "composition": composition, "arms": traced}


def figure(report, output):
    import matplotlib.pyplot as plt

    arms = report["arms"]
    fig, axes = plt.subplots(len(arms), 3, figsize=(12, 11), layout="constrained")
    for row, arm in zip(axes, arms):
        for axis, name in zip(row, ("train", "validation", "test")):
            data = arm["partitions"][name]["class_scores"]
            pooled = [v for part in arm["partitions"].values() for scores in part["class_scores"].values() for v in scores]
            # Plot 1-cosine on a log axis to resolve scores near 1. High scores
            # are on the left. Dashed line is the same unchanged cutoff.
            floor = 1e-12
            last = max(floor * 10, max(1 - value for value in pooled) * 1.1)
            first = min(1e-9, max(floor, min(1 - value for value in pooled) / 1.5))
            bins = np.geomspace(first, last, 20)
            for label, color in (("genuine", "#00786e"), ("impostor", "#b46836")):
                axis.hist([max(first, 1 - v) for v in data[label]], bins=bins, histtype="step",
                          label=label, linewidth=1.8, color=color)
            axis.axvline(max(first, 1 - arm["threshold"]), color="#25252b", linestyle="--", label="validation cutoff")
            axis.set_xscale("log")
            axis.set_xlim(first, last)
            axis.set_title(f"{arm['mode']} · {name}")
            axis.set_xlabel("1 − cosine (lower is more genuine-like)")
            axis.set_ylabel("Scored probes")
            axis.grid(axis="y", alpha=.2)
    axes[0, -1].legend(frameon=False, fontsize=8)
    fig.suptitle(f"Exact replay · inspected synthetic split, K=5, seed {report['seed']}, draw 201")
    with output.open("xb") as handle:
        fig.savefig(handle, format="png", dpi=155)
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("recordings", "plan", "archive", "transfer", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--figure", type=Path)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    if args.output.exists() or args.figure and args.figure.exists():
        parser.error("use fresh output paths")
    report = replay(args)
    write_new(args.output, report)
    if args.figure:
        figure(report, args.figure)


if __name__ == "__main__":
    main()
