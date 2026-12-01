"""Locked-test KMT Phase 3 comparisons with shared native temporal observations."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import random

import numpy as np

from research.kmt.keyboard_transfer_lab import paired_key_timing


def pointer_matrix(events):
    """Native-coordinate steps. Columns are dx/100, dy/100, seconds, px/ms, press."""
    points = []
    for event in events:
        if not isinstance(event, dict) or "Epoch" not in event or "Coordinates" not in event:
            continue
        values = [float(event["Epoch"]), *map(float, event["Coordinates"][:2])]
        if len(values) == 3 and np.isfinite(values).all():
            points.append((*values, float(str(event.get("Event", "")).lower() in {"pressed", "mousedown"})))
    if len(points) < 2:
        return np.zeros((0, 5), dtype=np.float32)
    array = np.asarray(points)
    dt = np.diff(array[:, 0])
    valid = dt > 0
    dp = np.diff(array[:, 1:3], axis=0)[valid]
    dt = dt[valid]
    speed = np.minimum(np.linalg.norm(dp, axis=1) / np.maximum(.001, dt) / 1000, 10)
    moving = np.linalg.norm(dp, axis=1) > 0
    first = np.column_stack((np.clip(dp / 100, -5, 5), np.minimum(dt, 2), speed, array[1:, 3][valid]))[:256]
    if moving[:256].sum() < 12:
        first = first[:0]
    return first.astype(np.float32)


def main():
    import torch

    from research.browser.events import Recording
    from research.browser.hybrid import partition_owners
    from research.browser.hybrid_lab import add_options, run
    from research.browser.metric_lab import Trial
    from research.browser.representations import FeatureCache

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--closure", action="store_true", help="run the fixed missing-modality and PCA diagnostics")
    add_options(parser)
    args = parser.parse_args()
    files = sorted(args.data.glob("raw_kmt_user_*.json"))
    if len(files) != 88 or args.output.exists():
        parser.error("expected all 88 file names and a fresh output")
    order = list(range(len(files)))
    random.Random(42).shuffle(order)
    train = set(order[:52])
    validation = set(order[52:68])
    heldout = set(order[68:])
    trials = {"train": [], "validation": []}
    native = {}
    fingerprint = sha256()
    for index, file in enumerate(files):
        if index in heldout:
            continue  # Do not open test files, even to compute the data fingerprint.
        payload = file.read_bytes()
        fingerprint.update(file.name.encode())
        fingerprint.update(sha256(payload).digest())
        data = json.loads(payload)
        group = trials["train" if index in train else "validation"]
        assert index in train or index in validation
        for genuine, key in ((True, "true_data"), (False, "false_data")):
            if len(data[key]) != 10:
                raise ValueError("expected ten examples per class per development owner")
            for trial_index, record in enumerate(data[key].values()):
                attempt = f"{index:02d}-{int(genuine)}-{trial_index:02d}"
                session = Recording.model_validate({
                    "schema_version": "browser-timing-v1",
                    "keyboard": paired_key_timing(record["key_events"]), "pointer": [],
                })
                phase = "enrollment" if genuine and trial_index < 7 else "probe"
                group.append(Trial(attempt, f"{index:02d}", genuine, phase, session))
                native[attempt] = torch.from_numpy(pointer_matrix(record["mouse_events"]))
    base, fusion = partition_owners(trials["train"], 40 / 52, 501)
    left, right = partition_owners(trials["validation"], .5, 502)
    groups = {"fit": base, "fusion": fusion, "validation_a": left, "validation_b": right}
    cache = FeatureCache(trials["train"] + trials["validation"])
    for key, matrix in native.items():
        cache.tensors[key] = (cache.tensors[key][0], matrix)
    if args.closure:
        from research.browser.closure_lab import run
    run(groups, cache, args, "kmt-owner-disjoint-development-only",
        {"development_data_sha256": fingerprint.hexdigest(), "original_split_seed": 42,
         "fit_split_seed": 501, "validation_fold_seed": 502, "actual_impostor_typist": "unknown",
         "test_file_count_unopened": len(heldout)})


if __name__ == "__main__":
    main()
