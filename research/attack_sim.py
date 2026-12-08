"""Seeded behavioral simulator for attack experiments.

This is SIMULATED data. It is used to exercise attack mechanics (replay,
synthetic input, imitation of aggregate statistics, profile poisoning) against
the deployed scoring, liveness and adaptation code. Absolute error rates on it
say nothing about accuracy on real people; those come from the KMT evaluation
(research/evaluate_live_pipeline.py) and a browser study.

Each simulated person has:

* keyboard: a base hold time and press interval, per-key-class hold offsets and
  per-key-pair interval offsets (the fine rhythm an imitator cannot perceive),
  log-normal noise and occasional pauses;
* pointer: aimed strokes with a minimum-jerk speed profile, personal speed,
  curvature and stroke duration, sampled at display frame times and rounded to
  whole CSS pixels.

Timestamps are rounded to 0.1 ms (Chrome's ``performance.now`` resolution).
"""
from dataclasses import dataclass, replace
import math
import random

import numpy as np

from ml.cadence.events import Recording

CLASSES = 28
WINDOW_MS = 15_000
SCREEN = 1600.


@dataclass(frozen=True)
class Person:
    dwell: float            # ms, median hold
    dwell_sd: float         # log sd
    interval: float         # ms, median press-to-press
    interval_sd: float      # log sd
    pause: float            # probability of a pause before a key
    key_offsets: tuple      # per class, log hold offsets
    pair_offsets: tuple     # CLASSES x CLASSES, log interval offsets
    speed: float            # viewport fraction per second
    curve: float            # stroke bow, fraction of stroke length
    stroke_ms: float        # typical stroke duration
    tremor: float           # px


def person(seed):
    rng = np.random.default_rng([2026, seed])
    return Person(
        dwell=float(rng.uniform(70, 140)), dwell_sd=float(rng.uniform(.12, .25)),
        interval=float(rng.uniform(150, 320)), interval_sd=float(rng.uniform(.18, .35)),
        pause=float(rng.uniform(.02, .08)),
        key_offsets=tuple(rng.normal(0, .18, CLASSES).round(4)),
        pair_offsets=tuple(map(tuple, rng.normal(0, .25, (CLASSES, CLASSES)).round(4))),
        speed=float(rng.uniform(.35, 1.2)), curve=float(rng.uniform(.03, .3)),
        stroke_ms=float(rng.uniform(350, 1100)), tremor=float(rng.uniform(.2, 1.2)),
    )


def drifted(base, seed, amount=.1):
    """The same person on another day: slower or faster, with slightly changed fine rhythm."""
    rng = np.random.default_rng([7, seed])
    tempo = math.exp(rng.normal(0, amount))
    return replace(base, dwell=base.dwell * math.exp(rng.normal(0, amount / 2)), interval=base.interval * tempo,
                   key_offsets=tuple(np.add(base.key_offsets, rng.normal(0, amount / 2, CLASSES)).round(4)),
                   pair_offsets=tuple(map(tuple, np.add(base.pair_offsets,
                                                        rng.normal(0, amount, (CLASSES, CLASSES))).round(4))),
                   speed=base.speed * math.exp(rng.normal(0, amount)))


def imitator(attacker, target, strength=1.0, fine=.2):
    """An attacker who studied the target: matches aggregate tempo and spread, copies little fine rhythm."""
    mix = lambda a, b, w: a + (b - a) * w  # noqa: E731
    logmix = lambda a, b, w: math.exp(mix(math.log(a), math.log(b), w))  # noqa: E731
    return replace(
        attacker,
        dwell=logmix(attacker.dwell, target.dwell, strength), dwell_sd=mix(attacker.dwell_sd, target.dwell_sd, strength),
        interval=logmix(attacker.interval, target.interval, strength),
        interval_sd=mix(attacker.interval_sd, target.interval_sd, strength),
        pause=mix(attacker.pause, target.pause, strength),
        key_offsets=tuple(np.add(np.multiply(attacker.key_offsets, 1 - fine * strength),
                                 np.multiply(target.key_offsets, fine * strength)).round(4)),
        pair_offsets=tuple(map(tuple, np.add(np.multiply(attacker.pair_offsets, 1 - fine * strength),
                                             np.multiply(target.pair_offsets, fine * strength)).round(4))),
        speed=logmix(attacker.speed, target.speed, strength), curve=mix(attacker.curve, target.curve, strength),
        stroke_ms=logmix(attacker.stroke_ms, target.stroke_ms, strength),
    )


