"""Anti-spoofing checks that run beside the behavioral model.

Client data is untrusted. Every check here is computed on the server from the
submitted timings alone, and none of them can *prove* that a human produced a
window. They only make specific cheap attacks fail:

* **Scripted timing.** Synthetic input from a script or an automation tool
  usually has near-constant key holds, near-constant rhythm, impossible speed,
  or perfectly straight pointer paths at constant speed. Human typing and
  pointing do not.
* **Replay.** The exact-digest check in the repository only catches a
  byte-identical resubmission. ``replay_coverage`` also catches recordings
  that were shifted in time, rescaled, lightly jittered, trimmed or spliced
  together from earlier windows, by finding long runs of near-identical
  consecutive timings against the user's recently seen windows (sketches).
* **Injected events.** The browser reports how many untrusted (script
  dispatched) input events it saw. A non-zero count is suspicious. A zero count
  proves nothing, because the client controls it.

Verdicts: ``fail`` restricts the session for a high-confidence copy;
``suspect`` contributes one low-confidence vote; ``doubt`` withholds evidence
and adaptation without adding a vote; ``pass`` lets the model score decide.

A statistical generator that samples fresh timings from the owner's own
distribution passes all of these checks. That attack is bounded by the
authorization rules (the passkey), not by this module; see
docs/THREAT_MODEL.md.
"""
from dataclasses import dataclass, field
import math

import numpy as np

SKETCH_VERSION = 1
SKETCH_KEYS = 96
SKETCH_MOVES = 96

# Scripted-timing limits. Deliberately far outside observed human behavior, so
# that a flag is strong evidence: human key-hold and press-interval
# coefficients of variation are typically 0.2 to 0.6.
MIN_KEYS = 12
MIN_MOVES = 20
CONSTANT_CV = 0.05
SUPERHUMAN_MEDIAN_INTERVAL_MS = 35
LINEAR_TURN = 1e-3
LINEAR_SHARE = 0.9

# Replay matching. Selected on 12 calibration users of the attack simulation
# (research/evaluate_attacks.py) for zero genuine false positives at both
# levels, then checked once on held-out simulated users.
KEY_TOLERANCE = 0.14       # largest log-ratio tolerance on hold time and press interval (about 15%)
KEY_TOLERANCE_SPREAD = 0.45  # ... and at most this share of the window's own robust log spread,
MIN_KEY_TOLERANCE = 0.04     # so very consistent typists do not match their own unrelated windows
KEY_RUN = 6
TURN_TOLERANCE = 0.03      # radians
STEP_TOLERANCE = 0.08      # tolerance on the log ratio of consecutive pointer steps
POINTER_RUN = 8
REPLAY_FAIL = 0.8          # share of a window copied from earlier windows: a replay
REPLAY_SUSPECT = 0.4       # partial copy (keyboard only): never genuine evidence, never adapts the profile
# Smooth pointer strokes resemble each other in short stretches, so partial pointer
# matches are too common in genuine use to act on. Only near-complete copies count.

SCRIPTED_FLAGS = frozenset({"constant_key_hold", "constant_key_rhythm", "superhuman_typing",
                            "scripted_pointer_path"})
SUSPECT_FLAGS = SCRIPTED_FLAGS | {"untrusted_events"}


@dataclass
class Liveness:
    verdict: str = "pass"                 # pass | doubt | suspect | fail
    flags: list = field(default_factory=list)
    replay: dict = field(default_factory=dict)  # modality -> share of the window copied from earlier windows

    def public(self):
        return {"verdict": self.verdict, "flags": sorted(self.flags),
                "replay": {name: round(value, 3) for name, value in self.replay.items()}}


def _cv(values):
    values = np.asarray(values, dtype=np.float64)
    mean = values.mean()
    return float(values.std() / mean) if mean > 0 else 0.


def keyboard_series(recording):
    """Hold time and press-to-press interval (ms) of each key; the first interval is NaN."""
    keys = [(key.start_ms, key.end_ms) for key in recording.keyboard if 0 < key.end_ms - key.start_ms <= 1000]
    if not keys:
        return np.zeros(0), np.zeros(0)
    keys = np.asarray(keys, dtype=np.float64)
    dwell = keys[:, 1] - keys[:, 0]
    interval = np.r_[np.nan, np.diff(keys[:, 0])]
    return dwell, interval


