"""Evaluate KMT with the browser timing contract and export a keyboard-only research encoder."""
import argparse
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
import random

import numpy as np


def paired_key_timing(events, *, origin=None, max_duration=60_000, max_pairs=384):
    if max_pairs is not None and max_pairs < 1:
        raise ValueError("max_pairs must be positive or None")
    held, matched = {}, []
    for item in events:
        if not isinstance(item, dict) or not all(k in item for k in ("Epoch", "Key", "Event")):
            continue
        time = float(item["Epoch"])
        if not isfinite(time):
            continue
        key = str(item["Key"]).casefold()
        kind = str(item["Event"]).casefold()
        if kind == "pressed":
            held.setdefault(key, time)
        elif kind == "released":
            start = held.pop(key, None)
            if start is not None and time >= start:
                matched.append((start, time))
    ordered = sorted(matched)
    if not ordered:
        return []
    start = ordered[0][0] if origin is None else origin
    keyboard = []
    previous = -1.
    for down, up in ordered:
        down_ms, up_ms = (down - start) * 1000., (up - start) * 1000.
        if 0 <= down_ms <= up_ms <= max_duration and down_ms > previous:
            keyboard.append({"start_ms": down_ms, "end_ms": up_ms})
            previous = down_ms
        if max_pairs is not None and len(keyboard) >= max_pairs:
            break
    return keyboard


def mouse_domain_stats(events):
    data = []
    for item in events:
        coordinates = item.get("Coordinates") if isinstance(item, dict) else None
        if isinstance(coordinates, (tuple, list)) and len(coordinates) >= 2 and "Epoch" in item:
            dt = float(item["Epoch"])
            x, y = map(float, coordinates[:2])
            if all(map(isfinite, (dt, x, y))):
                data.append((dt, x, y))
    array = np.asarray(data)
    if len(array) < 3:
        return len(data), [], np.zeros(11), np.zeros(11, dtype=bool)
    elapsed = np.diff(array[:, 0])
    displacements = np.diff(array[:, 1:], axis=0)
    lengths = np.linalg.norm(displacements, axis=1)
    speed = lengths / np.maximum(elapsed, .001)
    valid = (elapsed >= .004) & (elapsed <= .25) & (lengths > 1e-6)
    adjacent = valid[:-1] & valid[1:]
    seconds = (elapsed[:-1] + elapsed[1:]) / 2
    acceleration = np.divide(np.diff(speed), seconds, out=np.zeros_like(seconds), where=adjacent)
    unit = displacements / np.maximum(lengths[:, None], 1e-9)
    angles = np.arccos(np.clip((unit[:-1] * unit[1:]).sum(axis=1), -1, 1))
    joint = adjacent[:-1] & adjacent[1:]
    jerk_dt = (seconds[:-1] + seconds[1:]) / 2
    jerk = np.divide(np.diff(acceleration), jerk_dt, out=np.zeros_like(jerk_dt), where=joint)

    def pair(values):
        if not len(values):
            return (0., 0.), (False, False)
        low, center, high = np.quantile(values, (.1, .5, .9))
        return (float(center), float(high - low)), (True, True)

    values = (np.log1p(len(data)),)
    flags = (bool(valid.any()),)
    for quantity in (speed[valid], np.abs(acceleration[adjacent]), angles[adjacent],
                     np.abs(jerk[joint]), elapsed[elapsed > 0]):
        result, applicable = pair(quantity)
        values += result
        flags += applicable
    return len(data), speed[elapsed > 0].tolist(), np.asarray(values), np.asarray(flags)


