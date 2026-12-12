"""Deterministic synthetic adaptation stress at the embedding/scoring boundary.

The vectors are abstract session samples. No raw events, encoder, liveness,
authenticator, network, or score-guided sample generation is involved.
"""

import argparse
from collections import Counter
from dataclasses import replace
import json
import math
from pathlib import Path
import random
from types import SimpleNamespace

import torch

from ml.cadence.model import Evidence
from ml.cadence.policy import SessionTracker, WINDOW_SECONDS
from ml.cadence.scoring import DEFAULT_CONFIG, Profile, WindowScore, candidate, commit, drift, score_vectors
from research.evaluate_attacks import legacy_adapt
from research.evaluate_profile_adaptation import POLICY

SEED = 42819
DAYS = 12
WINDOWS = 6
PROBES = 12
CALIBRATION_SIZE = 16
TEST_SIZE = 32
MODEL = SimpleNamespace(calibration={"keyboard": {"spread": .045}})
EVIDENCE = {"keyboard": Evidence(torch.ones((28, 3)), duration=4., density=1.)}
CONFIGS = {
    "hardened_default": DEFAULT_CONFIG,
    "score_0.70": replace(DEFAULT_CONFIG, adapt_min_score=.70),
    "score_0.80": replace(DEFAULT_CONFIG, adapt_min_score=.80),
    "batch_2": replace(DEFAULT_CONFIG, adapt_min_candidates=2),
    "batch_5": replace(DEFAULT_CONFIG, adapt_min_candidates=5),
    "rate_0.025": replace(DEFAULT_CONFIG, adapt_rate=.025),
    "rate_0.075": replace(DEFAULT_CONFIG, adapt_rate=.075),
    "cosine_0.95": replace(DEFAULT_CONFIG, max_drift_cosine=.95),
    "cosine_0.99": replace(DEFAULT_CONFIG, max_drift_cosine=.99),
}


def vector(angle):
    return torch.tensor([math.cos(angle), math.sin(angle)] + [0.] * 30, dtype=torch.float64)


def subject(rng):
    location = rng.uniform(-math.pi, math.pi)
    direction = rng.choice([-1, 1])
    total_shift = rng.uniform(.32, .63)
    collision_direction = direction if rng.random() < .65 else -direction
    collision_center = location + collision_direction * rng.uniform(.27, .58)
    anchor = {"keyboard": vector(location).tolist()}
    profile = Profile("synthetic-keyboard-v1", dict(anchor), {"keyboard": rng.uniform(.87, .92)}, {}, 5,
                      anchor=anchor)

    def draw(mean, count, noise):
        return [vector(rng.gauss(mean, noise)) for _ in range(count)]

    sessions = []
    for day in range(DAYS + 1):
        genuine_center = location + direction * total_shift * day / DAYS
        sessions.append({"genuine": draw(genuine_center, WINDOWS, .09),
                         "collision": draw(collision_center, WINDOWS, .075),
                         "genuine_probes": draw(genuine_center, PROBES, .09),
                         "impostor_probes": draw(collision_center, PROBES, .075)})
    return profile, sessions


def score(profile, sample):
    vectors = {"keyboard": sample}
    value, modalities = score_vectors(MODEL, profile, EVIDENCE, vectors)
    return WindowScore(value, {}, modalities, vectors)


def update(profile, samples, variant, config, confirm, counts):
    tracker, pending = SessionTracker(POLICY), []
    for index, sample in enumerate(samples):
        result = score(profile, sample)
        if tracker.observe(index * WINDOW_SECONDS, result.score) == "suspicious":
            counts["restricted"] += 1
            return profile
        if variant == "legacy":
            updated = legacy_adapt(profile, result)
            counts["profile_updates"] += updated is not profile
            profile = updated
        elif variant != "frozen":
            if POLICY.observation(result.score) != "genuine_like":
                pending.clear()
            elif (staged := candidate(profile, result, config)) is not None:
                counts["staged"] += 1
                pending.append(staged)
    if variant not in ("frozen", "legacy") and confirm:
        profile, changed = commit(profile, pending, config)
        counts["profile_updates"] += changed
        counts["passkey_commits"] += changed
    return profile


