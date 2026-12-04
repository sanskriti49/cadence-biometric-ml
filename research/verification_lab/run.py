"""Frozen-encoder verification experiments; open only KMT development files."""
import argparse
from collections import defaultdict
from pathlib import Path
from time import perf_counter_ns

import numpy as np
import torch
from scipy.stats import spearmanr

from ml.cadence.model import MODALITIES, embed, load_model, padded
from research.encoder_ablation.data import audit_disjoint, dataset_fingerprint, file_partitions, load_protocol, read_split
from research.encoder_ablation.metrics import ClusterROC, calibrate, verify
from research.encoder_ablation.train import ROOT, environment, write_json


def normalize(vectors):
    return vectors / np.maximum(1e-12, np.linalg.norm(vectors, axis=-1, keepdims=True))


class Fold:
    def __init__(self, split, model):
        self.actors = sorted(split.participants)
        owner = {actor: i for i, actor in enumerate(self.actors)}
        self.probe = np.array([i for i, (_, trial, _) in enumerate(split.keys) if trial > 5])
        self.actor = np.array([owner[split.keys[i][0]] for i in self.probe])
        self.labels = self.actor[:, None] == np.arange(len(owner))
        self.keys = [split.keys[i] for i in self.probe]
        self.enrollment = defaultdict(list)
        for i, (actor, trial, _) in enumerate(split.keys):
            if trial <= 5:
                self.enrollment[actor].append((i, trial))
        self.length, self.quality, self.vectors = {}, {}, {}
        for modality, evidence in split.evidence.items():
            self.length[modality] = np.array([len(row.values) if row is not None else 0 for row in evidence])
            self.quality[modality] = np.array([row.reliability(modality) if row is not None else 0 for row in evidence])
            vectors = embed(model.models[modality], evidence)
            if any(row is not None and vector is None for row, vector in zip(evidence, vectors, strict=True)):
                raise ValueError("An eligible window failed encoder validation")
            self.vectors[modality] = np.stack([v.numpy() if v is not None else np.full(32, np.nan) for v in vectors])

    def profiles(self, modality, count=5, diverse=False, weighted=False):
        vectors, quality = self.vectors[modality], self.quality[modality]
        centers = np.full((len(self.actors), 32), np.nan)
        details = {}
        for j, actor in enumerate(self.actors):
            trials = defaultdict(list)
            for index, trial in self.enrollment[actor]:
                if quality[index] > 0:
                    trials[trial].append(index)
            if diverse:
                order = [index for rank in range(max(map(len, trials.values()), default=0))
                         for windows in trials.values() for index in windows[rank:rank + 1]]
            else:
                order = [index for windows in trials.values() for index in windows]
            if len(order) < count:
                continue
            chosen = order[:count]
            values = vectors[chosen]
            weights = quality[chosen] if weighted else np.ones(count)
            weighted_values = values * weights[:, None]
            total = weighted_values.sum(axis=0)
            centers[j] = normalize(total)
            loo = np.sum(values * normalize(total - weighted_values), axis=1)
            distinct = sum(bool(set(windows).intersection(chosen)) for windows in trials.values())
            details[actor] = {"distinct_trials": distinct, "loo_mean": float(loo.mean()), "loo_sd": float(loo.std(ddof=1))}
        return centers, details

    def score(self, modality, **settings):
        centers, details = self.profiles(modality, **settings)
        return np.clip(self.vectors[modality][self.probe] @ centers.T, -1, 1), details


def outcome(labels, scores, thresholds=None, mask=None):
    mask = np.isfinite(scores) if mask is None else mask & np.isfinite(scores)
    available = labels[mask]
    coverage = float(mask.mean()) if mask.size else 0.
    report = {"scored": int(mask.sum()), "possible": int(mask.size), "coverage": coverage,
              "abstention": 1 - coverage, "genuine": int(available.sum()), "impostor": int((~available).sum())}
    if available.any() and (~available).any():
        report.update(verify(available, scores[mask], thresholds))
    return report


