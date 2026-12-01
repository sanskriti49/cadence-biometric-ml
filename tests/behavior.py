"""Seeded synthetic capture windows for exercising code paths.

These are not behavioral data and say nothing about accuracy. Accuracy is
measured on human KMT recordings by research/evaluate_live_pipeline.py.
"""
import math
import random

from ml.cadence.events import Recording

STYLES = {
    "owner": {"dwell": (95, 12), "gap": (165, 35), "speed": 1.0, "curve": .15},
    "other": {"dwell": (55, 25), "gap": (330, 120), "speed": 2.6, "curve": 1.2},
}


def window(style="owner", seed=0, *, keys=40, moves=80, seconds=14.0):
    rng = random.Random(f"{style}:{seed}")
    profile = STYLES[style]
    keyboard, at = [], 200.
    for _ in range(keys):
        dwell = max(20., rng.gauss(*profile["dwell"]))
        if at + dwell > seconds * 1000:
            break
        keyboard.append({"start_ms": round(at, 3), "end_ms": round(at + dwell, 3)})
        at += max(30., rng.gauss(*profile["gap"]))
    pointer, t, x, y, heading = [], 100., .3, .5, 0.
    for _ in range(moves):
        t += rng.uniform(26, 60)
        if t > seconds * 1000:
            break
        heading += rng.gauss(0, profile["curve"])
        step = .012 * profile["speed"] * rng.uniform(.5, 1.5)
        x = min(.98, max(.02, x + step * math.cos(heading)))
        y = min(.98, max(.02, y + step * math.sin(heading)))
        pointer.append({"at_ms": round(t, 3), "x": round(x, 5), "y": round(y, 5), "kind": "move"})
    return Recording.model_validate({"schema_version": "browser-timing-v1", "keyboard": keyboard, "pointer": pointer})


def windows(style="owner", count=6, start=0, **kwargs):
    return [window(style, seed, **kwargs) for seed in range(start, start + count)]
