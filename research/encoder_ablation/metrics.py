"""Calibration, operating points, and two-sided participant uncertainty."""
import numpy as np
from sklearn.metrics import auc, roc_curve


def eer(far, frr):
    difference = far - frr
    upper = int(np.searchsorted(difference, 0.0))
    if difference[upper] == 0:
        return float(far[upper])
    low = upper - 1
    fraction = -difference[low] / (difference[upper] - difference[low])
    return float(far[low] + (far[upper] - far[low]) * fraction)


def rates(labels, scores, threshold):
    return {"far": float(np.mean(scores[~labels] >= threshold)),
            "frr": float(np.mean(scores[labels] < threshold))}


def calibrate(labels, scores, targets):
    far, tpr, thresholds = roc_curve(labels.ravel(), scores.ravel(), drop_intermediate=False)
    thresholds[0] = np.nextafter(scores.max(), np.inf)
    points = {"eer_cutoff": float(thresholds[np.argmin(np.abs(far - (1 - tpr)))])}
    for target in targets:
        supported = np.flatnonzero(far <= target)
        # Tied true-accept rates favor stricter (higher) similarity thresholds.
        best = supported[np.argmax(tpr[supported])]
        points[f"far_{target:g}"] = float(thresholds[best])
    return points


def verify(labels, scores, thresholds=None, *, include_curve=False):
    far, tpr, _ = roc_curve(labels.ravel(), scores.ravel(), drop_intermediate=False)
    result = {"eer": eer(far, 1 - tpr), "auc": float(auc(far, tpr))}
    if thresholds is not None:
        result["operating_points"] = {name: rates(labels, scores, threshold) for name, threshold in thresholds.items()}
    if include_curve:
        result["roc"] = {"far": far.tolist(), "tpr": tpr.tolist()}
    return result


class ClusterROC:
    """Pre-sort tied scores once, then recompute ROC for each participant draw."""
    def __init__(self, labels, scores, probe_actors, claim_actors):
        self.order = order = np.argsort(-scores.ravel(), kind="stable")
        self.positive = labels.ravel()[order]
        ordered_scores = scores.ravel()[order]
        self.ends = np.r_[np.flatnonzero(np.diff(ordered_scores)), len(order) - 1]
        probes = np.broadcast_to(probe_actors[:, None], scores.shape)
        claims = np.broadcast_to(claim_actors[None, :], scores.shape)
        self.probes = probes.ravel()[order]
        self.claims = claims.ravel()[order]

    def evaluate(self, counts):
        counts = np.asarray(counts)
        probes = counts[self.probes]
        weights = np.where(self.positive, probes, probes * counts[self.claims])
        pos = np.cumsum(weights * self.positive)[self.ends]
        neg = np.cumsum(weights * ~self.positive)[self.ends]
        if not (pos[-1] and neg[-1]):
            return None
        far, tpr = np.r_[0, neg / neg[-1]], np.r_[0, pos / pos[-1]]
        return eer(far, 1 - tpr), float(auc(far, tpr))
