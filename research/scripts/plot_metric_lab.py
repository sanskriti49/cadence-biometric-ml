"""Render aggregate research charts from phase-two JSON results."""
import argparse
import json
from pathlib import Path
from statistics import mean

import matplotlib.pyplot as plt
from matplotlib.ticker import PercentFormatter
import numpy as np


def load(path):
    return json.loads(path.read_bytes())


def point(series, role):
    return next(row[role] for row in series if row["k"] == 5 and row["draw"] == 201
                and row["target_far"] == .05 and role in row)


def annotate_percentage(ax, mode="both"):
    if mode in {"both", "x"}:
        ax.xaxis.set_major_formatter(PercentFormatter(1))
    if mode in {"both", "y"}:
        ax.yaxis.set_major_formatter(PercentFormatter(1))


def diagnostics(browser, kmt, output):
    figure, axes = plt.subplots(3, 3, figsize=(14.5, 12), layout="constrained")
    baseline = browser["baseline"]["mean_std"]
    frozen = browser["prior_frozen"]
    feature = kmt["baseline"]["logistic_pairs_train_scaled"]
    first = next(arm for arm in kmt["neural"] if arm["seed"] == 42 and arm["arm"] == "bigru-random")
    baseline_curve, frozen_curve = point(baseline, "test"), point(frozen["mean"], "test")
    trend = [(name, point(value, "validation")) for name, value in
             (("Logistic features", feature), ("BiGRU · random", first["mean"]))]
    ax = axes[0, 0]
    for label, color in (("genuine", "#008276"), ("impostor", "#ba6438")):
        hist = frozen_curve["histogram"]
        ax.stairs(hist[label], hist["edges"], label=label, color=color, linewidth=2)
    ax.set(title="Frozen browser score distributions", xlabel="Cosine score", ylabel="Attempts")
    ax.legend(frameon=False)
    ax = axes[0, 1]
    for label, curve in (("Mean/std", baseline_curve), ("Frozen neural", frozen_curve)):
        shape = curve["roc_det"]
        ax.plot(shape["fpr"], shape["tpr"], label=label)
    ax.plot([0, 1], [0, 1], color="grey", linestyle=":")
    ax.legend(frameon=False)
    ax.set(title="Synthetic browser ROC", xlabel="False acceptance", ylabel="True acceptance")
    annotate_percentage(ax)
    ax = axes[0, 2]
    for label, curve in trend:
        shape = curve["roc_det"]
        line, = ax.plot(shape["fpr"], shape["fnr"], label=label)
        ax.scatter(curve["far"], curve["frr"], color=line.get_color())
    ax.legend(frameon=False)
    ax.set(title="KMT DET · validation", xlabel="False acceptance", ylabel="False rejection", xlim=(-.005, .35))
    annotate_percentage(ax)
    ax = axes[1, 0]
    for name in ("bigru-random", "bigru-hard", "bigru-semi"):
        arm = next(item for item in browser["neural"] if item["seed"] == 42 and item["arm"] == name)
        history = arm["history"]
        line, = ax.plot([h["step"] for h in history], [h["fixed_random_validation_loss"] for h in history],
                        label=name + " val")
        ax.plot([h["step"] for h in history], [h["train_random_control_loss"] for h in history],
                "--", alpha=.55, color=line.get_color())
    ax.set(title="Triplet loss · synthetic browser", xlabel="Training step", ylabel="Fixed probe loss")
    ax.legend(fontsize=8, frameon=False)
    ax = axes[1, 1]
    z = np.asarray(frozen["geometry_validation"]["pca_2d"])
    ax.scatter(z[:, 0], z[:, 1], c=frozen["geometry_validation"]["pca_group"], cmap="viridis", s=31)
    ax.set(title="Exploratory PCA · frozen browser", xlabel="Centered PC1", ylabel="Centered PC2")
    ax = axes[1, 2]
    for label, results in (("BiGRU", first["mean"]), ("Logistic features", feature)):
        shots = sorted({p["k"] for p in results})
        error = [mean(p["validation"]["frr"] for p in results if p["k"] == k and p["target_far"] == .05)
                 for k in shots]
        ax.plot(shots, error, marker="o", label=label)
    ax.set(title="Enrollment size · KMT validation", xlabel="Enrollment trials", ylabel="FRR at 5% FAR budget")
    annotate_percentage(ax, "y")
    ax.legend(frameon=False)
    ax = axes[2, 0]
    arm = next(item for item in browser["neural"] if item["seed"] == 42 and item["arm"] == "bigru-random")
    names = ["Both", "Keyboard", "Pointer", "Half window", "Shuffled"]
    modes = [arm["mean"]] + [arm["input_ablations"][key] for key in
                            ("keyboard_only", "pointer_only", "half_sequence", "shuffle_time")]
    values = [point(mode, "test") for mode in modes]
    ax.bar(names, [v["auc"] or 0 for v in values], color="#326b9f")
    ax.set(title="Synthetic modality and sequence ablations", ylabel="ROC AUC", ylim=(0, 1))
    ax.tick_params(axis="x", labelrotation=24)
    ax = axes[2, 1]
    ax.bar(names, [v["insufficient_signal"] for v in values], color="#a8692f")
    ax.set(title="Coverage cost of ablations", ylabel="Insufficient signal", ylim=(0, 1))
    annotate_percentage(ax, "y")
    ax.tick_params(axis="x", labelrotation=24)
    ax = axes[2, 2]
    accounts = trend[0][1]["accounts_ordinal"]
    misses = [count["missed_genuine"] for count in accounts.values()]
    ax.bar(range(1, len(misses) + 1), misses, color="#007d74")
    ax.set(title="KMT account variability · logistic", xlabel="Validation account (ordinal)", ylabel="Missed genuine probes")
    for ax in axes.flat:
        ax.grid(alpha=.18, axis="y")
    figure.suptitle("Behavioral verification diagnostics\nKMT held-out card owners and synthetic browser fixture")
    with output.open("xb") as handle:
        figure.savefig(handle, format="png", dpi=145)
    plt.close(figure)


