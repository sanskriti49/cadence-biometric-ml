"""Replay the live Cadence decision pipeline on public human KMT recordings.

This evaluates the code that runs in the API (``ml.cadence.scoring`` and
``ml.cadence.policy``), not a research proxy:

* Every 15-second window of every trial is used, including short trailing
  windows and windows without enough evidence. No best-window selection.
  Like the live client, a window starts at the first input event after the
  previous window ended.
* Enrollment simulates the live flow: windows from the owner's trials 1-5 are
  taken in order until both modalities have five usable windows or twelve
  windows are collected. Keyboard is required, as in the API.
* Probes are all windows from trials 6-10. Impostor windows are another
  actor's genuine trials 6-10 scored against the owner's profile.
* Sessions replay the live policy: a genuine session is the owner's probe
  windows in order. A takeover session is the owner's trial-6 windows followed
  by another actor's probe windows. Windows are 15 s apart.

Parameter choices are made on the calibration actors only. The held-out test
actors are scored once with the frozen choice. The actor split is the one used
to train the shipped encoder (seed 2026), so no test actor was seen in training.

Usage::

    python -m research.evaluate_live_pipeline --data data/raw/kmt --output research/evidence/live-pipeline.json
"""
import argparse
from collections import defaultdict
from dataclasses import dataclass, replace
import itertools
import json
import math
from pathlib import Path
from statistics import median

import numpy as np
from sklearn.metrics import roc_auc_score, roc_curve

from ml.cadence.events import Recording
from ml.cadence.model import MODALITIES, load_model
from ml.cadence.policy import WINDOW_SECONDS, RiskPolicy, SessionTracker
from ml.cadence.scoring import (
    DEFAULT_CONFIG, MAX_ENROLL_WINDOWS, MIN_ENROLL_WINDOWS, InsufficientEnrollment, analyze, enroll_vectors,
    score_vectors,
)
from research.browser.personal import PersonalBrowserModel
from research.kmt.human_pretrain import groups_from_kmt
from research.kmt.keyboard_transfer_lab import paired_key_timing

WINDOW_MS = WINDOW_SECONDS * 1000


@dataclass
class Window:
    actor: str
    trial: int
    index: int
    recording: Recording


def trial_windows(actor, trial, record):
    """Split one KMT trial into consecutive 15 s wire-format windows (live semantics)."""
    mouse = []
    for item in record["mouse_events"]:
        if not isinstance(item, dict) or "Coordinates" not in item or "Epoch" not in item:
            continue
        event = str(item.get("Event", "")).lower()
        if event not in {"movement", "left press", "right press", "middle press"}:
            continue
        at, x, y = float(item["Epoch"]), *map(float, item["Coordinates"][:2])
        if np.isfinite([at, x, y]).all():
            mouse.append((at, x, y, event != "movement"))
    times = [float(item["Epoch"]) for item in record["key_events"]
             if isinstance(item, dict) and item.get("Epoch") is not None]
    origin = min([*times, *(row[0] for row in mouse)], default=0.)
    keys = paired_key_timing(record["key_events"], origin=origin, max_duration=float("inf"), max_pairs=None)
    # Live capture starts a window at the first input event after the previous
    # window ended, so windows are aligned to activity rather than to a clock.
    events = sorted([(key["start_ms"], "key", key) for key in keys] +
                    [((at - origin) * 1000, "mouse", (at, x, y, press)) for at, x, y, press in mouse],
                    key=lambda item: item[0])
    buckets = defaultdict(lambda: ([], []))
    bucket, start = -1, None
    for at, kind, item in events:
        if start is None or at >= start + WINDOW_MS:
            bucket, start = bucket + 1, at
        if kind == "key":
            if item["end_ms"] - start <= WINDOW_MS:
                buckets[bucket][0].append({"start_ms": at - start, "end_ms": item["end_ms"] - start})
        else:
            _, x, y, press = item
            buckets[bucket][1].append((at - start, x, y, press))
    windows = []
    for bucket in sorted(buckets):
        keyboard, points = buckets[bucket]
        if not keyboard and not points:
            continue
        x0 = min((p[1] for p in points), default=0.)
        y0 = min((p[2] for p in points), default=0.)
        scale = max(2048., *(max(p[1] - x0, p[2] - y0) for p in points)) if points else 2048.
        pointer = []
        for t, x, y, press in points:
            if pointer and (t <= pointer[-1]["at_ms"] or (not press and t - pointer[-1]["at_ms"] < 24)):
                continue
            pointer.append({"at_ms": t, "x": (x - x0) / scale, "y": (y - y0) / scale,
                            "kind": "press" if press else "move"})
        recording = Recording.model_validate({"schema_version": "browser-timing-v1", "keyboard": keyboard[:384],
                                              "pointer": pointer[:1024]})
        windows.append(Window(actor, trial, bucket, recording))
    return windows


