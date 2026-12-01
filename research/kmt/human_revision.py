"""Train and replay Cadence's revised shadow encoders on ordinary KMT windows."""
import argparse
from collections import defaultdict
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
import sklearn
from sklearn.metrics import roc_auc_score
import torch

from research.browser.bundle import canonical, encode
from research.browser.events import Recording
from ml.cadence.model import (
    EMBEDDING, MAX_FRAMES, MODALITIES, REVISED_SCHEMA, WIDTH, HumanCandidate,
    display_score, embed, extract, feature_columns, fuse, margin,
)
from research.browser.neural import NeuralCandidate
from research.browser.personal import PersonalBrowserModel
from research.kmt.human_pretrain import (
    Attempt, calibrate, comparisons, diagnostics, fit, groups_from_kmt, labels_for,
    latency, report_scores, score_arrays,
)
from research.kmt.keyboard_transfer_lab import paired_key_timing


CALIBRATED = (*MODALITIES, "equal", "dynamic")
CORE = ("statistical", "scripted", "keyboard_v1", "pointer_v1", "equal_v1", "dynamic_v1",
        "keyboard", "pointer", "equal", "dynamic", "keyboard_weighted", "hybrid")


def wire_window(keys, points, *, clip=False):
    x0 = min((p[1] for p in points), default=0.)
    y0 = min((p[2] for p in points), default=0.)
    span = max((max(x - x0, y - y0) for _, x, y, _ in points), default=0.)
    scale = 2048. if clip else max(2048., span)
    mapped = []
    for at, x, y, press in points:
        if mapped and (at <= mapped[-1]["at_ms"] or (not press and at - mapped[-1]["at_ms"] < 24)):
            continue
        if clip and max(x - x0, y - y0) > scale:
            continue
        mapped.append({"at_ms": at, "x": (x - x0) / scale, "y": (y - y0) / scale,
                       "kind": "press" if press else "move"})
    return Recording.model_validate({
        "schema_version": "browser-timing-v1", "pointer": mapped[:1024],
        "keyboard": [{"start_ms": a, "end_ms": b} for a, b in keys[:384]],
    })


