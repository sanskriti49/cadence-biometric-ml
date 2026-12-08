"""Attack evaluation: baseline Cadence 1.0 decisions versus the anti-spoofing pipeline.

    python -m research.evaluate_attacks --output research/evidence/attack-evaluation.json

Everything runs through the deployed functions: ``ml.cadence.scoring`` (score,
candidate, commit), ``ml.cadence.liveness`` (assess) and
``ml.cadence.policy`` (the session transition). Behavior comes from the seeded
simulator in ``research/attack_sim.py``.

SIMULATED DATA. Rates here measure attack *mechanics* (does a replay get
caught, how far can poisoning move a profile) on simulated people. They are not
accuracy on real people and must not be quoted as such. Replay-matching
constants were chosen on simulated users 0-11; this script reports users 20-39
only (participant-level separation).

Baseline means the decisions of ``main`` before this change: window score and
policy only, exact-digest replay rejection within 24 hours, a note save allowed
on fresh behavioral evidence alone, and adaptation of 5% toward every window
scoring at least 0.75.
"""
import argparse
from dataclasses import replace
import json
from pathlib import Path
from statistics import median
from time import perf_counter

import numpy as np
from sklearn.metrics import roc_curve
import torch

from ml.cadence import liveness as L
from ml.cadence.model import load_model
from ml.cadence.policy import WINDOW_SECONDS, RiskPolicy, SessionTracker
from ml.cadence.scoring import DEFAULT_CONFIG, Profile, candidate, commit, drift, enroll, score
from research import attack_sim as S

TEST_USERS = range(20, 40)
ENROLL = 8
HISTORY = 24
POLICY = RiskPolicy()
STRESS = replace(DEFAULT_CONFIG, adapt_min_score=.6)


def legacy_adapt(profile, window, config=DEFAULT_CONFIG):
    """Adaptation as shipped in main: every window scoring >= 0.75 moves the centroids 5%, without bound."""
    if window.score is None or window.score < config.adapt_min_score:
        return profile
    centroids = dict(profile.centroids)
    for modality, vector in window.vectors.items():
        if vector is None or centroids.get(modality) is None or modality not in window.modalities:
            continue
        moved = (1 - config.adapt_rate) * torch.tensor(centroids[modality], dtype=torch.float64) \
            + config.adapt_rate * vector.double()
        centroids[modality] = (moved / moved.norm()).tolist()
    return Profile(profile.model_id, centroids, profile.thresholds, profile.consistency, profile.windows,
                   profile.adaptations + 1, profile.anchor)


class Target:
    def __init__(self, model, user):
        self.user = user
        self.person = S.person(user)
        base = user * 10_000
        self.enrollment = S.windows(self.person, range(base, base + ENROLL))
        self.live = S.windows(self.person, range(base + 100, base + 100 + HISTORY))
        self.probes = S.windows(self.person, range(base + 500, base + 512))
        self.later = S.windows(S.drifted(self.person, user), range(base + 600, base + 612))
        self.profile = enroll(model, self.enrollment)
        self.history = [L.sketch(w) for w in self.enrollment + self.live]


def judge(model, target, recording, history=None):
    """Baseline and hardened outcome of one window."""
    result = score(model, target.profile, recording)
    live = L.assess(recording, target.history if history is None else history, recording.untrusted_events)
    observation = POLICY.observation(result.score)
    return {"score": result.score, "observation": observation, "liveness": live.verdict, "flags": live.flags,
            "baseline_flagged": observation == "suspicious",
            # "doubt" withholds evidence and adaptation but is not a flag against the user.
            "hardened_flagged": observation == "suspicious" or live.verdict in ("fail", "suspect"),
            "baseline_evidence": observation in ("genuine_like", "uncertain"),
            "hardened_evidence": observation in ("genuine_like", "uncertain") and live.verdict == "pass"}


def session(outcomes, prefix, hardened):
    """Replay a session through the policy; returns seconds from the first attack window to restriction."""
    tracker = SessionTracker(POLICY)
    for index, item in enumerate(outcomes):
        at = index * WINDOW_SECONDS
        if hardened and item["liveness"] == "fail":
            state = "suspicious"
        else:
            value = 0. if hardened and item["liveness"] == "suspect" and item["score"] is not None else item["score"]
            if hardened and item["liveness"] == "suspect" and value is None:
                value = 0.
            state = tracker.observe(at, value)
        if state == "suspicious":
            return max(0, (index - prefix + 1)) * WINDOW_SECONDS if index >= prefix else -1
    return None


