"""Alternative research backbones inside Cadence's existing modality encoder."""
import torch
from torch import nn
from torch.nn import functional as F
from torch.nn.utils.rnn import pack_padded_sequence, pad_packed_sequence

from ml.cadence.model import ModalityEncoder


class DilatedBlock(nn.Module):
    def __init__(self, width, dilation, dropout):
        super().__init__()
        self.layers = nn.ModuleList(nn.ModuleList((
            nn.Conv1d(width, width, 3, dilation=dilation, padding=dilation),
            nn.LayerNorm(width),
        )) for _ in range(2))
        self.dropout = nn.Dropout(dropout)

    def forward(self, frames, mask):
        residual = frames
        for conv, norm in self.layers:
            frames = conv(frames.transpose(1, 2)).transpose(1, 2)
            frames = self.dropout(F.relu(norm(frames))).masked_fill(~mask, 0)
        return (residual + frames).masked_fill(~mask, 0)


class NonHybridTemporal(nn.Module):
    def __init__(self, kind, features, width, kernel, tcn_width, dilations):
        super().__init__()
        self.conv = self.gru = None
        self.blocks = nn.ModuleList()
        channels = tcn_width if kind == "tcn" else width
        if kind in ("cnn", "tcn"):
            self.conv = nn.Conv1d(features, channels, kernel, padding=kernel // 2)
            self.norm = nn.LayerNorm(channels)
            self.dropout = nn.Dropout(.12)
        if kind == "bigru":
            self.gru = nn.GRU(features, width, batch_first=True, bidirectional=True)
            channels = 2 * width
        if kind == "tcn":
            self.blocks.extend(DilatedBlock(channels, dilation, .12) for dilation in dilations)
        self.project = nn.Linear(channels, width)

    def forward(self, inputs, lengths):
        present = torch.where(lengths > 0)[0]
        output = inputs.new_zeros(inputs.shape[0], self.project.out_features)
        if not present.numel():
            return output
        valid_lengths = lengths.index_select(0, present)
        frames = inputs.index_select(0, present)
        mask = (torch.arange(frames.shape[1], device=frames.device) < valid_lengths[:, None])[..., None]
        frames = frames.masked_fill(~mask, 0)
        if self.conv is not None:
            frames = self.conv(frames.transpose(1, 2)).transpose(1, 2)
            frames = self.dropout(F.relu(self.norm(frames))).masked_fill(~mask, 0)
        if self.gru is not None:
            packed = pack_padded_sequence(frames, valid_lengths.cpu(), batch_first=True, enforce_sorted=False)
            recurrent, _ = self.gru(packed)
            frames, _ = pad_packed_sequence(recurrent, batch_first=True, total_length=inputs.shape[1])
        for block in self.blocks:
            frames = block(frames, mask)
        pooled = frames.sum(dim=1) / valid_lengths[:, None]
        return output.index_copy(0, present, F.relu(self.project(pooled)))


def build(architecture, modality, protocol):
    if architecture not in protocol["architectures"]:
        raise ValueError(f"Unknown encoder {architecture}")
    model = ModalityEncoder(modality)
    width = protocol["width"]
    if architecture == "cnn_bigru":
        return model
    if architecture == "cnn_gru":
        model.temporal.gru = nn.GRU(width, width, batch_first=True)
        model.temporal.project = nn.Linear(width, width)
    else:
        model.temporal = NonHybridTemporal(architecture, len(model.center), width,
                                          model.temporal.conv.kernel_size[0], protocol["tcn_width"],
                                          protocol["tcn_dilations"])
    return model
