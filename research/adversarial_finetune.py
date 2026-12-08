"""Shadow experiment: does training with imitation hard negatives make the encoder harder to imitate?

    python -m research.adversarial_finetune --output research/evidence/imitation-hardening.json

The KMT recordings were not available when this was run, so both arms are
fine-tuned from the shipped keyboard encoder on SIMULATED people
(research/attack_sim.py, users 100-159) and evaluated on simulated users 20-39,
which neither arm sees. The two arms differ in one thing only:

* control: triplets with ordinary negatives (another person's window) and
  batch-hard mining;
* imitation: the same, plus targeted-imitation negatives, i.e. another person
  who has matched the anchor's tempo, spread and pauses (``attack_sim.imitator``),
  and realistic positive perturbations (another day's drift).

Neither result is shipped. An encoder fitted to a simulator would learn the
simulator. The point is to test the training recipe so it can be rerun on KMT
(and browser data) and promoted only if it holds there.
"""
import argparse
import json
from pathlib import Path
import random

import numpy as np
from sklearn.metrics import roc_curve
import torch
from torch.nn import functional as F

from ml.cadence.model import embed, extract, load_model, padded, reference, similarity
from research import attack_sim as S

TRAIN = range(100, 160)
TEST = range(20, 40)


def features(recordings):
    return [row for row in (extract(r)["keyboard"] for r in recordings) if row is not None]


def train_pool(seed_base=0):
    pool = {}
    for user in TRAIN:
        person = S.person(user)
        rng = random.Random(user)
        others = [S.person(o) for o in rng.sample([u for u in TRAIN if u != user], 4)]
        pool[user] = {
            "genuine": features(S.windows(person, range(user * 1000, user * 1000 + 10))
                                + S.windows(S.drifted(person, user), range(user * 1000 + 50, user * 1000 + 54))),
            "imitation": features([S.window(S.imitator(other, person, rng.uniform(.6, 1.)), user * 1000 + 100 + i)
                                   for i, other in enumerate(others * 2)]),
        }
    return pool


def batch_loss(model, pool, rng, imitation, size=32, margin=.3):
    users = rng.sample(list(pool), size)
    anchors, positives, negatives = [], [], []
    for user in users:
        a, p = rng.sample(pool[user]["genuine"], 2)
        anchors.append(a.values)
        positives.append(p.values)
        if imitation and rng.random() < .5:
            negatives.append(rng.choice(pool[user]["imitation"]).values)
        else:
            other = rng.choice([u for u in users if u != user])
            negatives.append(rng.choice(pool[other]["genuine"]).values)
    a, p, n = (model(*padded(rows)) for rows in (anchors, positives, negatives))
    positive = 1 - (a * p).sum(1)
    # Batch-hard: the closest of the given negative and every other anchor's positive.
    cross = 1 - a @ p.T
    cross = cross.masked_fill(torch.eye(len(users), dtype=torch.bool), float("inf"))
    negative = torch.minimum(1 - (a * n).sum(1), cross.min(1).values)
    return F.relu(positive - negative + margin).mean()


def finetune(base, pool, imitation, steps=400, seed=7):
    model = base.__class__("keyboard")
    model.load_state_dict(base.state_dict())
    model.train()
    optimizer = torch.optim.Adam(model.temporal.parameters(), lr=5e-4)
    optimizer.add_param_group({"params": model.head.parameters()})
    rng = random.Random(seed)
    torch.manual_seed(seed)
    for _ in range(steps):
        optimizer.zero_grad()
        loss = batch_loss(model, pool, rng, imitation)
        loss.backward()
        optimizer.step()
    return model.eval().requires_grad_(False)


def evaluate(model):
    genuine, impostor, imitation = [], [], []
    people = {u: S.person(u) for u in TEST}
    for user, person in people.items():
        enrolled = [v for v in embed(model, features(S.windows(person, range(user * 10_000, user * 10_000 + 8))))
                    if v is not None]
        centroid = reference(enrolled)
        probe = lambda rows: [similarity(v, centroid) for v in embed(model, features(rows)) if v is not None]  # noqa
        genuine += probe(S.windows(person, range(user * 10_000 + 500, user * 10_000 + 512))
                         + S.windows(S.drifted(person, user), range(user * 10_000 + 600, user * 10_000 + 612)))
        others = [p for u, p in people.items() if u != user]
        impostor += probe([S.window(o, 90_000 + user * 100 + i) for i, o in enumerate(others)])
        attacker = people[TEST[(TEST.index(user) + 1) % len(TEST)]]
        imitation += probe(S.windows(S.imitator(attacker, person, 1.), range(71_000 + user * 100,
                                                                             71_000 + user * 100 + 8)))
    labels = np.r_[np.ones(len(genuine)), np.zeros(len(impostor))]
    fpr, tpr, cut = roc_curve(labels, np.r_[genuine, impostor])
    index = int(np.argmin(np.abs(fpr - (1 - tpr))))
    threshold = float(np.quantile(genuine, .05))  # 5% of genuine windows rejected
    return {"eer_ordinary": round(float((fpr[index] + 1 - tpr[index]) / 2), 4),
            "imitation_accepted_at_5pct_frr": round(float(np.mean(np.array(imitation) >= threshold)), 4),
            "ordinary_accepted_at_5pct_frr": round(float(np.mean(np.array(impostor) >= threshold)), 4),
            "windows": {"genuine": len(genuine), "impostor": len(impostor), "imitation": len(imitation)}}


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--model", default="models/browser-human-kmt")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    torch.set_num_threads(2)
    base = load_model(args.model).models["keyboard"]
    pool = train_pool()
    report = {"data": "SIMULATED; shadow experiment, not shipped", "modality": "keyboard",
              "train_users": "simulated 100-159", "test_users": "simulated 20-39",
              "shipped": evaluate(base),
              "control_finetune": evaluate(finetune(base, pool, imitation=False)),
              "imitation_finetune": evaluate(finetune(base, pool, imitation=True))}
    text = json.dumps(report, indent=2)
    if args.output:
        args.output.write_text(text + "\n")
    print(text)


if __name__ == "__main__":
    main()
