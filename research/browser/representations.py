"""Research-only feature representations. The deployed browser-v1 schema is unchanged."""
from collections import defaultdict

import numpy as np
import torch

from research.browser.events import KEY_COLUMNS, MOUSE_COLUMNS, features


def quantiles(values, levels=(.05, .25, .5, .75, .95)):
    values = np.asarray(values)
    return np.quantile(values, levels).tolist() if len(values) else [None] * len(levels)


def robust_stats(values):
    if not len(values):
        return (0., 0., 0.)
    low, center, high = np.quantile(values, (.1, .5, .9))
    mad = max(0., float(np.median(abs(values - center))))
    return float(center), float(high - low), mad


def clock_derivatives(recording):
    """Viewport-relative kinematics over short, usable intervals.

    Acceleration and jerk are signed changes in scalar speed. Turning angle
    assumes comparable horizontal and vertical viewport fractions.
    """
    curvatures, acceleration, jerk = [], [], []
    points = recording.pointer[:257]
    previous = previous_acc = None
    for a, b in zip(points, points[1:]):
        dt = (b.at_ms - a.at_ms) / 1000.
        vector = np.asarray([b.x - a.x, b.y - a.y])
        length = np.linalg.norm(vector)
        if not .004 <= dt <= .25 or length <= 1e-6:
            previous = previous_acc = None
            continue
        speed = min(length / dt, 10.)
        if previous is not None:
            last_unit, last_speed, last_dt = previous
            separation = (dt + last_dt) / 2
            value = float(np.clip((speed - last_speed) / separation, -500., 500.))
            acceleration.append(value)
            curvatures.append(float(np.arccos(np.clip(last_unit @ (vector / length), -1, 1))))
            if previous_acc is not None:
                jerk.append(float(np.clip((value - previous_acc) / separation, -10_000, 10_000)))
            previous_acc = value
        previous = (vector / length, speed, dt)
    return acceleration, curvatures, jerk


class FeatureCache:
    def __init__(self, rows):
        self.rows = rows
        self.tensors = {row.attempt_id: features(row.recording) for row in rows}

    def arrays(self, row, modality="both", cut=1.):
        key, mouse = self.tensors[row.attempt_id]
        key = key[:max(1, int(cut * len(key)))]
        mouse = mouse[:max(1, int(cut * len(mouse)))]
        if modality == "keyboard":
            mouse = mouse[:0]
        if modality == "pointer":
            key = key[:0]
        return key, mouse

    def batch(self, rows, modality="both", cut=1.):
        keys, pointers = zip(*(self.arrays(row, modality, cut) for row in rows))
        pad = torch.nn.utils.rnn.pad_sequence
        return (pad(keys, batch_first=True), pad(pointers, batch_first=True),
                torch.tensor([len(k) for k in keys]), torch.tensor([len(p) for p in pointers]))

    def usable(self, row, modality):
        return any(len(values) for values in self.arrays(row, modality))


def descriptor(row, cache, modality, enriched):
    names, numbers, presence = [], [], []
    for tag, columns, matrix in zip(("key", "pointer"), (KEY_COLUMNS, MOUSE_COLUMNS),
                                    cache.arrays(row, modality)):
        data = matrix.numpy()
        valid = bool(len(data))
        for col, values in zip(columns, data.T):
            stats = robust_stats(values) if enriched else (
                float(values.mean()), float(values.std())) if valid else (0., 0.)
            labels = ("median", "p90_minus_p10", "mad") if enriched else ("mean", "std")
            names.extend(f"{tag}_{col}_{label}" for label in labels)
            numbers.extend(stats)
            presence.extend([valid] * len(stats))
        if enriched:
            if tag == "key":
                intervals = data[1:, 1]
                blocks = {
                    "count_log": np.log1p(len(data)),
                    "pause_fraction": float(np.mean(intervals >= .45)) if len(intervals) else 0.,
                    "burst_fraction": float(np.mean(intervals <= .15)) if len(intervals) else 0.,
                }
            else:
                acceleration, angle, jerk = clock_derivatives(row.recording) if valid else ([], [], [])
                blocks = {"count_log": np.log1p(len(data)),
                          "idle_fraction": float(np.mean(data[:, 2] >= .25)) if valid else 0.}
                for suffix, value in (("acceleration", acceleration), ("turn", angle), ("jerk", jerk)):
                    blocks[f"{suffix}_median_abs"] = robust_stats(np.abs(value))[0]
            names.extend(f"{tag}_{label}" for label in blocks)
            numbers.extend(blocks.values())
            presence.extend([valid] * len(blocks))
    return names, np.asarray(numbers), np.asarray(presence, dtype=bool)


def descriptors(groups, cache, modality, enriched, scale):
    ordered = [row for group in groups.values() for row in group]
    entries = {row.attempt_id: descriptor(row, cache, modality, enriched) for row in ordered}
    values = {attempt: (v, present) for attempt, (_, v, present) in entries.items()}
    result = scale_training(values, [row.attempt_id for row in groups["train"]]) if scale else values
    return result, entries


def scale_training(entries, train_ids):
    data = np.stack([entries[key][0] for key in train_ids])
    flags = np.stack([entries[key][1] for key in train_ids])
    offset, spread = np.zeros(data.shape[1]), np.ones(data.shape[1])
    for i in range(data.shape[1]):
        valid = data[flags[:, i], i]
        median, quantile_width, _ = robust_stats(valid)
        offset[i] = median
        spread[i] = max(quantile_width, 1e-4)
    return {attempt: (np.clip((v - offset) / spread, -5., 5.) * present, present)
            for attempt, (v, present) in entries.items()}


def characterize(rows, entries):
    """Genuine-only between-account share of total per-feature variation."""
    grouped = defaultdict(list)
    for row in rows:
        if row.genuine:
            grouped[row.account].append(entries[row.attempt_id])
    result = {}
    names = next(iter(entries.values()))[0]
    for i, name in enumerate(names):
        blocks = [np.asarray([entry[1][i] for entry in group if entry[2][i]]) for group in grouped.values()]
        blocks = [block for block in blocks if len(block) > 1]
        if len(blocks) < 2:
            continue
        flat = np.concatenate(blocks)
        total = float(np.var(flat)) if float(np.ptp(flat)) > 1e-12 else 0.
        within = float(sum(len(values) * np.var(values) for values in blocks) / len(flat))
        result[name] = {"quantiles": quantiles(flat), "within_variance": within,
                        "between_share": max(0., 1. - within / total) if total else 0.,
                        "owner_count": len(blocks)}
    return result
