"""Freeze calibration, then evaluate all selected encoders on the final KMT fold."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import random
from time import perf_counter_ns

import numpy as np
import torch

from ml.cadence.model import load_model
from .data import Verification, audit_disjoint, dataset_fingerprint, describe_split, file_partitions, read_split
from .encoders import build
from .metrics import ClusterROC, calibrate, verify
from .train import ROOT, arm_path, digest, environment, load_tensor, source_hashes, write_json


PRODUCTION = ROOT / "models/browser-human-kmt"


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def load_arm(run, modality, architecture, seed, protocol):
    directory = arm_path(run, modality, architecture, seed)
    weights_path = directory / "weights.pt"
    training = read_json(directory / "training.json")
    if (len(training["history"]) != protocol["epochs"] or training["weights_sha256"] != digest(weights_path)
            or (training["modality"], training["architecture"], training["seed"]) != (modality, architecture, seed)):
        raise ValueError(f"Training record or weights failed validation in {directory}")
    model = build(architecture, modality, protocol)
    model.load_state_dict(load_tensor(weights_path))
    return model.eval().requires_grad_(False), training


def all_models(run, production, modality, protocol):
    for architecture in protocol["architectures"]:
        for seed in protocol["seeds"]:
            model, training = load_arm(run, modality, architecture, seed, protocol)
            yield f"{architecture}/{seed}", model, training
    yield "shipped", production.models[modality], None


def freeze(run, protocol, split, production):
    selection = {}
    for modality in protocol["modalities"]:
        samples = Verification(split, modality, protocol)
        entries, tuning = {}, defaultdict(list)
        for name, model, training in all_models(run, production, modality, protocol):
            scores = samples.similarities(model)
            thresholds = calibrate(samples.labels, scores, protocol["fixed_far_targets"])
            entries[name] = {"thresholds": thresholds, "calibration": verify(samples.labels, scores, thresholds)}
            if training is not None:
                entries[name]["training_record_sha256"] = digest(arm_path(
                    run, modality, training["architecture"], training["seed"]) / "training.json")
                tuning[training["architecture"]].append(training["selected_tune_auc"])
        averages = {name: float(np.mean(values)) for name, values in tuning.items()}
        selection[modality] = {"tuning_mean_auc": averages, "tuning_selected_architecture": max(averages, key=averages.get),
                               "calibration_counts": samples.counts(), "arms": entries}
    return {"run_sha256": digest(run / "run.json"), "evaluator_sha256": digest(Path(__file__)),
            "production_model_id": production.id, "calibration_data_sha256": dataset_fingerprint(split),
            "modalities": selection}


def participant_metrics(samples, scores, thresholds):
    result = []
    for column, actor in enumerate(samples.enrollment):
        labels, values = samples.labels[:, column], scores[:, column]
        record = {"participant": actor, "genuine_comparisons": int(labels.sum()), "impostor_comparisons": int((~labels).sum())}
        if labels.any() and not labels.all():
            record.update(verify(labels, values, thresholds))
        result.append(record)
    return result


def bootstrap(samples, scores_by_arch, protocol):
    """Paired draws resample both sides of a comparison and retain seed pairing."""
    size = len(samples.actors)
    randomizer = np.random.default_rng(protocol["bootstrap_seed"])
    draws = randomizer.multinomial(size, np.full(size, 1 / size), protocol["bootstrap_draws"])
    genuine_actors = samples.claim_actors[samples.labels.any(axis=0)]
    draws = [draw for draw in draws if np.count_nonzero(draw[samples.claim_actors]) > 1 and
             np.any(draw[genuine_actors] > 0)]
    distributions = {}
    for architecture, seed_scores in scores_by_arch.items():
        rocs = [ClusterROC(samples.labels, scores, samples.probe_actors, samples.claim_actors) for scores in seed_scores]
        distributions[architecture] = np.stack([np.mean([roc.evaluate(draw) for roc in rocs], axis=0) for draw in draws])
    baseline = distributions["cnn_bigru"]
    return {"draws": len(draws), "intervals": {
        architecture: {"eer": np.quantile(distribution[:, 0], [.025, .975]).tolist(),
                       "auc": np.quantile(distribution[:, 1], [.025, .975]).tolist(),
                       "delta_eer_vs_reference": np.quantile((distribution - baseline)[:, 0], [.025, .975]).tolist(),
                       "delta_auc_vs_reference": np.quantile((distribution - baseline)[:, 1], [.025, .975]).tolist()}
        for architecture, distribution in distributions.items()}}


def latency(models, protocol):
    config = protocol["inference"]
    torch.set_num_threads(config["threads"])
    results = {}
    rng = random.Random(protocol["bootstrap_seed"])
    probe_rng = torch.Generator().manual_seed(protocol["bootstrap_seed"])
    try:
        for modality, arms in models.items():
            width = next(iter(arms.values())).center.numel()
            probe = torch.randn(config["batch_size"], config["frames"], width, generator=probe_rng)
            length = torch.full((config["batch_size"],), config["frames"], dtype=torch.long)
            times = {name: [] for name in arms}
            order = list(arms)
            with torch.inference_mode():
                for round_number in range(config["warmups"] + config["samples_per_seed"]):
                    rng.shuffle(order)
                    for name in order:
                        start = perf_counter_ns()
                        arms[name](probe, length)
                        elapsed = (perf_counter_ns() - start) / 1_000_000
                        if round_number >= config["warmups"]:
                            times[name].append(elapsed)
            results[modality] = times
    finally:
        torch.set_num_threads(protocol["training_threads"])
    return results


def score_all(run, protocol, split, production, selection):
    results, models = {}, {}
    for modality in protocol["modalities"]:
        print(f"Evaluating the locked {modality} matrix", flush=True)
        samples = Verification(split, modality, protocol)
        entries, scores_by_arch, scores_by_run = {}, defaultdict(list), {}
        models[modality] = {}
        for name, model, training in all_models(run, production, modality, protocol):
            selected = selection["modalities"][modality]["arms"][name]
            if training is not None:
                path = arm_path(run, modality, training["architecture"], training["seed"]) / "training.json"
                if selected["training_record_sha256"] != digest(path):
                    raise ValueError("Training record changed after calibration")
            thresholds = selected["thresholds"]
            scores = samples.similarities(model)
            models[modality][name] = model
            scores_by_run[name] = scores
            entry = {"thresholds": thresholds, "calibration": selected["calibration"],
                     "test": verify(samples.labels, scores, thresholds, include_curve=True),
                     "participants": participant_metrics(samples, scores, thresholds)}
            if training is None:
                checkpoint = PRODUCTION / f"{modality}.pt"
                entry["production"] = {"parameters": sum(p.numel() for p in model.parameters()),
                                       "weights_bytes": checkpoint.stat().st_size, "sha256": digest(checkpoint),
                                       "published_cosine_threshold": production.calibration[modality]["threshold"]}
            else:
                scores_by_arch[training["architecture"]].append(scores)
                entry["training"] = training
            entries[name] = entry
        np.savez_compressed(run / f"{modality}-scores.npz", **scores_by_run, labels=samples.labels,
                            participants=np.array(samples.actors), probe_actors=samples.probe_actors,
                            claim_actors=samples.claim_actors, probe_keys=np.array([split.keys[i] for i in samples.probe_indexes]))
        counts = samples.counts()
        counts["enrollment_distinct_trials"] = {actor: len({split.keys[index][1] for index in indexes})
                                                 for actor, indexes in samples.enrollment.items()}
        results[modality] = {"counts": counts, "runs": entries,
                             "participant_bootstrap": bootstrap(samples, scores_by_arch, protocol)}
    print("Measuring interleaved batch-one CPU latency", flush=True)
    for modality, timings in latency(models, protocol).items():
        for name, values in timings.items():
            results[modality]["runs"][name]["latency_ms"] = {
                "p50": float(np.quantile(values, .5)), "p95": float(np.quantile(values, .95)), "samples": values}
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--phase", required=True, choices=("calibrate", "test"))
    args = parser.parse_args()
    config = read_json(args.run / "run.json")
    if config["smoke"] or config["source_sha256"] != source_hashes():
        raise ValueError("Final evaluation requires a completed, source-matched full matrix")
    protocol = config["protocol"]
    torch.set_num_threads(protocol["training_threads"])
    torch.set_num_interop_threads(1)
    production = load_model(PRODUCTION)
    partitions = file_partitions(args.data, protocol)
    if config["split_files"] != {name: [path.name for path in paths] for name, paths in partitions.items()}:
        raise ValueError("Dataset participant partition changed")
    selection_path = args.run / "selection.json"
    if args.phase == "calibrate":
        if selection_path.exists():
            raise ValueError("Selection is frozen for this run. Use --phase test.")
        calibration = read_split(partitions["calibration"], protocol)
        write_json(selection_path, freeze(args.run, protocol, calibration, production))
        print(f"Froze all checkpoints and operating thresholds in {selection_path}", flush=True)
        return
    selection = read_json(selection_path)
    if (selection["run_sha256"] != digest(args.run / "run.json") or selection["production_model_id"] != production.id
            or selection["evaluator_sha256"] != digest(Path(__file__))):
        raise ValueError("Frozen selection no longer matches the training config, shipped model or evaluator")
    output = args.run / "test.json"
    if output.exists():
        raise ValueError("Final test results already exist. Use the saved results for analysis.")
    splits = {name: read_split(paths, protocol) for name, paths in partitions.items()}
    audit_disjoint(*splits.values())
    if any(split.overlapping_trial_ranges for split in splits.values()):
        raise ValueError("Owner trial time ranges overlap or are out of order")
    for name in ("train", "tune"):
        if dict(splits[name].files) != config["development_file_sha256"][name]:
            raise ValueError(f"{name} data changed after training")
    if selection["calibration_data_sha256"] != dataset_fingerprint(splits["calibration"]):
        raise ValueError("Calibration data changed after selection")
    fingerprint = dataset_fingerprint(*splits.values())
    if fingerprint != read_json(PRODUCTION / "manifest.json")["dataset_sha256"]:
        raise ValueError("Dataset or split does not match the shipped checkpoint provenance")
    dataset = {name: describe_split(split, protocol) for name, split in splits.items()}
    test = splits["test"]
    del splits
    results = score_all(args.run, protocol, test, production, selection)
    write_json(output, {"dataset_sha256": fingerprint, "dataset": dataset, "selection_sha256": digest(selection_path),
                        "inference_environment": environment(), "modalities": results})
    print(f"Saved final test results in {output}", flush=True)


if __name__ == "__main__":
    main()