def evaluate(participants, variant, config, source, confirm):
    days = [Counter() for _ in range(DAYS + 1)]
    minimum = [1.] * len(days)
    for profile, sessions in participants:
        for day, session in enumerate(sessions):
            counts = days[day]
            if day:
                before = counts["profile_updates"]
                profile = update(profile, session[source], variant, config, confirm, counts)
                counts["blocks_with_updates"] += before != counts["profile_updates"]
            cosine = drift(profile)["keyboard"]
            minimum[day] = min(minimum[day], cosine)
            counts["cosine_sum"] += cosine
            counts["false_rejections"] += sum(score(profile, row).score < POLICY.genuine_at
                                              for row in session["genuine_probes"])
            counts["false_acceptances"] += sum(score(profile, row).score >= POLICY.genuine_at
                                               for row in session["impostor_probes"])
    population = len(participants)
    total = population * PROBES
    return [dict(counts, day=day, per_class_probes=total, far=counts["false_acceptances"] / total,
                 frr=counts["false_rejections"] / total, minimum_anchor_cosine=minimum[day],
                 mean_anchor_cosine=counts["cosine_sum"] / population,
                 passkey_commits=counts["passkey_commits"], profile_updates=counts["profile_updates"],
                 blocks_with_updates=counts["blocks_with_updates"], staged=counts["staged"],
                 restricted=counts["restricted"])
            for day, counts in enumerate(days)]


def scenarios(subjects):
    return {name: {variant: evaluate(subjects, variant, config, source, confirm)
                   for variant, config in {"frozen": None, "legacy": None, **CONFIGS}.items()}
            for name, source, confirm in (
                ("genuine_confirmed", "genuine", True),
                ("borderline_unconfirmed", "collision", False),
                ("borderline_assuming_confirmation", "collision", True),
            )}


def select(calibration):
    """Predeclared calibration rule with separate safety margins on synthetic scenarios."""
    genuine = calibration["genuine_confirmed"]
    collision = calibration["borderline_assuming_confirmation"]
    kept = [variant for variant in CONFIGS if genuine[variant][-1]["frr"] < genuine["frozen"][-1]["frr"]
            and genuine[variant][-1]["far"] <= genuine["frozen"][-1]["far"] + .01
            and collision[variant][-1]["far"] <= collision["frozen"][-1]["far"] + .01]
    return min(kept, key=lambda variant: (genuine[variant][-1]["frr"], collision[variant][-1]["far"])) if kept else None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    torch.set_num_threads(1)
    rng = random.Random(SEED)
    calibration = scenarios([subject(rng) for _ in range(CALIBRATION_SIZE)])
    selected = select(calibration)
    held_out = scenarios([subject(rng) for _ in range(TEST_SIZE)])
    report = {
        "scope": "Synthetic abstract keyboard embeddings with arbitrary population spread and shift. Mechanics only.",
        "seed": SEED, "calibration_profiles": CALIBRATION_SIZE, "held_out_profiles": TEST_SIZE,
        "sessions_per_profile": DAYS, "exposure_windows_per_session": WINDOWS,
        "acceptance_threshold": POLICY.genuine_at,
        "selection_rule": "Lower final FRR than frozen and at most +1pp FAR in each confirmed scenario on calibration.",
        "calibration_selected": selected,
        "parameters": {name: {key: getattr(config, key) for key in ("adapt_min_score", "adapt_min_candidates",
                       "adapt_max_candidates", "adapt_rate", "max_drift_cosine")} for name, config in CONFIGS.items()},
        "calibration": calibration, "held_out": held_out,
    }
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
