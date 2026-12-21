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


def _series_flags(dwell, interval, turn, distance, untrusted_events=0):
    flags = []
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
    if len(distance) >= MIN_MOVES:
        straight = float(np.mean(np.abs(np.sin(turn)) < LINEAR_TURN))
        if straight >= LINEAR_SHARE and _cv(distance) < CONSTANT_CV:
            flags.append("scripted_pointer_path")
    if untrusted_events:
        flags.append("untrusted_events")
    return flags


def scripted_flags(recording, untrusted_events=0):
    dwell, interval = keyboard_series(recording)
    turn, _, distance = pointer_series(recording)
    return _series_flags(dwell, interval, turn, distance, untrusted_events)


# -- replay sketches -----------------------------------------------------------

def _sketch_from_series(dwell, interval, turn, relative):
    keys = [[round(float(d), 2), None if math.isnan(g) else round(float(g), 2)]
            for d, g in zip(dwell[:SKETCH_KEYS], interval[:SKETCH_KEYS])]
    moves = [[round(float(t), 4), round(float(s), 4)] for t, s in zip(turn[:SKETCH_MOVES], relative[:SKETCH_MOVES])]
    return {"v": SKETCH_VERSION, "k": keys, "p": moves}


def sketch(recording):
    """A compact timing sketch kept (encrypted, short-lived) to recognize replays.

    It holds hold times, press intervals and pointer turning/step geometry,
    never key identities or screen positions.
    """
    dwell, interval = keyboard_series(recording)
    turn, relative, _ = pointer_series(recording)
    return _sketch_from_series(dwell, interval, turn, relative)


def _key_arrays(item):
    cached = item.get("_ka")
    if cached is not None:
        return cached
    rows = item.get("k") or []
    if not rows:
        return None
    raw = np.asarray([[row[0], np.nan if row[1] is None else row[1]] for row in rows], dtype=np.float64)
    dwell = np.log(np.maximum(raw[:, 0], 1e-3))
    interval = np.log(np.maximum(raw[:, 1], 1e-3))
    return dwell, interval


def _pointer_arrays(item):
    rows = item.get("p") or []
    if not rows:
        return None
    arr = np.asarray(rows, dtype=np.float64).reshape(-1, 2)
    return arr[:, 0], arr[:, 1]


def _centered(values):
    finite = values[np.isfinite(values)]
    return values - (np.median(finite) if len(finite) else 0.)


def _stack(parts, gap):
    """Concatenate per-window columns with NaN separators so no run crosses two windows."""
    if not parts:
        return np.zeros(0, dtype=np.float64)
    total = sum(len(part) for part in parts) + gap * len(parts)
    out = np.full(total, np.nan, dtype=np.float64)
    pos = 0
    for part in parts:
        n = len(part)
        out[pos:pos + n] = part
        pos += n + gap
    return out


def _sorted_finite_index(values):
    """Return ``(sorted_values, original_indices)`` for finite elements of ``values``."""
    valid = np.flatnonzero(np.isfinite(values))
    if not len(valid):
        return np.zeros(0, dtype=np.float64), np.zeros(0, dtype=np.intp)
    subset = values[valid]
    order = np.argsort(subset, kind="mergesort")
    return subset[order], valid[order]


def _range_pairs(probe, sorted_values, orig_cols, raw_target, tolerance, batch_filter=None):
    """Yield exact ``(row, col)`` pairs with ``|probe[row] - raw_target[col]| <= tolerance``.

    Uses binary search on ``sorted_values`` with a tiny floating-point pad, then
    re-checks the exact inequality on the candidate subset (plus optional
    ``batch_filter(rows, cols)``) so peak memory stays bounded even for dense
    matches and results remain bit-for-bit identical to dense broadcasting.
    """
    if not len(probe) or not len(sorted_values):
        return np.zeros(0, dtype=np.intp), np.zeros(0, dtype=np.intp)
    pad = tolerance * 1e-12 + 1e-15
    los = np.searchsorted(sorted_values, probe - tolerance - pad, side="left")
    his = np.searchsorted(sorted_values, probe + tolerance + pad, side="right")
    out_rows = []
    out_cols = []
    step = 8
    for start in range(0, len(probe), step):
        stop = min(len(probe), start + step)
        r_chunks = []
        c_chunks = []
        for row in range(start, stop):
            if not np.isfinite(probe[row]):
                continue
            lo = int(los[row])
            hi = int(his[row])
            if hi > lo:
                cols = orig_cols[lo:hi]
                r_chunks.append(np.full(hi - lo, row, dtype=np.intp))
                c_chunks.append(cols)
        if not r_chunks:
            continue
        rows = np.concatenate(r_chunks)
        cols = np.concatenate(c_chunks)
        keep = np.abs(probe[rows] - raw_target[cols]) <= tolerance
        if not keep.all():
            rows = rows[keep]
            cols = cols[keep]
        if not len(rows):
            continue
        if batch_filter is not None:
            rows, cols = batch_filter(rows, cols)
            if not len(rows):
                continue
        out_rows.append(rows)
        out_cols.append(cols)
    if not out_rows:
        return np.zeros(0, dtype=np.intp), np.zeros(0, dtype=np.intp)
    return np.concatenate(out_rows), np.concatenate(out_cols)