def rate(values):
    values = list(values)
    return round(float(np.mean(values)), 4) if values else None


def eer(genuine, impostor):
    labels = np.r_[np.ones(len(genuine)), np.zeros(len(impostor))]
    values = np.r_[genuine, impostor]
    fpr, tpr, _ = roc_curve(labels, values)
    index = int(np.argmin(np.abs(fpr - (1 - tpr))))
    return round(float((fpr[index] + 1 - tpr[index]) / 2), 4)


def attacks_for(target, others, seed):
    p = target.person
    attacker = others[seed % len(others)].person
    src = target.enrollment[:2] + target.live[-2:]
    return {
        "ordinary_impostor": [S.window(o.person, 90_000 + seed * 100 + i) for i, o in enumerate(others)],
        "imitation_half": S.windows(S.imitator(attacker, p, .5), range(70_000 + seed * 100, 70_000 + seed * 100 + 8)),
        "imitation_full": S.windows(S.imitator(attacker, p, 1.), range(71_000 + seed * 100, 71_000 + seed * 100 + 8)),
        "replay_exact_after_24h": src,
        "replay_shifted": [S.shifted(r) for r in src],
        "replay_rescaled": [S.scaled(r, f) for r, f in zip(src, (.88, 1.12, .93, 1.07))],
        "replay_jitter_2ms": [S.jittered(r, 2, i) for i, r in enumerate(src)],
        "replay_jitter_5ms": [S.jittered(r, 5, i) for i, r in enumerate(src)],
        "replay_jitter_10ms": [S.jittered(r, 10, i) for i, r in enumerate(src)],
        "replay_jitter_20ms": [S.jittered(r, 20, i) for i, r in enumerate(src)],
        "replay_spliced": [S.spliced(a, b) for a, b in zip(src, src[1:] + src[:1])],
        "replay_dropped_events": [S.dropped(r, .2, i) for i, r in enumerate(src)],
        "replay_rotated_pointer": [S.rotated(r) for r in src],
        "bot_constant": [S.bot("constant", seed)],
        "bot_uniform": [S.bot("uniform", seed * 10 + i) for i in range(3)],
        "bot_statistical_mimic": [S.bot("mimic", seed * 10 + i, p) for i in range(4)],
        "injected_events": [S.window(attacker, 80_000 + seed).model_copy(update={"untrusted_events": 5})],
    }


def window_level(model, targets):
    genuine, impostor, rows = [], [], {}
    genuine_live = []
    for index, target in enumerate(targets):
        for recording in target.probes + target.later:
            item = judge(model, target, recording)
            genuine_live.append(item)
            if item["score"] is not None:
                genuine.append(item["score"])
        others = [t for t in targets if t is not target]
        for name, recordings in attacks_for(target, others, index).items():
            for recording in recordings:
                item = judge(model, target, recording)
                rows.setdefault(name, []).append(item)
                if name == "ordinary_impostor" and item["score"] is not None:
                    impostor.append(item["score"])
    threshold = POLICY.suspicious_below
    summary = {
        "genuine_windows": len(genuine_live),
        "eer_window_score": eer(genuine, impostor),
        "frr_baseline": rate(i["baseline_flagged"] for i in genuine_live),
        "frr_hardened": rate(i["hardened_flagged"] for i in genuine_live),
        "genuine_liveness_false_positives": rate(i["liveness"] != "pass" for i in genuine_live),
        "far_ordinary_baseline": rate(not i["baseline_flagged"] for i in rows["ordinary_impostor"]),
        "far_ordinary_hardened": rate(not i["hardened_flagged"] for i in rows["ordinary_impostor"]),
        "flag_threshold": threshold,
    }
    attacks = {}
    for name, items in rows.items():
        exact_within_day = name == "replay_exact_after_24h"
        attacks[name] = {
            "windows": len(items),
            "accepted_baseline": rate(not i["baseline_flagged"] for i in items),
            "accepted_hardened": rate(not i["hardened_flagged"] for i in items),
            "fresh_evidence_baseline": rate(i["baseline_evidence"] for i in items),
            "fresh_evidence_hardened": rate(i["hardened_evidence"] for i in items),
            "liveness_fail": rate(i["liveness"] == "fail" for i in items),
            "mean_score": rate(i["score"] for i in items if i["score"] is not None),
            **({"note": "byte-identical within 24 hours is refused by both (digest); this row is an older copy"}
               if exact_within_day else {}),
        }
    return summary, attacks, rows


