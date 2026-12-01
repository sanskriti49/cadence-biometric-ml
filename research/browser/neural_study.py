"""Fit on private browser sequences, freeze calibration, and evaluate held-out sessions."""
import argparse
from collections import defaultdict
from hashlib import sha256
import json
import math
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from typing import Literal

import numpy as np
from pydantic import Field
import torch

from research.browser.bundle import Architecture, Calibration, ShadowBrowserBundle, canonical, export_bundle
from research.browser.events import Recording
from research.browser.neural import ARMS, compose_score, cosine01, eligible, embeddings, enroll_embeddings
from research.browser.personal import PersonalBrowserModel
from research.browser.protocol import operating_threshold
from research.browser.research import fit
from ml.cadence.policy import RiskPolicy, WINDOW_SECONDS
from research.browser.study import write_new
from research.browser.takeover_evaluation import Run, ScoredWindow, StepUp, measure
from research.browser.transfer import import_keyboard


class SequenceWindow(ScoredWindow):
    score: float | None = None
    recording: Recording


class SequenceRun(Run):
    schema_version: Literal["cadence-sequences-v1"] = Field(alias="schema")
    split: Literal["fit", "calibration", "test"]
    source: Literal["browser-participants", "scripted-fixture"]
    enrollment: list[Recording] = Field(min_length=5, max_length=5)
    windows: list[SequenceWindow] = Field(max_length=512)
    model: str = PersonalBrowserModel.id
    policy: RiskPolicy = Field(default_factory=RiskPolicy)
    step_ups: list[StepUp] = Field(default_factory=list)


def recording_hash(recording, *, live_window=False):
    times = [key.end_ms for key in recording.keyboard] + [point.at_ms for point in recording.pointer]
    if not times:
        return None
    if live_window and max(times) > WINDOW_SECONDS * 1000 + 250:
        raise ValueError("sequence exceeds the deployed window duration")
    return sha256(canonical(recording.model_dump())).hexdigest()


def read_sequences(directory, split, registry):
    runs = []
    for path in sorted(directory.glob("sequence-*.json")):
        try:
            run = SequenceRun.model_validate_json(path.read_bytes())
            if (split is not None and run.split != split) or str(run.run_id) in registry["runs"]:
                raise ValueError("unexpected split or duplicate run ID")
            if registry["owners"].setdefault(run.owner, run.account_ref) != run.account_ref or (
                    registry["accounts"].setdefault(run.account_ref, run.owner) != run.owner):
                raise ValueError("each owner must have one stable account and participant code")
            pool = split or "descriptive"
            for actor in filter(None, (run.owner, run.takeover_actor)):
                if registry["actors"].setdefault(actor, pool) != pool:
                    raise ValueError("a participant appears in more than one split (including takeover roles)")
            assigned = f"enrollment:{run.owner}"
            enrollment = [recording_hash(recording) for recording in run.enrollment]
            if None in enrollment or len(set(enrollment)) != 5:
                raise ValueError("five distinct, nonempty enrollment samples are required")
            for digest in enrollment:
                if registry["recordings"].setdefault(digest, assigned) != assigned:
                    raise ValueError("enrollment overlaps another account or a probe")
            for window in run.windows:
                digest = recording_hash(window.recording, live_window=True)
                if digest is not None:
                    if digest in registry["recordings"]:
                        raise ValueError("probe overlaps enrollment or repeats a previously imported probe")
                    registry["recordings"][digest] = f"probe:{split}"
            registry["runs"].append(str(run.run_id))
            if registry.setdefault("source", run.source) != run.source:
                raise ValueError("scripted and participant recordings cannot be mixed")
            runs.append(run)
        except ValueError as exc:
            raise ValueError(f"{path.name}: {exc}") from None
    if not runs:
        raise ValueError(f"no sequence exports found for {split}")
    return runs


def replay_scores(runs, models):
    result = defaultdict(list)
    statistical = PersonalBrowserModel()
    for run in runs:
        profile = statistical.enroll(run.enrollment)
        rows = [window.recording for window in run.windows]
        baseline = [statistical.infer(row, profile)[0] for row in rows]
        scores = {"statistical": baseline}
        for name, model in models.items():
            vectors = embeddings(model, [*run.enrollment, *rows])
            try:
                center = enroll_embeddings(vectors[:5])
            except ValueError:
                # Include neural enrollment failures in coverage and detection metrics.
                scores[name] = [None] * len(rows)
            else:
                scores[name] = [cosine01(vector, center) for vector in vectors[5:]]
            scores[f"hybrid-{name}"] = [compose_score(f"hybrid-{name}", a, b) for a, b in zip(baseline, scores[name])]
        for name, values in scores.items():
            result[name].append(run.model_copy(update={"windows": [window.model_copy(update={"score": value})
                for window, value in zip(run.windows, values)]}))
    return result


