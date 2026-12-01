"""Phase 3 hybrid comparison. KMT invokes this on development owners only."""
import argparse
from copy import copy
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path
from sys import version_info
from time import perf_counter

import numpy as np
import torch

from research.browser.hybrid import (
    ARMS, Scorers, calibrate_assess, comparisons, descriptors, episodes, perturb_cache,
)
from research.browser.lab import fitted_parameter_digest
from research.browser.metric_lab import Trial, fit, geometry, make_encoder, vectors
from research.browser.protocol import operating_threshold
from research.browser.representations import FeatureCache
from research.browser.study import load_rows, partition, write_new
from research.browser.transfer import import_keyboard

PARTS = ("fit", "fusion", "validation_a", "validation_b")
CONDITIONS = ("half", "dropout", "timing_jitter", "no_keyboard", "no_pointer", "sparse")


def pipeline_fingerprint():
    root = Path(__file__).parent
    source_names = ("bundle", "decision", "encoder", "events", "hybrid", "hybrid_lab", "lab",
                    "lab_evaluation", "metric_lab", "protocol", "representations", "study", "transfer")
    digest = sha256()
    digest.update(f"python=={version_info.major}.{version_info.minor}.{version_info.micro}\n".encode())
    for name in source_names:
        digest.update(name.encode())
        digest.update(sha256((root / f"{name}.py").read_bytes().replace(b"\r\n", b"\n")).digest())
    for package in ("numpy", "pydantic", "scikit-learn", "scipy", "torch"):
        digest.update(f"{package}=={version(package)}\n".encode())
    return digest.hexdigest()


def add_options(parser):
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seeds", type=int, nargs="+", default=(42, 43))
    parser.add_argument("--steps", type=int, default=36)
    parser.add_argument("--threads", type=int, default=2)
    parser.add_argument("--conditions", choices=CONDITIONS, nargs="+", default=CONDITIONS)


def all_vectors(model, rows, cache):
    return {branch: vectors(model, rows, cache, branch) for branch in ("both", "keyboard", "pointer")}