def compare(cal, dev, arms, directory, *, uncertainty=False):
    common = [np.logical_and.reduce([np.isfinite(pair[i]) for pair in arms.values()]) for i in (0, 1)]
    result = {}
    for name, (cal_scores, dev_scores) in arms.items():
        available = np.isfinite(cal_scores)
        points = calibrate(cal.labels[available], cal_scores[available], [.01, .05])
        entry = {"thresholds": points, "calibration": outcome(cal.labels, cal_scores, points),
                 "assessment": outcome(dev.labels, dev_scores, points)}
        entry["assessment"]["scorable_probe_windows"] = int(np.isfinite(dev_scores).any(axis=1).sum())
        labels = cal.labels[common[0]]
        if labels.any() and (~labels).any():
            paired = calibrate(labels, cal_scores[common[0]], [.01, .05])
            entry["matched"] = outcome(dev.labels, dev_scores, paired, common[1])
        result[name] = entry
    if uncertainty and common[1].any():
        # Re-use the ablation's two-sided cluster weighting with matched cells.
        probes = np.broadcast_to(dev.actor[:, None], dev.labels.shape)[common[1]]
        claims = np.broadcast_to(np.arange(len(dev.actors)), dev.labels.shape)[common[1]]
        labels = dev.labels[common[1]][:, None]
        draws = np.random.default_rng(51628).multinomial(len(dev.actors), np.full(len(dev.actors), 1 / len(dev.actors)), 500)
        baseline = None
        for name, (_, scores) in arms.items():
            # Each retained pair is a one-column row, so pass the corresponding claim IDs explicitly.
            roc = ClusterROC(labels, scores[common[1]][:, None], probes, np.zeros(1, dtype=int))
            roc.claims = claims[roc.order]
            values = np.array([roc.evaluate(draw) or (np.nan, np.nan) for draw in draws])
            if baseline is None:
                baseline = values
            if np.isfinite(values[:, 0]).any():
                result[name]["matched_delta_eer_ci"] = np.nanquantile(values[:, 0] - baseline[:, 0], [.025, .975]).tolist()
    write_json(directory, result)
    return result


def accumulate(fold, scores, windows):
    output = np.full_like(scores, np.nan)
    lookup = {key: i for i, key in enumerate(fold.keys)}
    for row, (actor, trial, index) in enumerate(fold.keys):
        if index + 1 < windows:
            continue
        indexes = [lookup.get((actor, trial, prior)) for prior in range(index - windows + 1, index + 1)]
        if None in indexes:
            continue
        block = scores[indexes]
        # Ineligible slots advance the causal clock; remaining observations can contribute.
        counts = np.isfinite(block).sum(axis=0)
        output[row] = np.divide(np.nansum(block, axis=0), counts, out=np.full(scores.shape[1], np.nan), where=counts > 0)
    return output


def detection(fold, scores, threshold, matched_trials=None, *, genuine=False):
    cases = defaultdict(list)
    for row, (actor, trial, index) in enumerate(fold.keys):
        if matched_trials is not None and (actor, trial) not in matched_trials:
            continue
        for claim in np.flatnonzero(fold.labels[row] == genuine):
            cases[(actor, trial, int(claim))].append((index, scores[row, claim]))
    hits = [min(found) for values in cases.values()
            if (found := [15 * (index + 1) for index, value in values if value < threshold])]
    eligible = sum(any(np.isfinite(score) for _, score in values) for values in cases.values())
    return {"trials_against_claims": len(cases), "scorable": eligible, "detected": len(hits),
            "detected_fraction": len(hits) / len(cases) if cases else None,
            "nominal_detected_p50_seconds": float(np.median(hits)) if hits else None,
            "nominal_detected_p90_seconds": float(np.quantile(hits, .9)) if hits else None}


