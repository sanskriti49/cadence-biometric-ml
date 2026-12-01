"""Keyboard-only phase-2 encoder exchange. Artifacts are for offline experiments."""
from hashlib import sha256
import io
import json
from pathlib import Path

import torch

from research.browser.events import KEY_COLUMNS
from research.browser.study import write_new

FORMAT = "keyboard-transfer-timing-v1"


def export_keyboard(path, encoder, provenance):
    path = Path(path)
    path.mkdir(parents=True, exist_ok=False)
    weights = path / "keyboard.pt"
    torch.save(encoder.keyboard.state_dict(), weights)
    write_new(path / "transfer.json", {"format": FORMAT, "architecture": "packed-bigru-width12",
                                      "features": list(KEY_COLUMNS), "weights_sha256": sha256(
                                          weights.read_bytes()).hexdigest(), **provenance})


def import_keyboard(path, encoder, mode):
    path = Path(path)
    metadata = json.loads((path / "transfer.json").read_text(encoding="utf-8"))
    if (metadata.get("format"), metadata.get("architecture"), metadata.get("features")) != (
        FORMAT, "packed-bigru-width12", list(KEY_COLUMNS)
    ):
        raise ValueError("keyboard transfer metadata is incompatible")
    weight_path = path / "keyboard.pt"
    if weight_path.stat().st_size > 1_000_000:
        raise ValueError("keyboard artifact exceeds its size limit")
    weights = weight_path.read_bytes()
    if sha256(weights).hexdigest() != metadata["weights_sha256"]:
        raise ValueError("keyboard weight digest mismatch")
    state = torch.load(io.BytesIO(weights), map_location="cpu", weights_only=True)
    if not isinstance(state, dict) or not all(isinstance(value, torch.Tensor) and
                                              value.isfinite().all() for value in state.values()):
        raise ValueError("invalid transfer parameters")
    encoder.keyboard.load_state_dict(state, strict=True)
    if mode == "frozen":
        encoder.keyboard.requires_grad_(False)
    if mode == "partial":
        encoder.keyboard.conv.requires_grad_(False)
        encoder.keyboard.norm.requires_grad_(False)
    return metadata
