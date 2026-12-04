"""Train the locked Cadence encoder matrix on the development participants."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import random
import subprocess
from time import perf_counter

import numpy as np
import sklearn
import torch

from ml.cadence.model import EMBEDDING, MAX_FRAMES, WIDTH, ModalityEncoder
from ml.cadence.policy import WINDOW_SECONDS
from research.kmt.human_pretrain import triplet_batch
from .data import Verification, audit_disjoint, describe_split, file_partitions, load_protocol, read_split
from .encoders import build
from .metrics import verify


ROOT = Path(__file__).resolve().parents[2]


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def write_json(path, value):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    temporary.replace(path)


def save_tensor(path, value):
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("wb") as handle:
        torch.save(value, handle)
    temporary.replace(path)


def load_tensor(path):
    return torch.load(path, map_location="cpu", weights_only=True)


def source_hashes():
    return {name: digest(ROOT / name) for name in (
        "ml/cadence/encoder.py", "ml/cadence/model.py", "ml/cadence/events.py", "ml/cadence/scoring.py",
        "ml/cadence/policy.py", "research/evaluate_live_pipeline.py", "research/kmt/human_pretrain.py",
        "research/kmt/keyboard_transfer_lab.py", "research/encoder_ablation/protocol.json",
        "research/encoder_ablation/data.py", "research/encoder_ablation/metrics.py",
        "research/encoder_ablation/encoders.py", "research/encoder_ablation/train.py")}


def environment():
    cpu = platform.processor()
    if os.name == "nt":
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
            cpu = winreg.QueryValueEx(key, "ProcessorNameString")[0]
    return {"python": platform.python_version(), "torch": str(torch.__version__), "numpy": np.__version__,
            "sklearn": sklearn.__version__, "cpu": cpu, "logical_processors": os.cpu_count(),
            "platform": platform.platform(), "cuda_available": torch.cuda.is_available(), "device": "cpu"}


def validate_protocol(protocol):
    fixed = ("window_seconds", "max_frames", "embedding_dim", "width",
             "participants_per_batch", "distinct_trials_per_participant", "triplet_margin")
    actual = (WINDOW_SECONDS, MAX_FRAMES, EMBEDDING, WIDTH, 10, 3, .25)
    if tuple(protocol[key] for key in fixed) != actual:
        raise ValueError("Protocol must match the reused Cadence preprocessing and triplet sampler")


def smoke_contract(model, architecture, modality, protocol):
    probe = torch.Generator().manual_seed(50)
    dummy = torch.randn(2, 96, model.center.numel(), generator=probe)
    lengths = torch.tensor([17, 96])
    model.eval()
    with torch.inference_mode():
        output = model(dummy, lengths)
        if architecture == "cnn_bigru":
            state = torch.random.get_rng_state()
            production = ModalityEncoder(modality).eval()
            torch.random.set_rng_state(state)
            production.load_state_dict(model.state_dict())
            torch.testing.assert_close(output, production(dummy, lengths), rtol=0, atol=0)
        torch.testing.assert_close(model(dummy[:1, :17], lengths[:1])[0], output[0], rtol=1e-5, atol=1e-6)
        torch.testing.assert_close(output.norm(dim=1), torch.ones(2))
        if tuple(output.shape) != (2, protocol["embedding_dim"]) or not output.isfinite().all():
            raise ValueError("Embedding contract failed")


def arm_path(run, modality, architecture, seed):
    return run / modality / architecture / str(seed)


def fit(run, modality, architecture, seed, groups, tune, protocol):
    directory = arm_path(run, modality, architecture, seed)
    directory.mkdir(parents=True, exist_ok=True)
    report_path = directory / "training.json"
    weights_path = directory / "weights.pt"
    resume_path = directory / "resume.pt"
    if report_path.exists():
        if digest(weights_path) != json.loads(report_path.read_text())["weights_sha256"]:
            raise ValueError(f"Selected weights changed at {directory}")
        return
    torch.manual_seed(seed)
    rng = random.Random(seed)
    model = build(architecture, modality, protocol)
    smoke_contract(model, architecture, modality, protocol)
    sequences = [sample for trials in groups.values() for windows in trials for sample in windows]
    model.fit_normalization(sequences)
    optimizer = torch.optim.AdamW(model.parameters(), lr=protocol["learning_rate"], weight_decay=protocol["weight_decay"])
    history, best = [], None
    if resume_path.exists():
        saved = load_tensor(resume_path)
        model.load_state_dict(saved["model"])
        optimizer.load_state_dict(saved["optimizer"])
        rng.setstate(saved["sampler_rng"])
        torch.random.set_rng_state(saved["torch_rng"])
        history, best = saved["history"], saved["best"]
    for epoch in range(len(history) + 1, protocol["epochs"] + 1):
        started = perf_counter()
        model.train()
        losses = []
        for _ in range(protocol["steps_per_epoch"]):
            optimizer.zero_grad(set_to_none=True)
            loss, active, semi_hard, recovered = triplet_batch(model, groups, rng)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), protocol["gradient_clip"], error_if_nonfinite=True)
            optimizer.step()
            losses.append([float(loss.detach()), active, semi_hard, recovered])
        update_seconds = perf_counter() - started
        scores = tune.similarities(model.eval())
        metrics = verify(tune.labels, scores)
        loss, active, semi_hard, recovered = np.mean(losses, axis=0).tolist()
        record = {"epoch": epoch, "train_loss": loss, "active_fraction": active, "semi_hard_fraction": semi_hard,
                  "recovered_fraction": recovered, "tune_auc": metrics["auc"], "tune_eer": metrics["eer"],
                  "update_seconds": update_seconds, "fit_and_validation_seconds": perf_counter() - started}
        history.append(record)
        if best is None or record["tune_auc"] > best["tune_auc"]:
            best = {**record, "weights": {name: value.clone() for name, value in model.state_dict().items()}}
        save_tensor(resume_path, {"model": model.state_dict(), "optimizer": optimizer.state_dict(),
                                  "torch_rng": torch.random.get_rng_state(), "sampler_rng": rng.getstate(),
                                  "history": history, "best": best})
        print(f"{modality:8} {architecture:9} seed {seed}: {epoch:2}/{protocol['epochs']} "
              f"loss {loss:.4f} tune AUC {metrics['auc']:.4f} ({record['fit_and_validation_seconds']:.2f}s)", flush=True)
    save_tensor(weights_path, best["weights"])
    write_json(report_path, {"modality": modality, "architecture": architecture, "seed": seed,
                            "parameters": sum(p.numel() for p in model.parameters() if p.requires_grad),
                            "weights_bytes": weights_path.stat().st_size, "weights_sha256": digest(weights_path),
                            "normalization_windows": len(sequences), "selected_epoch": best["epoch"],
                            "selected_tune_auc": best["tune_auc"], "selected_tune_eer": best["tune_eer"],
                            "update_seconds": sum(row["update_seconds"] for row in history),
                            "fit_and_validation_seconds": sum(row["fit_and_validation_seconds"] for row in history),
                            "history": history})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--smoke", action="store_true", help="One seed, one epoch, two steps; development data only")
    args = parser.parse_args()
    protocol = load_protocol()
    validate_protocol(protocol)
    if args.smoke:
        protocol.update(seeds=protocol["seeds"][:1], epochs=1, steps_per_epoch=2)
    torch.set_num_threads(protocol["training_threads"])
    torch.set_num_interop_threads(1)
    torch.use_deterministic_algorithms(True)
    args.run.mkdir(parents=True, exist_ok=True)
    partitions = file_partitions(args.data, protocol)
    started = perf_counter()
    splits = {name: read_split(partitions[name], protocol) for name in ("train", "tune")}
    audit_disjoint(*splits.values())
    config_path = args.run / "run.json"
    config = {"protocol": protocol, "smoke": args.smoke, "environment": environment(),
              "git_revision": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
              "source_sha256": source_hashes(), "split_files": {name: [p.name for p in files] for name, files in partitions.items()},
              "development_file_sha256": {name: dict(split.files) for name, split in splits.items()}}
    if config_path.exists() and config != json.loads(config_path.read_text()):
        raise ValueError("Run protocol, source, environment or development data changed. Use a new run directory.")
    write_json(config_path, config)
    write_json(args.run / "development.json", {name: describe_split(split, protocol) for name, split in splits.items()})
    print(f"Prepared training and tuning data in {perf_counter() - started:.1f}s", flush=True)
    batches = {modality: splits["train"].training_groups(modality) for modality in protocol["modalities"]}
    tune = {modality: Verification(splits["tune"], modality, protocol) for modality in protocol["modalities"]}
    for seed in protocol["seeds"]:
        for architecture in protocol["architectures"]:
            for modality in protocol["modalities"]:
                fit(args.run, modality, architecture, seed, batches[modality], tune[modality], protocol)


if __name__ == "__main__":
    main()
