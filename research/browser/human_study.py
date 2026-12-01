"""Score consented browser sequence exports without fitting encoder weights."""
import argparse
from collections import Counter
import json
from pathlib import Path
from statistics import median

import torch

from research.browser.bundle import encode, reference, similarity
from ml.cadence.model import MODALITIES, REVISED_SCHEMA, HumanCandidate, available_centroids, fuse, margin
from research.browser.neural import NeuralCandidate
from research.browser.neural_study import read_sequences, recording_hash
from research.browser.personal import PersonalBrowserModel
from research.browser.study import write_new
from research.browser.takeover_evaluation import Run, measure
from research.kmt.human_pretrain import calibrate, diagnostics, report_scores, score_arrays


def round_robin(runs, candidate, scripted):
    baseline = PersonalBrowserModel()
    enrollment, hashes, probes = {}, {}, []
    active = Counter()
    for run in runs:
        fingerprint = tuple(recording_hash(row) for row in run.enrollment)
        if hashes.setdefault(run.owner, fingerprint) != fingerprint:
            raise ValueError("use the same five enrollment samples throughout a participant's study")
        enrollment[run.owner] = run.enrollment
        for window in run.windows:
            if run.phase(window) == "genuine":
                probes.append((run.owner, window.recording))
                active[run.owner] += bool(window.recording.keyboard or window.recording.pointer)
    if len(enrollment) < 3 or any(active[actor] < 8 for actor in enrollment):
        raise ValueError("need at least 3 people with at least 8 separate nonempty genuine windows each")

    def profiles(enroll):
        result = {}
        for actor, rows in enrollment.items():
            try:
                result[actor] = enroll(rows)
            except ValueError:
                result[actor] = None
        return result

    enrolled = profiles(candidate.enroll_live)
    available = {actor: available_centroids(profile, allow_partial=candidate.schema == REVISED_SCHEMA)
                 if profile is not None else (False, False) for actor, profile in enrolled.items()}
    base_profiles = profiles(baseline.enroll)
    scripted_profiles = {}
    for name, options in (("scripted", {"require_both": True}), ("scripted_keyboard", {"modality": "keyboard"})):
        scripted_profiles[name] = {}
        for actor, recordings in enrollment.items():
            vectors = encode(scripted.bundle.model, recordings, **options)
            scripted_profiles[name][actor] = reference(vectors) if all(v is not None for v in vectors) else None
    recordings = [probe[1] for probe in probes]
    evidence, vectors = candidate.encode(recordings)
    vectors.update({"scripted": encode(scripted.bundle.model, recordings, require_both=True),
                    "scripted_keyboard": encode(scripted.bundle.model, recordings, modality="keyboard")})
    labels = {}
    scores = {name: {} for name in (*MODALITIES, "statistical", "scripted", "scripted_keyboard")}
    for index, (actual, recording) in enumerate(probes):
        for claimed, profile in enrolled.items():
            key = (index, claimed)
            labels[key] = actual == claimed
            for i, modality in enumerate(MODALITIES):
                vector = vectors[modality][index]
                scores[modality][key] = similarity(vector, profile[i]) if vector is not None and available[claimed][i] else None
            base = base_profiles[claimed]
            scores["statistical"][key] = baseline.infer(recording, base)[0] if base is not None else None
            for name in scripted_profiles:
                center, vector = scripted_profiles[name][claimed], vectors[name][index]
                scores[name][key] = similarity(vector, center) if center is not None and vector is not None else None
    return {"labels": labels, "scores": scores, "evidence": evidence, "geometry": {
        name: diagnostics(arm) for name, arm in vectors.items()},
        "counts": {"participants": len(enrollment), "sign_in_runs": len(runs), "unique_genuine_windows": len(probes),
                   "unique_nonempty_windows": sum(active.values()), "impostor_comparisons": len(labels) - len(probes)}}


def fusion_scores(data, public, thresholds=None, *, fit=False):
    labels, scores = data["labels"], dict(data["scores"])
    calibration = {} if thresholds is None else dict(thresholds)

    def maybe_fit(name):
        if fit:
            calibration[name] = calibrate(*score_arrays(labels, scores[name]))

    for name in scores:
        maybe_fit(name)
    normalizers = {name: calibration.get(name) or public.get(name) for name in MODALITIES}
    scores["equal"], scores["dynamic"] = {}, {}
    for key in labels:
        parts = {name: margin(scores[name][key], normalizers[name])
                 for name in MODALITIES if scores[name][key] is not None}
        scores["equal"][key], scores["dynamic"][key] = fuse(parts, data["evidence"][key[0]])
    for name in ("equal", "dynamic"):
        maybe_fit(name)
    neural, statistical = (calibration.get("equal") or public["equal"],
                           calibration.get("statistical") or public.get("statistical_mapped"))
    scores["hybrid"] = {}
    for key in labels:
        a, b = scores["equal"][key], scores["statistical"][key]
        scores["hybrid"][key] = (margin(a, neural) + margin(b, statistical)) / 2 if (
            a is not None and b is not None and statistical is not None) else None
    maybe_fit("hybrid")
    return scores, calibration


