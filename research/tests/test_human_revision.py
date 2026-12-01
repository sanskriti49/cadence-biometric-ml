import pytest
import torch

from ml.cadence.model import ModalityEncoder, REVISED_SCHEMA, keyboard_evidence, pointer_evidence
from research.kmt.human_pretrain import triplet_loss
from research.kmt.human_revision import wire_window
from research.kmt.keyboard_transfer_lab import paired_key_timing


def test_keyboard_keeps_original_adjacency_and_neutrally_imputes_missing_values():
    starts = [0, 100, 160, 200, 1200, 1300, 1400, 1500, 1600, 1700, 1800]
    keys = [(at, at + (0 if at == 160 else 100)) for at in starts]
    evidence = keyboard_evidence(keys, revised=True)
    values = evidence.values
    assert values[:4, -1].tolist() == [0, 1, 0, 1]
    assert values[1, 2] == 0  # Real zero flight time.
    assert values[3, 1] == 0  # Real 1000 ms press interval.
    assert 0 <= evidence.density <= 1
    with pytest.raises(ValueError, match="strictly increasing"):
        keyboard_evidence(keys[::-1], revised=True)
    model = ModalityEncoder("keyboard", schema=REVISED_SCHEMA).eval()
    model.fit_normalization([values])
    captured = []
    with torch.no_grad():
        handle = model.temporal.register_forward_pre_hook(lambda _, args: captured.append(args[0]))
        model(values[None], torch.tensor([len(values)]))
        handle.remove()
    assert torch.equal(captured[0][0, [0, 2], 1:3], torch.zeros(2, 2))
    assert captured[0][0, 3, 1] > 0


def test_pointer_retains_long_trajectory_without_promoting_short_click_steps():
    points = [(i * 32, float(i), float(i % 3), False) for i in range(250)]
    points.insert(1, (4, .1, .2, True))
    revised = pointer_evidence(points, revised=True)
    same_geometry = pointer_evidence([(t, x * 7 + 300, y * 7 - 420, press) for t, x, y, press in points],
                                     revised=True)
    assert revised.duration > 7.9
    assert len(revised.values) == 96
    assert torch.equal(revised.values[:, -1], torch.tensor([0] + [1] * 95))
    assert torch.allclose(revised.values, same_geometry.values, atol=1e-6)
    large = [(t, x * 100, y * 100, press) for t, x, y, press in points]
    assert len(wire_window([], large).pointer) > len(wire_window([], large, clip=True).pointer)


def test_triplet_recovers_margin_violation_and_handles_identical_embeddings():
    distances = torch.tensor([[0., .5, .3, .9], [.5, 0., .65, .9],
                              [.3, .65, 0., .5], [.9, .9, .5, 0.]])
    labels = torch.tensor([0, 0, 1, 1])
    loss, active, semi_hard, recovered = triplet_loss(distances, labels)
    assert loss == pytest.approx((.45 + .10 + .10) / 4)
    assert (active, semi_hard, recovered) == (.75, .5, .25)

    same = torch.ones(30, 32, requires_grad=True)
    distances = torch.cdist(same, same)
    loss, *_ = triplet_loss(distances, torch.arange(10).repeat_interleave(3))
    loss.backward()
    assert torch.isfinite(same.grad).all()


def test_kmt_pairing_can_read_past_the_per_recording_wire_limit():
    events = [{"Epoch": i * .5 + offset, "Key": "a", "Event": action}
              for i in range(400) for action, offset in (("pressed", 0), ("released", .1))]
    assert len(paired_key_timing(events, max_duration=float("inf"))) == 384
    assert len(paired_key_timing(events, max_duration=float("inf"), max_pairs=None)) == 400
