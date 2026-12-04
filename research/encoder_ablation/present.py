"""Summarize the frozen experiment and generate figures from its saved results."""
import argparse
import csv
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from .evaluate import read_json
from .train import write_json


NAMES = {"cnn_bigru": "CNN–BiGRU", "cnn": "1D CNN", "bigru": "BiGRU", "cnn_gru": "CNN–GRU", "tcn": "TCN"}
COLORS = {"cnn_bigru": "#25354f", "cnn": "#007a70", "bigru": "#b24728", "cnn_gru": "#8053a8", "tcn": "#196fa5"}


def distribution(values):
    values = np.asarray(values, dtype=float)
    return {"mean": float(values.mean()), "sample_sd": float(values.std(ddof=1)) if len(values) > 1 else None,
            "min": float(values.min()), "max": float(values.max()), "values": values.tolist()}


def summarize(run, protocol, data):
    summary, participants = {}, []
    for modality, result in data["modalities"].items():
        base = [result["runs"][f"cnn_bigru/{seed}"]["test"] for seed in protocol["seeds"]]
        rows = {}
        for architecture in protocol["architectures"]:
            entries = [result["runs"][f"{architecture}/{seed}"] for seed in protocol["seeds"]]
            participants.extend({"modality": modality, "architecture": architecture, "seed": seed, **record}
                                for seed, entry in zip(protocol["seeds"], entries, strict=True)
                                for record in entry["participants"])
            test = [entry["test"] for entry in entries]
            learning = [entry["training"] for entry in entries]
            latency = np.concatenate([entry["latency_ms"]["samples"] for entry in entries])
            actor_eers = [[row["eer"] for row in entry["participants"] if "eer" in row] for entry in entries]
            if not all(len(row) == len(actor_eers[0]) for row in actor_eers):
                raise ValueError("Participant coverage changed across seeds")
            actor_eers = np.mean(actor_eers, axis=0)
            actor_auc = np.mean([[row["auc"] for row in entry["participants"] if "auc" in row] for entry in entries], axis=0)
            rows[architecture] = {
                "parameters": learning[0]["parameters"], "weights_bytes": learning[0]["weights_bytes"],
                "epochs_selected": [row["selected_epoch"] for row in learning],
                "tune_auc": distribution([row["selected_tune_auc"] for row in learning]),
                "eer": distribution([row["eer"] for row in test]), "auc": distribution([row["auc"] for row in test]),
                "paired_delta_eer": distribution([row["eer"] - ref["eer"] for row, ref in zip(test, base, strict=True)]),
                "paired_delta_auc": distribution([row["auc"] - ref["auc"] for row, ref in zip(test, base, strict=True)]),
                "participant_bootstrap": result["participant_bootstrap"]["intervals"][architecture],
                "participant_eer_p10_p50_p90": np.quantile(actor_eers, [.1, .5, .9]).tolist(),
                "participant_auc_p10_p50_p90": np.quantile(actor_auc, [.1, .5, .9]).tolist(),
                "train_update_seconds": distribution([row["update_seconds"] for row in learning]),
                "fit_and_validation_seconds": distribution([row["fit_and_validation_seconds"] for row in learning]),
                "latency_ms_p50": float(np.quantile(latency, .5)), "latency_ms_p95": float(np.quantile(latency, .95)),
                "latency_per_seed_p50": [row["latency_ms"]["p50"] for row in entries],
                "operating_points": {name: {metric: distribution([row["operating_points"][name][metric] for row in test])
                                            for metric in ("far", "frr")}
                                     for name in test[0]["operating_points"]},
            }
        shipped = result["runs"]["shipped"]
        participants.extend({"modality": modality, "architecture": "shipped", "seed": None, **record}
                            for record in shipped["participants"])
        summary[modality] = {"counts": result["counts"], "architectures": rows,
                             "shipped": {**shipped["production"], **{k: v for k, v in shipped["test"].items() if k != "roc"},
                                         "latency_ms_p50": shipped["latency_ms"]["p50"],
                                         "latency_ms_p95": shipped["latency_ms"]["p95"]}}
    write_json(run / "summary.json", summary)
    fields = ("modality", "architecture", "seed", "participant", "genuine_comparisons", "impostor_comparisons", "auc", "eer",
              *(f"{key}_{metric}" for key in ("eer_cutoff", "far_0.01", "far_0.05") for metric in ("far", "frr")))
    with (run / "participants.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for participant in participants:
            points = participant.pop("operating_points", {})
            writer.writerow({**participant, **{f"{name}_{key}": value for name, rates in points.items()
                                              for key, value in rates.items()}})
    return summary


def figures(run, protocol, data, summary):
    plt.rcParams.update({"font.size": 10, "axes.spines.top": False, "axes.spines.right": False,
                         "axes.titleweight": "bold", "axes.grid": True, "grid.alpha": .18,
                         "figure.dpi": 150, "savefig.dpi": 200})
    roc_figure, roc_axes = plt.subplots(1, 2, figsize=(10, 4.5), constrained_layout=True)
    learning_figure, learning_axes = plt.subplots(2, 2, figsize=(10, 7), constrained_layout=True)
    costs_figure, costs_axes = plt.subplots(1, 2, figsize=(10, 4.5), constrained_layout=True)
    grid = np.unique(np.r_[np.geomspace(.001, .1, 140), np.linspace(.1, 1, 181)])
    epochs = range(1, protocol["epochs"] + 1)
    labels = ("Keyboard", "Mouse")
    for column, (modality, result) in enumerate(data["modalities"].items()):
        roc_axis, costs_axis = roc_axes[column], costs_axes[column]
        loss_axis, auc_axis = learning_axes[:, column]
        for architecture in protocol["architectures"]:
            color, label = COLORS[architecture], NAMES[architecture]
            entries = [result["runs"][f"{architecture}/{seed}"] for seed in protocol["seeds"]]
            tprs = []
            for entry in entries:
                curve = entry["test"]["roc"]
                tprs.append(np.interp(grid, curve["far"], curve["tpr"]))
            roc_axis.plot(grid * 100, np.mean(tprs, axis=0) * 100, color=color, label=label)
            for target_axis, key in ((loss_axis, "train_loss"), (auc_axis, "tune_auc")):
                values = np.array([[row[key] for row in entry["training"]["history"]] for entry in entries])
                target_axis.plot(epochs, values.mean(axis=0), color=color, label=label)
                target_axis.fill_between(epochs, values.min(axis=0), values.max(axis=0), color=color, alpha=.08, linewidth=0)
            metrics = summary[modality]["architectures"][architecture]
            costs_axis.errorbar(metrics["latency_ms_p50"], metrics["eer"]["mean"] * 100,
                                yerr=metrics["eer"]["sample_sd"] * 100, fmt="o", color=color, capsize=4, label=label)
        roc_axis.set(xscale="log", xlim=(.1, 100), ylim=(0, 101), xlabel="False acceptance rate (%)",
                     ylabel="True acceptance rate (%)", title=labels[column])
        for far in protocol["fixed_far_targets"]:
            roc_axis.axvline(far * 100, color="#8692a0", linewidth=.7, linestyle="--", zorder=0)
        costs_axis.set(xscale="log", xlabel="Median encoder latency (ms, log scale)", ylabel="Test EER (%)",
                       title=labels[column])
        loss_axis.set(title=labels[column], xlabel="Epoch", ylabel="Mean training triplet loss")
        auc_axis.set(xlabel="Epoch", ylabel="Tuning ROC-AUC")
    roc_axes[0].legend(loc="lower right", fontsize=8)
    learning_axes[0, 0].legend(fontsize=8)
    costs_axes[0].legend(fontsize=8)
    for figure, name, title in ((roc_figure, "roc", "Held-out KMT verification · Mean of three seeds"),
                                (learning_figure, "learning", "Training and tuning · Mean and seed range"),
                                (costs_figure, "latency-vs-eer", "Verification and compute · Error bars show seed SD")):
        figure.suptitle(title, fontweight="bold", color="#25354f")
        figure.savefig(run / f"{name}.png", bbox_inches="tight")
        plt.close(figure)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    args = parser.parse_args()
    protocol = read_json(args.run / "run.json")["protocol"]
    data = read_json(args.run / "test.json")
    summary = summarize(args.run, protocol, data)
    figures(args.run, protocol, data, summary)


if __name__ == "__main__":
    main()