def pointer_series(recording):
    """Turning angle (rad) and log ratio of consecutive step sizes, per moving step."""
    points = np.asarray([(p.at_ms, p.x, p.y) for p in recording.pointer], dtype=np.float64).reshape(-1, 3)
    if len(points) < 3:
        return np.zeros(0), np.zeros(0), np.zeros(0)
    steps = np.diff(points, axis=0)
    distance = np.hypot(steps[:, 1], steps[:, 2])
    moving = (steps[:, 0] >= 12) & (distance > 1e-6)
    steps, distance = steps[moving], distance[moving]
    if len(steps) < 3:
        return np.zeros(0), np.zeros(0), np.zeros(0)
    heading = np.arctan2(steps[:, 2], steps[:, 1])
    turn = np.angle(np.exp(1j * np.diff(heading)))
    # Ratio of consecutive step sizes: unchanged by moving, rescaling, cropping or splicing a path.
    relative = np.diff(np.log(distance))
    return turn, relative, distance


def scripted_flags(recording, untrusted_events=0):
    flags = []
    dwell, interval = keyboard_series(recording)
    if len(dwell) >= MIN_KEYS:
        gaps = interval[1:]
        gaps = gaps[(gaps >= 1) & (gaps <= 1000)]
        if _cv(dwell) < CONSTANT_CV:
            flags.append("constant_key_hold")
        if len(gaps) >= MIN_KEYS - 2:
            if _cv(gaps) < CONSTANT_CV:
                flags.append("constant_key_rhythm")
            if float(np.median(gaps)) < SUPERHUMAN_MEDIAN_INTERVAL_MS:
                flags.append("superhuman_typing")
    turn, _, distance = pointer_series(recording)
    if len(distance) >= MIN_MOVES:
        straight = float(np.mean(np.abs(np.sin(turn)) < LINEAR_TURN))
        if straight >= LINEAR_SHARE and _cv(distance) < CONSTANT_CV:
            flags.append("scripted_pointer_path")
    if untrusted_events:
        flags.append("untrusted_events")
    return flags


# -- replay sketches -----------------------------------------------------------

def sketch(recording):
    """A compact timing sketch kept (encrypted, short-lived) to recognize replays.

    It holds hold times, press intervals and pointer turning/step geometry,
    never key identities or screen positions.
    """
    dwell, interval = keyboard_series(recording)
    turn, relative, _ = pointer_series(recording)
    keys = [[round(float(d), 2), None if math.isnan(g) else round(float(g), 2)]
            for d, g in zip(dwell[:SKETCH_KEYS], interval[:SKETCH_KEYS])]
    moves = [[round(float(t), 4), round(float(s), 4)] for t, s in zip(turn[:SKETCH_MOVES], relative[:SKETCH_MOVES])]
    return {"v": SKETCH_VERSION, "k": keys, "p": moves}


def _key_arrays(item):
    rows = item.get("k") or []
    if not rows:
        return None
    dwell = np.log(np.maximum(np.asarray([row[0] for row in rows], dtype=np.float64), 1e-3))
    interval = np.log(np.maximum(np.asarray([np.nan if row[1] is None else row[1] for row in rows],
                                            dtype=np.float64), 1e-3))
    return dwell, interval


def _centered(values):
    finite = values[np.isfinite(values)]
    return values - (np.median(finite) if len(finite) else 0.)


def _stack(parts, gap):
    """Concatenate per-window columns with NaN separators so no run crosses two windows."""
    pad = np.full(gap, np.nan)
    return np.concatenate([np.concatenate((part, pad)) for part in parts]) if parts else np.zeros(0)


def _runs_sparse(rows, cols, count, length):
    """Probe rows covered by a diagonal run of at least ``length`` matching (row, col) pairs."""
    covered = np.zeros(count, dtype=bool)
    if len(rows) < length:
        return covered
    diagonal = cols - rows
    order = np.lexsort((rows, diagonal))
    rows, diagonal = rows[order], diagonal[order]
    starts = np.r_[True, (np.diff(diagonal) != 0) | (np.diff(rows) != 1)]
    run = np.cumsum(starts) - 1
    covered[rows[np.bincount(run)[run] >= length]] = True
    return covered


def _runs(match, length):
    """Rows of a boolean match matrix covered by a diagonal run of at least ``length`` matches."""
    rows, cols = np.nonzero(match)
    return _runs_sparse(rows, cols, match.shape[0], length)


def _spread(values):
    """Robust standard deviation (MAD based) of finite values."""
    finite = values[np.isfinite(values)]
    return float(1.4826 * np.median(np.abs(finite - np.median(finite)))) if len(finite) >= 4 else 0.


def _close(a, b, tolerance, missing=False):
    difference = np.abs(a[:, None] - b[None, :])
    if missing:
        # The first press of a window has no interval: compare its hold time only.
        return np.where(np.isnan(difference), True, difference <= tolerance)
    return difference <= tolerance


