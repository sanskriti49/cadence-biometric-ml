import json
import math

import pytest
import torch

from research.browser.bundle import Architecture, BrowserBundle, Calibration, export_bundle, similarity
from research.browser.decision import outcome


def test_shift_preserves_ranking_and_breaks_validation_threshold():
    pytest.importorskip("sklearn")
    from research.browser.protocol import metrics, operating_threshold

    negative = [.1, .12, .13, .16, .2, .23]
    threshold = operating_threshold(negative, .05)
    assert threshold == math.nextafter(.23, math.inf)
    rows = [("a", False, .70), ("b", False, .75), ("a", True, .90), ("b", True, .99),
            ("a", False, math.nan), ("a", True, math.nan)]
    evaluated = metrics(rows, threshold)
    assert evaluated["auc"] == 1 and evaluated["far"] == 1
    assert evaluated["false_accepts"] == evaluated["impostor_scored"] == 2
    assert evaluated["impostor_acceptance_per_attempt"] == pytest.approx(2 / 3)
    assert evaluated["genuine_step_up"] == pytest.approx(1 / 3)
    assert evaluated["insufficient_signal"] == pytest.approx(1 / 3)


def test_ties_decimal_budget_and_nonfinite_calibration():
    pytest.importorskip("sklearn")
    from research.browser.protocol import operating_threshold

    cutoff = operating_threshold([.8, .8, .3, .2], .25)
    assert cutoff == math.nextafter(.8, math.inf)
    assert outcome(.8, cutoff) == "suspicious"
    assert outcome(cutoff, cutoff) == "genuine_like"
    assert outcome(math.nan, cutoff) == outcome(None, cutoff) == "insufficient"
    scores = list(range(100))
    assert sum(score >= operating_threshold(scores, .29) for score in scores) == 29
    for bad in ([], [[.4, .6]], [.5, math.nan], [float("inf")]):
        with pytest.raises(ValueError):
            operating_threshold(bad, .05)


def test_unit_distance_identity_hex_serialization_and_incompatible_contract(tmp_path):
    a = torch.tensor([1, 0], dtype=torch.float64)
    points = [torch.tensor([0., 1.], dtype=torch.float64), a, -a]
    scores = [similarity(a, probe) for probe in points]
    assert scores == [0, 1, -1]
    for probe, score in zip(points, scores):
        assert (probe - a).square().sum().item() == pytest.approx(2 - 2 * score)
    version = Architecture(width=8)
    cutoff = math.nextafter(1., math.inf)
    root = tmp_path / "calibration"
    saved = export_bundle(root, version.create(), version,
                          Calibration(k=5, target_far=.05, threshold=cutoff, impostor_count=6),
                          "a" * 64, "synthetic-smoke", {}, {})
    path = root / "manifest.json"
    value = json.loads(path.read_bytes())
    assert BrowserBundle(root).manifest.calibration.threshold.hex() == cutoff.hex()
    assert saved.manifest.calibration.threshold.hex() == cutoff.hex()
    assert outcome(1., cutoff) == "suspicious"
    value["metric"] = "euclidean-lower-is-genuine"
    path.write_text(json.dumps(value), encoding="utf-8")
    with pytest.raises(ValueError, match="metric"):
        BrowserBundle(root)
    value["metric"] = "unit-cosine-float64"
    value["feature_schema"] = "other"
    path.write_text(json.dumps(value), encoding="utf-8")
    with pytest.raises(ValueError, match="feature_schema"):
        BrowserBundle(root)
