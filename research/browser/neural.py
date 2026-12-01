"""Shared five-shot sequence scorer and experimental live-candidate loader."""
from hashlib import sha256
import json
from pathlib import Path

import torch

from research.browser.bundle import ShadowBrowserBundle, canonical, encode, reference, similarity
from research.browser.personal import PersonalBrowserModel
from ml.cadence.policy import RiskPolicy


ARMS = ("statistical", "scratch", "transfer", "hybrid-scratch", "hybrid-transfer")
LIVE_MODALITIES = ("keyboard", "pointer")


def compose_score(arm, statistical, neural):
    if arm == "statistical":
        return statistical
    if neural is None or statistical is None:
        return None
    return (statistical + neural) / 2 if arm.startswith("hybrid-") else neural


def eligible(recording):
    return PersonalBrowserModel.feature_vector(recording)[0] is not None


def embeddings(model, recordings):
    chosen = [index for index, row in enumerate(recordings) if eligible(row)]
    output = [None] * len(recordings)
    if chosen:
        for index, vector in zip(chosen, encode(model, [recordings[index] for index in chosen], require_both=True)):
            output[index] = vector
    return output


def enroll_embeddings(vectors):
    if len(vectors) != 5 or any(vector is None for vector in vectors):
        raise ValueError("The sequence encoder requires five eligible enrollment windows.")
    return reference(vectors)


def cosine01(vector, profile):
    return None if vector is None else (similarity(vector, profile) + 1) / 2


class NeuralCandidate:
    def __init__(self, directory, promote=False, shadow_arm=None):
        directory = Path(directory)
        plan_bytes = (directory / "plan.json").read_bytes()
        plan = json.loads(plan_bytes)
        arm = plan["selected"] if promote else shadow_arm or plan["shadow"]
        if plan.get("schema") != "cadence-neural-plan-v1" or arm not in ARMS[1:]:
            raise ValueError("The candidate plan does not select a neural scorer.")
        self.bundle = ShadowBrowserBundle(directory / arm.removeprefix("hybrid-"))
        if self.bundle.id != plan["bundles"][arm.removeprefix("hybrid-")]:
            raise ValueError("Candidate model does not match the frozen plan.")
        self.id = self.bundle.id
        self.separate_evidence = False
        self.arm = arm
        self.policy = None
        if promote:
            receipt = json.loads((directory / "evaluation.json").read_bytes())
            if (receipt.get("plan_sha256") != sha256(plan_bytes).hexdigest() or receipt.get("frozen_candidate") != arm
                    or plan["source"] != "browser-participants" or self.bundle.manifest.evidence != "browser-research"
                    or receipt.get("promotable") is not True or receipt.get("source") != plan["source"]
                    or receipt.get("schema") != "cadence-neural-evaluation-v1"):
                raise ValueError("The candidate requires a matching held-out participant promotion receipt.")
            self.policy = RiskPolicy.model_validate(plan["policies"][arm])
        self.scorer = f"{arm}:{self.id}:{sha256(canonical(plan['policies'][arm])).hexdigest()}"

    def enroll(self, recordings):
        return enroll_embeddings(embeddings(self.bundle.model, recordings))

    def score(self, recording, profile):
        return cosine01(embeddings(self.bundle.model, [recording])[0], profile)

    def enroll_live(self, recordings):
        model = self.bundle.model
        fused = self.enroll(recordings)
        streams = [encode(model, recordings, modality=stream) for stream in LIVE_MODALITIES]
        # Always preserve the fused profile if a single-stream projection is unavailable.
        if any(vector is None for stream in streams for vector in stream):
            return fused
        try:
            return torch.stack([fused, *(enroll_embeddings(stream) for stream in streams)])
        except ValueError:
            return fused

    def score_live(self, recording, profile, quality):
        """Return a full score or a separately labelled, shadow-only partial score."""
        width = self.bundle.model.embedding_dim
        if profile.shape not in {(width,), (3, width)} or not profile.isfinite().all():
            raise ValueError("invalid live neural profile")
        available = [stream for stream in LIVE_MODALITIES if quality[stream]]
        if len(available) == 2:
            vector, = encode(self.bundle.model, [recording], require_both=True)
            return cosine01(vector, profile if profile.ndim == 1 else profile[0]), None
        if len(available) != 1 or profile.ndim == 1:
            return None, None
        stream = available[0]
        vector, = encode(self.bundle.model, [recording], modality=stream)
        score = cosine01(vector, profile[LIVE_MODALITIES.index(stream) + 1])
        return None, {"modality": stream, "score": score} if score is not None else None


def load_candidate(directory, promote=False, shadow_arm=None):
    directory = Path(directory)
    if (directory / "manifest.json").is_file() and not (directory / "plan.json").exists():
        from ml.cadence.model import HumanCandidate

        if promote or shadow_arm:
            raise ValueError("public pretraining is available only as its own shadow candidate")
        return HumanCandidate(directory)
    return NeuralCandidate(directory, promote, shadow_arm)
