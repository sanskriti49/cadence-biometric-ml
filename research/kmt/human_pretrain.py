"""Train and evaluate the browser shadow encoders using identified KMT actors."""
from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha256
import json
import random
from time import perf_counter

import numpy as np
from sklearn.metrics import roc_auc_score, roc_curve
import torch
from torch.nn import functional as F

from research.browser.bundle import canonical, encode, reference, similarity
from research.browser.events import Recording
from ml.cadence.model import (
    MODALITIES, ModalityEncoder,
    embed, fuse, keyboard_evidence, margin, padded, pointer_evidence,
)
from research.browser.personal import PersonalBrowserModel
from research.kmt.keyboard_transfer_lab import paired_key_timing


@dataclass
class Attempt:
    actor: str
    trial: int
    streams: dict
    approximation: Recording
    windows: int
    bucket: int = 0


def kmt_attempt(actor, trial, record):
    mouse = []
    for item in record["mouse_events"]:
        if not isinstance(item, dict) or "Coordinates" not in item or "Epoch" not in item:
            continue
        event = str(item.get("Event", "")).lower()
        if event not in {"movement", "left press", "right press", "middle press"}:
            continue
        at, x, y = float(item["Epoch"]), *map(float, item["Coordinates"][:2])
        if np.isfinite([at, x, y]).all():
            mouse.append((at, x, y, event != "movement"))
    usable_times = [float(item["Epoch"]) for item in record["key_events"]
                    if isinstance(item, dict) and item.get("Epoch") is not None]
    origin = min((at for at in [*usable_times, *(row[0] for row in mouse)] if np.isfinite(at)), default=0.)
    keys = paired_key_timing(record["key_events"], origin=origin, max_duration=float("inf"))
    windows = defaultdict(lambda: ([], []))
    for key in keys:
        bucket = int(key["start_ms"] // 15_000)
        start, end = key["start_ms"] - bucket * 15_000, key["end_ms"] - bucket * 15_000
        if end <= 15_000:
            windows[bucket][0].append((start, end))
    for at, x, y, press in sorted(mouse):
        milliseconds = (at - origin) * 1000
        bucket = int(milliseconds // 15_000)
        windows[bucket][1].append((milliseconds - bucket * 15_000, x, y, press))

    def evidence_rank(item):
        _, streams, _, bucket = item
        return sum(row is not None for row in streams.values()), sum(
            row.reliability(name) for name, row in streams.items() if row is not None), -bucket

    candidates = [(keys, {"keyboard": keyboard_evidence(keys), "pointer": pointer_evidence(points)}, points, bucket)
                  for bucket, (keys, points) in windows.items()]
    keys, streams, points, bucket = max(candidates, key=evidence_rank) if candidates else (
        [], dict.fromkeys(MODALITIES), [], 0)
    # Only the unchanged browser baseline and legacy bundle need the absolute
    # region-normalized wire format. KMT has no capture-region dimensions.
    x0 = min((p[1] for p in points), default=0.)
    y0 = min((p[2] for p in points), default=0.)
    mapped = []
    for t, x, y, press in points:
        if mapped and (t <= mapped[-1]["at_ms"] or (not press and t - mapped[-1]["at_ms"] < 24)):
            continue
        if max(x - x0, y - y0) <= 2048:
            mapped.append({"at_ms": t, "x": (x - x0) / 2048, "y": (y - y0) / 2048,
                           "kind": "press" if press else "move"})
    wire = Recording.model_validate({"schema_version": "browser-timing-v1", "pointer": mapped[:1024],
                                    "keyboard": [{"start_ms": a, "end_ms": b} for a, b in keys[:384]]})
    return Attempt(actor, trial, streams, wire, len(windows), bucket)


def groups_from_kmt(directory, seed, prepare=kmt_attempt):
    paths = sorted(directory.glob("raw_kmt_user_*.json"))
    if len(paths) != 88:
        raise ValueError("expected 88 KMT public files")
    random.Random(seed).shuffle(paths)
    fingerprint = sha256()
    splits = {}
    for name, files in zip(("train", "tune", "calibration", "test"),
                           (paths[:48], paths[48:60], paths[60:72], paths[72:])):
        rows = []
        for path in files:
            payload = path.read_bytes()
            source = json.loads(payload)
            true = source["true_data"]
            if len(true) != 10:
                raise ValueError("expected ten owner trials per KMT identity")
            # The file ID is the actor for true_data only. In false_data it
            # identifies the claimed card holder, so those rows stay excluded.
            fingerprint.update(path.name.encode() + sha256(canonical(true)).digest())
            rows.extend(prepare(path.stem[-4:], trial, true[f"test_{trial}"]) for trial in range(1, 11))
        splits[name] = rows
    return splits, fingerprint.hexdigest()


def comparisons(rows, vectors):
    centers = {}
    actors = sorted({row.actor for row in rows})
    for actor in actors:
        enrollment = [vector for row, vector in zip(rows, vectors) if row.actor == actor and row.trial <= 5]
        centers[actor] = reference(enrollment) if len(enrollment) == 5 and all(v is not None for v in enrollment) else None
    return {(index, claimed): similarity(vector, center) if vector is not None and center is not None else None
            for index, (row, vector) in enumerate(zip(rows, vectors)) if row.trial > 5
            for claimed, center in centers.items()}


def score_arrays(labels, values):
    return [np.asarray([values[k] for k, label in labels.items() if label == which and values[k] is not None])
            for which in (True, False)]


def calibrate(genuine, impostor):
    if not genuine.size or not impostor.size:
        return None
    labels = np.r_[np.ones(len(genuine)), np.zeros(len(impostor))]
    far, true_positive, thresholds = roc_curve(labels, np.r_[genuine, impostor], drop_intermediate=False)
    fr = 1 - true_positive
    choices = np.flatnonzero(np.isfinite(thresholds))
    index = choices[np.argmin(np.abs(far[choices] - fr[choices]))]
    spreads = [np.subtract(*np.quantile(arm, [.75, .25])) / 1.349 for arm in (genuine, impostor)]
    return {"threshold": float(thresholds[index]), "spread": float(max(.01, np.mean(spreads))),
            "eer": float((far[index] + fr[index]) / 2)}


def report_scores(labels, values, calibration):
    genuine, impostor = score_arrays(labels, values)
    own_fit = calibrate(genuine, impostor)
    result = {"genuine": distribution(genuine), "impostor": distribution(impostor),
              "coverage": (len(genuine) + len(impostor)) / len(labels)}
    result["abstention"] = 1 - result["coverage"]
    if own_fit:
        result.update({"auc": float(roc_auc_score(np.r_[np.ones(len(genuine)), np.zeros(len(impostor))],
                                                   np.r_[genuine, impostor])), "eer": own_fit["eer"]})
    if own_fit and calibration:
        threshold = calibration["threshold"]
        result.update({"far": float(np.mean(impostor >= threshold)), "frr": float(np.mean(genuine < threshold))})
    return result


def distribution(values):
    return {"count": len(values), "mean": float(values.mean()), "sd": float(values.std()),
            "p05_p50_p95": np.quantile(values, [.05, .5, .95]).tolist()} if len(values) else {"count": 0}


def labels_for(rows):
    actors = sorted({row.actor for row in rows})
    return {(i, actor): row.actor == actor for i, row in enumerate(rows) if row.trial > 5 for actor in actors}


def triplet_batch(model, groups, rng):
    num_actors = min(10, len(groups))
    actors = rng.sample(list(groups), num_actors)
    # Sample distinct trials first so positives never reuse the same trial.
    samples = [[rng.choice(trial) for trial in rng.sample(groups[actor], 3)] for actor in actors]
    vectors = model(*padded([sample for group in samples for sample in group]))
    label = torch.arange(num_actors).repeat_interleave(3)
    return triplet_loss(torch.cdist(vectors, vectors), label)


def triplet_loss(distances, label, margin_width=.25):
    same = label[:, None] == label[None, :]
    distinct = ~torch.eye(len(label), dtype=torch.bool, device=label.device)
    positives = distances.masked_fill(~(same & distinct), -1).max(dim=1).values
    outside = ~same
    lower = positives.detach()[:, None]
    semi_hard = outside & (distances > lower) & (distances < lower + margin_width)
    regular_negative = distances.masked_fill(~outside, float("inf")).min(dim=1).values
    selected = distances.masked_fill(~semi_hard, float("inf")).min(dim=1).values
    has_semi_hard = torch.isfinite(selected)
    losses = (positives - torch.where(has_semi_hard, selected, regular_negative) + margin_width).relu()
    # Keep the reduction comparable across batches and measure how many
    # anchors contribute before deciding whether to change gradient scaling.
    easy_exists = (outside & (distances >= lower + margin_width)).any(dim=1)
    return (losses.mean(), float((losses > 0).float().mean()), float(has_semi_hard.float().mean()),
            float((~has_semi_hard & easy_exists & (losses > 0)).float().mean()))


def fit(modality, splits, args, *, train_windows=None, encoder_options=None):
    model = ModalityEncoder(modality, **(encoder_options or {}))
    groups = {}
    for split in ("train", "tune"):
        temporary = defaultdict(lambda: defaultdict(list))
        source = train_windows if train_windows is not None and split == "train" else splits[split]
        for row in source:
            stream = row.streams[modality]
            if stream is not None:
                temporary[row.actor][row.trial].append(stream.values)
        groups[split] = {actor: list(trials.values()) for actor, trials in temporary.items() if len(trials) >= 3}
    if min(map(len, groups.values())) < 2:
        raise ValueError(f"too few identified actors for {modality}")
    fit_sequences = [window for trials in groups["train"].values() for windows in trials for window in windows]
    model.fit_normalization(fit_sequences)
    opt = torch.optim.AdamW(model.parameters(), lr=.002, weight_decay=.0005)
    rng = random.Random(args.seed)
    rows = splits["tune"]
    labels = labels_for(rows)
    best_auc, best_state, history, best_epoch = -1, None, [], 0
    for epoch in range(1, args.epochs + 1):
        model.train()
        losses = []
        for _ in range(args.batches):
            opt.zero_grad()
            loss, active, semi_hard, recovered = triplet_batch(model, groups["train"], rng)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 2.)
            opt.step()
            losses.append((float(loss.detach()), active, semi_hard, recovered))
        model.eval()
        validation_rng = random.Random(args.seed + 1)
        with torch.no_grad():
            val, val_active, _, _ = np.mean([triplet_batch(model, groups["tune"], validation_rng)
                                            for _ in range(8)], axis=0)
        stats = report_scores(labels, comparisons(rows, embed(model, [row.streams[modality] for row in rows])), None)
        auc = stats["auc"]
        loss, active, semi_hard, recovered = np.mean(losses, axis=0).tolist()
        entry = {"epoch": epoch, "train_loss": loss, "validation_loss": float(val), "validation_auc": auc,
                 "active_fraction": active, "validation_active_fraction": float(val_active),
                 "semi_hard_fraction": semi_hard, "recovered_active_fraction": recovered}
        history.append(entry)
        print(modality, json.dumps(entry, separators=(",", ":")), flush=True)
        if auc > best_auc + .0001:
            best_auc, best_epoch = auc, epoch
            best_state = {name: tensor.detach().clone() for name, tensor in model.state_dict().items()}
        if epoch >= args.minimum_epochs and epoch - best_epoch >= args.patience:
            break
    model.load_state_dict(best_state)
    return model.eval(), {"eligible_actors": {k: len(v) for k, v in groups.items()},
                          "eligible_training_trials": sum(len(trials) for trials in groups["train"].values()),
                          "normalization_windows": len(fit_sequences),
                          "selected_epoch": best_epoch, "history": history}


def diagnostics(vectors):
    items = [vector.numpy() for vector in vectors if vector is not None]
    if not items:
        return {}
    matrix = np.stack(items)
    eigen = np.linalg.svd(matrix - matrix.mean(axis=0), compute_uv=False) ** 2
    spectrum = eigen[eigen > 1e-12] / max(eigen.sum(), 1e-12)
    return {"embedding_count": len(items), "mean_embedding_variance": float(matrix.var(axis=0).mean()),
            "effective_rank": float(np.exp(-np.sum(spectrum * np.log(spectrum)))) if spectrum.size else 0.}


def score_split(rows, models, calibration, scripted):
    baseline = PersonalBrowserModel()
    wires = [row.approximation for row in rows]
    vectors = {name: embed(model, [row.streams[name] for row in rows]) for name, model in models.items()}
    vectors.update({"scripted_keyboard": encode(scripted.bundle.model, wires, modality="keyboard"),
                    "scripted_mapped": encode(scripted.bundle.model, wires, require_both=True)})
    geometry = {name: diagnostics(items) for name, items in vectors.items()}
    results = {name: comparisons(rows, values) for name, values in vectors.items()}
    enrolled = {}
    for actor in sorted({row.actor for row in rows}):
        try:
            enrolled[actor] = baseline.enroll([row.approximation for row in rows if row.actor == actor and row.trial <= 5])
        except ValueError:
            enrolled[actor] = None
    labels = labels_for(rows)
    results["statistical_mapped"] = {(i, actor): baseline.infer(rows[i].approximation, enrolled[actor])[0]
                                     if enrolled[actor] is not None else None for i, actor in labels}
    calibration = {} if calibration is None else dict(calibration)
    for name, scores in results.items():
        if name not in calibration:
            calibration[name] = calibrate(*score_arrays(labels, scores))
    results["equal"], results["dynamic"] = {}, {}
    for key in labels:
        values = {s: margin(results[s][key], calibration[s]) for s in MODALITIES if results[s][key] is not None}
        results["equal"][key], results["dynamic"][key] = fuse(values, rows[key[0]].streams)
    for name in ("equal", "dynamic"):
        if name not in calibration:
            calibration[name] = calibrate(*score_arrays(labels, results[name]))
    results["hybrid_mapped"] = {}
    for key, equal in results["equal"].items():
        score = results["statistical_mapped"][key]
        results["hybrid_mapped"][key] = (margin(equal, calibration["equal"]) +
            margin(score, calibration["statistical_mapped"])) / 2 if equal is not None and score is not None else None
    if "hybrid_mapped" not in calibration:
        calibration["hybrid_mapped"] = calibrate(*score_arrays(labels, results["hybrid_mapped"]))
    common = {key: label for key, label in labels.items() if all(scores[key] is not None for scores in results.values())}
    test = {name: report_scores(labels, scores, calibration[name]) for name, scores in results.items()}
    matched = {name: report_scores(common, scores, calibration[name]) for name, scores in results.items()} if common else {}
    return calibration, {"metrics": test, "matched_coverage_metrics": matched, "matched_comparisons": len(common),
                         "geometry": geometry}


def latency(candidate, rows):
    pairs = [(row.approximation, candidate.encode([row.approximation])) for row in rows if row.trial > 5]
    complete = [recording for recording, (_, vectors) in pairs if all(v[0] is not None for v in vectors.values())]
    if not complete:
        return None
    _, vectors = candidate.encode(complete[:1])
    profile = torch.stack([vectors[name][0] for name in MODALITIES])
    durations = []
    for recording in (complete * 2)[:60]:
        started = perf_counter()
        candidate.score_live(recording, profile, {})
        durations.append((perf_counter() - started) * 1000)
    return {"n": len(durations), "median": float(np.median(durations)), "p95": float(np.quantile(durations, .95))}


def main():
    from research.kmt.human_revision import main as revised_main

    revised_main()


if __name__ == "__main__":
    main()
