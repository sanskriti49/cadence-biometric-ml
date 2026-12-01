"""Enrollment, per-window scoring and slow profile adaptation.

This module is the single scoring path. The API server and the offline KMT
evaluation (``research/evaluate_live_pipeline.py``) both call these functions,
so the evaluated pipeline is the deployed pipeline.

How a window is scored
----------------------
1. Each modality (keyboard timing, pointer movement) with enough evidence is
   embedded by its frozen, KMT-pretrained encoder (``ml.cadence.model``).
2. The cosine to that modality's enrolled centroid is turned into a margin:
   ``(cosine - threshold) / spread``. ``spread`` comes from the public
   calibration split. ``threshold`` is personal (see below).
3. Available margins are averaged with fixed modality weights and an evidence
   reliability term, then mapped to a bounded score with
   ``0.5 + 0.5 * tanh(margin / 2)``. A score of 0.5 sits exactly on the
   personal threshold. ``ml.cadence.policy.RiskPolicy`` turns a sequence of
   these scores into a session decision.

Personal thresholds
-------------------
Five to twelve enrollment windows are too few to fit a personal model, but
they are enough to see how consistent a person is with themselves.
Leave-one-out cosines (each window against the centroid of the others) give a
small genuine distribution. The personal threshold is
``mean - k * sd`` of that distribution, clipped to the interval
``[population - floor * spread, population]``. It is never stricter than the
population equal-error threshold, which protects consistent users from
over-tight cutoffs fitted on a handful of samples. It can relax for
inconsistent users only by a bounded amount, which protects impostor
rejection. ``k`` and ``floor`` were selected on the KMT calibration actors
only, never on the held-out test actors (see ``docs/ML_EVALUATION.md``).
"""
from dataclasses import dataclass, field
import math

import torch

from ml.cadence.model import MODALITIES, extract, embed, reference, similarity


MIN_ENROLL_WINDOWS = 5
MAX_ENROLL_WINDOWS = 12
PROFILE_SCHEMA = "cadence-profile-v1"


@dataclass(frozen=True)
class ScoringConfig:
    # Selected on the 12 KMT calibration actors with the rule "genuine windows
    # flagged suspicious <= 5%, then maximize takeover detection"; see
    # research/evidence/live-pipeline.json and docs/ML_EVALUATION.md.
    personal_k: float = 1.5
    floor_spreads: float = 0.5
    weights: tuple = (("keyboard", 1.0), ("pointer", 1.0))
    adapt_rate: float = 0.05
    adapt_min_score: float = 0.75

    def weight(self, modality):
        return dict(self.weights)[modality]


DEFAULT_CONFIG = ScoringConfig()


class InsufficientEnrollment(ValueError):
    """Raised when enrollment windows do not cover the primary modality."""

    def __init__(self, counts):
        super().__init__("insufficient enrollment evidence")
        self.counts = counts


@dataclass
class Profile:
    model_id: str
    centroids: dict              # modality -> list[float] (unit vector) or None
    thresholds: dict             # modality -> personal cosine threshold
    consistency: dict            # modality -> {"mean", "sd", "n"} of leave-one-out cosines
    windows: int
    adaptations: int = 0
    schema: str = PROFILE_SCHEMA

    def to_dict(self):
        return {"schema": self.schema, "model_id": self.model_id, "centroids": self.centroids,
                "thresholds": self.thresholds, "consistency": self.consistency,
                "windows": self.windows, "adaptations": self.adaptations}

    @classmethod
    def from_dict(cls, data):
        if data.get("schema") != PROFILE_SCHEMA:
            raise ValueError("unsupported profile schema")
        profile = cls(model_id=data["model_id"], centroids=data["centroids"], thresholds=data["thresholds"],
                      consistency=data["consistency"], windows=int(data["windows"]),
                      adaptations=int(data.get("adaptations", 0)))
        for modality in MODALITIES:
            vector = profile.centroids.get(modality)
            if vector is None:
                continue
            tensor = torch.tensor(vector, dtype=torch.float64)
            if not tensor.isfinite().all() or abs(float(tensor.norm()) - 1) > 1e-6:
                raise ValueError("invalid profile centroid")
            if not math.isfinite(profile.thresholds[modality]):
                raise ValueError("invalid profile threshold")
        if profile.centroids.get("keyboard") is None:
            raise ValueError("profile has no keyboard reference")
        return profile

    def enrolled(self):
        return {modality: self.centroids.get(modality) is not None for modality in MODALITIES}


@dataclass
class WindowScore:
    score: float | None
    quality: dict
    modalities: dict = field(default_factory=dict)  # modality -> {"cosine", "margin"}
    vectors: dict = field(default_factory=dict)     # modality -> embedding (not serialized)

    def public(self):
        return {"score": self.score, "quality": self.quality,
                "modalities": {name: {"score": _bounded(item["margin"])} for name, item in self.modalities.items()}}


def _bounded(value):
    return .5 + .5 * math.tanh(value / 2)


