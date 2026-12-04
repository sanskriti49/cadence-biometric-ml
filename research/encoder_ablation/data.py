"""Participant partitioning and matched five-window KMT verification inputs."""
from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import random

import numpy as np
import torch

from ml.cadence.model import embed, extract, reference
from research.browser.bundle import canonical
from research.evaluate_live_pipeline import trial_windows


PROTOCOL_PATH = Path(__file__).with_name("protocol.json")


def load_protocol():
    return json.loads(PROTOCOL_PATH.read_text(encoding="utf-8"))


def file_partitions(directory, protocol):
    paths = sorted(directory.glob("raw_kmt_user_*.json"))
    sizes = protocol["split_sizes"]
    if len(paths) != sum(sizes.values()) or len({p.stem[-4:] for p in paths}) != len(paths):
        raise ValueError("Expected 88 unique raw KMT participant files")
    random.Random(protocol["split_seed"]).shuffle(paths)
    partitions, start = {}, 0
    for name in ("train", "tune", "calibration", "test"):
        partitions[name] = paths[start:start + sizes[name]]
        start += sizes[name]
    return partitions


@dataclass
class DatasetSplit:
    keys: list
    evidence: dict
    participants: list
    files: list
    trial_hashes: set
    overlapping_trial_ranges: int

    def training_groups(self, modality):
        actors = defaultdict(lambda: defaultdict(list))
        for (actor, trial, _), row in zip(self.keys, self.evidence[modality], strict=True):
            if row is not None:
                actors[actor][trial].append(row.values)
        return {actor: list(trials.values()) for actor, trials in actors.items() if len(trials) >= 3}


def read_split(paths, protocol):
    keys, files, participants = [], [], []
    trial_hashes = set()
    overlapping_trial_ranges = 0
    evidence = {modality: [] for modality in protocol["modalities"]}
    for path in paths:
        actor = path.stem[-4:]
        participants.append(actor)
        owner = json.loads(path.read_bytes())["true_data"]
        if set(owner) != {f"test_{trial}" for trial in range(1, 11)}:
            raise ValueError("Each owner must have exactly ten numbered trials")
        files.append((path.name, sha256(canonical(owner)).hexdigest()))
        previous_end = -np.inf
        seen_event_times = set()
        for trial in range(1, 11):
            raw = owner[f"test_{trial}"]
            digest = sha256(canonical([raw["key_events"], raw["mouse_events"]])).hexdigest()
            if digest in trial_hashes:
                raise ValueError("Duplicate event trial")
            trial_hashes.add(digest)
            times = {float(event["Epoch"]) for field in ("key_events", "mouse_events") for event in raw[field]
                     if isinstance(event, dict) and event.get("Epoch") is not None}
            times = {at for at in times if np.isfinite(at)}
            if not times or not times.isdisjoint(seen_event_times):
                raise ValueError("Empty or timestamp-duplicated owner trial")
            seen_event_times.update(times)
            overlapping_trial_ranges += min(times) <= previous_end
            previous_end = max(previous_end, max(times))
            for window in trial_windows(actor, trial, raw):
                keys.append((actor, trial, window.index))
                features = extract(window.recording)
                for modality, rows in evidence.items():
                    rows.append(features[modality])
    if len(set(keys)) != len(keys):
        raise ValueError("Duplicate window identifier")
    return DatasetSplit(keys, evidence, participants, files, trial_hashes, overlapping_trial_ranges)


def audit_disjoint(*splits):
    for index, split in enumerate(splits):
        for other in splits[index + 1:]:
            if set(split.participants).intersection(other.participants) or split.trial_hashes & other.trial_hashes:
                raise ValueError("Participant or duplicate event trial across splits")


class Verification:
    def __init__(self, split, modality, protocol):
        self.evidence = split.evidence[modality]
        self.actors = sorted(split.participants)
        enrollment = defaultdict(list)
        self.probe_indexes, self.probe_actors = [], []
        self.total_probe_windows = 0
        for index, ((actor, trial, _), stream) in enumerate(zip(split.keys, self.evidence, strict=True)):
            if trial <= protocol["last_enrollment_trial"]:
                if stream is not None:
                    enrollment[actor].append(index)
                continue
            self.total_probe_windows += 1
            if stream is not None:
                self.probe_indexes.append(index)
                self.probe_actors.append(self.actors.index(actor))
        count = protocol["enrollment_windows"]
        self.enrollment = {actor: enrollment[actor][:count] for actor in self.actors
                           if len(enrollment[actor]) >= count}
        self.probe_actors = np.asarray(self.probe_actors)
        self.claim_actors = np.asarray([self.actors.index(actor) for actor in self.enrollment])
        self.labels = self.probe_actors[:, None] == self.claim_actors[None, :]
        if not self.labels.any() or self.labels.all():
            raise ValueError("Insufficient genuine or impostor comparisons")

    def similarities(self, model):
        needed = sorted(set(self.probe_indexes).union(*self.enrollment.values()))
        encoded = dict(zip(needed, embed(model, [self.evidence[i] for i in needed]), strict=True))
        if any(vector is None for vector in encoded.values()):
            raise ValueError("Invalid embedding on common eligible windows")
        centers = torch.stack([reference([encoded[i] for i in indexes]) for indexes in self.enrollment.values()])
        return (torch.stack([encoded[i] for i in self.probe_indexes]) @ centers.T).clamp(-1, 1).numpy()

    def counts(self):
        return {"participants": len(self.actors), "enrolled_participants": len(self.enrollment),
                "probe_windows": self.total_probe_windows, "usable_probe_windows": len(self.probe_indexes),
                "genuine_comparisons": int(self.labels.sum()), "impostor_comparisons": int((~self.labels).sum())}


def describe_split(split, protocol):
    result = {"participants": len(split.participants), "owner_trials": len(split.trial_hashes),
              "total_windows": len(split.keys), "out_of_order_or_overlapping_trial_ranges": split.overlapping_trial_ranges}
    for modality, rows in split.evidence.items():
        lengths = [len(row.values) for row in rows if row is not None]
        groups = split.training_groups(modality)
        result[modality] = {"usable_windows": len(lengths), "eligible_training_actors": len(groups),
                            "eligible_training_trials": sum(map(len, groups.values())),
                            "eligible_training_windows": sum(len(rows) for trials in groups.values() for rows in trials),
                            "frame_count_min_p50_max": np.quantile(lengths, [0, .5, 1]).tolist(),
                            **Verification(split, modality, protocol).counts()}
    return result


def dataset_fingerprint(*splits):
    digest = sha256()
    for split in splits:
        for name, fingerprint in split.files:
            digest.update(name.encode() + bytes.fromhex(fingerprint))
    return digest.hexdigest()