@dataclass
class Prepared:
    windows: list
    evidence: list
    vectors: dict


def prepare(model, rows):
    windows = [window for trial in rows for window in trial]
    evidence, vectors = analyze(model, [window.recording for window in windows])
    return Prepared(windows, evidence, vectors)


def actor_indexes(prepared):
    by_actor = defaultdict(lambda: {"enroll": [], "probe": [], "first_probe_trial": []})
    for index, window in enumerate(prepared.windows):
        slot = by_actor[window.actor]
        if window.trial <= 5:
            slot["enroll"].append(index)
        else:
            slot["probe"].append(index)
            if window.trial == 6:
                slot["first_probe_trial"].append(index)
    return by_actor


def enrollment_choice(prepared, candidates):
    """Keep a window only if it adds a stream that still needs samples (the live enrollment rule)."""
    chosen, counts = [], dict.fromkeys(MODALITIES, 0)
    for index in candidates:
        adds = [m for m in MODALITIES if prepared.vectors[m][index] is not None and counts[m] < MIN_ENROLL_WINDOWS]
        if not adds:
            continue
        chosen.append(index)
        for modality in MODALITIES:
            counts[modality] += prepared.vectors[modality][index] is not None
        if all(count >= MIN_ENROLL_WINDOWS for count in counts.values()) or len(chosen) == MAX_ENROLL_WINDOWS:
            break
    return chosen


def build_profiles(model, prepared, by_actor, config):
    profiles, failures = {}, []
    for actor, slot in by_actor.items():
        chosen = enrollment_choice(prepared, slot["enroll"])
        vectors = {m: [prepared.vectors[m][i] for i in chosen] for m in MODALITIES}
        try:
            profiles[actor] = enroll_vectors(model, vectors, len(chosen), config)
        except InsufficientEnrollment:
            failures.append(actor)
    return profiles, failures


def window_scores(model, prepared, profiles, config):
    """Scores for every (probe window, claimed actor) pair."""
    cache = {}
    for actor, profile in profiles.items():
        for index, window in enumerate(prepared.windows):
            if window.trial <= 5:
                continue
            vectors = {m: prepared.vectors[m][index] for m in MODALITIES}
            cache[(index, actor)] = score_vectors(model, profile, prepared.evidence[index], vectors, config)[0]
    return cache


def binary_metrics(cache, prepared, policy):
    genuine, impostor, total = [], [], 0
    for (index, actor), value in cache.items():
        total += 1
        if value is None:
            continue
        (genuine if prepared.windows[index].actor == actor else impostor).append(value)
    genuine, impostor = np.asarray(genuine), np.asarray(impostor)
    labels = np.r_[np.ones(len(genuine)), np.zeros(len(impostor))]
    scores = np.r_[genuine, impostor]
    far, tpr, _ = roc_curve(labels, scores)
    frr = 1 - tpr
    at = int(np.argmin(np.abs(far - frr)))
    return {
        "genuine_windows": len(genuine), "impostor_windows": len(impostor),
        "coverage": float((len(genuine) + len(impostor)) / total) if total else 0.,
        "auc": float(roc_auc_score(labels, scores)), "eer": float((far[at] + frr[at]) / 2),
        "genuine_flagged_suspicious": float(np.mean(genuine < policy.suspicious_below)),
        "impostor_flagged_suspicious": float(np.mean(impostor < policy.suspicious_below)),
        "impostor_accepted_genuine_like": float(np.mean(impostor >= policy.genuine_at)),
    }