def trial_windows(actor, trial, record):
    mouse = []
    for event in record["mouse_events"]:
        coords = event.get("Coordinates") if isinstance(event, dict) else None
        kind = str(event.get("Event", "")).lower() if coords else ""
        if len(coords or ()) < 2 or event.get("Epoch") is None or kind not in {
            "movement", "left press", "right press", "middle press",
        }:
            continue
        at, x, y = float(event["Epoch"]), *map(float, coords[:2])
        if np.isfinite([at, x, y]).all():
            mouse.append((at, x, y, kind != "movement"))
    times = [float(e["Epoch"]) for e in record["key_events"] if isinstance(e, dict) and e.get("Epoch") is not None]
    times.extend(p[0] for p in mouse)
    times = [at for at in times if np.isfinite(at)]
    origin, end = (min(times), max(times)) if times else (0., 0.)
    keys = paired_key_timing(record["key_events"], origin=origin, max_duration=float("inf"), max_pairs=None)
    count = int((end - origin) * 1000 // 15_000) + 1
    windows = [([], []) for _ in range(count)]
    for key in keys:
        bucket = int(key["start_ms"] // 15_000)
        offset = bucket * 15_000
        if key["end_ms"] <= offset + 15_000:
            windows[bucket][0].append((key["start_ms"] - offset, key["end_ms"] - offset))
    for at, x, y, press in sorted(mouse, key=lambda p: p[0]):
        t = (at - origin) * 1000
        bucket = int(t // 15_000)
        windows[bucket][1].append((t - bucket * 15_000, x, y, press))
    rows, clipped = [], []
    audit = dict.fromkeys(("duplicate_pointer_timestamps", "clipped_points", "fabricated_key_transitions",
                           "sub_12ms_pointer_press_steps", "pointer_windows_over_frame_cap"), 0)
    for bucket, (timings, points) in enumerate(windows):
        wire = wire_window(timings, points)
        historical = wire_window(timings, points, clip=True)
        audit["duplicate_pointer_timestamps"] += len(points) - len({p[0] for p in points})
        audit["clipped_points"] += len({p.at_ms for p in wire.pointer} - {p.at_ms for p in historical.pointer})
        kept_keys = [(i, key.start_ms) for i, key in enumerate(wire.keyboard)
                     if 15 <= key.end_ms - key.start_ms <= 500][:MAX_FRAMES]
        audit["fabricated_key_transitions"] += sum(
            j > i + 1 and 20 <= end - start <= 1000 for (i, start), (j, end) in zip(kept_keys, kept_keys[1:]))
        audit["sub_12ms_pointer_press_steps"] += sum(
            b.at_ms - a.at_ms < 12 and "press" in (a.kind, b.kind) for a, b in zip(wire.pointer, wire.pointer[1:]))
        streams = extract(wire, schema=REVISED_SCHEMA)
        pointer = streams["pointer"]
        audit["pointer_windows_over_frame_cap"] += pointer is not None and pointer.frames_before_cap > MAX_FRAMES
        rows.append(Attempt(actor, trial, streams, wire, count, bucket))
        clipped.append(historical)
    return rows, clipped, {"pairs_over_trial_cap": max(0, len(keys) - 384), **audit}


def best_window(windows):
    def rank(row):
        usable = [(name, evidence) for name, evidence in row.streams.items() if evidence is not None]
        return len(usable), sum(e.reliability(name) for name, e in usable), -row.bucket

    return max(windows, key=rank)


def pointer_variant(rows, variant):
    if variant != "rotation-invariant":
        return rows
    return [replace(row, streams={**row.streams, "pointer": replace(e, values=e.values[:, 2:])})
            if (e := row.streams["pointer"]) is not None else row for row in rows]


def participant_sensitivity(rows, labels, scores, thresholds):
    actors = sorted({row.actor for row in rows})
    results = {}
    for name in (*MODALITIES, "equal"):
        before = name + "_v1"
        shared = {key: label for key, label in labels.items()
                  if scores[name][key] is not None and scores[before][key] is not None}
        deltas = defaultdict(list)
        for actor in actors:
            reduced = {key: label for key, label in shared.items() if actor not in (rows[key[0]].actor, key[1])}
            if not reduced:
                continue
            baseline = report_scores(reduced, scores[before], thresholds[before])
            revised = report_scores(reduced, scores[name], thresholds[name])
            for metric in ("auc", "eer", "far", "frr"):
                if metric in baseline and metric in revised:
                    deltas[metric].append(revised[metric] - baseline[metric])
        results[name] = {metric: {"omissions": len(values), "min_delta": min(values), "max_delta": max(values)}
                         for metric, values in deltas.items()}
    return results


def evaluate(enrollment, probes, clipped, models, old, scripted, variant, frozen=None, keyboard_weight=None):
    rows = [*enrollment, *probes]
    labels = labels_for(rows)
    wires = [r.approximation for r in rows]
    legacy_features = [extract(wire) for wire in wires]
    modern = pointer_variant(rows, variant)
    vectors = {name: embed(models[name], [r.streams[name] for r in modern]) for name in MODALITIES}
    vectors.update({f"{name}_v1": embed(old.models[name], [r[name] for r in legacy_features]) for name in MODALITIES})
    vectors["scripted"] = encode(scripted.bundle.model, wires, require_both=True)
    vectors["scripted_2048"] = encode(scripted.bundle.model, clipped, require_both=True)
    scores = {name: comparisons(rows, values) for name, values in vectors.items()}
    baseline = PersonalBrowserModel()
    for arm, wires in (("statistical", wires), ("statistical_2048", clipped)):
        profiles = {}
        for actor in sorted({r.actor for r in enrollment}):
            try:
                profiles[actor] = baseline.enroll([w for r, w in zip(enrollment, wires) if r.actor == actor])
            except ValueError:
                profiles[actor] = None
        features = [baseline.feature_vector(wire)[0] is not None for wire in wires]
        scores[arm] = {(i, actor): baseline.infer(wires[i], profiles[actor])[0]
                       if profiles[actor] is not None and features[i] else None for i, actor in labels}
    thresholds = {} if frozen is None else dict(frozen)

    def fit_threshold(name):
        if name not in thresholds:
            thresholds[name] = calibrate(*score_arrays(labels, scores[name]))

    for name in scores:
        fit_threshold(name)
    parts = {}
    for version in ("", "_v1"):
        equal, dynamic = f"equal{version}", f"dynamic{version}"
        scores[equal], scores[dynamic] = {}, {}
        for key in labels:
            margins = {name: margin(scores[name + version][key], thresholds[name + version])
                       for name in MODALITIES if scores[name + version][key] is not None}
            evidence = legacy_features[key[0]] if version else rows[key[0]].streams
            scores[equal][key], scores[dynamic][key] = fuse(margins, evidence)
            if not version and len(margins) == 2:
                parts[key] = (margins["keyboard"], margins["pointer"])
        fit_threshold(equal)
        fit_threshold(dynamic)
    if keyboard_weight is None:
        targets = [labels[key] for key in parts]
        mixture = np.asarray(list(parts.values()))
        # Fit one constrained weight on calibration only. Prefer equal weights on ties.
        keyboard_weight = max((.5, .625, .75, .875, 1.),
                              key=lambda w: roc_auc_score(targets, mixture @ np.array([w, 1 - w])))
    scores["keyboard_weighted"] = {key: keyboard_weight * parts[key][0] + (1 - keyboard_weight) * parts[key][1]
                                   if key in parts else None for key in labels}
    scores["hybrid"] = {key: (margin(scores["equal"][key], thresholds["equal"])
                             + margin(scores["statistical"][key], thresholds["statistical"])) / 2
                        if scores["equal"][key] is not None and scores["statistical"][key] is not None else None
                        for key in labels}
    for name in ("keyboard_weighted", "hybrid"):
        fit_threshold(name)

    def matched(arms):
        shared = {key: label for key, label in labels.items() if all(scores[arm][key] is not None for arm in arms)}
        return {"comparisons": len(shared), "genuine": sum(shared.values()),
                "fraction_of_possible": len(shared) / len(labels),
                "metrics": {arm: report_scores(shared, scores[arm], thresholds[arm]) for arm in arms} if shared else {}}

    start = len(enrollment)
    coverage = {name: {
        "eligible_probe_windows": sum(vector is not None for vector in vs[start:]),
        "enrolled_participants": sum(
            all(vector is not None for row, vector in zip(enrollment, vs[:start]) if row.actor == actor)
            for actor in {r.actor for r in enrollment}),
    } for name, vs in vectors.items()}
    report = {
        "possible_comparisons": len(labels), "probe_windows": len(probes),
        "probe_trials": len({(r.actor, r.trial) for r in probes}),
        "metrics": {name: report_scores(labels, values, thresholds[name]) for name, values in scores.items()},
        "matched": matched(CORE),
        "matched_modalities": {name: matched((name + "_v1", name)) for name in (*MODALITIES, "equal")},
        "matched_mapping": {name: matched((name + "_2048", name)) for name in ("statistical", "scripted")},
        "evidence": coverage, "geometry": {name: diagnostics(vs) for name, vs in vectors.items()},
    }
    if frozen is not None:
        report["leave_one_participant_out_deltas"] = participant_sensitivity(rows, labels, scores, thresholds)
    return thresholds, keyboard_weight, report


def evaluation_rows(source, best, all_rows, split, ordinary):
    rows = all_rows[split] if ordinary else best[split]
    enrollment = [r for r in best[split] if r.trial <= 5]
    probes = [r for r in rows if r.trial > 5]
    clipped = {(window.actor, window.trial, window.bucket): wire for windows, wires, _ in source[split]
               for window, wire in zip(windows, wires)}
    return enrollment, probes, [clipped[(r.actor, r.trial, r.bucket)] for r in (*enrollment, *probes)]


def tune_summary(model, old, modality, best, windows, variant):
    enrollment = [r for r in best if r.trial <= 5]
    probes = [r for r in windows if r.trial > 5]
    rows = [*enrollment, *probes]
    labels = labels_for(rows)
    if old:
        evidence = [extract(r.approximation)[modality] for r in rows]
    else:
        evidence = [r.streams[modality] for r in pointer_variant(rows, variant if modality == "pointer" else "relative")]
    return report_scores(labels, comparisons(rows, embed(model, evidence)), None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data/raw/kmt"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--scripted", type=Path, default=Path("models/browser-scripted"))
    parser.add_argument("--baseline", type=Path, default=Path("models/browser-human-kmt"))
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--epochs", type=int, default=28)
    parser.add_argument("--minimum-epochs", type=int, default=12)
    parser.add_argument("--batches", type=int, default=22)
    parser.add_argument("--patience", type=int, default=7)
    parser.add_argument("--threads", type=int, default=2)
    parser.add_argument("--pointer-variants", nargs="+", choices=("relative", "relative-statistics", "rotation-invariant"),
                        default=["relative", "relative-statistics", "rotation-invariant"])
    args = parser.parse_args()
    if args.output.exists():
        parser.error("choose a fresh output directory")
    torch.set_num_threads(args.threads)
    source, fingerprint = groups_from_kmt(args.data, args.seed, trial_windows)
    legacy = HumanCandidate(args.baseline)
    old_manifest = json.loads((args.baseline / "manifest.json").read_bytes())
    if fingerprint != old_manifest["dataset_sha256"] or args.seed != old_manifest["split_seed"]:
        parser.error("baseline and revised replay require identical dataset fingerprints and participant splits")
    scripted = NeuralCandidate(args.scripted)
    best = {name: [best_window(rows) for rows, _, _ in trials] for name, trials in source.items()}
    all_rows = {name: [row for rows, _, _ in trials for row in rows] for name, trials in source.items()}
    counts = {name: {
        "participants": len({r.actor for r in best[name]}), "trials": len(trials), "windows": len(all_rows[name]),
        "eligible_windows": {m: sum(r.streams[m] is not None for r in all_rows[name]) for m in MODALITIES},
        "trials_over_key_pair_cap": sum(audit["pairs_over_trial_cap"] > 0 for _, _, audit in trials),
        **{key: sum(audit[key] for _, _, audit in trials) for key in trials[0][2]},
    } for name, trials in source.items()}
    print(json.dumps(counts), flush=True)
    training, models = {}, {}
    candidates = [("keyboard", "relative"), *(("pointer", v) for v in args.pointer_variants)]
    pointer_trials = {}
    for modality, variant in candidates:
        torch.manual_seed(args.seed)
        options = {"schema": REVISED_SCHEMA, "pointer_variant": variant}
        selection = {name: pointer_variant(rows, variant) for name, rows in best.items()}
        print("training", modality, variant, flush=True)
        model, trace = fit(modality, selection, args, train_windows=pointer_variant(all_rows["train"], variant),
                           encoder_options=options)
        trace["tune_all_windows"] = tune_summary(model, False, modality, best["tune"], all_rows["tune"], variant)
        if modality == "pointer":
            pointer_trials[variant] = (model, trace)
        else:
            models[modality], training[modality] = model, trace
    variant = max(pointer_trials, key=lambda v: pointer_trials[v][1]["tune_all_windows"]["auc"])
    models["pointer"], training["pointer"] = pointer_trials[variant]
    print("selected pointer", variant, flush=True)

    calibration, keyboard_weight, calibration_report = evaluate(
        *evaluation_rows(source, best, all_rows, "calibration", True), models, legacy, scripted, variant)
    held_out = {name: evaluate(*evaluation_rows(source, best, all_rows, "test", ordinary), models, legacy, scripted, variant,
                               frozen=calibration, keyboard_weight=keyboard_weight)[2]
                for name, ordinary in (("all_windows", True), ("best_window", False))}
    args.output.mkdir(parents=True)
    weights = {}
    for name, model in models.items():
        path = args.output / f"{name}.pt"
        torch.save(model.state_dict(), path)
        weights[name] = sha256(path.read_bytes()).hexdigest()
    manifest = {"schema": REVISED_SCHEMA, "source": "KMT-true-data", "dataset_doi": "10.17632/fnf8b85kr6.1",
                "dataset_sha256": fingerprint, "weights_sha256": weights,
                "feature_columns": feature_columns(REVISED_SCHEMA, variant), "pointer_variant": variant,
                "architecture": {"width": WIDTH, "embedding": EMBEDDING, "max_frames": MAX_FRAMES},
                "five_shot": True, "calibration": {m: calibration[m] for m in CALIBRATED},
                "scope": "public-pretraining-shadow-only", "split_seed": args.seed}
    temporary = args.output / ".manifest.tmp"
    temporary.write_bytes(canonical(manifest))
    temporary.rename(args.output / "manifest.json")
    perfect = {m: display_score(1., legacy.calibration[m]) for m in MODALITIES}
    perfect["equal"] = display_score(np.mean([margin(1., legacy.calibration[m]) for m in MODALITIES]),
                                     legacy.calibration["equal"])
    report = {
        "schema": "cadence-kmt-shadow-replay-v2", "dataset": manifest["dataset_doi"],
        "dataset_sha256": fingerprint, "baseline_manifest_sha256": legacy.id, "scripted_bundle_id": scripted.id,
        "protocol": ("Five distinct enrollment trials per modality. Best evidence-only window from each enrollment "
                     "trial. Trials 6–10 supply all consecutive 15s windows, including empty interior and partial "
                     "trailing windows. The secondary replay uses the best window from each probe trial. Mapping "
                     "uses one isotropic denominator, increased from 2048 only for spans that would clip. Both "
                     "checkpoints and the comparators receive the same probe and enrollment recordings. Calibration "
                     "uses ordinary windows from its own actors for all arms. Independent comparisons are limited by "
                     "a single source session per actor and reuse of probes and references. This is not EXP-03."),
        "counts": counts, "training": training, "selected_pointer_variant": variant,
        "training_runtime": {"torch": torch.__version__, "numpy": np.__version__, "scikit_learn": sklearn.__version__},
        "training_parameters": {key: getattr(args, key) for key in
                                ("seed", "epochs", "minimum_epochs", "batches", "patience", "threads", "pointer_variants")},
        "pointer_ablations": {name: trace for name, (_, trace) in pointer_trials.items()},
        "baseline_tune_all_windows": {m: tune_summary(legacy.models[m], True, m, best["tune"], all_rows["tune"], "relative")
                                      for m in MODALITIES},
        "calibration": calibration_report, "calibration_thresholds": calibration,
        "experimental_keyboard_weight": keyboard_weight, "baseline_perfect_display_scores": perfect,
        "held_out": held_out, "cpu_dual_path_latency_ms": latency(HumanCandidate(args.output), best["test"]),
    }
    temporary = args.output / ".evaluation.tmp"
    temporary.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    temporary.rename(args.output / "evaluation.json")
    metrics = held_out["all_windows"]["matched"]["metrics"]
    print(json.dumps({name: {k: row[k] for k in ("auc", "eer", "far", "frr")} for name, row in metrics.items()}),
          flush=True)


if __name__ == "__main__":
    main()
