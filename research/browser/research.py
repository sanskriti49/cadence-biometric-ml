"""Local study CLI. Use python -m research.browser.research --help."""
import argparse
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path
from importlib.metadata import version
import platform
import random
from time import perf_counter

import numpy as np
import torch
from torch.nn import functional as F

from research.browser.bundle import Architecture, Calibration, encode, export_bundle, reference, similarity
from research.browser.events import batch_features, features, mask_streams
from research.browser.protocol import cluster_intervals, metrics, operating_threshold
from research.browser.study import assign, load_rows, partition, write_new


def by_account(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[row.account].append(row)
    return groups


def fit(model, rows, steps, seed, *, train_missing_modalities=False):
    rng = random.Random(seed)
    qualifies = all if train_missing_modalities else any
    valid = [row for row in rows if qualifies(len(modality) for modality in features(row.recording))]
    enrollment = {acct: [r for r in group if r.phase == "enrollment"]
                  for acct, group in by_account(valid).items()}
    eligible = []
    for acct, group in by_account(valid).items():
        own = enrollment[acct]
        gen = [r for r in group if r.phase == "probe" and r.typist == acct]
        neg = [r for r in group if r.phase == "probe" and r.typist != acct]
        if own and gen and neg:
            eligible.append((own, gen, neg))
    if len(eligible) < 2:
        raise ValueError("training needs two or more complete accounts with usable enrollment and probes")
    optimizer = torch.optim.AdamW(model.parameters(), lr=.001)
    model.train()
    for _ in range(steps):
        triplets = [tuple(rng.choice(pool).recording for pool in rng.choice(eligible)) for _ in range(12)]
        batch = batch_features([recording for triplet in triplets for recording in triplet])
        if train_missing_modalities:
            # All three members of a triplet must use the same sensors.
            # Eight triplets remain paired; two exercise each single stream.
            modes = torch.arange(len(triplets), device=batch[2].device).repeat_interleave(3)
            batch = mask_streams(batch, keyboard_only=(modes >= 8) & (modes < 10), pointer_only=modes >= 10)
        anchors, genuine, impostors = model(*batch).reshape(-1, 3, model.embedding_dim).unbind(dim=1)
        loss = F.triplet_margin_loss(anchors, genuine, impostors, margin=.3)
        optimizer.zero_grad()
        loss.backward()
        torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
        optimizer.step()
    return model.eval()


def summary_baseline(recording):
    output = []
    for values, width in zip(features(recording), (3, 5)):
        if len(values):
            output.append(torch.cat((values.mean(0), values.std(0, unbiased=False))))
        else:
            output.append(torch.zeros(2 * width))
    result = torch.cat(output).double()
    return F.normalize(result, dim=0) if result.norm() > 0 else None


def score_trials(rows, embeddings, shot, draw):
    comparisons, by_input = [], defaultdict(list)
    for account, group in sorted(by_account(rows).items()):
        enrollment = sorted(
            (row.attempt_id for row in group if row.phase == "enrollment"
             and embeddings[row.attempt_id] is not None)
        )
        random.Random(f"{draw}:{account}").shuffle(enrollment)
        centroid = reference([embeddings[key] for key in enrollment[:shot]]) if len(enrollment) >= shot else None
        for probe in (row for row in group if row.phase == "probe"):
            vector = embeddings[probe.attempt_id]
            score = similarity(vector, centroid) if centroid is not None and vector is not None else np.nan
            comparison = (account, probe.typist == account, score)
            comparisons.append(comparison)
            by_input[probe.input].append(comparison)
    return comparisons, by_input


def evaluate(dev, test, vectors, ks, draws, fars, bootstrap):
    output = []
    for draw in draws:
        for k in ks:
            validation, _ = score_trials(dev, vectors, k, draw)
            probes, by_input = score_trials(test, vectors, k, draw)
            impostors = [score for _, genuine, score in validation if not genuine and np.isfinite(score)]
            for far in fars:
                point = {"seed": draw, "k": k, "target_far": far, "dev_impostor_count": len(impostors)}
                if not impostors:
                    output.append({**point, "threshold": None})
                    continue
                threshold = operating_threshold(impostors, far)
                result = {**point, "threshold": threshold, "validation": metrics(validation, threshold)}
                if test:
                    result["test"] = metrics(probes, threshold)
                    result["test_account_cluster_ci95"] = cluster_intervals(probes, threshold, draw, bootstrap)
                    result["test_by_input"] = {key: metrics(rows, threshold) for key, rows in by_input.items()}
                output.append(result)
    return output


def train(args):
    rows, digest = load_rows(args.recordings)
    plan = json.loads(args.plan.read_text(encoding="utf-8"))["participants"]
    split = partition(rows, plan)
    torch.set_num_threads(args.threads)
    torch.manual_seed(args.seed)
    torch.use_deterministic_algorithms(True)
    arch = Architecture(width=args.width, fusion=args.fusion)
    started = perf_counter()
    model = fit(arch.create(), split["train"], args.steps, args.seed)
    training_seconds = perf_counter() - started
    dev = split["validation"]
    test = split["test"] if args.evaluate_test else []
    measured = dev + test
    # Keep per-attempt latency separate from offline batch throughput.
    started = perf_counter()
    encoded = []
    for offset in range(0, len(measured), 16):
        encoded.extend(encode(model, [row.recording for row in measured[offset:offset + 16]]))
    batch_seconds = perf_counter() - started
    latency = []
    for row in measured[: min(64, len(measured))]:
        started = perf_counter()
        encode(model, [row.recording])
        latency.append((perf_counter() - started) * 1000)
    vectors = {row.attempt_id: vector for row, vector in zip(measured, encoded)}
    simple = {row.attempt_id: summary_baseline(row.recording) for row in measured}
    ks = sorted(set([1, 3, 5, 7, args.enroll_k]))
    fars = sorted(set([.01, .05, args.target_far]))
    neural = evaluate(dev, test, vectors, ks, args.draws, fars, args.bootstrap)
    baseline = evaluate(dev, test, simple, ks, args.draws, fars, args.bootstrap)
    # Inference threshold is locked to the predeclared first enrollment draw.
    # Repeated draws quantify sensitivity and do not select the export threshold.
    selected = next(point for point in neural if point["k"] == args.enroll_k
                    and point["target_far"] == args.target_far and point["seed"] == args.draws[0])
    if selected["threshold"] is None:
        raise ValueError("validation has no eligible targeted impostor scores at the selected K")
    training = {"seed": args.seed, "steps": args.steps, "optimizer": "AdamW", "loss": "triplet-margin-.3",
                "plan_sha256": sha256(args.plan.read_bytes()).hexdigest(), "threads": args.threads,
                "torch": torch.__version__, "python": platform.python_version(), "device": "cpu"}
    try:
        import psutil
    except ImportError:
        resources = {}
    else:
        memory = psutil.Process().memory_info()
        resources = {"process_rss_bytes": memory.rss}
        if hasattr(memory, "peak_wset"):
            resources["process_peak_rss_bytes"] = memory.peak_wset
    training.update({"numpy": np.__version__, "scikit_learn": version("scikit-learn"),
                     "architecture": arch.name, "training_triplet_batch": 12, "learning_rate": .001})
    report = {"resource_snapshot": resources, "evidence": rows[0].evidence, "dataset_sha256": digest, "training": training,
              "test_evaluated": bool(test), "architecture": arch.model_dump(),
              "counts": {key: len(value) for key, value in split.items()},
              "parameters": sum(p.numel() for p in model.parameters()),
              "training_seconds": training_seconds, "batch_seconds": batch_seconds,
              "batch_attempts": len(measured), "single_attempt_ms_p50_p95": np.quantile(latency, [.5, .95]).tolist(),
              "mean_std_baseline": baseline, "metric_learning": neural}
    bundle = export_bundle(args.bundle, model, arch, Calibration(
        k=args.enroll_k, target_far=args.target_far, threshold=selected["threshold"],
        impostor_count=selected["dev_impostor_count"]), digest, rows[0].evidence, training,
        {"account_and_typist_disjoint": True, "selected_draw": args.draws[0],
         "validation": {key: value for key, value in selected["validation"].items()
                        if key not in ("roc_det", "score_quantiles")}})
    report["bundle_id"] = bundle.id
    report["weights_bytes"] = (args.bundle / "weights.pt").stat().st_size
    write_new(args.bundle / "report.json", report)
    print(json.dumps({"bundle_id": bundle.id, "evidence": rows[0].evidence,
                      "weights_bytes": report["weights_bytes"], "selected": bundle.manifest.evaluation}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    plan = commands.add_parser("plan")
    plan.add_argument("--roster", type=Path, required=True, help="one pseudonymous participant ID per line")
    plan.add_argument("--output", type=Path, required=True)
    plan.add_argument("--seed", type=int, default=42)
    validate = commands.add_parser("validate")
    train_parser = commands.add_parser("train")
    for command in (validate, train_parser):
        command.add_argument("--recordings", type=Path, required=True, help="one study recording per JSON line")
        command.add_argument("--plan", type=Path, required=True)
    train_parser.add_argument("--bundle", type=Path, required=True)
    train_parser.add_argument("--seed", type=int, default=42)
    train_parser.add_argument("--draws", type=int, nargs="+", default=(201, 202, 203))
    train_parser.add_argument("--steps", type=int, default=100)
    train_parser.add_argument("--width", type=int, default=32)
    train_parser.add_argument("--fusion", choices=("uniform", "quality"), default="uniform")
    train_parser.add_argument("--threads", type=int, default=2)
    train_parser.add_argument("--bootstrap", type=int, default=200)
    train_parser.add_argument("--enroll-k", type=int, default=5)
    train_parser.add_argument("--target-far", type=float, default=.05)
    train_parser.add_argument("--evaluate-test", action="store_true")
    args = parser.parse_args()
    if args.command == "plan":
        participants = [line.strip() for line in args.roster.read_text(encoding="utf-8").splitlines()
                        if line.strip()]
        write_new(args.output, {"protocol": "browser-study-split-v1", "seed": args.seed,
                                "participants": assign(participants, args.seed)})
    elif args.command == "validate":
        rows, digest = load_rows(args.recordings)
        split = partition(rows, json.loads(args.plan.read_text(encoding="utf-8"))["participants"])
        print(json.dumps({"dataset_sha256": digest, "evidence": rows[0].evidence,
                          "counts": {key: len(value) for key, value in split.items()}}))
    else:
        if min(args.threads, args.steps, args.bootstrap) < 1 or not 1 <= args.enroll_k <= 12:
            parser.error("threads, steps and bootstrap must be positive, and K must be in [1, 12]")
        if args.bundle.exists():
            parser.error("bundle path already exists")
        train(args)


if __name__ == "__main__":
    main()