def diagnostics(fold, modality, scores, details, cutoff):
    labels = fold.labels
    lengths = fold.length[modality][fold.probe]
    finite = np.isfinite(scores)
    groups = (8, 16, 25, 97) if modality == "keyboard" else (12, 30, 60, 97)
    cohorts = {}
    for low, high in zip(groups, groups[1:]):
        subset = (lengths >= low) & (lengths < high)
        cohorts[f"{low}-{high - 1}"] = {"windows": int(subset.sum()),
                                       **outcome(labels[subset], scores[subset], {"far_0.05": cutoff})}
    by_actor = {}
    for i, actor in enumerate(fold.actors):
        row = outcome(labels[:, i], scores[:, i], {"far_0.05": cutoff})
        by_actor[actor] = {**details.get(actor, {}), **row}
    def association(a, b):
        coefficient = float(spearmanr(a, b).statistic) if len(a) > 2 else np.nan
        return coefficient if np.isfinite(coefficient) else None
    g_rows, g_cols = np.where(labels & finite)
    overlap = {name: np.quantile(scores[mask & finite], [.05, .5, .95]).tolist()
               for name, mask in (("genuine", labels), ("impostor", ~labels))}
    return {"by_actor": by_actor, "length_bands": cohorts, "eligible_windows": int((lengths > 0).sum()),
            "total_windows": len(lengths), "score_p05_p50_p95": overlap,
            "length_genuine_spearman": association(lengths[g_rows], scores[g_rows, g_cols]),
            "loo_vs_claimant_eer_spearman": association([r["loo_mean"] for r in by_actor.values() if "eer" in r],
                                                        [r["eer"] for r in by_actor.values() if "eer" in r])}


def cohort_normalize(fold, modality, scores, cohort_centers):
    pool = cohort_centers[np.isfinite(cohort_centers).all(axis=1)]
    background = fold.vectors[modality][fold.probe] @ pool.T
    return (scores - background.mean(axis=1, keepdims=True)) / background.std(axis=1, keepdims=True).clip(.05)


def fusion(fold, scores, center, scale, weighted):
    matrix = np.stack([(scores[m] - center[i]) / scale[i] for i, m in enumerate(MODALITIES)])
    weight = np.stack([fold.quality[m][fold.probe, None] for m in MODALITIES]) if weighted else 1.
    weights = np.isfinite(matrix) * weight
    denominator = weights.sum(axis=0)
    return np.divide((np.nan_to_num(matrix) * weights).sum(axis=0), denominator,
                     out=np.full_like(denominator, np.nan, dtype=float), where=denominator > 0)