def counts(runs):
    return {"control_owners": len({run.owner for run in runs if run.control}),
            "takeover_owners": len({run.owner for run in runs if not run.control}),
            "takeover_actors": len({run.takeover_actor for run in runs if not run.control})}


def objective(metrics):
    delay = metrics["detection_delay_seconds"]["median"]
    return (-metrics["takeover_detection_rate"], metrics["false_alarms"], delay if delay is not None else math.inf)


def improves(candidate, baseline):
    if candidate["false_alarms"] > baseline["false_alarms"] or (
            candidate["control_session_frr"] > baseline["control_session_frr"]):
        return False
    for phase in ("genuine", "takeover"):
        if candidate["evidence"][phase]["coverage"] < baseline["evidence"][phase]["coverage"]:
            return False
    return objective(candidate) < objective(baseline)


def calibrate_policy(runs, target):
    observed = [window.score for run in runs for window in run.windows if window.score is not None]
    legitimate = [window.score for run in runs for window in run.windows
                  if window.score is not None and run.phase(window) == "genuine"]
    high = median(legitimate) if legitimate else .5
    quantiles = np.quantile(observed, np.linspace(0, 1, 65)).tolist() if observed else []
    candidates = []
    max_high = math.nextafter(1., 0.)
    max_low = math.nextafter(max_high, 0.)
    for low in sorted({.000001, max_low, *(min(max_low, max(.000001, value)) for value in quantiles)}):
        policy = RiskPolicy(suspicious_below=low, genuine_at=min(max_high, max(high, math.nextafter(low, 1.))))
        result = measure(runs, policy, rank=False)
        if result["control_session_frr"] <= target:
            candidates.append((objective(result), policy, result))
    if not candidates:
        raise ValueError("no calibrated session cutoff meets the control false-prompt budget")
    _, policy, _ = min(candidates, key=lambda row: row[0])
    return policy, measure(runs, policy)


def training_trials(runs):
    rows, seen = [], set()
    for run in runs:
        for recording in run.enrollment:
            digest = recording_hash(recording)
            if digest not in seen and eligible(recording):
                rows.append(SimpleNamespace(account=run.owner, typist=run.owner, phase="enrollment", recording=recording))
                seen.add(digest)
        for window in run.windows:
            phase = run.phase(window)
            if phase != "boundary" and eligible(window.recording):
                actor = run.owner if phase == "genuine" else run.takeover_actor
                rows.append(SimpleNamespace(account=run.owner, typist=actor, phase="probe", recording=window.recording))
    return rows


def fit_and_calibrate(args):
    if args.output.exists():
        raise ValueError("choose a fresh artifact directory")
    registry = {"actors": {}, "owners": {}, "accounts": {}, "runs": [], "recordings": {}}
    fit_runs = read_sequences(args.fit, "fit", registry)
    calibration_runs = read_sequences(args.calibration, "calibration", registry)
    if min(counts(calibration_runs).values()) < 2:
        raise ValueError("calibration needs at least two independent control owners, takeover owners and takeover actors")
    arch = Architecture(width=12, embedding_dim=32)
    models, transfer_metadata = {}, None
    trials = training_trials(fit_runs)
    for arm in ("scratch", "transfer"):
        torch.manual_seed(args.seed)
        model = arch.create()
        if arm == "transfer":
            transfer_metadata = import_keyboard(args.keyboard, model, "partial")
        models[arm] = fit(model, trials, args.steps, args.seed, train_missing_modalities=True)
    scored = replay_scores(calibration_runs, models)
    calibrated = {arm: calibrate_policy(scored[arm], args.max_control_frr) for arm in ARMS}
    metrics = {arm: calibrated[arm][1] for arm in ARMS}
    shadow = min(("scratch", "transfer"), key=lambda arm: objective(metrics[arm]))
    best = [arm for arm in ("scratch", "transfer") if improves(metrics[arm], metrics["statistical"])]
    selected = min(best, key=lambda arm: objective(metrics[arm])) if best else None
    hybrids = [arm for arm in ARMS[3:] if improves(metrics[arm], metrics[shadow])
               and improves(metrics[arm], metrics["statistical"])]
    if hybrids:
        selected = min(hybrids, key=lambda arm: objective(metrics[arm]))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=args.output.parent) as scratch:
        stage = Path(scratch) / "artifact"
        bundles = {}
        data_id = sha256(canonical(sorted(recording_hash(row.recording) for row in trials))).hexdigest()
        for arm, model in models.items():
            negatives = [2 * window.score - 1 for run in scored[arm] for window in run.windows
                         if run.phase(window) == "takeover" and window.score is not None]
            if not negatives:
                raise ValueError(f"{arm} has no eligible calibration takeover scores")
            window_cutoff = operating_threshold(negatives, .05)
            artifact_path = stage / arm
            export_bundle(artifact_path, model, arch, Calibration(k=5, threshold=float(window_cutoff),
                          target_far=.05, impostor_count=len(negatives)), data_id,
                          "browser-research" if registry["source"] == "browser-participants" else "synthetic-smoke",
                          {"arm": arm, "seed": args.seed, "steps": args.steps,
                           "paired_triplets": 8, "keyboard_only_triplets": 2, "pointer_only_triplets": 2,
                           "keyboard_transfer": transfer_metadata if arm == "transfer" else None}, metrics[arm])
            bundles[arm] = ShadowBrowserBundle(artifact_path).id
        write_new(stage / "plan.json", {"schema": "cadence-neural-plan-v1", "source": registry["source"],
                  "bundles": bundles, "shadow": shadow, "selected": selected, "max_control_frr": args.max_control_frr,
                  "policies": {arm: calibrated[arm][0].model_dump() for arm in ARMS},
                  "calibration_counts": counts(calibration_runs), "calibration": metrics, "registry": registry})
        stage.rename(args.output)


