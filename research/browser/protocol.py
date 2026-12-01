"""Fixed-probe few-shot evaluation and validation-only operating points."""
from collections import defaultdict
from decimal import Decimal

import numpy as np
from sklearn.metrics import roc_auc_score, roc_curve


def operating_threshold(negative_scores, max_far):
    """Least restrictive threshold honoring empirical FAR with ties kept together."""
    negatives = np.asarray(negative_scores, dtype=np.float64)
    if (negatives.ndim != 1 or not len(negatives)
            or not np.isfinite(negatives).all() or not 0 <= max_far < 1):
        raise ValueError("threshold calibration needs negative scores and 0 <= FAR < 1")
    negatives = np.sort(negatives)[::-1]
    budget = int(Decimal(str(max_far)) * len(negatives))
    return float(np.nextafter(np.float64(negatives[budget]), np.inf))


def metrics(rows, threshold):
    labels = np.asarray([row[1] for row in rows], dtype=bool)
    scores = np.asarray([row[2] for row in rows], dtype=np.float64)
    scored = np.isfinite(scores)
    genuine, impostors = scores[labels & scored], scores[~labels & scored]
    tp, fa = np.count_nonzero(genuine >= threshold), np.count_nonzero(impostors >= threshold)
    counts = {"genuine_attempts": int(labels.sum()), "impostor_attempts": int((~labels).sum()),
              "genuine_scored": len(genuine), "impostor_scored": len(impostors),
              "false_accepts": int(fa), "false_rejects": int(len(genuine) - tp)}
    rates = {"far": float(fa / len(impostors)) if len(impostors) else None,
             "frr": float(1 - tp / len(genuine)) if len(genuine) else None,
             "tar": float(tp / len(genuine)) if len(genuine) else None,
             "genuine_step_up": float(1 - tp / labels.sum()) if labels.any() else None,
             "impostor_acceptance_per_attempt": float(fa / (~labels).sum()) if (~labels).any() else None,
             "impostor_step_up": float(1 - fa / (~labels).sum()) if (~labels).any() else None,
             "insufficient_signal": float(1 - scored.mean()) if len(rows) else None}
    if not len(genuine) or not len(impostors):
        return {**counts, **rates, "auc": None, "eer": None}
    fpr, tpr, thresholds = roc_curve(labels[scored], scores[scored], drop_intermediate=False)
    fnr = 1 - tpr
    i = np.argmin(abs(fnr - fpr))
    return {**counts, **rates, "auc": float(roc_auc_score(labels[scored], scores[scored])),
            "eer": float((fpr[i] + fnr[i]) / 2),
            "roc_det": {"fpr": fpr.tolist(), "tpr": tpr.tolist(), "fnr": fnr.tolist(),
                        "thresholds": [float(t) if np.isfinite(t) else None for t in thresholds]},
            "score_quantiles": {name: np.quantile(group, [0, .05, .25, .5, .75, .95, 1]).tolist()
                                for name, group in (("genuine", genuine), ("impostor", impostors))}}


def cluster_intervals(rows, threshold, seed, repetitions=300):
    """Account-cluster bootstrap conditional on this fitted model and enrollment draw."""
    grouped = defaultdict(list)
    for row in rows:
        grouped[row[0]].append(row)
    accounts = sorted(grouped)
    rng = np.random.default_rng(seed)
    values = defaultdict(list)
    for _ in range(repetitions):
        clusters = rng.choice(accounts, len(accounts))
        probes = [row for account in clusters for row in grouped[account]]
        point = metrics(probes, threshold)
        for name in ("far", "frr", "tar", "eer", "auc", "genuine_step_up", "insufficient_signal"):
            if point[name] is not None:
                values[name].append(point[name])
    return {key: np.quantile(series, [0.025, 0.975]).tolist() for key, series in values.items()}