def text(rng, length):
    """Key classes of free text: words of 2 to 8 letters separated by the space class (0)."""
    classes = []
    while len(classes) < length:
        classes.extend(int(c) for c in rng.integers(1, CLASSES, rng.integers(2, 9)))
        classes.append(0)
    return classes[:length]


def keyboard(p, rng, until=WINDOW_MS - 300, start=None):
    at = rng.uniform(50, 400) if start is None else start
    classes = text(rng, 200)
    keys = []
    for index, cls in enumerate(classes):
        hold = p.dwell * math.exp(p.key_offsets[cls] + rng.normal(0, p.dwell_sd))
        hold = min(max(hold, 18.), 480.)
        if at + hold > until:
            break
        keys.append((round(at, 1), round(at + hold, 1)))
        nxt = classes[index + 1] if index + 1 < len(classes) else 0
        gap = p.interval * math.exp(p.pair_offsets[cls][nxt] + rng.normal(0, p.interval_sd))
        if rng.random() < p.pause:
            gap += rng.uniform(300, 650)
        at += min(max(gap, 35.), 990.)
    return keys


def pointer(p, rng, until=WINDOW_MS - 200):
    frame = 1000 / 60
    t = rng.uniform(40, 500)
    x, y = rng.uniform(.2, .8), rng.uniform(.2, .5)
    points = []
    while t < until:
        duration = p.stroke_ms * math.exp(rng.normal(0, .25))
        length = p.speed * duration / 1000 * math.exp(rng.normal(0, .2))
        heading = rng.uniform(0, 2 * math.pi)
        tx = min(.95, max(.05, x + length * math.cos(heading)))
        ty = min(.6, max(.05, y + length * math.sin(heading)))
        bow = p.curve * rng.normal(1, .3) * (1 if rng.random() < .5 else -1)
        nx, ny = -(ty - y), tx - x
        begin = math.ceil(t / frame) * frame
        steps = max(3, int(duration / frame))
        for step in range(1, steps + 1):
            s = step / steps
            progress = 10 * s ** 3 - 15 * s ** 4 + 6 * s ** 5
            px = x + (tx - x) * progress + nx * bow * math.sin(math.pi * progress)
            py = y + (ty - y) * progress + ny * bow * math.sin(math.pi * progress)
            px += rng.normal(0, p.tremor) / SCREEN
            py += rng.normal(0, p.tremor) / SCREEN
            at = begin + step * frame + rng.normal(0, .3)
            if at >= until:
                break
            points.append((round(at, 1), round(min(1, max(0, px)) * SCREEN) / SCREEN,
                           round(min(1, max(0, py)) * SCREEN) / SCREEN))
        x, y, t = tx, ty, begin + duration + rng.uniform(150, 900)
    # The browser capture keeps moves at least 24 ms apart.
    kept = []
    for point in points:
        if not kept or point[0] - kept[-1][0] >= 24:
            kept.append(point)
    return kept


def recording(keys, points):
    return Recording.model_validate({
        "schema_version": "browser-timing-v1",
        "keyboard": [{"start_ms": float(a), "end_ms": float(b)} for a, b in keys],
        "pointer": [{"at_ms": float(t), "x": float(x), "y": float(y), "kind": "move"} for t, x, y in points]})


def window(p, seed, *, typing=True, moving=True):
    rng = np.random.default_rng([11, seed])
    return recording(keyboard(p, rng) if typing else [], pointer(p, rng) if moving else [])


def windows(p, seeds, **kwargs):
    return [window(p, seed, **kwargs) for seed in seeds]


# -- replay modifications ------------------------------------------------------

def _clean(keys, points):
    keys = sorted(keys)
    keys = [k for i, k in enumerate(keys) if 0 <= k[0] <= k[1] <= WINDOW_MS + 200 and (i == 0 or k[0] > keys[i - 1][0])]
    points = [pt for i, pt in enumerate(points) if 0 <= pt[0] <= WINDOW_MS + 200
              and (i == 0 or pt[0] > points[i - 1][0])]
    return recording(keys, points)


