"""Replay the frozen Cadence pipeline on held-out KMT owner recordings."""
import argparse
from collections import Counter
import json
from pathlib import Path
from statistics import median

import numpy as np
import torch

from ml.cadence.liveness import (
    REPLAY_FAIL, SCRIPTED_FLAGS, assess, mutual_replay, replay_coverage, scripted_flags, sketch,
)
from ml.cadence.model import load_model
from ml.cadence.policy import RiskPolicy, SessionTracker, WINDOW_SECONDS
from ml.cadence.scoring import DEFAULT_CONFIG
from research.attack_sim import jittered
from research.evaluate_live_pipeline import (
    actor_indexes, binary_metrics, build_profiles, enrollment_choice, prepare, trial_windows, window_scores,
)
from research.kmt.human_pretrain import groups_from_kmt

NOISE_LEVELS = (5, 10, 20)
MODES = ("original", "hardened", "current")


def first_restriction(scores, checks, policy):
    tracker = SessionTracker(policy)
    for i, (score, verdict) in enumerate(zip(scores, checks)):
        if verdict == "fail":
            return i
        if verdict == "suspect":
            score = 0.
        elif verdict == "doubt":
            score = None
        if tracker.observe(i * WINDOW_SECONDS, score) == "suspicious":
            return i
    return None


def legacy_verdict(row, probe, history):
    flags = scripted_flags(row)
    if SCRIPTED_FLAGS.intersection(flags) or max(replay_coverage(probe, history).values(), default=0.) >= REPLAY_FAIL:
        return "fail"
    # The shipped version still used the model vote for a partial match.
    return "pass"


def check_sequence(rows, enrollment, mode):
    history = list(enrollment)
    verdicts, flags = [], Counter()
    for row in rows:
        probe = sketch(row)
        if mode == "original":
            verdict = "pass"
        elif mode == "hardened":
            verdict = legacy_verdict(row, probe, history[-120:])
            history.append(probe)
        else:
            live = assess(row, history[-120:])
            verdict = live.verdict
            flags.update(live.flags)
            if verdict == "pass":
                history.append(probe)
        verdicts.append(verdict)
    return verdicts, flags


def study(model, rows):
    policy = RiskPolicy()
    data = prepare(model, rows)
    actors = actor_indexes(data)
    profiles, insufficient = build_profiles(model, data, actors, DEFAULT_CONFIG)
    cache = window_scores(model, data, profiles, DEFAULT_CONFIG)
    metrics = {mode: Counter() for mode in MODES}
    delays = {mode: [] for mode in MODES}
    enrollment_rejected = Counter()
    flags = Counter()
    noise = {n: Counter() for n in NOISE_LEVELS}
    for owner in profiles:
        slot = actors[owner]
        chosen = [data.windows[i].recording for i in enrollment_choice(data, slot["enroll"])]
        history = [sketch(row) for row in chosen]
        enrollment_rejected["hardened"] += any(
            legacy_verdict(row, history[i], history[:i] + history[i+1:]) == "fail"
            for i, row in enumerate(chosen))
        enrollment_rejected["current"] += any(
            row.verdict in ("fail", "suspect") for row in mutual_replay(chosen))
        own = slot["probe"]
        records = [data.windows[i].recording for i in own]
        own_scores = [cache[i, owner] for i in own]
        for mode in MODES:
            m = metrics[mode]
            checks, own_flags = check_sequence(records, history, mode)
            flags.update(own_flags)
            m["genuine_windows"] += len(own)
            m["genuine_sessions"] += 1
            m["model_scored_genuine_windows"] += sum(value is not None for value in own_scores)
            m["genuine_liveness_failures"] += checks.count("fail")
            m["genuine_liveness_low_votes"] += checks.count("suspect")
            m["genuine_liveness_abstentions"] += checks.count("doubt")
            m["genuine_flagged_windows"] += sum(
                verdict in ("fail", "suspect")
                or (verdict == "pass" and value is not None and value < policy.suspicious_below)
                for value, verdict in zip(own_scores, checks))
            m["genuine_restrictions"] += first_restriction(own_scores, checks, policy) is not None
        prefix = slot["first_probe_trial"]
        for other in profiles:
            if owner == other:
                continue
            ordered = prefix + actors[other]["probe"]
            records_in_session = [data.windows[i].recording for i in ordered]
            scores = [cache[i, owner] for i in ordered]
            for mode in MODES:
                m = metrics[mode]
                m["takeovers"] += 1
                checks, _ = check_sequence(records_in_session, history, mode)
                lock = first_restriction(scores, checks, policy)
                if lock is not None:
                    if lock < len(prefix):
                        m["pre_handover_restrictions"] += 1
                    else:
                        m["takeovers_detected"] += 1
                        delays[mode].append((lock - len(prefix) + 1) * WINDOW_SECONDS)
        # Fixed perturbation fixtures only. Compare each held-back recorded
        # keyboard window against its original and the enrollment history.
        for j, record in enumerate(records):
            if len(sketch(record)["k"]) < 25:
                continue
            typing = record.model_copy(update={"pointer": []})
            past = history + [sketch(typing)]
            for n in NOISE_LEVELS:
                modified = jittered(typing, n, seed=j)
                live = assess(modified, past)
                existing = max(replay_coverage(sketch(modified), past).values(), default=0.) >= REPLAY_FAIL
                noise[n]["windows"] += 1
                noise[n]["hardened_replays_detected"] += existing
                noise[n]["current_replays_detected"] += "replay" in live.flags
    owner_scores = [value for (index, claimed), value in cache.items()
                    if value is not None and data.windows[index].actor == claimed]
    return {
        "actors": len(actors), "insufficient_model_enrollment": len(insufficient),
        "paired_profiles": len(profiles), "enrollment_liveness_rejected": dict(enrollment_rejected),
        "genuine_flags": dict(flags), "rank_metrics_model_only": binary_metrics(cache, data, policy) | {
            "false_reject_rate_at_personal_threshold": sum(score < .5 for score in owner_scores) / len(owner_scores),
        },
        "modes": {mode: dict(counts) | {
            "median_takeover_detection_seconds": median(delays[mode]) if delays[mode] else None,
        } for mode, counts in metrics.items()},
        "synthetic_keyboard_replays": dict(noise),
        "all_enrollment_and_probe_windows": len(data.windows),
        "windows_with_recorded_pointer": sum(bool(row.recording.pointer) for row in data.windows),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--model", type=Path, default=Path("models/browser-human-kmt"))
    parser.add_argument("--split", choices=("calibration", "test"), required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    torch.set_num_threads(1)
    groups, fingerprint = groups_from_kmt(args.data, 2026, prepare=trial_windows)
    report = {
        "split": args.split, "split_seed": 2026, "dataset_sha256": fingerprint,
        "model": str(args.model),
        "protocol": "KMT true_data; trials 1–5 enroll; trials 6–10 probe; shared enrolled cohort",
        "results": study(load_model(args.model), groups[args.split]),
    }
    args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
