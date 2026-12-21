"""Frozen per-modality sequence encoders pretrained on public human KMT recordings.

Feature extraction here is shared by KMT training (research/kmt) and live scoring.
"""
from dataclasses import dataclass
from hashlib import sha256
import io
import json
import math
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import torch
from torch import nn
from torch.nn import functional as F

from ml.cadence.encoder import TemporalEncoder


SCHEMA = "cadence-human-late-fusion-v1"
REVISED_SCHEMA = "cadence-human-late-fusion-v2"
MODALITIES = ("keyboard", "pointer")
COLUMNS = {
    "keyboard": ("log_dwell_s", "log_press_interval_s", "signed_log_flight_s"),
    "pointer": ("direction_x", "direction_y", "log_interval_s", "log_relative_step",
                "log_relative_speed_per_s", "relative_log_speed_acceleration", "turn_cos", "turn_sin"),
}
MAX_FRAMES = 96
WIDTH = 24
EMBEDDING = 32
POINTER_VARIANTS = ("relative", "relative-statistics", "rotation-invariant")


def feature_columns(schema, pointer_variant="relative"):
    if schema == SCHEMA:
        return COLUMNS
    pointer = (*COLUMNS["pointer"][:5], "log_speed_midpoint_derivative", "turn_cos", "turn_sin", "adjacent")
    if pointer_variant == "rotation-invariant":
        pointer = pointer[2:]
    return {"keyboard": (*COLUMNS["keyboard"], "adjacent"), "pointer": pointer}


@dataclass
class Evidence:
    values: torch.Tensor
    duration: float
    density: float
    frames_before_cap: int = 0

    def reliability(self, modality):
        # Soft saturation and a temporal-spread term keep bursts from dominating fusion.
        target = 28 if modality == "keyboard" else 50
        return .55 + .45 * (min(1., len(self.values) / target) * min(1., self.duration / 2)
                             * min(1., self.density / .65)) ** (1 / 3)


def keyboard_evidence(pairs, *, revised=False):
    keys = np.asarray(pairs, dtype=np.float64).reshape(-1, 2)  # milliseconds
    if not np.isfinite(keys).all() or np.any(np.diff(keys[:, 0]) <= 0):
        raise ValueError("keyboard starts must be finite and strictly increasing")
    dwell = np.diff(keys, axis=1).ravel()
    indexes = np.flatnonzero((dwell >= 15) & (dwell <= 500))[:MAX_FRAMES]
    keys = keys[indexes]
    gaps = np.diff(keys[:, 0])
    contiguous = (gaps >= 20) & (gaps <= 1000)
    if revised:
        contiguous &= np.diff(indexes) == 1
    if len(keys) < 8 or contiguous.sum() < 6:
        return None
    flight = keys[1:, 0] - keys[:-1, 1]
    values = np.column_stack((
        np.log((keys[:, 1] - keys[:, 0]) / 1000),
        np.r_[0, np.where(contiguous, np.log(np.clip(gaps, 20, 1000) / 1000), 0)],
        np.r_[0, np.where(contiguous, np.sign(flight) * np.log1p(np.abs(flight) / 50), 0)],
    ))
    if revised:
        values = np.column_stack((values, np.r_[False, contiguous]))
    duration = (keys[-1, 0] - keys[0, 0]) / 1000
    return Evidence(torch.from_numpy(values.astype(np.float32)), duration,
                    min(1., float(gaps[contiguous].sum() / (duration * 1000))))