def _runs_sparse(rows, cols, count, length):
    """Probe rows covered by a diagonal run of at least ``length`` matching (row, col) pairs."""
    covered = np.zeros(count, dtype=bool)
    if len(rows) < length:
        return covered
    diagonal = cols - rows
    # Pack (diagonal, row) into a single int64 when rows fit in 16 bits: 1D np.sort is
    # much faster than two-key np.lexsort with identical lexicographic order.
    if count < 65_536:
        offset = int(diagonal.min())
        keys = ((diagonal - offset) << 16) | rows
        keys.sort()
        s_diag = keys >> 16
        s_rows = keys & 0xFFFF
    else:
        order = np.lexsort((rows, diagonal))
        s_diag = diagonal[order]
        s_rows = rows[order]
    starts = np.empty(len(s_rows), dtype=bool)
    starts[0] = True
    starts[1:] = (s_diag[1:] != s_diag[:-1]) | (s_rows[1:] != s_rows[:-1] + 1)
    run = np.cumsum(starts) - 1
    covered[s_rows[np.bincount(run)[run] >= length]] = True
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


def _preparse_history(history):
    """Extract reusable numpy arrays once per sketch (accepts raw dicts or pre-parsed tuples)."""
    if isinstance(history, PreparedHistory):
        return history
    key_raw = []
    key_centered = []
    ptr_raw = []
    for item in history:
        ka = _key_arrays(item)
        if ka is not None:
            key_raw.append(ka)
            key_centered.append((_centered(ka[0]), _centered(ka[1])))
        pa = _pointer_arrays(item)
        if pa is not None and len(pa[0]) >= POINTER_RUN:
            ptr_raw.append(pa)
    return PreparedHistory(history, key_raw, key_centered, ptr_raw)


def parse_sketch(item):
    """Pre-parse one decrypted replay sketch dict into compact float64 numpy arrays.

    Returns ``(key_raw, key_centered, ptr_raw, seq_entry)`` with zero Python
    lists retained, so cached historical sketches are stacked in milliseconds
    without re-parsing on every incoming window.
    """
    ka = _key_arrays(item)
    kc = (_centered(ka[0]), _centered(ka[1])) if ka is not None else None
    pa = _pointer_arrays(item)
    rows = item.get("k") or []
    seq = None
    if len(rows) >= 25:
        arr = np.asarray(rows[1:], dtype=np.float64)
        csum = np.empty((len(arr) + 1, 2), dtype=np.float64)
        csum[0] = 0.0
        np.cumsum(arr, axis=0, out=csum[1:])
        seq = (arr, csum)
    return (ka, kc, pa, seq)


def prepare_parsed_history(parsed_items, *, key_run=KEY_RUN, pointer_run=POINTER_RUN):
    """Build a :class:`PreparedHistory` directly from cached :func:`parse_sketch` tuples."""
    key_raw = []
    key_centered = []
    ptr_raw = []
    seq_rows = []
    for ka, kc, pa, seq in parsed_items:
        if ka is not None:
            key_raw.append(ka)
            key_centered.append(kc)
        if pa is not None and len(pa[0]) >= pointer_run:
            ptr_raw.append(pa)
        if seq is not None:
            seq_rows.append(seq)
    return PreparedHistory(bool(parsed_items), key_raw, key_centered, ptr_raw,
                           key_run=key_run, pointer_run=pointer_run, seq_rows=seq_rows)