def latency(model, split):
    torch.set_num_threads(1)
    probes = {}
    for modality in MODALITIES:
        values = [e.values for e in split.evidence[modality] if e is not None]
        values.sort(key=len)
        probes[modality] = padded([values[len(values) // 2]])
    arms = (*MODALITIES, "both")
    timings = {arm: [] for arm in arms}
    with torch.inference_mode():
        for step in range(230):
            for offset in range(3):
                arm = arms[(step + offset) % 3]
                start = perf_counter_ns()
                for m in MODALITIES if arm == "both" else (arm,):
                    model.models[m](*probes[m])
                if step >= 30:
                    timings[arm].append((perf_counter_ns() - start) / 1e6)
    return {"threads": 1, "frames": {m: int(inputs[1].item()) for m, inputs in probes.items()},
            "encoder_forward_ms": {arm: {"p50": float(np.median(values)), "p95": float(np.quantile(values, .95))}
                                   for arm, values in timings.items()}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    protocol = load_protocol()
    files = file_partitions(args.data, protocol)
    torch.set_num_threads(2)
    torch.set_num_interop_threads(1)
    development = {key: read_split(files[key], protocol) for key in ("train", "calibration", "tune")}
    audit_disjoint(*development.values())
    if any(split.overlapping_trial_ranges for split in development.values()):
        raise ValueError("Unexpected trial time overlap")
    model = load_model(ROOT / "models/browser-human-kmt")
    train, cal, dev = [Fold(development[name], model) for name in development]
    write_json(args.output / "manifest.json", {"model": model.id, "environment": environment(),
               "development_sha256": dataset_fingerprint(*development.values()),
               "roles": {name: split.participants for name, split in development.items()}})
    baseline = [{m: fold.score(m)[0] for m in MODALITIES} for fold in (cal, dev)]
    for modality in MODALITIES:
        base = tuple(row[modality] for row in baseline)
        arms = {"first5": base}
        diversity = {"first5": base}
        profiles = {}
        profiles["first5"] = {name: fold.profiles(modality)[1] for name, fold in (("calibration", cal), ("assessment", dev))}
        for name, settings in (("first3", {"count": 3}), ("first8", {"count": 8}),
                               ("diverse5", {"diverse": True}), ("weighted5", {"weighted": True})):
            pair = tuple(fold.score(modality, **settings)[0] for fold in (cal, dev))
            profiles[name] = {name: fold.profiles(modality, **settings)[1]
                              for name, fold in (("calibration", cal), ("assessment", dev))}
            (arms if name in ("first3", "first8") else diversity)[name] = pair
        write_json(args.output / f"{modality}-profiles.json", profiles)
        centers = train.profiles(modality)[0]
        diversity["cohort_norm"] = tuple(cohort_normalize(fold, modality, score, centers)
                                          for fold, score in zip((cal, dev), base))
        compare(cal, dev, arms, args.output / f"{modality}-count.json")
        results = compare(cal, dev, diversity, args.output / f"{modality}-scoring.json", uncertainty=True)
        details = dev.profiles(modality)[1]
        cut = results["first5"]["thresholds"]["far_0.05"]
        write_json(args.output / f"{modality}-diagnosis.json", diagnostics(dev, modality, base[1], details, cut))
    imp = [baseline[0][m][~cal.labels & np.isfinite(baseline[0][m])] for m in MODALITIES]
    center, scale = [v.mean() for v in imp], [max(.05, v.std()) for v in imp]
    fused = {"keyboard": tuple(row["keyboard"] for row in baseline), "pointer": tuple(row["pointer"] for row in baseline)}
    for kind in ("equal", "quality"):
        fused[kind] = tuple(fusion(fold, row, center, scale, kind == "quality")
                            for fold, row in zip((cal, dev), baseline))
    compare(cal, dev, fused, args.output / "fusion.json", uncertainty=True)
    for modality in ("keyboard", "pointer", "quality"):
        arms = {str(w * 15): tuple(accumulate(fold, scores, w) for fold, scores in zip((cal, dev), fused[modality]))
                for w in (1, 2, 3, 4)}
        results = compare(cal, dev, arms, args.output / f"{modality}-accumulation.json", uncertainty=True)
        # Exploratory follow-up: keep every current-window decision opportunity.
        adaptive = tuple(np.where(np.isfinite(current), np.where(np.isfinite(prior), prior, current), np.nan)
                         for current, prior in zip(arms["15"], arms["30"]))
        compare(cal, dev, {"15": arms["15"], "available_30": adaptive},
                args.output / f"{modality}-full-coverage.json", uncertainty=True)
        common_trials = {(actor, trial) for (actor, trial, _), row in zip(dev.keys, arms["60"][1], strict=True)
                         if np.isfinite(row).any()}
        delays = {}
        for budget, (_, scores) in arms.items():
            cutoff = results[budget]["thresholds"]["far_0.05"]
            delays[budget] = {"all": detection(dev, scores, cutoff),
                              "matched_trials": detection(dev, scores, cutoff, common_trials),
                              "genuine_first_rejections": detection(dev, scores, cutoff, genuine=True)}
            if budget != "15":
                compare(cal, dev, {"15": arms["15"], budget: arms[budget]},
                        args.output / f"{modality}-matched-15-vs-{budget}.json", uncertainty=True)
        write_json(args.output / f"{modality}-delay.json", delays)
    write_json(args.output / "latency.json", latency(model, development["tune"]))


if __name__ == "__main__":
    main()