def summarize(data, scores, thresholds):
    labels = data["labels"]
    common = {key: label for key, label in labels.items() if all(arm[key] is not None for arm in scores.values())}
    metrics = {name: report_scores(labels, values, thresholds.get(name)) for name, values in scores.items()}
    for name, values in scores.items():
        metrics[name]["unique_genuine_probes_scored"] = sum(label and values[key] is not None for key, label in labels.items())
    return {"counts": data["counts"], "metrics": metrics, "embedding_geometry": data["geometry"],
            "matched_comparisons": len(common), "matched_coverage_metrics": {
                name: report_scores(common, values, thresholds.get(name)) for name, values in scores.items()} if common else {}}


def observed_takeovers(directory, sequence_runs):
    registered = {run.run_id: run for run in sequence_runs if not run.control}
    observed = []
    for path in sorted(directory.glob("takeover-*.json")):
        run = Run.model_validate_json(path.read_bytes())
        other = registered.get(run.run_id)
        if other is None:
            continue
        if any(getattr(run, field) != getattr(other, field) for field in (
                "owner", "takeover_actor", "account_ref", "started_at", "ended_at", "handover_at")):
            raise ValueError("takeover and sequence exports disagree")
        observed.append(run)
        del registered[run.run_id]
    evidence = [measure([run], run.policy, observed=True, rank=False) for run in observed]
    delays = sorted(delay for result in evidence for delay in result["detection_delay_seconds"]["all_detected"])
    return {"distinct_takeover_sign_ins": len(observed), "missing_matching_result_exports": len(registered),
            "observed": {"detected_takeovers": len(delays), "takeover_detection_rate": len(delays) / len(observed),
                         "detection_delay_seconds": {"median": median(delays) if delays else None, "all_detected": delays},
                         "false_alarms": sum(result["false_alarms"] for result in evidence)} if observed else None}


def run_study(*, descriptives=None, calibration=None, test=None, artifact, scripted_path):
    registry = {key: {} for key in ("owners", "accounts", "actors", "recordings")}
    registry["runs"] = []
    candidate, scripted = HumanCandidate(artifact), NeuralCandidate(scripted_path)
    thresholds = {}
    if descriptives:
        target_directory = descriptives
        runs = read_sequences(descriptives, None, registry)
    else:
        development = read_sequences(calibration, "calibration", registry)
        runs = read_sequences(test, "test", registry)
        target_directory = test
    if registry["source"] != "browser-participants":
        raise ValueError("this human study only accepts consented browser-participant exports")
    if not descriptives:
        calibration_data = round_robin(development, candidate, scripted)
        _, thresholds = fusion_scores(calibration_data, candidate.calibration, fit=True)
    data = round_robin(runs, candidate, scripted)
    scores, _ = fusion_scores(data, candidate.calibration, thresholds)
    return {"schema": "cadence-preliminary-human-browser-v1",
            "mode": "descriptive-public-normalization" if descriptives else "disjoint-browser-calibration-test",
            "model": candidate.id, "promotable": False,
            "warning": "This is a preliminary study. Cross-person comparisons reuse probes and are dependent. "
                       "EER describes the scored cohort. Reported FAR/FRR use separate browser calibration when supplied.",
            "calibration": None if descriptives else {"counts": calibration_data["counts"], "thresholds": thresholds},
            "verification": summarize(data, scores, thresholds),
            "takeovers": observed_takeovers(target_directory, runs)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--runs", type=Path, help="one descriptive preliminary cohort")
    modes.add_argument("--calibration", type=Path, help="browser calibration pool for a separate test pool")
    parser.add_argument("--test", type=Path)
    parser.add_argument("--artifact", type=Path, default=Path("models/browser-human-kmt"))
    parser.add_argument("--scripted", type=Path, default=Path("models/browser-scripted"))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if bool(args.calibration) != bool(args.test):
        parser.error("--calibration and --test must be used together")
    torch.set_num_threads(1)
    result = run_study(descriptives=args.runs, calibration=args.calibration, test=args.test,
                       artifact=args.artifact, scripted_path=args.scripted)
    write_new(args.output, result)
    print(json.dumps(result["verification"]["counts"]), flush=True)


if __name__ == "__main__":
    main()