def run(parts, cache, args, evidence, fingerprints):
    if args.output.exists() or min(args.steps, args.threads) <= 0:
        raise ValueError("use fresh paths and positive steps/threads")
    if set(parts) - {*PARTS, "test"} or any(not parts.get(side) for side in PARTS):
        raise ValueError("four distinct fit, fusion, calibration/assessment groups are required")
    owners = {group: {row.account for row in rows} for group, rows in parts.items()}
    for name, members in owners.items():
        if any(members & other for key, other in owners.items() if key != name):
            raise ValueError("each claimed account must be in one subgroup")
    if evidence.startswith("kmt") and "test" in parts:
        raise ValueError("this KMT experiment keeps the test partition locked")
    torch.set_num_threads(args.threads)
    torch.use_deterministic_algorithms(True)
    rows = [row for group in parts.values() for row in group]
    training = {"train": parts["fit"], "validation": parts["fusion"]}
    report = {
        "format": "phase3-hybrid-v1", "evidence": evidence, "fingerprints": fingerprints,
        "parts": {name: {"owners": len(owners[name]), "attempts": len(group)} for name, group in parts.items()},
        "test_opened": "test" in parts, "k_primary": 5,
        "draws": [201, 202, 203], "targets": [.01, .05],
        "steps": args.steps, "threads": args.threads, "pytorch": torch.__version__, "seeds": args.seeds,
        "runs": [],
    }
    plain = descriptors(rows, cache, parts["fit"])
    for seed in args.seeds:
        torch.manual_seed(seed)
        model = make_encoder("bigru")
        mode = getattr(args, "transfer_mode", "none")
        provenance = import_keyboard(args.transfer, model, mode) if mode != "none" else None
        history = fit(model, training, cache, "both", seed, args.steps, "triplet", "random", mode)
        lock = getattr(args, "evaluation_lock", None)
        if lock and fitted_parameter_digest(model) != lock["weights_sha256"]:
            raise ValueError("fitted model differs from the preregistered development model")
        begin = perf_counter()
        embedded = all_vectors(model, rows, cache)
        encoding_ms = (perf_counter() - begin) * 1000 / len(rows)
        scorers = Scorers(parts["fit"], parts["fusion"], cache, plain, embedded)
        def measure(cases):
            started = perf_counter()
            for enrollment, probe in cases:
                scorers.score(enrollment, probe)
            return (perf_counter() - started) * 1000 / max(1, len(cases))
        sample_pairs = list(episodes(parts["validation_a"], 5, 201))[:40]
        entry = {"seed": seed, "transfer": provenance, "transfer_mode": mode, "weights_sha256": fitted_parameter_digest(model), "loss": history,
                 "timings": {"offline_batch_ms_per_attempt_three_views": encoding_ms,
                             "cached_scores_ms_per_attempt_all_arms": measure(sample_pairs)},
                 "geometry": {name: geometry(parts["validation_a"] + parts["validation_b"], z, include_points=False)
                              for name, z in embedded.items()},
                 "baseline": [], "stress": []}
        clean = {}
        locked = getattr(args, "evaluation_lock", None)
        ks = (locked["k"],) if locked else (1, 3, 5, 7)
        draws = (locked["draw"],) if locked else (201, 202, 203)
        goals = (locked["target_far"],) if locked else (.01, .05)
        for k in ks:
            for draw in draws:
                clean[k, draw] = {}
                selected = locked["arm"] if locked else None
                scored = {name: comparisons(scorers, parts[name], k, draw, selected)
                          for name in ("validation_a", "validation_b")}
                sides = (("validation_a", "validation_b"), ("validation_b", "validation_a"))
                lock_cutoffs = None
                if locked:
                    joint = scored["validation_a"][selected] + scored["validation_b"][selected]
                    impostors = [score for _, genuine, score in joint if not genuine and np.isfinite(score)]
                    if not impostors:
                        raise ValueError("locked operating point has no eligible validation impostors")
                    lock_cutoffs = {selected: operating_threshold(impostors, goals[0])}
                    scored["validation_all"] = {selected: joint}
                    scored["test"] = comparisons(scorers, parts["test"], k, draw, selected)
                    sides = (("validation_all", "test"),)
                for calibration, assessment in sides:
                    for goal in goals:
                        result = calibrate_assess(scored[calibration], scored[assessment], goal,
                                                  policy_cutoffs=lock_cutoffs)
                        clean[k, draw][calibration, assessment, goal] = result
                        entry["baseline"].append({"k": k, "draw": draw, "target_far": goal,
                                                "calibration": calibration, "assessment": assessment, "arms": result})
        if "test" not in parts:
            views = parts["validation_a"] + parts["validation_b"]
            for condition in args.conditions:
                damaged = perturb_cache(cache, views, condition, seed)
                evaluated = copy(scorers)
                evaluated.cache = damaged
                evaluated.statistics = descriptors(rows, damaged, parts["fit"])
                changed = all_vectors(model, views, damaged)
                evaluated.embeddings = {key: {**embedded[key], **changed[key]} for key in embedded}
                for draw in (201, 202, 203):
                    for calibration, assessment in (("validation_a", "validation_b"), ("validation_b", "validation_a")):
                        chosen = clean[5, draw][calibration, assessment, .05]
                        cutoffs = {arm: result["cutoff"] for arm, result in chosen.items()}
                        nominal = comparisons(scorers, parts[calibration], 5, draw)
                        degraded = comparisons(evaluated, parts[assessment], 5, draw)
                        entry["stress"].append({"condition": condition, "draw": draw, "calibration": calibration,
                                                "assessment": assessment, "arms": calibrate_assess(
                                                    nominal, degraded, .05, policy_cutoffs=cutoffs)})
        report["runs"].append(entry)
        print("completed development arms for seed", seed, flush=True)
    write_new(args.output, report)


