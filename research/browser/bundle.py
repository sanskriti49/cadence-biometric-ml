"""Browser inference bundle. Same loader, feature transform and scorer in CLI and API."""
from hashlib import sha256
import io
import json
import math
from pathlib import Path
from typing import Literal

import torch
from pydantic import Field
from torch.nn.functional import normalize

from research.browser.encoder import BehavioralEncoder
from ml.cadence.model import reference, similarity  # noqa: F401  (re-exported)
from research.browser.events import (
    EVENT_SCHEMA, FEATURE_SCHEMA, KEY_COLUMNS, MOUSE_COLUMNS, Recording, StrictModel, batch_features, mask_streams,
)

BUNDLE_SCHEMA = "browser-risk-bundle-v1"


class Architecture(StrictModel):
    name: Literal["packed-cnn-bigru-v1"] = "packed-cnn-bigru-v1"
    width: int = Field(default=32, ge=4, le=128)
    embedding_dim: int = Field(default=128, ge=8, le=256)
    dropout: float = Field(default=.2, ge=0, lt=1)
    fusion: Literal["uniform", "quality"] = "uniform"

    def create(self):
        return BehavioralEncoder(len(KEY_COLUMNS), len(MOUSE_COLUMNS), self.width,
                                 self.embedding_dim, self.dropout, self.fusion)


class Calibration(StrictModel):
    split: Literal["validation"] = "validation"
    k: int = Field(ge=1, le=12)
    target_far: float = Field(ge=0, lt=1, allow_inf_nan=False)
    threshold: float = Field(ge=-1, le=math.nextafter(1, math.inf), allow_inf_nan=False)
    impostor_count: int = Field(ge=1)


class Manifest(StrictModel):
    bundle_schema: Literal["browser-risk-bundle-v1"] = BUNDLE_SCHEMA
    event_schema: Literal["browser-timing-v1"] = EVENT_SCHEMA
    feature_schema: Literal["browser-timing-features-v1"] = FEATURE_SCHEMA
    keyboard_columns: list[str]
    pointer_columns: list[str]
    metric: Literal["unit-cosine-float64"] = "unit-cosine-float64"
    centroid: Literal["mean-unit-l2"] = "mean-unit-l2"
    architecture: Architecture
    calibration: Calibration
    weights_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    dataset_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    evidence: Literal["synthetic-smoke", "browser-research"]
    training: dict
    evaluation: dict


def canonical(payload):
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


@torch.inference_mode()
def encode(model, recordings: list[Recording], *, require_both=False, modality=None):
    inputs = batch_features(recordings)
    if modality is not None:
        if modality not in {"keyboard", "pointer"}:
            raise ValueError("unknown input modality")
        lengths = inputs[2]
        inputs = mask_streams(inputs, keyboard_only=torch.full_like(lengths, modality == "keyboard", dtype=torch.bool),
                              pointer_only=torch.full_like(lengths, modality == "pointer", dtype=torch.bool))
    key, pointer = inputs[2] > 0, inputs[3] > 0
    qualified = key & pointer if require_both else key | pointer
    if not qualified.any():
        return [None] * len(recordings)
    embedded = model(*inputs)
    usable = qualified & embedded.isfinite().all(dim=1) & (embedded.norm(dim=1) > 1e-8)
    return [normalize(row.double(), dim=0) if ok else None for row, ok in zip(embedded, usable)]


class BrowserBundle:
    def __init__(self, path):
        path = Path(path)
        manifest_path = path / "manifest.json"
        weights_path = path / "weights.pt"
        if manifest_path.stat().st_size > 512_000 or weights_path.stat().st_size > 12_000_000:
            raise ValueError("bundle files exceed their size limits")
        self.manifest = Manifest.model_validate_json(manifest_path.read_bytes())
        if (self.manifest.keyboard_columns != list(KEY_COLUMNS)
                or self.manifest.pointer_columns != list(MOUSE_COLUMNS)):
            raise ValueError("bundle feature columns do not match browser v1")
        weights = weights_path.read_bytes()
        if sha256(weights).hexdigest() != self.manifest.weights_sha256:
            raise ValueError("weights digest mismatch")
        state = torch.load(io.BytesIO(weights), map_location="cpu", weights_only=True)
        if not isinstance(state, dict) or not all(
            isinstance(t, torch.Tensor) and bool(t.isfinite().all()) for t in state.values()
        ):
            raise ValueError("invalid bundle weights")
        self.model = self.manifest.architecture.create()
        self.model.load_state_dict(state, strict=True)
        self.model.eval()
        self.id = sha256(canonical(self.manifest.model_dump())).hexdigest()

    def encode(self, recordings):
        return encode(self.model, recordings)

    def enroll(self, recordings):
        if len(recordings) < self.manifest.calibration.k:
            raise ValueError("insufficient enrollment samples")
        embeddings = self.encode(recordings)
        if any(item is None for item in embeddings):
            raise ValueError("insufficient evidence in an enrollment sample")
        return reference(embeddings)

    def score(self, recording, centroid):
        if (centroid.shape != (self.manifest.architecture.embedding_dim,)
                or not centroid.isfinite().all()
                or not torch.isclose(centroid.double().norm(), torch.tensor(1., dtype=torch.float64))):
            raise ValueError("incompatible enrollment centroid")
        embedding, = self.encode([recording])
        return None if embedding is None else similarity(embedding, centroid)


class ShadowBrowserBundle(BrowserBundle):
    """Serving policy for the currently supported keyboard-plus-pointer condition."""

    def __init__(self, path):
        super().__init__(path)
        self.id = sha256(canonical({"bundle": self.id, "policy": "shadow-both-streams-v1"})).hexdigest()

    def encode(self, recordings):
        return encode(self.model, recordings, require_both=True)


def export_bundle(path, model, architecture, calibration, dataset_sha256, evidence, training, evaluation):
    path = Path(path)
    path.mkdir(parents=True, exist_ok=False)
    weights_path = path / "weights.pt"
    torch.save(model.state_dict(), weights_path)
    manifest = Manifest(architecture=architecture, calibration=calibration,
                        keyboard_columns=list(KEY_COLUMNS), pointer_columns=list(MOUSE_COLUMNS),
                        weights_sha256=sha256(weights_path.read_bytes()).hexdigest(),
                        dataset_sha256=dataset_sha256, evidence=evidence,
                        training=training, evaluation=evaluation)
    # Publish manifest last. Concurrent readers can only load a complete bundle.
    temporary = path / ".manifest.tmp"
    temporary.write_bytes(canonical(manifest.model_dump()) + b"\n")
    temporary.rename(path / "manifest.json")
    return BrowserBundle(path)
