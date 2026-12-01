"""Wire format and shared browser-v1 feature transform. Timestamps use milliseconds."""

import torch

from ml.cadence.events import (  # noqa: F401  (re-exported for research code)
    EVENT_SCHEMA, MAX_DURATION, KeyTiming, Pointer, Recording, StrictModel,
)


FEATURE_SCHEMA = "browser-timing-features-v1"
KEY_COLUMNS = ("dwell_s", "press_interval_s", "release_interval_s")
MOUSE_COLUMNS = ("dx_fraction", "dy_fraction", "elapsed_s", "speed", "press")
KEY_MAX, MOUSE_MAX = 96, 256
KEY_MIN, MOUSE_MIN = 8, 12


def features(recording: Recording):
    keys, points = [], []
    previous = None
    for event in recording.keyboard[:KEY_MAX]:
        stop = event.end_ms
        start = event.start_ms
        keys.append((
            min((stop - start) / 1000, 1.5),
            min((start - previous.start_ms) / 1000, 2) if previous else 0,
            max(-1.5, min((start - previous.end_ms) / 1000, 2)) if previous else 0,
        ))
        previous = event
    for prev, event in zip(recording.pointer, recording.pointer[1:MOUSE_MAX + 1]):
        dt = (event.at_ms - prev.at_ms) / 1000
        dx, dy = event.x - prev.x, event.y - prev.y
        points.append((dx, dy, min(dt, 2), min((dx * dx + dy * dy) ** 0.5 / max(dt, .001), 10),
                       float(event.kind == "press")))
    key_count = len(keys) if len(keys) >= KEY_MIN else 0
    pointer_movement = sum(row[0] != 0 or row[1] != 0 for row in points)
    mouse_count = len(points) if pointer_movement >= MOUSE_MIN else 0
    return (
        torch.tensor(keys[:key_count], dtype=torch.float32).reshape(-1, len(KEY_COLUMNS)),
        torch.tensor(points[:mouse_count], dtype=torch.float32).reshape(-1, len(MOUSE_COLUMNS)),
    )


def batch_features(recordings):
    inputs = [features(recording) for recording in recordings]
    keys, points = zip(*inputs)
    return (
        torch.nn.utils.rnn.pad_sequence(keys, batch_first=True),
        torch.nn.utils.rnn.pad_sequence(points, batch_first=True),
        torch.tensor([len(seq) for seq in keys]),
        torch.tensor([len(seq) for seq in points]),
    )


def mask_streams(batch, *, keyboard_only, pointer_only):
    """Apply the same per-example masks during training and scoring."""
    keys, points, key_lengths, pointer_lengths = batch
    return keys, points, key_lengths.masked_fill(pointer_only, 0), pointer_lengths.masked_fill(keyboard_only, 0)
