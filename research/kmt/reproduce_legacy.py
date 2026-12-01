"""Evaluate the original three frozen experiments without writing model artifacts."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import random

import numpy as np
import torch

from research.kmt.dataset import load_kmt_dataset
from research.kmt.dataset_v2 import load_kmt_dataset_v2
from research.kmt.model import MultimodalBiometricEncoder
from research.kmt.model_v2 import MultimodalBiometricEncoderV2
from research.kmt.train import compute_eer, evaluate_few_shot
from research.kmt.train_exp03 import evaluate_few_shot_v2


def evaluate(samples, model, weight, evaluate_trials):
    owners = sorted({row.user_idx for row in samples})
    if len(owners) != 88:
        raise ValueError("historical comparison requires all 88 account files")
    random.Random(42).shuffle(owners)
    validation, test = set(owners[52:68]), set(owners[68:])
    model.load_state_dict(torch.load(weight, map_location="cpu", weights_only=True), strict=True)
    vlabel, vscore = evaluate_trials(model, [s for s in samples if s.user_idx in validation], K=5)
    tlabel, tscore = evaluate_trials(model, [s for s in samples if s.user_idx in test], K=5)
    _, threshold, _ = compute_eer(vlabel, vscore)
    eer, _, auc = compute_eer(tlabel, tscore)
    return {"file": weight.name, "sha256": sha256(weight.read_bytes()).hexdigest(),
            "threshold": threshold, "eer": eer, "auc": auc,
            "far": float(np.mean(tscore[tlabel == 0] >= threshold)),
            "frr": float(np.mean(tscore[tlabel == 1] < threshold))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--weights", type=Path, default=Path("models/kmt"))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    torch.set_num_threads(2)
    samples, _ = load_kmt_dataset(args.data)
    results = {}
    for name, file in (("exp01", "kmt_multimodal_siamese.pth"), ("exp02", "kmt_multimodal_siamese_exp02.pth")):
        results[name] = evaluate(samples, MultimodalBiometricEncoder(128), args.weights / file, evaluate_few_shot)
    samples, _ = load_kmt_dataset_v2(args.data)
    results["exp03"] = evaluate(samples, MultimodalBiometricEncoderV2(), args.weights /
                                "kmt_multimodal_siamese_exp03_best.pth", evaluate_few_shot_v2)
    report = {"protocol": "historical-first-k-5-owner-split-seed-42", "device": "cpu", "threads": 2,
              "actual_typist_overlap": "unknown", "torch": torch.__version__, "results": results}
    with args.output.open("x", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, allow_nan=False)
    print(json.dumps(report))


if __name__ == "__main__":
    main()