def session_level(model, targets):
    """Owner works for two windows, then the attacker continues for ten (2.5 minutes)."""
    out = {}
    genuine_restricted = {"baseline": 0, "hardened": 0}
    for index, target in enumerate(targets):
        owner = [judge(model, target, r) for r in target.probes + target.later]
        for mode in ("baseline", "hardened"):
            genuine_restricted[mode] += session(owner, len(owner), mode == "hardened") is not None
        others = [t for t in targets if t is not target]
        for name, recordings in attacks_for(target, others, index).items():
            if name in ("ordinary_impostor",):
                recordings = recordings[:10]
            attack = [judge(model, target, r) for r in (recordings * 10)[:10]]
            for mode in ("baseline", "hardened"):
                delay = session(owner[:2] + attack, 2, mode == "hardened")
                bucket = out.setdefault(name, {}).setdefault(mode, [])
                bucket.append(delay)
    sessions = {}
    for name, modes in out.items():
        sessions[name] = {}
        for mode, delays in modes.items():
            caught = [d for d in delays if d is not None and d >= 0]
            sessions[name][mode] = {"sessions": len(delays), "restricted": rate(d is not None for d in delays),
                                    "median_seconds_to_restriction": median(caught) if caught else None}
    return {"owner_sessions": len(targets), "owner_sessions_restricted": genuine_restricted,
            "takeovers": sessions}


def poisoning(model, targets, windows=400, config=DEFAULT_CONFIG):
    """Gradual poisoning with a score oracle (worst case for both pipelines).

    The attacker starts from windows indistinguishable from the owner (as if
    they had a generator of the owner's rhythm that evades replay matching)
    and moves toward their own rhythm, advancing after every window that was
    adapted on and backing off otherwise. In main, the API returned each
    window's score, so this feedback was available. The hardened API no longer
    returns scores; the simulation grants the oracle anyway.

    Hardened worst case: every qualifying candidate is committed, as if the
    owner verified the passkey after every six. The baseline adapts on every
    window scoring >= 0.75, as main did.
    """
    rows = []
    for index, target in enumerate(targets[:12]):
        attacker = targets[(index + 7) % len(targets)].person
        profiles = {"baseline": target.profile, "hardened": target.profile, "none": target.profile}
        progress = {"baseline": 0., "hardened": 0.}
        staged = []
        for step in range(windows):
            for mode in ("baseline", "hardened"):
                blend = S.imitator(target.person, attacker, progress[mode], fine=1.)
                recording = S.window(blend, 300_000 + index * 1000 + step)
                result = score(model, profiles[mode], recording)
                if mode == "baseline":
                    adapted = result.score is not None and result.score >= config.adapt_min_score
                    profiles[mode] = legacy_adapt(profiles[mode], result, config)
                else:
                    item = candidate(profiles[mode], result, config)
                    adapted = item is not None
                    if item:
                        staged.append(item)
                    if len(staged) >= config.adapt_max_candidates:
                        profiles[mode], _ = commit(profiles[mode], staged, config)
                        staged = []
                progress[mode] = min(1., progress[mode] + .03) if adapted else max(0., progress[mode] - .01)
        natural = S.windows(attacker, range(400_000 + index * 100, 400_000 + index * 100 + 12))
        owner = target.probes
        row = {}
        for mode, profile in profiles.items():
            attacker_scores = [score(model, profile, r).score for r in natural]
            owner_scores = [score(model, profile, r).score for r in owner]
            row[mode] = {
                "attacker_accepted": rate(s is not None and s >= POLICY.suspicious_below for s in attacker_scores),
                "attacker_genuine_like": rate(s is not None and s >= POLICY.genuine_at for s in attacker_scores),
                "owner_flagged": rate(s is not None and s < POLICY.suspicious_below for s in owner_scores),
                "min_cosine_to_enrollment": round(min(drift(replace(profile, anchor=target.profile.anchor)).values()),
                                                  4),
            }
            tracker_target = [{"score": s, "liveness": "pass"} for s in attacker_scores[:10]]
            row[mode]["attacker_session_restricted"] = session(tracker_target, 0, False) is not None
            row[mode]["campaign_progress"] = progress.get(mode, 0.)
        rows.append(row)
    summary = {}
    for mode in ("none", "baseline", "hardened"):
        summary[mode] = {key: rate(row[mode][key] for row in rows)
                         for key in ("attacker_accepted", "attacker_genuine_like", "owner_flagged",
                                     "min_cosine_to_enrollment", "attacker_session_restricted",
                                     "campaign_progress")}
    return {"targets": len(rows), "campaign_windows": windows, "summary": summary}