def trajectory(report, output):
    case = report["first_sequence"]
    names = ["single", "two_of_three", "decay_hysteresis"]
    figure, (ax, summary) = plt.subplots(2, 1, figsize=(11, 6), layout="constrained")
    switches = case["takeover_index"]
    for offset, name in enumerate(names):
        data = case[name]
        ax.step(range(1, len(data) + 1), [offset + .72 * window["state"] for window in data], where="post",
                label=name.replace("_", " "))
    ax.axvline(switches + 1, color="#ac632f", linestyle="--", label="Scripted change")
    ax.set(title="One scripted trajectory", xlabel="Ordered window", yticks=[])
    ax.legend(frameon=False, loc="upper left")
    results = report["summary"]
    x = np.arange(len(names))
    false = [results[name]["false_prompt_prefixes"] / results[name]["genuine_prefixes"] for name in names]
    detected = [results[name]["new_prompt_after_switch"] / results[name]["impostor_suffixes"] for name in names]
    summary.bar(x - .17, false, width=.34, label="Genuine prefix with prompt")
    summary.bar(x + .17, detected, width=.34, label="Post-switch prompt")
    summary.set(xticks=x, xticklabels=[name.replace("_", " ") for name in names], ylim=(0, 1.05))
    annotate_percentage(summary, "y")
    summary.legend(frameon=False, loc="upper left")
    figure.suptitle("Continuous risk policy comparison · scripted simulation")
    with output.open("xb") as handle:
        figure.savefig(handle, format="png", dpi=150)
    plt.close(figure)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser", type=Path, required=True)
    parser.add_argument("--kmt", type=Path, required=True)
    parser.add_argument("--policy", type=Path, required=True)
    parser.add_argument("--figure", type=Path, required=True)
    parser.add_argument("--trajectory", type=Path, required=True)
    args = parser.parse_args()
    diagnostics(load(args.browser), load(args.kmt), args.figure)
    trajectory(load(args.policy), args.trajectory)


if __name__ == "__main__":
    main()
