"""Frozen representation geometry and a fixed synthetic margin sensitivity study."""
import argparse
import json
from pathlib import Path

import numpy as np
import torch

from research.browser.bundle import BrowserBundle
from research.browser.lab import fitted_parameter_digest
from research.browser.metric_lab import Trial, episodes, fit, geometry, make_encoder, pools, vectors
from research.browser.representations import FeatureCache, quantiles
from research.browser.study import load_rows, partition, write_new


def pairs(rows, cache, encoded, modality):
    batches = list(episodes(pools(rows, cache, modality), seed=692, count=6))
    good, bad = [], []
    for batch in batches:
        for index in range(0, len(batch), 5):
            anchor, positive, *negative = [encoded[r.attempt_id] for r in batch[index:index + 5]]
            good.append(float((anchor - positive).norm()))
            bad.extend(float((anchor - v).norm()) for v in negative)
    return {"positive_euclidean": quantiles(good), "targeted_negative_euclidean": quantiles(bad),
            "positive_n": len(good), "negative_n": len(bad)}


def describe(model, rows, cache, modality):
    values = vectors(model, rows, cache, modality)
    z = torch.stack([v for v in values.values() if v is not None])
    covariance = (z - z.mean(dim=0)).T @ (z - z.mean(dim=0)) / len(z)
    square = covariance.square().sum()
    output = geometry(rows, values, include_points=False)
    output["all_eligible_covariance_trace"] = float(covariance.trace())
    output["covariance_off_diagonal_fraction"] = float(
        (square - covariance.diag().square().sum()) / square.clamp_min(1e-30))
    output["embedding_norm_quantiles"] = quantiles(z.norm(dim=1).numpy())
    output["triplets"] = pairs(rows, cache, values, modality)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("recordings", "plan", "bundle", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("use a fresh output")
    raw, digest = load_rows(args.recordings)
    if raw[0].evidence != "synthetic-smoke":
        raise ValueError("geometry margin diagnostic requires the synthetic fixture")
    original = partition(raw, json.loads(args.plan.read_bytes())["participants"])
    groups = {side: [Trial(r.attempt_id, r.account, r.account == r.typist, r.phase, r.recording) for r in rows]
              for side, rows in original.items() if side in ("train", "validation")}
    cache = FeatureCache(groups["train"] + groups["validation"])
    torch.set_num_threads(2)
    torch.use_deterministic_algorithms(True)
    frozen = BrowserBundle(args.bundle)
    output = {"evidence": "synthetic-development-only", "data_sha256": digest, "steps": 24,
              "original_bundle": frozen.id, "frozen": {}, "margins": []}
    for modality in ("both", "keyboard", "pointer"):
        output["frozen"][modality] = describe(frozen.model, groups["validation"], cache, modality)
    for seed in (42, 43):
        for margin in (.15, .3, .6):
            torch.manual_seed(seed)
            model = make_encoder("bigru")
            history = fit(model, groups, cache, "both", seed, 24, "triplet", "random",
                          margin_override=margin)
            output["margins"].append({"seed": seed, "margin": margin, "weights_sha256": fitted_parameter_digest(model),
                                      "history": history, "validation": describe(model, groups["validation"], cache, "both")})
    write_new(args.output, output)


if __name__ == "__main__":
    main()