def pointer_evidence(points, *, revised=False, variant="relative"):
    # KMT native coordinates and browser region fractions can differ by a translation
    # and isotropic scale. Use the same relative geometry with real event times.
    chosen = []
    for at, x, y, press in points:
        if chosen:
            gap = at - chosen[-1][0]
            if gap <= 0 or ((revised or not press) and gap < 24):
                continue
        chosen.append((at, x, y))
    steps = np.diff(np.asarray(chosen, dtype=np.float64).reshape(-1, 3), axis=0)
    displacement = steps[:, 1:]
    distance = np.linalg.norm(displacement, axis=1)
    timed = (steps[:, 0] >= 12) & (steps[:, 0] <= 250)
    moving = timed & (distance > 1e-9)
    if moving.sum() < 12:
        return None
    scale = np.median(distance[moving])
    indexes = np.flatnonzero(moving & (distance >= scale * .02))
    if len(indexes) < 12:
        return None
    frames_before_cap = len(indexes)
    if revised:
        # Derive transitions on the original trajectory, then retain frames across
        # the window. Subsampling frames cannot create artificial transitions.
        selected = np.linspace(0, len(indexes) - 1, min(MAX_FRAMES, len(indexes)), dtype=int)
    else:
        indexes = indexes[:MAX_FRAMES]
    dt = steps[indexes, 0] / 1000
    step = distance[indexes]
    unit = displacement[indexes] / step[:, None]
    speed = np.log(step / scale / dt)
    adjacent = np.diff(indexes) == 1
    factor = 2 if revised else .2
    # This is a derivative of log speed, in inverse seconds.
    limit = 80 if revised else 8
    accel = np.where(adjacent, np.clip(np.diff(speed) * factor / (dt[:-1] + dt[1:]), -limit, limit), 0)
    cos = np.where(adjacent, (unit[:-1] * unit[1:]).sum(axis=1), 0)
    sin = np.where(adjacent, unit[:-1, 0] * unit[1:, 1] - unit[:-1, 1] * unit[1:, 0], 0)
    values = np.column_stack((unit, np.log(dt), np.log(step / scale).clip(-8, 8),
                              speed.clip(-8, 8), np.r_[0, accel], np.r_[0, cos], np.r_[0, sin]))
    duration = (chosen[indexes[-1] + 1][0] - chosen[indexes[0]][0]) / 1000
    if revised:
        values = np.column_stack((values, np.r_[False, adjacent]))[selected]
        if variant == "rotation-invariant":
            values = values[:, 2:]
    return Evidence(torch.from_numpy(values.astype(np.float32)), duration, min(1., float(dt.sum() / duration)),
                    frames_before_cap)


def extract(recording, *, schema=SCHEMA, pointer_variant="relative"):
    return {
        "keyboard": keyboard_evidence([(key.start_ms, key.end_ms) for key in recording.keyboard],
                                      revised=schema == REVISED_SCHEMA),
        "pointer": pointer_evidence([(p.at_ms, p.x, p.y, p.kind == "press") for p in recording.pointer],
                                    revised=schema == REVISED_SCHEMA, variant=pointer_variant),
    }


class ModalityEncoder(nn.Module):
    def __init__(self, modality, *, schema=SCHEMA, pointer_variant="relative"):
        super().__init__()
        names = feature_columns(schema, pointer_variant)[modality]
        columns = len(names)
        conditional = ("log_press_interval_s", "signed_log_flight_s", "log_speed_midpoint_derivative", "turn_cos", "turn_sin")
        self.conditional_columns = tuple(i for i, name in enumerate(names) if name in conditional) if schema == REVISED_SCHEMA else ()
        self.register_buffer("center", torch.zeros(columns))
        self.register_buffer("scale", torch.ones(columns))
        self.temporal = TemporalEncoder(columns, WIDTH, 3 if modality == "keyboard" else 5, .12,
                                        statistics_pooling=modality == "pointer" and pointer_variant == "relative-statistics")
        self.head = nn.Sequential(nn.Linear(WIDTH, EMBEDDING), nn.LayerNorm(EMBEDDING))

    @torch.no_grad()
    def fit_normalization(self, sequences):
        rows = torch.cat(sequences)
        bounds = torch.quantile(rows, torch.tensor([.25, .50, .75]), dim=0)
        if self.conditional_columns:
            valid = rows[rows[:, -1].bool()]
            if not len(valid):
                raise ValueError("no valid transitions for normalization")
            bounds[:, self.conditional_columns] = torch.quantile(
                valid[:, self.conditional_columns], torch.tensor([.25, .50, .75]), dim=0)
            bounds[:, -1] = torch.tensor([-.6745, 0., .6745])  # Binary flag remains 0 or 1.
        self.center.copy_(bounds[1])
        self.scale.copy_(((bounds[2] - bounds[0]) / 1.349).clamp_min(.10))

    def forward(self, values, lengths):
        valid = values[..., -1:].bool() if self.conditional_columns else None
        values = ((values - self.center) / self.scale).clamp(-8, 8)
        if valid is not None:
            values[..., self.conditional_columns] = values[..., self.conditional_columns].masked_fill(~valid, 0.)
        return F.normalize(self.head(self.temporal(values, lengths)), dim=1)