def replay(scores, policy, handover=None, *, spacing=WINDOW_SECONDS):
    """Run the live session tracker. Returns the window index of the first restriction, or None."""
    tracker = SessionTracker(policy)
    for position, value in enumerate(scores):
        if tracker.observe(position * spacing, value) == "suspicious":
            return position
    return None


def session_metrics(cache, prepared, by_actor, profiles, policy, *, spacing=WINDOW_SECONDS,
                    all_intruders=False):
    genuine_locks, genuine_sessions, genuine_windows = 0, 0, 0
    detections, delays, takeovers, early_alarms = 0, [], 0, 0
    for owner in profiles:
        own = [cache[(i, owner)] for i in by_actor[owner]["probe"]]
        genuine_sessions += 1
        genuine_windows += len(own)
        genuine_locks += replay(own, policy, spacing=spacing) is not None
        prefix = [cache[(i, owner)] for i in by_actor[owner]["first_probe_trial"]]
        for other in (by_actor if all_intruders else profiles):
            if other == owner:
                continue
            intruder = [cache[(i, owner)] for i in by_actor[other]["probe"]]
            lock = replay(prefix + intruder, policy, spacing=spacing)
            takeovers += 1
            if lock is not None and lock < len(prefix):
                early_alarms += 1
            elif lock is not None:
                detections += 1
                delays.append((lock - len(prefix)) * spacing + WINDOW_SECONDS)
    hours = genuine_windows * WINDOW_SECONDS / 3600
    return {
        "genuine_sessions": genuine_sessions, "genuine_active_minutes": round(genuine_windows * WINDOW_SECONDS / 60, 1),
        "false_restriction_rate": genuine_locks / genuine_sessions,
        "false_restrictions_per_active_hour": genuine_locks / hours if hours else None,
        "takeover_sessions": takeovers, "detection_rate": detections / takeovers,
        "restricted_before_handover": early_alarms / takeovers,
        "median_detection_seconds": median(delays) if delays else None,
        "p90_detection_seconds": float(np.quantile(delays, .9)) if delays else None,
    }


def evaluate(model, prepared, config, policy):
    by_actor = actor_indexes(prepared)
    profiles, failures = build_profiles(model, prepared, by_actor, config)
    cache = window_scores(model, prepared, profiles, config)
    return {"actors": len(by_actor), "failed_to_enroll": len(failures),
            "windows": binary_metrics(cache, prepared, policy),
            "sessions": session_metrics(cache, prepared, by_actor, profiles, policy)}


def statistical_baseline(prepared, policy):
    """The previous decision model (robust diagonal distance), replayed on the same windows."""
    baseline = PersonalBrowserModel()
    by_actor = actor_indexes(prepared)
    vectors = [baseline.feature_vector(window.recording)[0] for window in prepared.windows]
    profiles = {}
    for actor, slot in by_actor.items():
        usable = [i for i in slot["enroll"] if vectors[i] is not None][:MAX_ENROLL_WINDOWS]
        if len(usable) >= 5:
            profiles[actor] = baseline.enroll([prepared.windows[i].recording for i in usable])
    cache = {}
    for actor, profile in profiles.items():
        for index, window in enumerate(prepared.windows):
            if window.trial > 5:
                cache[(index, actor)] = baseline.infer(window.recording, profile)[0] if vectors[index] is not None else None
    return {"actors": len(by_actor), "failed_to_enroll": len(by_actor) - len(profiles),
            "windows": binary_metrics(cache, prepared, policy),
            "sessions": session_metrics(cache, prepared, by_actor, profiles, policy)}