def browser_parts(rows, plan, locked):
    partition(rows, plan["participants"])
    subgroups = plan.get("research_groups", {})
    expected = {"fit": "train", "fusion": "train", "validation_a": "validation",
                "validation_b": "validation", "test": "test"}
    if (set(subgroups) != set(plan["participants"])
            or any(expected.get(group) != plan["participants"][owner] for owner, group in subgroups.items())):
        raise ValueError("use a study plan with preallocated Phase 3 subgroups")
    parts = {side: [] for side in ((*PARTS, "test") if locked else PARTS)}
    for row in rows:
        group = subgroups[row.typist]
        if group != subgroups[row.account]:
            raise ValueError("actual typist and claimed account must share the fine-grained subgroup")
        if group in parts:
            parts[group].append(Trial(row.attempt_id, row.account, row.typist == row.account, row.phase,
                                      row.recording, row.session_id or "", row.window_index))
    return parts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--recordings", type=Path, required=True)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--locked-browser-test", action="store_true")
    parser.add_argument("--lock", type=Path)
    parser.add_argument("--freeze-from", type=Path, help="write a one-shot evaluation lock using a development report")
    parser.add_argument("--select-arm", choices=(*ARMS, "early_stat_matched"), default="statistical")
    parser.add_argument("--select-k", type=int, choices=(1, 3, 5, 7), default=5)
    parser.add_argument("--select-far", type=float, choices=(.01, .05), default=.05)
    parser.add_argument("--select-seed", type=int, default=42)
    parser.add_argument("--transfer", type=Path)
    parser.add_argument("--transfer-mode", choices=("none", "frozen", "partial", "full"), default="none")
    add_options(parser)
    args = parser.parse_args()
    rows, dataset = load_rows(args.recordings)
    plan = args.plan.read_bytes()
    if rows[0].evidence != "browser-research":
        raise ValueError("this runner expects a consented browser study")
    if args.output.exists():
        raise ValueError("use a fresh output")
    if bool(args.transfer) != (args.transfer_mode != "none"):
        raise ValueError("choose a transfer artifact and non-scratch transfer mode together")
    fingerprints = {"dataset": dataset, "plan": sha256(plan).hexdigest(), "pipeline": pipeline_fingerprint()}
    if args.transfer:
        metadata = json.loads((args.transfer / "transfer.json").read_bytes())
        actual = sha256((args.transfer / "keyboard.pt").read_bytes()).hexdigest()
        if metadata["weights_sha256"] != actual:
            raise ValueError("transfer artifact hash mismatch")
        fingerprints["transfer"] = actual
    if args.freeze_from:
        if args.lock or args.locked_browser_test:
            parser.error("freeze and score in separate operations")
        report_bytes = args.freeze_from.read_bytes()
        report = json.loads(report_bytes)
        if report["evidence"] != "browser-research" or report["test_opened"] or report["fingerprints"] != fingerprints:
            raise ValueError("freeze requires the development-only report for these exact recordings, plan and artifact")
        chosen = next(entry for entry in report["runs"] if entry["seed"] == args.select_seed)
        if chosen["transfer_mode"] != args.transfer_mode:
            raise ValueError("transfer mode changed since development")
        eligible = {point["calibration"] for point in chosen["baseline"]
                    if point["draw"] == 201 and point["k"] == args.select_k and point["target_far"] == args.select_far
                    and point["arms"].get(args.select_arm, {}).get("cutoff") is not None}
        if eligible != {"validation_a", "validation_b"}:
            raise ValueError("selected operating point was not calibratable in development")
        write_new(args.output, {"format": "phase3-browser-lock-v1", "fingerprints": fingerprints,
                                "development_report": sha256(report_bytes).hexdigest(),
                                "arm": args.select_arm, "k": args.select_k, "target_far": args.select_far,
                                "draw": 201, "seed": chosen["seed"], "steps": report["steps"],
                                "threads": report["threads"], "transfer_mode": args.transfer_mode,
                                "weights_sha256": chosen["weights_sha256"]})
        return
    if args.locked_browser_test != bool(args.lock):
        parser.error("a frozen lock is required only for the final test")
    if args.lock:
        lock = json.loads(args.lock.read_bytes())
        if (lock.get("format") != "phase3-browser-lock-v1" or lock.get("fingerprints") != fingerprints
                or lock.get("transfer_mode") != args.transfer_mode):
            raise ValueError("evaluation lock is incompatible with the input")
        args.evaluation_lock = lock
        args.steps, args.threads, args.seeds = lock["steps"], lock["threads"], [lock["seed"]]
        # A local one-shot guard. The coordinator is responsible for access to the held-out file.
        marker = args.lock.with_suffix(args.lock.suffix + ".used")
        write_new(marker, {"output": str(args.output), "lock_sha256": sha256(args.lock.read_bytes()).hexdigest()})
    parts = browser_parts(rows, json.loads(plan), args.locked_browser_test)
    run(parts, FeatureCache([row for group in parts.values() for row in group]), args,
        "browser-research", fingerprints)



if __name__ == "__main__":
    main()
