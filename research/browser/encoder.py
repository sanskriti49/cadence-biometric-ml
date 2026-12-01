"""Shared, length-aware metric encoder for KMT research and browser v1."""
import torch
from torch import nn
from torch.nn import functional as F

from ml.cadence.encoder import TemporalEncoder


class BehavioralEncoder(nn.Module):
    """Encode eligible modalities with uniform, or learned quality-aware, weights."""

    def __init__(self, key_features=3, mouse_features=5, width=32, embedding_dim=128,
                 dropout=0.2, fusion="uniform"):
        super().__init__()
        if fusion not in {"uniform", "quality"}:
            raise ValueError("unknown fusion")
        self.keyboard = TemporalEncoder(key_features, width, 3, dropout)
        self.mouse = TemporalEncoder(mouse_features, width, 5, dropout)
        self.gate = nn.Linear(2 * width + 2, 2) if fusion == "quality" else None
        self.head = nn.Sequential(nn.Linear(2 * width, embedding_dim), nn.LayerNorm(embedding_dim))
        self.embedding_dim = embedding_dim

    def forward(self, keyboard, mouse, key_lengths, mouse_lengths):
        key = self.keyboard(keyboard, key_lengths)
        pointer = self.mouse(mouse, mouse_lengths)
        counts = torch.stack((key_lengths, mouse_lengths), dim=1)
        present = counts > 0
        if self.gate is None:
            weights = present / present.sum(dim=1, keepdim=True).clamp_min(1)
        else:
            quality = counts.to(key.dtype).log1p()
            logits = self.gate(torch.cat((key, pointer, quality), dim=1))
            weights = logits.masked_fill(~present, torch.finfo(logits.dtype).min).softmax(dim=1)
            weights = weights * present
        mixed = torch.cat((key * weights[:, :1], pointer * weights[:, 1:2]), dim=1)
        embedding = F.normalize(self.head(mixed), dim=1)
        return embedding.masked_fill(~present.any(dim=1, keepdim=True), 0)