class PreparedHistory:
    """Pre-stacked, sorted replay-sketch indices for fast repeated comparisons.

    Stores only timing/turning geometry already decoded for one request or
    bounded in-memory cache; never holds key identities or positions.
    """

    def __init__(self, raw_history, key_raw, key_centered, ptr_raw, *, key_run=KEY_RUN, pointer_run=POINTER_RUN,
                 seq_rows=None):
        self.has_history = bool(raw_history)
        self.key_run = key_run
        self.pointer_run = pointer_run
        # Keyboard stacks (raw and tempo-centered) with sorted dwell indices
        self.key_indices = []
        for parts in (key_raw, key_centered):
            if parts:
                dwell = _stack([item[0] for item in parts], key_run)
                interval = _stack([item[1] for item in parts], key_run)
                s_dwell, c_dwell = _sorted_finite_index(dwell)
                self.key_indices.append((dwell, interval, s_dwell, c_dwell))
            else:
                self.key_indices.append(None)
        # Pointer stack with sorted step index
        if ptr_raw:
            turn = _stack([item[0] for item in ptr_raw], pointer_run)
            step = _stack([item[1] for item in ptr_raw], pointer_run)
            s_step, c_step = _sorted_finite_index(step)
            self.ptr_index = (turn, step, s_step, c_step)
        else:
            self.ptr_index = None
        # Pre-parsed keyboard (dwell, interval) rows for aligned sequence matching
        if seq_rows is not None:
            self.seq_rows = seq_rows
        else:
            self.seq_rows = []
            for item in raw_history:
                rows = item.get("k") or []
                if len(rows) >= 25:
                    arr = np.asarray(rows[1:], dtype=np.float64)
                    csum = np.empty((len(arr) + 1, 2), dtype=np.float64)
                    csum[0] = 0.0
                    np.cumsum(arr, axis=0, out=csum[1:])
                    self.seq_rows.append((arr, csum))


def prepare_history(history, *, key_run=KEY_RUN, pointer_run=POINTER_RUN):
    """Build a :class:`PreparedHistory` once so many windows avoid re-parsing/sorting."""
    if isinstance(history, PreparedHistory) and history.key_run == key_run and history.pointer_run == pointer_run:
        return history
    return prepare_parsed_history([parse_sketch(item) for item in history], key_run=key_run, pointer_run=pointer_run)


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
    prepared = prepare_history(history, key_run=key_run, pointer_run=pointer_run)
    keys = _key_arrays(probe)
    if keys is not None and len(keys[0]) >= 2 * key_run and prepared.key_indices[0] is not None:
        covered = np.zeros(len(keys[0]), dtype=bool)
        tolerances = [max(MIN_KEY_TOLERANCE, min(key_tolerance, KEY_TOLERANCE_SPREAD * _spread(column)))
                      for column in keys]
        tol0, tol1 = tolerances
        for transform, idx_entry in zip((lambda values: values, _centered), prepared.key_indices):
            if idx_entry is None:
                continue
            dwell, interval, s_dwell, c_dwell = idx_entry
            p_dwell = transform(keys[0])
            p_interval = transform(keys[1])

            def filter_interval(rows, cols, _p_int=p_interval, _h_int=interval, _tol=tol1):
                diff = np.abs(_p_int[rows] - _h_int[cols])
                keep = np.isnan(diff) | (diff <= _tol)
                return rows[keep], cols[keep]

            rows, cols = _range_pairs(p_dwell, s_dwell, c_dwell, dwell, tol0, batch_filter=filter_interval)
            covered |= _runs_sparse(rows, cols, len(p_dwell), key_run)
        result["keyboard"] = float(covered.mean())
    probe_ptr = _pointer_arrays(probe)
    if probe_ptr is not None and len(probe_ptr[0]) >= 2 * pointer_run and prepared.ptr_index is not None:
        probe_turn, probe_step = probe_ptr
        turn, step, s_step, c_step = prepared.ptr_index
        rows_exact_list, cols_exact_list = [], []
        rows_mir_list, cols_mir_list = [], []

        two_pi_minus_tol = 2 * np.pi - turn_tolerance

        def filter_turn(rows, cols):
            pt_r = probe_turn[rows]
            ht_c = turn[cols]
            ad = np.abs(pt_r - ht_c)
            keep_e = (ad <= turn_tolerance) | (ad >= two_pi_minus_tol)
            if keep_e.any():
                rows_exact_list.append(rows[keep_e])
                cols_exact_list.append(cols[keep_e])
            am = np.abs(pt_r + ht_c)
            keep_m = (am <= turn_tolerance) | (am >= two_pi_minus_tol)
            if keep_m.any():
                rows_mir_list.append(rows[keep_m])
                cols_mir_list.append(cols[keep_m])
            return np.zeros(0, dtype=np.intp), np.zeros(0, dtype=np.intp)

        _range_pairs(probe_step, s_step, c_step, step, step_tolerance, batch_filter=filter_turn)
        covered = np.zeros(len(probe_turn), dtype=bool)
        if rows_exact_list:
            covered |= _runs_sparse(np.concatenate(rows_exact_list), np.concatenate(cols_exact_list),
                                    len(probe_turn), pointer_run)
        if rows_mir_list:
            covered |= _runs_sparse(np.concatenate(rows_mir_list), np.concatenate(cols_mir_list),
                                    len(probe_turn), pointer_run)
        result["pointer"] = float(covered.mean())
    return result


