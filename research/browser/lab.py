"""Run the controlled feature/metric-learning research matrix without changing deployment bundles."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import platform
import random
from collections import defaultdict
from time import perf_counter

import numpy as np
import torch

from research.browser.bundle import BrowserBundle
from research.browser.lab_evaluation import (
    adaptive_enrollment, enrollment_consistency, fit_pairs, from_descriptors, linear_pair_scorer, run_points, vector_scorer,
)
from research.browser.metric_lab import Trial, fit, geometry, make_encoder, vectors
from research.browser.representations import FeatureCache, characterize, descriptors, quantiles
from research.browser.risk_lab import recorded_windows
from research.browser.study import load_rows, partition, write_new
from research.browser.transfer import export_keyboard, import_keyboard

ARMS = {
    "bigru-random": ("bigru", "triplet", "random"),
    "bigru-hard": ("bigru", "triplet", "hard"),
    "bigru-semi": ("bigru", "triplet", "semi"),
    "bigru-contrastive": ("bigru", "contrastive", "random"),
    "cnn-random": ("cnn", "triplet", "random"),
    "bigru-quality": ("bigru", "triplet", "random"),
}
PHASE2_ARMS = tuple(ARMS)


def add_training_options(parser):
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seeds", type=int, nargs="+", default=(42, 43))
    parser.add_argument("--steps", type=int, default=24)
    parser.add_argument("--threads", type=int, default=2)
    parser.add_argument("--arms", choices=PHASE2_ARMS, nargs="+", default=PHASE2_ARMS)
    parser.add_argument("--evaluate-test", action="store_true")
    parser.add_argument("--adaptive", action="store_true", help="evaluate a train-only study consistency rule")


def vector_report(model, cache, groups, modality):
    shown = groups["validation"] + groups.get("test", [])
    embedded = vectors(model, shown, cache, modality)
    val_geometry = geometry(groups["validation"], embedded)
    usable = lambda row: embedded[row.attempt_id] is not None
    result = {"geometry_validation": val_geometry, "mean": run_points(
        groups, usable, vector_scorer(embedded, cache, "mean", modality)
    )}
    for cohort in ("validation", "test"):
        rows = groups.get(cohort, [])
        if not any(row.group for row in rows):
            continue
        point = next((item for item in result["mean"] if item["k"] == 5
                      and item["target_far"] == .05 and item["draw"] == 201), None)
        if point is None:
            continue
        pools = defaultdict(list)
        for row in rows:
            if row.phase == "enrollment" and usable(row):
                pools[row.account].append(row)
        for account, pool in list(pools.items()):
            pool.sort(key=lambda row: row.attempt_id)
            random.Random(f"201:{account}").shuffle(pool)
            pools[account] = pool[:5] if len(pool) >= 5 else []
        result[f"ordered_sessions_{cohort}"] = recorded_windows(
            rows, pools, vector_scorer(embedded, cache, "mean", modality), usable, point["threshold"])
    return result, embedded


def fitted_parameter_digest(model):
    digest = sha256()
    for name, tensor in sorted(model.state_dict().items()):
        value = tensor.detach().contiguous().cpu().numpy()
        digest.update(f"{name}:{value.dtype}:{value.shape}".encode())
        digest.update(value.tobytes())
    return digest.hexdigest()


def run_lab(groups, evidence, fingerprints, args, modality):
    torch.set_num_threads(args.threads)
    torch.use_deterministic_algorithms(True)
    shown = {key: rows for key, rows in groups.items() if key != "test" or args.evaluate_test}
    rows = [row for group in shown.values() for row in group]
    cache = FeatureCache(rows)
    fitted = {}
    for method, enriched, scale in (("mean_std", False, False), ("robust_unscaled", True, False),
                                    ("robust_train_scaled", True, True)):
        data, entries = descriptors(shown, cache, modality, enriched, scale)
        embedded = from_descriptors(data)
        eligible = lambda row: embedded[row.attempt_id] is not None
        fitted[method] = run_points(shown, eligible, vector_scorer(embedded, cache, "mean", modality))
        if method == "robust_train_scaled":
            pair = fit_pairs(shown["train"], data)
            fitted["logistic_pairs_train_scaled"] = run_points(
                shown, lambda row: data[row.attempt_id][1].any(), linear_pair_scorer(pair, data))
            distributions = {side: characterize(shown[side], entries) for side in ("train", "validation")}
    report = {"schema": "behavioral-research-matrix-v2", "evidence": evidence, "fingerprints": fingerprints,
              "test_scored": bool(args.evaluate_test), "seeds": args.seeds, "steps": args.steps,
              "threads": args.threads, "torch": torch.__version__, "python": platform.python_version(),
              "train_only_feature_scaling": True,
              "split_counts": {key: {"trials": len(value), "owners": len({row.account for row in value})}
                               for key, value in groups.items()},
              "input_lengths": {name: {"key": quantiles([len(row.recording.keyboard) for row in cohort]),
                                       "pointer": quantiles([len(row.recording.pointer) for row in cohort])}
                                for name, cohort in shown.items()},
              "feature_distributions": distributions, "baseline": fitted, "neural": []}
    if getattr(args, "prior_bundle", None):
        prior = BrowserBundle(args.prior_bundle)
        result, _ = vector_report(prior.model, cache, shown, modality)
        report["prior_frozen"] = {"bundle_id": prior.id, **result}
    modes = [(arm, "none") for arm in args.arms]
    if getattr(args, "transfer", None):
        modes += [("bigru-random", mode) for mode in ("frozen", "partial", "full")]
    for seed in args.seeds:
        for arm, mode in modes:
            torch.manual_seed(seed)
            arch, objective, mining = ARMS[arm]
            fusion = "quality" if arm == "bigru-quality" else "uniform"
            model = make_encoder(arch, fusion)
            provenance = import_keyboard(args.transfer, model, mode) if mode != "none" else None
            started = perf_counter()
            history = fit(model, shown, cache, modality, seed, args.steps, objective, mining, mode)
            elapsed = perf_counter() - started
            output, embedded = vector_report(model, cache, shown, modality)
            entry = {"arm": arm, "seed": seed, "transfer_mode": mode, "source": provenance,
                     "weights_sha256": fitted_parameter_digest(model),
                     "parameters": sum(p.numel() for p in model.parameters()), "seconds_training": elapsed,
                     "history": history, **output}
            if arm == "bigru-random" and mode == "none":
                selected = shown["validation"] + shown.get("test", [])
                variants = {}
                for method in ("quality", "trimmed", "nearest", "euclidean"):
                    variants[method] = run_points(
                        shown, lambda r: embedded[r.attempt_id] is not None,
                        vector_scorer(embedded, cache, method, modality))
                entry["enrollment_variants"] = variants
                if args.adaptive:
                    enrollments = [row for row in shown["train"] if row.phase == "enrollment"]
                    trained = vectors(model, enrollments, cache, modality)
                    entry["adaptive_enrollment"] = adaptive_enrollment(
                        shown, trained, embedded, cache, modality)
                entry["enrollment_consistency"] = enrollment_consistency(
                    {role: group for role, group in shown.items() if role != "train"}, embedded, cache)
                perturbations = [("half_sequence", modality, .5, None),
                                 ("shuffle_time", modality, 1., 999)]
                if modality == "both":
                    perturbations += [("keyboard_only", "keyboard", 1., None),
                                      ("pointer_only", "pointer", 1., None)]
                entry["input_ablations"] = {}
                for name, branch, fraction, shuffle in perturbations:
                    z = vectors(model, selected, cache, branch, fraction, shuffle)
                    entry["input_ablations"][name] = run_points(
                        shown, lambda r: z[r.attempt_id] is not None,
                        vector_scorer(z, cache, "mean", branch))
                if getattr(args, "export_keyboard", None) and seed == args.seeds[0]:
                    export_keyboard(args.export_keyboard, model, {
                        "evidence": evidence, "seed": seed, "steps": args.steps,
                        "source_data": fingerprints, "source_arm": arm,
                    })
            report["neural"].append(entry)
            print(f"{arm}/{mode} seed {seed} trained in {elapsed:.2f} s", flush=True)
    write_new(args.output, report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--recordings", type=Path, required=True)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--prior-bundle", type=Path)
    parser.add_argument("--transfer", type=Path)
    parser.add_argument("--modality", choices=("both", "keyboard", "pointer"), default="both")
    add_training_options(parser)
    args = parser.parse_args()
    if args.output.exists() or min(args.steps, args.threads) < 1:
        parser.error("use positive steps and threads and a fresh output")
    if args.transfer and args.modality == "pointer":
        parser.error("keyboard transfer requires an enabled keyboard branch")
    rows, file_hash = load_rows(args.recordings)
    planned = args.plan.read_bytes()
    groups = partition(rows, json.loads(planned)["participants"])
    splits = {key: [Trial(row.attempt_id, row.account, row.typist == row.account, row.phase, row.recording,
                         row.session_id or "", row.window_index) for row in value]
              for key, value in groups.items()}
    run_lab(splits, rows[0].evidence, {"recordings": file_hash, "plan": sha256(planned).hexdigest()},
            args, args.modality)


if __name__ == "__main__":
    main()
