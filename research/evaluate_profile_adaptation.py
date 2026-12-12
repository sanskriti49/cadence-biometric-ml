"""Compare profile adaptation on held-out public KMT behavior.

Run with python -m research.evaluate_profile_adaptation --data PATH --output PATH.
Trials 1–5 supply enrollment, 6–8 supply sequential exposure, and 9–10
supply fixed read-only probes. Trials come from one recording visit per actor.
"""

import argparse
from collections import Counter, defaultdict
from dataclasses import replace
import json
from pathlib import Path

import torch

from ml.cadence.liveness import assess
from ml.cadence.model import MODALITIES, load_model
from ml.cadence.policy import RiskPolicy, SessionTracker, WINDOW_SECONDS
from ml.cadence.scoring import DEFAULT_CONFIG, WindowScore, candidate, commit, drift, score_vectors
from research.evaluate_attacks import legacy_adapt
from research.evaluate_live_pipeline import actor_indexes, build_profiles, prepare, trial_windows
from research.kmt.human_pretrain import groups_from_kmt

POLICY = RiskPolicy()
EXPOSURE = (6, 7, 8)
LIMITS = (.95, .97, .99)
VARIANTS = {"frozen": None, "legacy": None, **{f"hardened_{limit:.2f}": limit for limit in LIMITS}}
UPDATE_COUNTS = ("update_windows_seen", "restricted_blocks", "staged", "updates")


def window_score(model, prepared, profile, index):
    vectors = {modality: prepared.vectors[modality][index] for modality in MODALITIES}
    value, modalities = score_vectors(model, profile, prepared.evidence[index], vectors)
    return WindowScore(value, {}, modalities, vectors)


def expose(model, prepared, profile, indices, verdicts, variant, authorize):
    """Replay one block in a previously verified session, with optional end-of-block confirmation."""
    tracker = SessionTracker(POLICY)
    pending, counts = [], Counter()
    for step, index in enumerate(indices):
        result = window_score(model, prepared, profile, index)
        verdict = verdicts[index] if VARIANTS[variant] is not None else "pass"
        effective = 0. if verdict == "suspect" else None if verdict == "doubt" else result.score
        state = tracker.observe(step * WINDOW_SECONDS, effective)
        counts["update_windows_seen"] += 1
        if verdict == "fail" or state == "suspicious":
            counts["restricted_blocks"] += 1
            pending.clear()
            break
        if variant == "legacy":
            updated = legacy_adapt(profile, result)
            counts["updates"] += updated is not profile
            profile = updated
        elif variant == "frozen":
            continue
        elif verdict != "pass" or POLICY.observation(result.score) != "genuine_like":
            pending.clear()
        elif (staged := candidate(profile, result)) is not None:
            counts["staged"] += 1
            pending.append(staged)
    if authorize and VARIANTS[variant] is not None:
        profile, changed = commit(profile, pending, replace(DEFAULT_CONFIG, max_drift_cosine=VARIANTS[variant]))
        counts["updates"] += changed
    return profile, counts


def probe(model, prepared, profile, indices, genuine, counts):
    label = "genuine" if genuine else "impostor"
    for index in indices:
        value = window_score(model, prepared, profile, index).score
        counts[f"{label}_total"] += 1
        if value is not None:
            counts[f"{label}_scored"] += 1
            counts["false_rejections" if genuine else "false_acceptances"] += (
                value < POLICY.genuine_at if genuine else value >= POLICY.genuine_at)


def evaluate(model, prepared, profiles, blocks, verdicts, exposure, authorize):
    output = {}
    for variant in VARIANTS:
        checkpoints = [Counter(dict.fromkeys(UPDATE_COUNTS, 0)) for _ in range(len(EXPOSURE) + 1)]
        cosines = [defaultdict(list) for _ in checkpoints]
        for actor, original in profiles.items():
            for other in sorted(blocks.keys() - {actor}):
                profile = original
                counts = Counter()
                for step, trial in enumerate((None, *EXPOSURE)):
                    if trial is not None:
                        profile, updates = expose(model, prepared, profile, blocks[actor if exposure == "genuine" else other][trial],
                                                  verdicts, variant, authorize)
                        counts.update(updates)
                    checkpoints[step].update(counts)
                    probe(model, prepared, profile, blocks[actor]["probe"], True, checkpoints[step])
                    probe(model, prepared, profile, blocks[other]["probe"], False, checkpoints[step])
                    for modality, cosine in drift(profile).items():
                        cosines[step][modality].append(cosine)
        output[variant] = [
            dict(counts, exposure_blocks=step, far=counts["false_acceptances"] / counts["impostor_scored"],
                 frr=counts["false_rejections"] / counts["genuine_scored"],
                 anchor_cosine={modality: {"min": min(values), "mean": sum(values) / len(values),
                                           "below_0_97": sum(value < .97 - 1e-9 for value in values)}
                                for modality, values in cosines[step].items()})
            for step, counts in enumerate(checkpoints)
        ]
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--model", type=Path, default=Path("models/browser-human-kmt"))
    args = parser.parse_args()
    torch.set_num_threads(1)
    model = load_model(args.model)
    splits, fingerprint = groups_from_kmt(args.data, 2026, prepare=trial_windows)
    if fingerprint != json.loads((args.model / "manifest.json").read_text())["dataset_sha256"]:
        parser.error("KMT content does not match the checkpoint's recorded dataset")
    prepared = prepare(model, splits["test"])
    profiles, failed = build_profiles(model, prepared, actor_indexes(prepared), DEFAULT_CONFIG)
    blocks = defaultdict(lambda: defaultdict(list))
    verdicts = {}
    for index, window in enumerate(prepared.windows):
        blocks[window.actor]
        if window.trial in EXPOSURE:
            blocks[window.actor][window.trial].append(index)
            verdicts[index] = assess(window.recording).verdict
        elif window.trial >= 9:
            blocks[window.actor]["probe"].append(index)
    report = {
        "dataset_sha256": fingerprint, "model_id": model.id, "split_seed": 2026,
        "enrolled_targets": len(profiles), "failed_enrollment_ids": failed, "held_out_actors": len(blocks),
        "ordered_pairs": len(profiles) * (len(blocks) - 1), "exposure_trials": EXPOSURE,
        "probe_trials": [9, 10], "acceptance_threshold": POLICY.genuine_at,
        "adaptation_score_threshold": DEFAULT_CONFIG.adapt_min_score,
        "scope": ("One-sitting human recordings replayed as trial-sized blocks. Passkey outcomes are labels; "
                  "liveness uses only per-window checks; replay history, idle time, and HTTP are excluded. "
                  "FAR/FRR summarize scored behavior at a fixed threshold, not authentication outcomes. "
                  "Ordered pairs reuse actors and probes and are not independent observations."),
        "genuine_with_confirmation": evaluate(model, prepared, profiles, blocks, verdicts, "genuine", True),
        "impostor_without_confirmation": evaluate(model, prepared, profiles, blocks, verdicts, "impostor", False),
        "impostor_assuming_confirmation": evaluate(model, prepared, profiles, blocks, verdicts, "impostor", True),
    }
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