def padded(sequences):
    return (nn.utils.rnn.pad_sequence(sequences, batch_first=True),
            torch.tensor([len(row) for row in sequences]))


@torch.inference_mode()
def embed(model, evidence):
    indexes = [index for index, row in enumerate(evidence) if row is not None]
    output = [None] * len(evidence)
    if len(indexes) == 1:
        idx = indexes[0]
        seq = evidence[idx].values
        length = torch.tensor([len(seq)], dtype=torch.long)
        vector = model(seq.unsqueeze(0), length)[0]
        if vector.isfinite().all() and vector.norm() > 1e-8:
            output[idx] = F.normalize(vector.double(), dim=0)
        return output
    for offset in range(0, len(indexes), 64):
        batch = indexes[offset:offset + 64]
        vectors = model(*padded([evidence[index].values for index in batch]))
        for index, vector in zip(batch, vectors):
            if vector.isfinite().all() and vector.norm() > 1e-8:
                output[index] = F.normalize(vector.double(), dim=0)
    return output


def reference(embeddings):
    """Unit-length mean of unit embeddings (the enrolled centroid)."""
    average = torch.stack(embeddings).double().mean(dim=0)
    norm = average.norm()
    if not norm.isfinite() or norm <= 1e-8:
        raise ValueError("enrollment embeddings do not define a stable reference")
    return average / norm


def similarity(probe, centroid):
    return min(1.0, max(-1.0, float(torch.dot(probe.double(), centroid.double()))))


def margin(score, calibration):
    return (score - calibration["threshold"]) / calibration["spread"]


def fuse(margins, evidence):
    key, pointer = (margins.get(modality) for modality in MODALITIES)
    if key is None or pointer is None:
        return None, None
    kw, pw = (evidence[modality].reliability(modality) for modality in MODALITIES)
    return (key + pointer) / 2, (key * kw + pointer * pw) / (kw + pw)


def display_score(value, calibration):
    """Bounded monotonic score, centered at a provisional public-data threshold."""
    return .5 + .5 * math.tanh(margin(value, calibration) / 2)


def available_centroids(profile, *, allow_partial):
    if profile.shape != (len(MODALITIES), EMBEDDING) or not profile.isfinite().all():
        raise ValueError("incompatible human neural profile")
    norms = profile.double().norm(dim=1)
    present = torch.isclose(norms, torch.ones_like(norms))
    if allow_partial and present.any() and (present | (norms == 0)).all():
        return present.tolist()
    if not present.all():
        raise ValueError("incompatible human neural centroids")
    return present.tolist()


