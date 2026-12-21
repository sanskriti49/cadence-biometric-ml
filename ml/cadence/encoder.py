"""Length-aware Conv1d + BiGRU sequence encoder shared by KMT training and live scoring."""
import torch
from torch import nn
from torch.nn import functional as F
from torch.nn.utils.rnn import pack_padded_sequence, pad_packed_sequence


class TemporalEncoder(nn.Module):
    def __init__(self, features, width, kernel, dropout, *, statistics_pooling=False):
        super().__init__()
        self.conv = nn.Conv1d(features, width, kernel, padding=kernel // 2)
        self.norm = nn.LayerNorm(width)
        self.dropout = nn.Dropout(dropout)
        self.gru = nn.GRU(width, width, batch_first=True, bidirectional=True)
        self.statistics_pooling = statistics_pooling
        self.project = nn.Linear((4 if statistics_pooling else 2) * width, width)

    def forward(self, inputs, lengths):
        # Fast path for the common single-sequence live inference case: no padding
        # means pack/unpack and mask scatter add pure dispatch overhead.
        if inputs.shape[0] == 1 and int(lengths[0]) == inputs.shape[1] and inputs.shape[1] > 0:
            frames = self.conv(inputs.transpose(1, 2)).transpose(1, 2)
            frames = self.dropout(F.relu(self.norm(frames)))
            recurrent, _ = self.gru(frames)
            pooled = recurrent.mean(dim=1)
            if self.statistics_pooling:
                variance = (recurrent - pooled[:, None]).square().mean(dim=1)
                pooled = torch.cat((pooled, (variance + 1e-8).sqrt()), dim=1)
            return F.relu(self.project(pooled))
        present = torch.where(lengths > 0)[0]
        output = inputs.new_zeros(inputs.shape[0], self.project.out_features)
        if present.numel() == 0:
            return output
        valid_lengths = lengths.index_select(0, present)
        inputs = inputs.index_select(0, present)
        mask = torch.arange(inputs.shape[1], device=inputs.device) < valid_lengths[:, None]
        safe_inputs = inputs.masked_fill(~mask[..., None], 0)
        frames = self.conv(safe_inputs.transpose(1, 2)).transpose(1, 2)
        frames = self.dropout(F.relu(self.norm(frames)))
        packed = pack_padded_sequence(frames, valid_lengths.cpu(), batch_first=True, enforce_sorted=False)
        recurrent, _ = self.gru(packed)
        frames, _ = pad_packed_sequence(recurrent, batch_first=True, total_length=inputs.shape[1])
        pooled = frames.sum(dim=1) / valid_lengths[:, None]
        if self.statistics_pooling:
            deviations = (frames - pooled[:, None]).masked_fill(~mask[..., None], 0)
            variance = deviations.square().sum(dim=1) / valid_lengths[:, None]
            pooled = torch.cat((pooled, (variance + 1e-8).sqrt()), dim=1)
        return output.index_copy(0, present, F.relu(self.project(pooled)))
