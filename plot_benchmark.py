"""Draw matched-probe ROC and DET views for a declared shot and enrollment draw."""
import argparse
import json
from pathlib import Path

import matplotlib.pyplot as plt
from matplotlib.ticker import PercentFormatter
import numpy as np


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, action="append", required=True)
    parser.add_argument("--draw", type=int, default=101)
    parser.add_argument("--k", type=int, default=5)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    figure, (roc, det) = plt.subplots(1, 2, figsize=(12, 4.8), layout="constrained")
    for path in args.report:
        report = json.loads(path.read_bytes())
        entries = [run for run in report["runs"] if run["draw"] == args.draw and run["k"] == args.k]
        if not entries:
            parser.error(f"requested draw or K is absent from {path.name}")
        chart = entries[0]["test"]["roc_det"]
        x = np.asarray(chart["fpr"])
        auc = entries[0]["test"]["auc"]
        label = f"{report['architecture']} (AUC {auc:.3f})"
        line, = roc.plot(x, chart["tpr"], lw=1.9, label=label)
        det.plot(x, chart["fnr"], color=line.get_color(), lw=1.9, label=report["architecture"])
        for run in entries:
            if run["dev_target_far"] == .01:
                point = run["test"]
                det.scatter(point["far"], point["frr"], color=line.get_color(), s=42, zorder=3,
                            edgecolor="white", linewidth=.7)
    roc.plot([0, 1], [0, 1], color="#999999", linestyle=":", label="Chance")
    roc.set(title="Receiver operating characteristic", xlabel="False acceptance rate", ylabel="True acceptance rate",
            xlim=(0, 1), ylim=(0, 1.02))
    det.set(title="Detection error trade-off · operating region", xlabel="False acceptance rate",
            ylabel="False rejection rate", xlim=(-.004, .16), ylim=(0, 1.02))
    for axis in (roc, det):
        axis.xaxis.set_major_formatter(PercentFormatter(1))
        axis.yaxis.set_major_formatter(PercentFormatter(1))
        axis.grid(alpha=.22)
        axis.legend(loc="best", frameon=False)
    figure.suptitle(f"KMT held-out card owners · K={args.k} · enrollment draw {args.draw}\n"
                    "Dots mark thresholds chosen for 1% FAR in validation")
    with args.output.open("xb") as output:
        figure.savefig(output, format="png", dpi=180)
    plt.close(figure)


if __name__ == "__main__":
    main()