def evaluate_held_out(args):
    output = args.artifact / "evaluation.json"
    if output.exists():
        raise ValueError("this frozen plan already has a held-out report")
    plan_bytes = (args.artifact / "plan.json").read_bytes()
    plan = json.loads(plan_bytes)
    runs = read_sequences(args.test, "test", plan["registry"])
    test_counts = counts(runs)
    if min(test_counts.values()) < 2:
        raise ValueError("held-out replay needs two independent control owners, takeover owners and takeover actors")
    models = {}
    for arm in ("scratch", "transfer"):
        bundle = ShadowBrowserBundle(args.artifact / arm)
        if bundle.id != plan["bundles"][arm]:
            raise ValueError("bundle does not match the frozen plan")
        models[arm] = bundle.model
    scored = replay_scores(runs, models)
    metrics = {arm: measure(scored[arm], RiskPolicy.model_validate(plan["policies"][arm])) for arm in ARMS}
    selected = plan["selected"]
    passes = selected is not None and metrics[selected]["control_session_frr"] <= plan["max_control_frr"] and (
        improves(metrics[selected], metrics["statistical"]))
    if passes and selected.startswith("hybrid-"):
        passes = improves(metrics[selected], metrics["scratch"]) and improves(metrics[selected], metrics["transfer"])
    usable_actors = []
    if selected:
        for comparison in (plan["calibration"][selected], metrics[selected]):
            ranking = comparison["participant_median_ranking"]
            usable_actors.extend((ranking["genuine_actors"], ranking["takeover_actors"]))
    promotable = (passes and plan["source"] == "browser-participants" and min(usable_actors) >= 5
                  and min(test_counts.values()) >= 5 and min(plan["calibration_counts"].values()) >= 5)
    fingerprint = sha256(plan_bytes).hexdigest()
    write_new(output, {"schema": "cadence-neural-evaluation-v1", "plan_sha256": fingerprint,
              "source": plan["source"], "frozen_candidate": selected, "promotable": bool(promotable),
              "test_counts": test_counts, "held_out": metrics})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    train = commands.add_parser("fit")
    for directory in ("fit", "calibration", "keyboard", "output"):
        train.add_argument(f"--{directory}", type=Path, required=True)
    train.add_argument("--max-control-frr", type=float, required=True)
    train.add_argument("--seed", type=int, default=42)
    train.add_argument("--steps", type=int, default=160)
    train.set_defaults(operation=fit_and_calibrate)
    evaluate = commands.add_parser("evaluate")
    evaluate.add_argument("--test", type=Path, required=True)
    evaluate.add_argument("--artifact", type=Path, required=True)
    evaluate.set_defaults(operation=evaluate_held_out)
    args = parser.parse_args()
    torch.set_num_threads(1)
    try:
        if args.command == "fit" and (not 0 <= args.max_control_frr < 1 or args.steps < 1):
            raise ValueError("specify a false-prompt target from 0 to below 1 and positive training steps")
        args.operation(args)
    except (OSError, ValueError, KeyError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