class HumanCandidate:
    arm = "human-pretrained-late-fusion"
    evidence = "human-public-pretrained"
    policy = None  # Promotion uses a separate, held-out browser evidence path.
    scorer = None
    separate_evidence = True

    def __init__(self, directory):
        directory = Path(directory)
        manifest_path = directory / "manifest.json"
        if manifest_path.stat().st_size > 256_000:
            raise ValueError("oversized human candidate manifest")
        payload = manifest_path.read_bytes()
        metadata = json.loads(payload)
        self.schema = metadata["schema"]
        self.pointer_variant = metadata.get("pointer_variant", "relative")
        if (self.schema not in (SCHEMA, REVISED_SCHEMA) or self.pointer_variant not in POINTER_VARIANTS
                or (self.schema == SCHEMA and self.pointer_variant != "relative")
                or metadata["feature_columns"] !=
                {k: list(v) for k, v in feature_columns(self.schema, self.pointer_variant).items()}
                or metadata["source"] != "KMT-true-data"
                or metadata["architecture"] != {"width": WIDTH, "embedding": EMBEDDING, "max_frames": MAX_FRAMES}):
            raise ValueError("incompatible human candidate contract")
        self.id = sha256(payload).hexdigest()
        self.bundle = SimpleNamespace(manifest=SimpleNamespace(evidence=self.evidence))
        self.calibration = metadata["calibration"]
        self.models = {}
        for name in (*MODALITIES, "equal", "dynamic"):
            item = self.calibration[name]
            if not math.isfinite(item["threshold"]) or not 0 < item["spread"] < math.inf:
                raise ValueError("invalid public score calibration")
        for modality in MODALITIES:
            path = directory / f"{modality}.pt"
            if path.stat().st_size > 1_000_000:
                raise ValueError("oversized human candidate checkpoint")
            weights = path.read_bytes()
            if sha256(weights).hexdigest() != metadata["weights_sha256"][modality]:
                raise ValueError("human candidate checksum mismatch")
            model = ModalityEncoder(modality, schema=self.schema, pointer_variant=self.pointer_variant)
            model.load_state_dict(torch.load(io.BytesIO(weights), map_location="cpu", weights_only=True))
            if not all(tensor.isfinite().all() for tensor in model.state_dict().values()) or (model.scale <= 0).any():
                raise ValueError("invalid human candidate parameters")
            self.models[modality] = model.eval().requires_grad_(False)

    def encode(self, recordings):
        features = [extract(row, schema=self.schema, pointer_variant=self.pointer_variant) for row in recordings]
        vectors = {stream: embed(model, [row[stream] for row in features]) for stream, model in self.models.items()}
        return features, vectors

    def enroll_live(self, recordings):
        if len(recordings) != 5:
            raise ValueError("five enrollment samples are required")
        _, vectors = self.encode(recordings)
        allow_partial = self.schema == REVISED_SCHEMA
        centers = []
        for stream in MODALITIES:
            if all(vector is not None for vector in vectors[stream]):
                try:
                    centers.append(reference(vectors[stream]))
                    continue
                except ValueError:
                    if not allow_partial:
                        raise
            centers.append(torch.zeros(EMBEDDING, dtype=torch.float64))
        profile = torch.stack(centers)
        available_centroids(profile, allow_partial=allow_partial)
        return profile

    def comparisons(self, evidence, vectors, profile):
        available = available_centroids(profile, allow_partial=self.schema == REVISED_SCHEMA)
        raw = {stream: similarity(vectors[stream], profile[i]) if available[i] and vectors[stream] is not None else None
               for i, stream in enumerate(MODALITIES)}
        margins = {stream: margin(score, self.calibration[stream]) for stream, score in raw.items() if score is not None}
        raw["equal"], raw["dynamic"] = fuse(margins, evidence)
        return raw

    def score_live(self, recording, profile, _quality):
        features, vectors = self.encode([recording])
        raw = self.comparisons(features[0], {stream: rows[0] for stream, rows in vectors.items()}, profile)
        scores = {stream: display_score(value, self.calibration[stream]) if value is not None else None
                  for stream, value in raw.items()}
        preview = {"method": "human-late-fusion", "keyboard": scores["keyboard"],
                   "pointer": scores["pointer"], "fused": scores["equal"],
                   "cosine": {stream: raw[stream] for stream in MODALITIES}}
        if self.schema == REVISED_SCHEMA:
            preview["enrolled"] = dict(zip(MODALITIES, profile.ne(0).any(dim=1).tolist()))
        return scores["equal"], preview


def load_model(directory):
    """Load the frozen, checksum-verified per-modality encoders used for live scoring."""
    return HumanCandidate(directory)