def matches_keyboard_sequence(probe, history):
    """Check for an aligned copy using both timing shape and millisecond error."""
    rows = probe["k"]
    if len(rows) < 25:
        return False
    # Skip the first press, which has no preceding interval in a sketch.
    values = np.asarray(rows[1:], dtype=np.float64)
    count = len(values)
    val_mean = values.mean(axis=0)
    center = values - val_mean
    scale = np.linalg.norm(center, axis=0)
    if not np.all(scale > 0):
        return False
    rms_sq_limit = (24.0 * 24.0) * count
    if isinstance(history, PreparedHistory):
        candidates = history.seq_rows
    else:
        candidates = []
        for previous in history:
            prev_rows = previous.get("k") or []
            if len(prev_rows) <= count:
                continue
            arr = np.asarray(prev_rows[1:], dtype=np.float64)
            csum = np.vstack((np.zeros((1, 2), dtype=np.float64), np.cumsum(arr, axis=0)))
            candidates.append((arr, csum))
    for prior, csum in candidates:
        if len(prior) < count:
            continue
        # Necessary condition by Jensen's inequality: |mean(seg) - mean(val)| <= 24 on both columns.
        seg_means = (csum[count:] - csum[:-count]) / count
        keep = np.all(np.abs(seg_means - val_mean) <= 24.0 + 1e-9, axis=1)
        if not keep.any():
            continue
        for idx in np.flatnonzero(keep):
            seg = prior[idx:idx + count]
            diff = seg - values
            if float(np.sum(diff[:, 0] * diff[:, 0])) > rms_sq_limit:
                continue
            if float(np.sum(diff[:, 1] * diff[:, 1])) > rms_sq_limit:
                continue
            centered = seg - seg_means[idx]
            d0 = float(np.linalg.norm(centered[:, 0])) * float(scale[0])
            if d0 <= 0 or float(np.dot(centered[:, 0], center[:, 0])) / d0 < 0.72:
                continue
            d1 = float(np.linalg.norm(centered[:, 1])) * float(scale[1])
            if d1 <= 0 or float(np.dot(centered[:, 1], center[:, 1])) / d1 < 0.92:
                continue
            return True
    return False


def assess(recording, history=(), untrusted_events=0, *, precomputed_sketch=None):
    """Combine scripted-timing flags with replay coverage into one verdict."""
    dwell, interval = keyboard_series(recording)
    turn, relative, distance = pointer_series(recording)
    flags = _series_flags(dwell, interval, turn, distance, untrusted_events)
    has_history = history.has_history if isinstance(history, PreparedHistory) else bool(history)
    probe = None
    if has_history:
        probe = precomputed_sketch if precomputed_sketch is not None else _sketch_from_series(
            dwell, interval, turn, relative)
    replay = replay_coverage(probe, history) if has_history else {}
    if max(replay.values(), default=0.) >= REPLAY_FAIL:
        flags.append("replay")
    elif has_history and matches_keyboard_sequence(probe, history):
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
