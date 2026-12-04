import numpy as np
import pytest

from research.encoder_ablation.metrics import ClusterROC, calibrate, verify


def test_interpolated_eer_with_tied_scores():
    metrics = verify(np.array([True, False]), np.array([.5, .5]))
    assert metrics == {"eer": .5, "auc": .5}


def test_fixed_far_calibration_obeys_targets_and_rejects_inclusive_tie():
    labels = np.array([True, True, False, False])
    scores = np.array([.9, .8, .9, .7])
    thresholds = calibrate(labels, scores, [.01, .05])
    for name in ("far_0.01", "far_0.05"):
        assert thresholds[name] > .9
        assert verify(labels, scores, thresholds)["operating_points"][name] == {"far": 0, "frr": 1}


def test_two_sided_resampling_weights_genuine_once_and_impostors_on_both_sides():
    actors = np.array([0, 1, 2])
    labels = actors[:, None] == actors[None, :]
    scores = np.array([[.4, .6, .2], [.3, .6, .3], [.4, .1, .3]])
    cluster = ClusterROC(labels, scores, actors, actors)
    counts = np.array([2, 0, 1])
    multiplicity = np.where(labels, counts[:, None], counts[:, None] * counts[None, :]).ravel()
    expected = verify(np.repeat(labels.ravel(), multiplicity), np.repeat(scores.ravel(), multiplicity))
    assert cluster.evaluate(counts) == pytest.approx((expected["eer"], expected["auc"]))