def quality_of(evidence, recording):
    return {
        "keyboard": evidence["keyboard"] is not None,
        "pointer": evidence["pointer"] is not None,
        "key_pairs": len(evidence["keyboard"].values) if evidence["keyboard"] is not None else
        min(len(recording.keyboard), 96),
        "pointer_moves": len(evidence["pointer"].values) if evidence["pointer"] is not None else
        sum(1 for a, b in zip(recording.pointer, recording.pointer[1:]) if (a.x, a.y) != (b.x, b.y)),
    }


def analyze(model, recordings):
    """Extract evidence and embeddings for a batch of windows."""
    evidence = [extract(row, schema=model.schema, pointer_variant=model.pointer_variant) for row in recordings]
    vectors = {modality: embed(model.models[modality], [item[modality] for item in evidence])
               for modality in MODALITIES}
    return evidence, vectors


def quality(model, recording):
    return quality_of(extract(recording, schema=model.schema, pointer_variant=model.pointer_variant), recording)


def personal_threshold(loo, population, spread, config=DEFAULT_CONFIG):
    mean = sum(loo) / len(loo)
    sd = (sum((value - mean) ** 2 for value in loo) / max(1, len(loo) - 1)) ** .5
    lower = population - config.floor_spreads * spread
    return min(population, max(lower, mean - config.personal_k * sd)), {"mean": mean, "sd": sd, "n": len(loo)}


def needs(counts):
    """Streams that still need enrollment windows. A window is worth keeping only if it adds one."""
    return [modality for modality in MODALITIES if counts.get(modality, 0) < MIN_ENROLL_WINDOWS]


def enroll(model, recordings, config=DEFAULT_CONFIG):
    """Build a profile from up to 12 windows. Keyboard is required; pointer is used when available."""
    if not 1 <= len(recordings) <= MAX_ENROLL_WINDOWS:
        raise InsufficientEnrollment({"windows": len(recordings)})
    _, vectors = analyze(model, recordings)
    return enroll_vectors(model, vectors, len(recordings), config)


def enroll_vectors(model, vectors, windows, config=DEFAULT_CONFIG):
    centroids, thresholds, consistency, counts = {}, {}, {}, {}
    for modality in MODALITIES:
        usable = [vector for vector in vectors[modality] if vector is not None]
        counts[modality] = len(usable)
        if len(usable) < MIN_ENROLL_WINDOWS:
            centroids[modality] = None
            continue
        loo = [similarity(vector, reference(usable[:index] + usable[index + 1:]))
               for index, vector in enumerate(usable)]
        calibration = model.calibration[modality]
        thresholds[modality], consistency[modality] = personal_threshold(
            loo, calibration["threshold"], calibration["spread"], config)
        centroids[modality] = reference(usable).tolist()
    if centroids["keyboard"] is None:
        raise InsufficientEnrollment(counts)
    return Profile(model.id, centroids, thresholds, consistency, windows)


def score_vectors(model, profile, evidence, vectors, config=DEFAULT_CONFIG):
    """Score one window from its extracted evidence and embeddings."""
    modalities, total, weight_sum = {}, 0., 0.
    for modality in MODALITIES:
        centroid = profile.centroids.get(modality)
        vector = vectors.get(modality)
        if centroid is None or vector is None:
            continue
        cosine = similarity(vector, torch.tensor(centroid, dtype=torch.float64))
        value = (cosine - profile.thresholds[modality]) / model.calibration[modality]["spread"]
        weight = config.weight(modality) * evidence[modality].reliability(modality)
        modalities[modality] = {"cosine": cosine, "margin": value}
        total += weight * value
        weight_sum += weight
    return (_bounded(total / weight_sum) if weight_sum else None), modalities


def score(model, profile, recording, config=DEFAULT_CONFIG):
    evidence, vectors = analyze(model, [recording])
    evidence, vectors = evidence[0], {modality: rows[0] for modality, rows in vectors.items()}
    value, modalities = score_vectors(model, profile, evidence, vectors, config)
    return WindowScore(value, quality_of(evidence, recording), modalities, vectors)


def adapt(profile, window, config=DEFAULT_CONFIG):
    """Move centroids slowly toward a high-confidence genuine window.

    Only windows scoring at least ``adapt_min_score`` are used, the step is
    small and the personal thresholds are unchanged, so a single window cannot
    move the profile far and a borderline impostor cannot teach it.
    """
    if window.score is None or window.score < config.adapt_min_score:
        return profile, False
    changed = False
    centroids = dict(profile.centroids)
    for modality, vector in window.vectors.items():
        if vector is None or centroids.get(modality) is None or modality not in window.modalities:
            continue
        current = torch.tensor(centroids[modality], dtype=torch.float64)
        moved = (1 - config.adapt_rate) * current + config.adapt_rate * vector.double()
        centroids[modality] = (moved / moved.norm()).tolist()
        changed = True
    if not changed:
        return profile, False
    return Profile(profile.model_id, centroids, profile.thresholds, profile.consistency, profile.windows,
                   profile.adaptations + 1), True