def main():
    from research.browser.events import Recording
    from research.browser.lab import add_training_options, run_lab
    from research.browser.metric_lab import Trial
    from research.browser.representations import FeatureCache, descriptors, quantiles, scale_training
    from research.browser.lab_evaluation import fit_pairs, linear_pair_scorer, run_points
    from research.browser.study import write_new

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--export-keyboard", type=Path)
    parser.add_argument("--domain-report", type=Path, required=True)
    parser.add_argument("--mouse-report", type=Path)
    add_training_options(parser)
    args = parser.parse_args()
    if args.output.exists() or args.domain_report.exists() or min(args.steps, args.threads) < 1:
        parser.error("use fresh outputs and positive steps and threads")
    files = sorted(args.data.glob("raw_kmt_user_*.json"))
    if len(files) != 88:
        parser.error("the KMT protocol requires 88 owner files")
    owners = list(range(88))
    random.Random(42).shuffle(owners)
    labels = dict.fromkeys(owners[:52], "train")
    labels.update(dict.fromkeys(owners[52:68], "validation"))
    labels.update(dict.fromkeys(owners[68:], "test"))
    splits = {name: [] for name in ("train", "validation", "test")}
    counts, speeds, fingers = [], [], []
    pointer_features = {}
    digest = sha256()
    for index, file in enumerate(files):
        payload = file.read_bytes()
        digest.update(file.name.encode())
        digest.update(sha256(payload).digest())
        data = json.loads(payload)
        genuine = data["true_data"]
        impostors = data["false_data"]
        if len(genuine) != 10 or len(impostors) != 10:
            parser.error("a KMT account does not have ten trials per class")
        target = splits[labels[index]]
        for label, trials in ((True, genuine), (False, impostors)):
            for step, record in enumerate(trials.values()):
                paired = paired_key_timing(record["key_events"])
                condition = "enrollment" if label and step < 7 else "probe"
                recording = Recording.model_validate({
                    "schema_version": "browser-timing-v1", "keyboard": paired, "pointer": [],
                })
                attempt = f"{index:02d}-{int(label)}-{step:02d}"
                target.append(Trial(attempt, f"{index:02d}", label, condition, recording))
                if labels[index] == "train" or args.mouse_report and labels[index] == "validation":
                    count, motion, pixel_features, present = mouse_domain_stats(record["mouse_events"])
                    pointer_features[attempt] = (pixel_features, present)
                    if labels[index] == "train":
                        counts.append(count)
                        speeds.extend(motion)
                        fingers.append(len(paired))
    data_hash = digest.hexdigest()
    write_new(args.domain_report, {"dataset_sha256": data_hash, "scope": "train partition",
                                  "paired_keyboard_events": quantiles(fingers), "raw_pointer_events": quantiles(counts),
                                  "raw_pointer_speed_pixels_per_sec": quantiles(speeds),
                                  "shared_branch": "keyboard only", "actual_impostor_typist": "unknown"})
    if args.mouse_report:
        inspected = {side: splits[side] for side in ("train", "validation")}
        cache = FeatureCache(splits["train"] + splits["validation"])
        keys, _ = descriptors(inspected, cache, "keyboard", enriched=True, scale=False)
        joint = {attempt: (np.concatenate((values, pointer_features[attempt][0])),
                           np.concatenate((present, pointer_features[attempt][1])))
                 for attempt, (values, present) in keys.items()}
        train_ids = [row.attempt_id for row in splits["train"]]
        conditions = {}
        names = ("log_count", "speed_median", "speed_p90_p10", "abs_acc_median", "abs_acc_p90_p10",
                 "turn_median", "turn_p90_p10", "abs_jerk_median", "abs_jerk_p90_p10",
                 "event_gap_median", "event_gap_p90_p10")
        for name, vectors in (("keyboard_only", keys), ("mouse_only_native_pixels", pointer_features),
                              ("keyboard_and_native_mouse", joint)):
            scaled = scale_training(vectors, train_ids)
            fit = fit_pairs(splits["train"], scaled)
            conditions[name] = run_points(inspected, lambda row: scaled[row.attempt_id][1].any(),
                                          linear_pair_scorer(fit, scaled))
        set_train = set(train_ids)
        pointer_quantiles = {
            name: quantiles([value[i] for attempt, (value, present) in pointer_features.items()
                             if attempt in set_train and bool(present[i])])
            for i, name in enumerate(names)
        }
        write_new(args.mouse_report, {"evidence": "kmt-owner-disjoint-validation",
                                      "train_pixel_and_time_features": pointer_quantiles,
                                      "dataset_sha256": data_hash, "arms": conditions})
    run_lab(splits, "kmt-owner-disjoint-actual-typist-unknown", {"dataset": data_hash, "owner_seed": 42},
            args, "keyboard")


if __name__ == "__main__":
    main()
