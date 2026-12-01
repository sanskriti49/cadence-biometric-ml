import torch

from research.kmt.benchmark import PackedFrozenBranch, scores
from research.kmt.dataset_v2 import _counted_key_matrix


def test_reported_keyboard_length_ignores_incomplete_events():
    _, length = _counted_key_matrix(
        [{"Event": "Pressed"}, {"Event": "Pressed", "Epoch": 1.0, "Key": "a"}], 3
    )
    assert length == 1


def test_frozen_packed_diagnostic_ignores_invalid_padding():
    model = PackedFrozenBranch(4, 32, 64, 3).eval()
    sample = torch.randn(1, 12, 4)
    baseline = model(sample, torch.tensor([12]))
    padded = torch.cat((sample, torch.full((1, 7, 4), float("nan"))), dim=1)
    torch.testing.assert_close(baseline, model(padded, torch.tensor([12])))


def test_k_comparison_keeps_genuine_and_impostor_probe_counts():
    generator = torch.Generator().manual_seed(12)
    gen = torch.nn.functional.normalize(torch.randn(10, 8, generator=generator))
    imp = torch.nn.functional.normalize(torch.randn(10, 8, generator=generator))
    embeddings = {1: (gen, imp)}
    for shot in (1, 3, 5, 7):
        output = scores(embeddings, {1}, shot, draw=101, probe_seed=42)
        assert [label for _, label, _ in output] == [True] * 3 + [False] * 10
        assert output == scores(embeddings, {1}, shot, draw=101, probe_seed=42)