def parts(rec):
    return ([(k.start_ms, k.end_ms) for k in rec.keyboard], [(p.at_ms, p.x, p.y) for p in rec.pointer])


def shifted(rec, ms=137.3):
    keys, points = parts(rec)
    return _clean([(a + ms, b + ms) for a, b in keys], [(t + ms, x, y) for t, x, y in points])


def scaled(rec, factor):
    keys, points = parts(rec)
    return _clean([(round(a * factor, 1), round(b * factor, 1)) for a, b in keys],
                  [(round(t * factor, 1), x, y) for t, x, y in points])


def jittered(rec, sd_ms, seed=0):
    rng = random.Random(seed)
    keys, points = parts(rec)
    out = []
    for a, b in keys:
        a2 = a + rng.gauss(0, sd_ms)
        out.append((round(a2, 1), round(max(a2 + 5, b + rng.gauss(0, sd_ms)), 1)))
    pts = [(round(t + rng.gauss(0, sd_ms / 4), 1), x + rng.gauss(0, .0004), y + rng.gauss(0, .0004))
           for t, x, y in points]
    pts = [(t, min(1, max(0, x)), min(1, max(0, y))) for t, x, y in pts]
    return _clean(out, pts)


def spliced(first, second):
    """First half of one window followed by the second half of another, retimed to be contiguous."""
    a_keys, a_points = parts(first)
    b_keys, b_points = parts(second)
    half = WINDOW_MS / 2
    keys = [k for k in a_keys if k[1] < half] + [k for k in b_keys if k[0] >= half]
    points = [p for p in a_points if p[0] < half] + [p for p in b_points if p[0] >= half]
    return _clean(keys, points)


def dropped(rec, share=.2, seed=0):
    rng = random.Random(seed)
    keys, points = parts(rec)
    return _clean([k for k in keys if rng.random() > share], [p for p in points if rng.random() > share])


def rotated(rec, angle=.7):
    keys, points = parts(rec)
    c, s = math.cos(angle), math.sin(angle)
    return _clean(keys, [(t, min(1, max(0, .5 + (x - .5) * c - (y - .3) * s)),
                          min(1, max(0, .3 + (x - .5) * s + (y - .3) * c))) for t, x, y in points])


# -- synthetic bots ------------------------------------------------------------

def bot(kind, seed, target=None):
    """Scripted input.

    constant  fixed hold and interval, straight constant-speed pointer path
    uniform   i.i.d. uniform timings, straight interpolated strokes
    mimic     log-normal timings with the target's measured aggregate statistics, human-like strokes
    """
    rng = np.random.default_rng([13, seed])
    keys, points = [], []
    if kind == "constant":
        at = 100.
        while at + 90 < WINDOW_MS - 300:
            keys.append((at, at + 90.))
            at += 180.
        t, x = 100., .2
        while t < WINDOW_MS - 300 and x < .95:
            points.append((t, x, .4))
            t, x = t + 33.3, x + .004
    elif kind == "uniform":
        at = 100.
        while True:
            hold = rng.uniform(60, 120)
            if at + hold > WINDOW_MS - 300:
                break
            keys.append((round(at, 1), round(at + hold, 1)))
            at += rng.uniform(120, 300)
        t = 100.
        while t < WINDOW_MS - 600:
            x0, y0, x1, y1 = rng.uniform(.1, .9, 4)
            for step in range(1, 21):
                points.append((round(t, 1), x0 + (x1 - x0) * step / 20, (y0 + (y1 - y0) * step / 20) * .6))
                t += 33.3
            t += rng.uniform(100, 400)
    elif kind == "mimic":
        flat = replace(target, key_offsets=(0.,) * CLASSES, pair_offsets=((0.,) * CLASSES,) * CLASSES)
        keys = keyboard(flat, rng)
        points = pointer(replace(target, curve=target.curve * rng.uniform(.5, 1.5)), rng)
    else:
        raise ValueError(kind)
    return _clean(keys, points)
