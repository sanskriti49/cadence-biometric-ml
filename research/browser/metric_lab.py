"""Controlled CNN/BiGRU, objective, and negative-selection experiments."""
from collections import defaultdict
from dataclasses import dataclass
import random

import numpy as np
import torch
from torch import nn
from torch.nn import functional as F

from research.browser.encoder import BehavioralEncoder
from research.browser.representations import quantiles


@dataclass(frozen=True)
class Trial:
    attempt_id: str
    account: str
    genuine: bool
    phase: str
    recording: object
    group: str = ""
    window_index: int | None = None


class MeanCNN(nn.Module):
    def __init__(self, columns, width, kernel):
        super().__init__()
        self.conv = nn.Conv1d(columns, width, kernel, padding=kernel // 2)
        self.norm = nn.LayerNorm(width)

    def forward(self, x, length):
        if x.shape[1] == 0:
            return x.new_zeros(x.shape[0], self.conv.out_channels)
        mask = torch.arange(x.shape[1], device=x.device)[None, :] < length[:, None]
        out = self.conv(x.masked_fill(~mask[..., None], 0).transpose(1, 2)).transpose(1, 2)
        out = F.relu(self.norm(out)).masked_fill(~mask[..., None], 0)
        return out.sum(1) / length.clamp_min(1)[:, None]


def make_encoder(family, fusion="uniform"):
    model = BehavioralEncoder(width=12, embedding_dim=32, dropout=.15, fusion=fusion)
    if family == "cnn":
        model.keyboard = MeanCNN(3, 12, 3)
        model.mouse = MeanCNN(5, 12, 5)
    return model


def pools(rows, cache, modality):
    grouped = defaultdict(lambda: [[], [], []])
    for row in rows:
        if cache.usable(row, modality):
            index = 0 if row.phase == "enrollment" else 1 if row.genuine else 2
            grouped[row.account][index].append(row)
    return [tuple(group) for _, group in sorted(grouped.items()) if all(group)]


def episodes(groups, seed, count, batch_size=8, candidates=3):
    if not groups:
        raise ValueError("split has no usable genuine and targeted trials across phases")
    rng = random.Random(seed)
    for _ in range(count):
        batch = []
        for _ in range(batch_size):
            reference, genuine, targeted = rng.choice(groups)
            # Candidate identities and sampling order are fixed across mining arms.
            batch.extend([rng.choice(reference), rng.choice(genuine)])
            batch.extend(rng.sample(targeted, min(candidates, len(targeted))))
            if len(targeted) < candidates:
                batch.extend([targeted[-1]] * (candidates - len(targeted)))
        yield batch


def negative_distance(positive, candidates, mining, margin):
    if mining == "random":
        return candidates[:, 0], torch.ones_like(positive, dtype=torch.bool)
    hard = candidates.min(dim=1).values
    if mining == "hard":
        return hard, torch.ones_like(positive, dtype=torch.bool)
    acceptable = (candidates > positive[:, None]) & (candidates < positive[:, None] + margin)
    semi = candidates.masked_fill(~acceptable, torch.inf).min(dim=1).values
    found = torch.isfinite(semi)
    return torch.where(found, semi, hard), found


def loss_batch(model, batch, cache, modality, objective, mining, margin):
    anchor, probe, *negatives = model(*cache.batch(batch, modality)).reshape(-1, 5, 32).unbind(dim=1)
    ap = (anchor - probe).norm(dim=1)
    all_an = (anchor[:, None, :] - torch.stack(negatives, dim=1)).norm(dim=2)
    an, found = negative_distance(ap, all_an, mining, margin)
    if objective == "contrastive":
        terms = ap.square() + (margin - an).clamp_min(0).square()
        active = an < margin
    else:
        terms = (ap - an + margin).clamp_min(0)
        active = terms > 0
    return terms.mean(), {"positive_distance": float(ap.detach().mean()),
                          "negative_distance": float(an.detach().mean()),
                          "active_fraction": float(active.float().mean()),
                          "candidate_found_fraction": float(found.float().mean())}


def fit(model, splits, cache, modality, seed, steps, objective, mining, transfer_mode="none",
        margin_override=None):
    train = pools(splits["train"], cache, modality)
    validation = pools(splits["validation"], cache, modality)
    val_batches = list(episodes(validation, seed + 1024, 4))
    margin = margin_override if margin_override is not None else (.6 if objective == "contrastive" else .3)
    optimizer = torch.optim.AdamW((p for p in model.parameters() if p.requires_grad), lr=.001)
    history = []
    for step, batch in enumerate(episodes(train, seed + 512, steps), 1):
        model.train()
        if transfer_mode == "frozen":
            model.keyboard.eval()
        optimizer.zero_grad()
        train_loss, diagnostics = loss_batch(model, batch, cache, modality, objective, mining, margin)
        train_loss.backward()
        grad_norm = torch.nn.utils.clip_grad_norm_(model.parameters(), 1.)
        if step in {1, steps} or step % 4 == 0:
            diagnostics["grad_norm_before_clip"] = float(grad_norm)
            for name, layer in (("keyboard", model.keyboard), ("pointer", model.mouse)):
                diagnostics[f"{name}_grad_norm_after_clip"] = sum(
                    float(p.grad.detach().square().sum()) for p in layer.parameters() if p.grad is not None
                ) ** .5
        optimizer.step()
        if step in {1, steps} or step % 4 == 0:
            model.eval()
            with torch.inference_mode():
                val = [float(loss_batch(model, v, cache, modality, objective, "random", margin)[0])
                       for v in val_batches]
                training_control = float(loss_batch(model, batch, cache, modality, objective, "random", margin)[0])
            history.append({"step": step, "mined_train_loss": float(train_loss.detach()),
                            "train_random_control_loss": training_control,
                            "fixed_random_validation_loss": float(np.mean(val)), **diagnostics})
    return history


@torch.inference_mode()
def vectors(model, rows, cache, modality, cut=1., shuffle_seed=None):
    model.eval()
    result = {}
    generator = torch.Generator().manual_seed(shuffle_seed) if shuffle_seed is not None else None
    for offset in range(0, len(rows), 32):
        selected = rows[offset:offset + 32]
        keys, mouse, kl, ml = cache.batch(selected, modality, cut)
        if generator is not None:
            for tensor, lengths in ((keys, kl), (mouse, ml)):
                for index, length in enumerate(lengths.tolist()):
                    tensor[index, :length] = tensor[index, torch.randperm(length, generator=generator)]
        for row, z, eligible in zip(selected, model(keys, mouse, kl, ml), (kl > 0) | (ml > 0)):
            result[row.attempt_id] = F.normalize(z.double(), dim=0) if eligible and z.norm() > 0 else None
    return result


def geometry(rows, embedded, include_points=True):
    eligible = [(row, embedded[row.attempt_id]) for row in rows
                if row.genuine and embedded[row.attempt_id] is not None]
    if len(eligible) < 3:
        return {}
    owners = [row.account for row, _ in eligible]
    z = torch.stack([value for _, value in eligible])
    _, s, directions = torch.linalg.svd(z - z.mean(0), full_matrices=False)
    fractions = s.square() / s.square().sum().clamp_min(1e-20)
    rank = float(torch.exp(-(fractions * fractions.clamp_min(1e-20).log()).sum()))
    first, second = torch.triu_indices(len(z), len(z), 1)
    same = torch.tensor([owners[i] == owners[j] for i, j in zip(first.tolist(), second.tolist())])
    distances = (z[first] - z[second]).norm(dim=1)
    projected = ((z - z.mean(0)) @ directions[:2].T).tolist()
    result = {"effective_rank": rank, "dominant_variance_share": float(fractions[0]),
            "mean_vector_norm": float(z.mean(0).norm()),
            "within_euclidean": quantiles(distances[same].numpy()),
            "between_euclidean": quantiles(distances[~same].numpy()),
            "variance_per_dimension": z.var(0, unbiased=False).tolist(),
            "singular_values": s.tolist(),
            "centered_spectrum_fraction": fractions.tolist(),
            "pair_count_same": int(same.sum()),
            "pair_count_other": int((~same).sum())}
    if include_points:
        result.update(pca_2d=projected, pca_group=[sorted(set(owners)).index(owner) for owner in owners])
    return result