def genuine_drift(model, targets, config=DEFAULT_CONFIG):
    """Does bounded, passkey-committed adaptation still follow a real owner who changes slowly?"""
    rows = {"none": [], "baseline": [], "hardened": []}
    for index, target in enumerate(targets[:12]):
        later = S.drifted(target.person, 1000 + index, amount=.18)
        profiles = {mode: target.profile for mode in rows}
        staged = []
        for step in range(60):
            recording = S.window(later, 500_000 + index * 1000 + step)
            result = score(model, profiles["baseline"], recording)
            profiles["baseline"] = legacy_adapt(profiles["baseline"], result, config)
            result = score(model, profiles["hardened"], recording)
            item = candidate(profiles["hardened"], result, config)
            if item:
                staged.append(item)
            if len(staged) >= config.adapt_max_candidates:
                profiles["hardened"], _ = commit(profiles["hardened"], staged, config)
                staged = []
        final = S.windows(later, range(600_000 + index * 100, 600_000 + index * 100 + 20))
        for mode, profile in profiles.items():
            rows[mode].extend(score(model, profile, r).score < POLICY.suspicious_below for r in final)
    return {mode: {"owner_windows_flagged_after_drift": rate(values)} for mode, values in rows.items()}


def latency(model, targets):
    target = targets[0]
    history = target.history + [L.sketch(w) for w in S.windows(target.person, range(700_000, 700_000 + 96))]
    probes = S.windows(target.person, range(800_000, 800_040))
    score_ms, live_ms = [], []
    for recording in probes:
        start = perf_counter()
        score(model, target.profile, recording)
        score_ms.append((perf_counter() - start) * 1000)
        start = perf_counter()
        L.assess(recording, history)
        live_ms.append((perf_counter() - start) * 1000)
    q = lambda values, p: round(float(np.quantile(values, p)), 1)  # noqa: E731
    return {"history_sketches": len(history), "score_ms_p50": q(score_ms, .5), "score_ms_p95": q(score_ms, .95),
            "liveness_ms_p50": q(live_ms, .5), "liveness_ms_p95": q(live_ms, .95)}


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--model", default="models/browser-human-kmt")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    torch.set_num_threads(1)
    model = load_model(args.model)
    targets = [Target(model, user) for user in TEST_USERS]
    summary, attacks, _ = window_level(model, targets)
    report = {
        "data": "SIMULATED (research/attack_sim.py); attack mechanics only, not real-world accuracy",
        "users": {"replay_constants_selected_on": "simulated users 0-11", "reported": "simulated users 20-39"},
        "model": args.model,
        "windows": summary,
        "attacks": attacks,
        "sessions": session_level(model, targets),
        "poisoning": poisoning(model, targets),
        "genuine_drift": genuine_drift(model, targets),
        # With the shipped 0.75 adaptation threshold almost no simulated window qualifies, so the
        # adaptation paths are also exercised with the threshold lowered to 0.6 for BOTH pipelines.
        "stress_adapt_min_score_0_6": {
            "poisoning": poisoning(model, targets, config=STRESS),
            "genuine_drift": genuine_drift(model, targets, config=STRESS),
        },
        "adaptation_eligible_share_of_genuine_windows": rate(
            score(model, t.profile, r).score >= DEFAULT_CONFIG.adapt_min_score for t in targets for r in t.probes),
        "latency": latency(model, targets),
    }
    text = json.dumps(report, indent=2)
    if args.output:
        args.output.write_text(text + "\n")
    print(text)


if __name__ == "__main__":
    main()
