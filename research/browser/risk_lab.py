"""Research-only comparison of session decisions on ordered windows."""
import argparse
from collections import defaultdict, deque
from pathlib import Path
import random

import numpy as np

from research.browser.representations import quantiles
from research.browser.study import write_new

POLICIES = ("single", "two_of_three", "decay_hysteresis")


def trajectory(windows, policy):
    history = deque(maxlen=3)
    risk = 0.
    previous = False
    output = []
    for observation in windows:
        if observation != "insufficient":
            history.append(observation)
        if policy == "single":
            active = observation == "suspicious"
        elif policy == "two_of_three":
            active = history.count("suspicious") >= 2
        else:
            if observation != "insufficient":
                risk = .65 * risk + .35 * (observation == "suspicious")
            active = risk >= (.30 if previous else .55)
        output.append({"observation": observation, "state": bool(active),
                       "prompt": bool(active and not previous)})
        previous = active
    return output


def compare(sessions):
    summary = {}
    for policy in POLICIES:
        false_sessions = detected = 0
        delays, prompts = [], []
        genuine_count = impostor_count = 0
        for windows, takeover_index in sessions:
            predicted = trajectory(windows, policy)
            cut = len(windows) if takeover_index is None else takeover_index
            if cut:
                genuine_count += 1
                false_sessions += any(point["prompt"] for point in predicted[:cut])
            prompts.append(sum(point["prompt"] for point in predicted))
            if takeover_index is not None:
                impostor_count += 1
                first = next((i for i in range(cut, len(predicted)) if predicted[i]["prompt"]), None)
                if first is not None:
                    detected += 1
                    delays.append(first - cut + 1)
        summary[policy] = {"genuine_prefixes": genuine_count, "impostor_suffixes": impostor_count,
                           "false_prompt_prefixes": int(false_sessions),
                           "new_prompt_after_switch": int(detected), "delay_windows": quantiles(delays),
                           "prompts_per_session": float(np.mean(prompts)) if prompts else None}
    return summary


def recorded_windows(rows, templates, score, usable, threshold):
    """Keep consented playback separated by session and claimed account."""
    ordered = defaultdict(list)
    for row in rows:
        if row.phase == "probe" and row.group and row.window_index is not None:
            value = score(templates.get(row.account, []), row) if (
                templates.get(row.account) and usable(row)
            ) else None
            observation = ("insufficient" if value is None else
                           "genuine_like" if value >= threshold else "suspicious")
            ordered[row.group, row.account].append((row.window_index, row.genuine, observation))
    sessions = []
    for series in ordered.values():
        prepared = sorted(series)
        if len(prepared) < 2 or len({entry[1] for entry in prepared}) != 1:
            continue  # A changed-actor scenario requires its own registered labels.
        sessions.append(([row[2] for row in prepared], None if prepared[0][1] else 0))
    return {"repeat_ordered_segments": len(sessions), "policies": compare(sessions)} if sessions else {}


def simulation(seed, size):
    rng = random.Random(seed)
    alphabet = ["genuine_like", "suspicious", "insufficient"]
    sessions = []
    for _ in range(size):
        genuine = rng.choices(alphabet, weights=[.88, .06, .06], k=12)
        impostor = rng.choices(alphabet, weights=[.20, .65, .15], k=12)
        sessions.append((genuine + impostor, 12))
        sessions.append((rng.choices(alphabet, weights=[.88, .06, .06], k=24), None))
    windows, step = sessions[0]
    return {"evidence": "scripted-simulation", "seed": seed, "synthetic_sequences": len(sessions),
            "assumed_outcome_weights": {"genuine": [.88, .06, .06], "impostor": [.20, .65, .15]},
            "summary": compare(sessions),
            "first_sequence": {"takeover_index": step, **{policy: trajectory(windows, policy) for policy in POLICIES}}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=1213)
    parser.add_argument("--scenarios", type=int, default=500)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.scenarios < 1:
        parser.error("provide at least one scenario")
    write_new(args.output, simulation(args.seed, args.scenarios))


if __name__ == "__main__":
    main()