def objective(result, max_genuine_flag_rate):
    """Maximize takeover detection while keeping genuine windows rarely flagged.

    The constraint uses window-level genuine flag rate, which has ten times more
    samples than the session-level false-restriction rate on twelve actors.
    """
    windows, sessions = result["windows"], result["sessions"]
    feasible = windows["genuine_flagged_suspicious"] <= max_genuine_flag_rate
    delay = sessions["median_detection_seconds"] or math.inf
    if not feasible:
        return (False, -windows["genuine_flagged_suspicious"], 0.)
    return (True, sessions["detection_rate"] - sessions["false_restriction_rate"], -delay)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--data", type=Path, default=Path("data/raw/kmt"))
    parser.add_argument("--model", type=Path, default=Path("models/browser-human-kmt"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--max-genuine-flag-rate", type=float, default=.05,
                        help="Largest share of genuine calibration windows allowed below the suspicious cutoff")
    args = parser.parse_args()
    model = load_model(args.model)
    splits, fingerprint = groups_from_kmt(args.data, 2026, prepare=trial_windows)
    if model.calibration and fingerprint != json.loads((args.model / "manifest.json").read_text())["dataset_sha256"]:
        raise SystemExit("The KMT files do not match the dataset the model was trained on.")
    calibration = prepare(model, splits["calibration"])
    test = prepare(model, splits["test"])

    population = replace(DEFAULT_CONFIG, personal_k=1e9, floor_spreads=0.)
    grid = []
    for k, floor, key_weight, low in itertools.product((None, 1., 1.5, 2., 3.), (.5, 1., 1.5), (1., 2., 3.),
                                                       (.34, .38, .42, .46)):
        if k is None and floor != .5:
            continue
        config = replace(population if k is None else DEFAULT_CONFIG, personal_k=1e9 if k is None else k,
                         floor_spreads=0. if k is None else floor,
                         weights=(("keyboard", key_weight), ("pointer", 1.)))
        # Keep the original calibration experiment reproducible.
        policy = RiskPolicy(history_size=4, suspicious_below=low, genuine_at=round(low + .14, 2))
        result = evaluate(model, calibration, config, policy)
        grid.append(({"personal_k": k, "floor_spreads": None if k is None else floor, "keyboard_weight": key_weight,
                      "suspicious_below": low}, config, policy, result))
    chosen = max(grid, key=lambda item: objective(item[3], args.max_genuine_flag_rate))
    best_population = max((item for item in grid if item[0]["personal_k"] is None),
                          key=lambda item: objective(item[3], args.max_genuine_flag_rate))
    default_policy = RiskPolicy()
    report = {
        "schema": "cadence-live-pipeline-evaluation-v1",
        "dataset": "KMT 10.17632/fnf8b85kr6.1 (true_data only)", "dataset_sha256": fingerprint,
        "model_id": model.id, "split_seed": 2026,
        "protocol": __doc__.split("\n\n")[1],
        "selection": {"split": "calibration (12 actors)", "max_genuine_flag_rate": args.max_genuine_flag_rate,
                      "chosen": chosen[0], "chosen_calibration_result": chosen[3],
                      "best_population_threshold": best_population[0],
                      "grid_size": len(grid)},
        "held_out_test": {
            "chosen_pipeline": evaluate(model, test, chosen[1], chosen[2]),
            "population_threshold_pipeline": evaluate(model, test, best_population[1], best_population[2]),
            "shipped_defaults": evaluate(model, test, DEFAULT_CONFIG, default_policy),
            # Judged with the provisional cutoffs it shipped with, not the new defaults.
            "previous_statistical_model": statistical_baseline(
                test, RiskPolicy(history_size=4, suspicious_below=.42, genuine_at=.56)),
        },
        "limitations": [
            "KMT owners were recorded in one sitting. Cross-day drift is not measured.",
            "KMT is a fixed card-entry form, not free text in a browser.",
            "Impostors are other actors' genuine trials, not deliberate imitation.",
            "Twelve calibration and sixteen test actors give wide uncertainty on every rate.",
            "Session replays reuse each owner's probe windows across all takeover pairs.",
        ],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=1) + "\n")
    print(json.dumps({"chosen": chosen[0], "test": report["held_out_test"]}, indent=1))


if __name__ == "__main__":
    main()