def replay_coverage(probe, history, *, key_tolerance=KEY_TOLERANCE, turn_tolerance=TURN_TOLERANCE,
                    step_tolerance=STEP_TOLERANCE, key_run=KEY_RUN, pointer_run=POINTER_RUN):
    """Share of the probe's keys and pointer steps that repeat earlier windows.

    A row counts as copied when it lies in a run of ``key_run`` (keyboard) or
    ``pointer_run`` (pointer) consecutive near-identical values against any
    earlier sketch, either as recorded or after removing a global tempo or
    scale change. Pointer steps are compared by turning angle and relative
    step size, so rotating, mirroring, moving or rescaling a path does not
    hide it. Returns ``{modality: share}`` for modalities with enough events.
    """
    result = {}
    keys = _key_arrays(probe)
    stored = [arrays for arrays in map(_key_arrays, history) if arrays is not None]
    if keys is not None and len(keys[0]) >= 2 * key_run and stored:
        covered = np.zeros(len(keys[0]), dtype=bool)
        tolerances = [max(MIN_KEY_TOLERANCE, min(key_tolerance, KEY_TOLERANCE_SPREAD * _spread(column)))
                      for column in keys]
        for transform in (lambda values: values, _centered):
            dwell = _stack([transform(item[0]) for item in stored], key_run)
            interval = _stack([transform(item[1]) for item in stored], key_run)
            # Separators are NaN hold times, which never match.
            match = _close(transform(keys[0]), dwell, tolerances[0]) & _close(
                transform(keys[1]), interval, tolerances[1], missing=True)
            covered |= _runs(match, key_run)
        result["keyboard"] = float(covered.mean())
    moves = probe.get("p") or []
    others = [item.get("p") for item in history if len(item.get("p") or []) >= pointer_run]
    if len(moves) >= 2 * pointer_run and others:
        probe_turn, probe_step = (np.asarray(column, dtype=np.float64) for column in zip(*moves))
        turn = _stack([np.asarray([row[0] for row in rows], dtype=np.float64) for rows in others], pointer_run)
        step = _stack([np.asarray([row[1] for row in rows], dtype=np.float64) for rows in others], pointer_run)
        rows, cols = np.nonzero(_close(probe_step, step, step_tolerance))
        difference = probe_turn[rows] - turn[cols]
        mirrored = probe_turn[rows] + turn[cols]
        covered = np.zeros(len(moves), dtype=bool)
        for value in (difference, mirrored):  # as recorded, and mirrored
            keep = np.abs((value + np.pi) % (2 * np.pi) - np.pi) <= turn_tolerance
            covered |= _runs_sparse(rows[keep], cols[keep], len(moves), pointer_run)
        result["pointer"] = float(covered.mean())
    return result


def matches_keyboard_sequence(probe, history):
    """Check for an aligned copy using both timing shape and millisecond error."""
    rows = probe["k"]
    if len(rows) < 25:
        return False
    # Skip the first press, which has no preceding interval in a sketch.
    values = np.asarray(rows[1:], dtype=float)
    count = len(values)
    center = values - values.mean(axis=0)
    scale = np.linalg.norm(center, axis=0)
    if not np.all(scale > 0):
        return False
    for previous in history:
        rows = previous.get("k") or []
        if len(rows) <= count:
            continue
        prior = np.asarray(rows[1:], dtype=float)
        segments = np.lib.stride_tricks.sliding_window_view(prior, count, axis=0).transpose(0, 2, 1)
        centered = segments - segments.mean(axis=1, keepdims=True)
        denom = np.linalg.norm(centered, axis=1) * scale
        correlation = np.divide((centered * center).sum(axis=1), denom,
                                out=np.zeros_like(denom), where=denom > 0)
        rms_error = np.sqrt(np.mean((segments - values) ** 2, axis=1))
        if np.any(np.all((correlation >= [.72, .92]) & (rms_error <= 24.), axis=1)):
            return True
    return False


def assess(recording, history=(), untrusted_events=0):
    """Combine scripted-timing flags with replay coverage into one verdict."""
    flags = scripted_flags(recording, untrusted_events)
    probe = sketch(recording) if history else None
    replay = replay_coverage(probe, history) if history else {}
    if max(replay.values(), default=0.) >= REPLAY_FAIL:
        flags.append("replay")
    elif history and matches_keyboard_sequence(probe, history):
        flags.extend(("replay", "aligned_keyboard_replay"))
    elif replay.get("keyboard", 0.) >= REPLAY_SUSPECT:
        flags.append("partial_replay")
    if "replay" in flags:
        verdict = "fail"
    elif any(flag in SUSPECT_FLAGS for flag in flags):
        verdict = "suspect"
    elif flags:
        verdict = "doubt"
    else:
        verdict = "pass"
    return Liveness(verdict, flags, replay)


def mutual_replay(recordings):
    """Liveness for a batch submitted together (enrollment): each window against the others."""
    sketches = [sketch(recording) for recording in recordings]
    return [assess(recording, sketches[:index] + sketches[index + 1:]) for index, recording in enumerate(recordings)]
