"""Fixed development-only missing-stream and embedding-dimension comparisons."""
from copy import copy

import numpy as np
from sklearn.decomposition import PCA
import torch

from research.browser.hybrid import Scorers, descriptors, episodes, perturb_cache, safe_logistic
from research.browser.hybrid_lab import PARTS, all_vectors
from research.browser.lab import fitted_parameter_digest
from research.browser.lab_evaluation import pair_difference
from research.browser.metric_lab import fit, make_encoder
from research.browser.protocol import metrics, operating_threshold
from research.browser.study import write_new


MODES = ("both", "keyboard", "pointer")
DRAWS = (201, 202, 203)
TARGETS = (.01, .05)
FEATURES = ("statistical", "neural", "neural_present", "keyboard_cosine", "pointer_cosine",
            "keyboard_present", "pointer_present", "keyboard_log_count", "pointer_log_count")


def mode_view(scorer, model, rows, fit_rows, modality, seed):
    if modality == "both":
        return scorer
    removed = "no_pointer" if modality == "keyboard" else "no_keyboard"
    changed = copy(scorer)
    changed.cache = perturb_cache(scorer.cache, rows, removed, seed)
    changed.statistics = descriptors(rows, changed.cache, fit_rows)
    changed.embeddings = all_vectors(model, rows, changed.cache)
    return changed


def fit_modality_statistical(view, rows):
    x, y = [], []
    for profile, probe in episodes(rows, 7, 1301):
        for sample in profile:
            diff = pair_difference(view.statistics[sample.attempt_id], view.statistics[probe.attempt_id])
            if diff is not None:
                x.append(diff)
                y.append(probe.genuine)
    return safe_logistic(x, y)


def cosine(a, b):
    if not len(a) or b is None:
        return np.nan
    centroid = np.mean(a, axis=0)
    denom = np.linalg.norm(centroid) * np.linalg.norm(b)
    return np.clip(float(centroid @ b) / denom, -1., 1.) if denom > 1e-12 else np.nan


def projections(embedded, fit_rows):
    train = [embedded[row.attempt_id].numpy() for row in fit_rows
             if row.genuine and embedded[row.attempt_id] is not None]
    pca = PCA(svd_solver="full").fit(train)
    result = {}
    for key, vec in embedded.items():
        if vec is None:
            continue
        centered = vec.numpy() - pca.mean_
        components = pca.components_ @ centered
        result[key] = {"full": vec.numpy(), "centered_full": centered, "pca2": components[:2],
                       "pca8": components[:8]}
    return result, pca.explained_variance_ratio_.tolist()


def rows_for(views, cohort, draw, heads, dropout, projected):
    output, contributions = {}, []
    for profile, probe in episodes(cohort, 5, draw):
        raw = {mode: view._raw(profile, probe) for mode, view in views.items()}
        before = views["both"].fusion["quality_hybrid"]
        scaler, logistic = tuple(before.named_steps.values())
        for mode, values in raw.items():
            scores = {}
            if values is not None:
                x = Scorers._fusion_features(values, "quality_hybrid")
                scores = {
                    "statistical": values[0],
                    "modality_statistical": float(heads[mode].decision_function(values[4]).mean()),
                    "neural": values[1],
                    "clean_fusion": float(before.decision_function([x])[0]),
                    "dropout_fusion": float(dropout.decision_function([x])[0]),
                }
                if mode == "pointer" and raw["both"] is not None and not probe.genuine:
                    clean = Scorers._fusion_features(raw["both"], "quality_hybrid")
                    contributions.append(logistic.coef_[0] * (scaler.transform([x])[0] - scaler.transform([clean])[0]))
                if mode == "both" and probe.attempt_id in projected:
                    for name, value in projected[probe.attempt_id].items():
                        sources = [projected[s.attempt_id][name] for s in profile if s.attempt_id in projected]
                        scores[name] = cosine(sources, value)
            output.setdefault(mode, []).append((probe.account, probe.genuine, scores))
    return output, contributions


