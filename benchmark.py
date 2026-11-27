"""Re-score frozen KMT checkpoints with matched probes and reproducible enrollment draws."""
import argparse
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path
import random
import statistics
import sys
from time import perf_counter

import numpy as np
import torch
from torch.nn.functional import normalize, relu
from torch.nn.utils.rnn import pack_padded_sequence, pad_packed_sequence

from dataset_v2 import load_kmt_dataset_v2
from model_v2 import MaskedTemporalBranch, MultimodalBiometricEncoderV2


class PackedFrozenBranch(MaskedTemporalBranch):
    """Diagnostic only: use the original frozen normalization and weights."""

    def forward(self, x, lengths):
        if self.training or torch.any(lengths < 1):
            raise ValueError("frozen packed diagnostic requires nonempty eval inputs")
        mask = torch.arange(x.shape[1], device=x.device)[None, :] < lengths[:, None]
        frames = self.conv(x.masked_fill(~mask[..., None], 0).transpose(1, 2)).transpose(1, 2)
        packed = pack_padded_sequence(frames, lengths.cpu(), batch_first=True, enforce_sorted=False)
        outcome, _ = self.gru(packed)
        real, _ = pad_packed_sequence(outcome, batch_first=True)
        return relu(self.fc(real.sum(dim=1) / lengths[:, None]))


def scores(embeddings, accounts, shot, draw, probe_seed):
    output = []
    for account in sorted(accounts):
        genuine, impostors = embeddings[account]
        # Fix probes across K and enrollment repeats. The same enrollment order
        # prefixes a shared 7-trial pool so earlier shots are nested in later shots.
        order = random.Random(f"{probe_seed}:{account}").sample(range(len(genuine)), len(genuine))
        pool, probes = order[3:], order[:3]
        enrolled = random.Random(f"{draw}:{account}").sample(pool, len(pool))[:shot]
        ref = normalize(torch.stack([genuine[i] for i in enrolled]).mean(0), dim=0)
        for is_genuine, probes_for_class in ((True, [genuine[i] for i in probes]), (False, impostors)):
            values = torch.stack(tuple(probes_for_class)).double() @ ref.double()
            output.extend((account, is_genuine, float(value)) for value in values)
    return output


@torch.inference_mode()
def encode(model, samples):
    lookup = defaultdict(lambda: ([], []))
    for start in range(0, len(samples), 32):
        batch = samples[start:start + 32]
        result = model(torch.stack([s.key_matrix for s in batch]),
                       torch.stack([s.mouse_matrix for s in batch]),
                       torch.tensor([s.key_len for s in batch]),
                       torch.tensor([s.mouse_len for s in batch]))
        for sample, embedding in zip(batch, result):
            lookup[sample.user_idx][not sample.is_genuine].append(embedding)
    return lookup


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--checkpoint", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--app-repo", type=Path, default=Path(__file__).resolve().parent.parent /
                        "behavioral-biometric-authentication")
    parser.add_argument("--architecture", choices=("v2", "v2-packed-inference", "packed"), default="v2")
    parser.add_argument("--fusion", choices=("uniform", "quality"), default="uniform")
    parser.add_argument("--split-seed", type=int, default=42)
    parser.add_argument("--enrollment-seeds", type=int, nargs="+", default=(101, 102, 103, 104, 105))
    parser.add_argument("--far", type=float, nargs="+", default=(.01, .05))
    parser.add_argument("--bootstrap", type=int, default=300)
    parser.add_argument("--threads", type=int, default=2)
    args = parser.parse_args()
    sys.path.insert(0, str(args.app_repo.resolve()))
    from ml.browser_v1.encoder import BehavioralEncoder
    from ml.browser_v1.protocol import cluster_intervals, metrics, operating_threshold

    torch.set_num_threads(args.threads)
    samples, _ = load_kmt_dataset_v2(args.data)
    owners = sorted({s.user_idx for s in samples})
    if len(owners) != 88:
        parser.error("the historical protocol requires the complete 88-owner dataset")
    random.Random(args.split_seed).shuffle(owners)
    validation, test = set(owners[52:68]), set(owners[68:])
    model = (BehavioralEncoder(key_features=4, fusion=args.fusion) if args.architecture == "packed"
             else MultimodalBiometricEncoderV2())
    if args.architecture == "v2-packed-inference":
        model.key_branch = PackedFrozenBranch(4, 32, 64, 3)
        model.mouse_branch = PackedFrozenBranch(5, 32, 64, 5)
    model.load_state_dict(torch.load(args.checkpoint, map_location="cpu", weights_only=True), strict=True)
    model.eval()
    selected = [s for s in samples if s.user_idx in validation | test]
    started = perf_counter()
    embeddings = encode(model, selected)
    elapsed = perf_counter() - started
    if any(len(g) != 10 or len(n) != 10 for g, n in embeddings.values()):
        parser.error("expected ten genuine and ten targeted trials for every held-out owner")
    runs = []
    for draw in args.enrollment_seeds:
        for shot in (1, 3, 5, 7):
            dev = scores(embeddings, validation, shot, draw, args.split_seed)
            probes = scores(embeddings, test, shot, draw, args.split_seed)
            for desired_far in args.far:
                threshold = operating_threshold([score for _, label, score in dev if not label],
                                                desired_far)
                point = metrics(probes, threshold)
                intervals = cluster_intervals(probes, threshold, seed=draw, repetitions=args.bootstrap)
                runs.append({"draw": draw, "k": shot, "dev_target_far": desired_far,
                             "threshold": threshold, "validation": metrics(dev, threshold),
                             "test": point, "test_owner_cluster_ci95": intervals})
    report = {"protocol": "kmt-owner-disjoint-matched-probes-v1",
              "actual_typist_overlap": "unknown", "deployment_evidence": False,
              "architecture": args.architecture, "fusion": args.fusion,
              "model_bytes": args.checkpoint.stat().st_size,
              "weight_sha256": sha256(args.checkpoint.read_bytes()).hexdigest(),
              "split_seed": args.split_seed, "owner_order": owners,
              "pytorch": torch.__version__, "threads": args.threads, "device": "cpu",
              "batch_size": 32, "encode_seconds": elapsed,
              "aggregate": [
                  {"k": k, "dev_target_far": far, **{
                      name: statistics.mean(run["test"][name] for run in runs
                                            if run["k"] == k and run["dev_target_far"] == far)
                      for name in ("eer", "auc", "far", "frr", "genuine_step_up")}}
                  for k in (1, 3, 5, 7) for far in args.far
              ],
              "runs": runs}
    with args.output.open("x", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, allow_nan=False)
    print(json.dumps({"aggregate": report["aggregate"], "encode_seconds": elapsed}))


if __name__ == "__main__":
    main()