def operating_point(calibration, assessment, name, target):
    def get(scores):
        value = scores.get(name)
        return float(value) if value is not None else np.nan

    eligible = [get(scores) for _, genuine, scores in calibration if not genuine and np.isfinite(get(scores))]
    if not eligible:
        return None
    cutoff = operating_threshold(eligible, target)
    result = metrics([(owner, genuine, get(scores)) for owner, genuine, scores in assessment], cutoff)
    columns = ("auc", "eer", "far", "frr", "tar", "insufficient_signal", "genuine_step_up", "impostor_step_up",
               "genuine_attempts", "impostor_attempts", "genuine_scored", "impostor_scored",
               "impostor_acceptance_per_attempt")
    return {"cutoff": cutoff, "validation_impostors": len(eligible), **{column: result[column] for column in columns}}


def run(parts, cache, args, evidence, fingerprints):
    if set(parts) != set(PARTS) or args.output.exists() or not evidence.startswith("kmt"):
        raise ValueError("this fixed diagnostic takes only KMT development owners and a fresh output path")
    torch.set_num_threads(args.threads)
    torch.use_deterministic_algorithms(True)
    rows = [row for group in parts.values() for row in group]
    plain = descriptors(rows, cache, parts["fit"])
    report = {"format": "kmt-closure-v1", "evidence": evidence, "fingerprints": fingerprints,
              "steps": args.steps, "seeds": args.seeds, "draws": DRAWS, "targets": TARGETS, "runs": []}
    for seed in args.seeds:
        torch.manual_seed(seed)
        model = make_encoder("bigru")
        fit(model, {"train": parts["fit"], "validation": parts["fusion"]}, cache, "both",
            seed, args.steps, "triplet", "random")
        embedded = all_vectors(model, rows, cache)
        base = Scorers(parts["fit"], parts["fusion"], cache, plain, embedded)
        views = {mode: mode_view(base, model, rows, parts["fit"], mode, seed) for mode in MODES}
        heads = {mode: (base.stat if mode == "both" else fit_modality_statistical(view, parts["fit"]))
                 for mode, view in views.items()}
        dropout_x, dropout_y = [], []
        for view in views.values():
            for k in (3, 5, 7):
                for draw in (1302, 1303):
                    for profile, probe in episodes(parts["fusion"], k, draw):
                        raw = view._raw(profile, probe)
                        if raw is not None:
                            dropout_x.append(Scorers._fusion_features(raw, "quality_hybrid"))
                            dropout_y.append(probe.genuine)
        dropout = safe_logistic(dropout_x, dropout_y, scale=True)
        projected, spectrum = projections(embedded["both"], parts["fit"])
        entry = {"seed": seed, "weights_sha256": fitted_parameter_digest(model), "pca_spectrum": spectrum,
                 "observations": []}
        shifts = []
        for draw in DRAWS:
            scored = {}
            for fold in ("validation_a", "validation_b"):
                scored[fold], added = rows_for(views, parts[fold], draw, heads, dropout, projected)
                shifts.extend(added)
            for calibration, assessment in (("validation_a", "validation_b"), ("validation_b", "validation_a")):
                for mode in MODES:
                    clean = scored[calibration]["both"]
                    matched = scored[calibration][mode]
                    assess = scored[assessment][mode]
                    for target in TARGETS:
                        arms = {
                            "statistical_clean_cutoff": operating_point(clean, assess, "statistical", target),
                            "fusion_clean_cutoff": operating_point(clean, assess, "clean_fusion", target),
                            "fusion_mode_cutoff": operating_point(matched, assess, "clean_fusion", target),
                            "dropout_mode_cutoff": operating_point(matched, assess, "dropout_fusion", target),
                            "mode_statistical": operating_point(matched, assess, "modality_statistical", target),
                            "mode_neural": operating_point(matched, assess, "neural", target),
                        }
                        if mode == "both":
                            for name in ("full", "centered_full", "pca2", "pca8"):
                                arms[name] = operating_point(matched, assess, name, target)
                        else:
                            arms["abstain"] = {"far": None, "frr": None, "insufficient_signal": 1.,
                                               "genuine_step_up": 1., "impostor_step_up": 1.,
                                               "impostor_acceptance_per_attempt": 0.}
                        entry["observations"].append({"draw": draw, "calibration": calibration, "assessment": assessment,
                                                      "mode": mode, "target_far": target, "arms": arms})
        entry["pointer_only_impostor_mean_logit_shift"] = dict(zip(FEATURES, np.mean(shifts, axis=0).tolist()))
        report["runs"].append(entry)
        print(f"completed fixed KMT closure comparisons for seed {seed}", flush=True)
    write_new(args.output, report)
