"""Unit tests for the live scoring path (ml.cadence.scoring) with the shipped encoder."""
import math

import pytest
import torch

from ml.cadence.model import load_model
from ml.cadence.scoring import (
    DEFAULT_CONFIG, MIN_ENROLL_WINDOWS, InsufficientEnrollment, Profile, adapt, enroll, needs, personal_threshold,
    quality, score,
)
from tests.behavior import window, windows


@pytest.fixture(scope="module")
def model():
    return load_model("models/browser-human-kmt")


@pytest.fixture(scope="module")
def profile(model):
    return enroll(model, windows("owner", 6))


def test_enrollment_builds_unit_centroids_and_bounded_personal_thresholds(model, profile):
    assert profile.model_id == model.id
    assert profile.enrolled() == {"keyboard": True, "pointer": True}
    for modality in ("keyboard", "pointer"):
        centroid = torch.tensor(profile.centroids[modality], dtype=torch.float64)
        assert abs(float(centroid.norm()) - 1) < 1e-9
        population = model.calibration[modality]
        assert population["threshold"] - DEFAULT_CONFIG.floor_spreads * population["spread"] - 1e-12 \
            <= profile.thresholds[modality] <= population["threshold"] + 1e-12
        assert profile.consistency[modality]["n"] == 6


def test_keyboard_is_required_but_pointer_is_optional(model):
    with pytest.raises(InsufficientEnrollment) as error:
        enroll(model, windows("owner", 6, keys=0))
    assert error.value.counts["keyboard"] == 0
    keyboard_only = enroll(model, windows("owner", MIN_ENROLL_WINDOWS, moves=0))
    assert keyboard_only.enrolled() == {"keyboard": True, "pointer": False}
    assert needs({"keyboard": 5, "pointer": 2}) == ["pointer"]


def test_profile_round_trip_and_tamper_detection(profile):
    restored = Profile.from_dict(profile.to_dict())
    assert restored.to_dict() == profile.to_dict()
    broken = profile.to_dict()
    broken["centroids"]["keyboard"] = [2.0] * len(broken["centroids"]["keyboard"])
    with pytest.raises(ValueError):
        Profile.from_dict(broken)
    with pytest.raises(ValueError):
        Profile.from_dict({**profile.to_dict(), "schema": "other"})


def test_personal_threshold_never_exceeds_population_and_has_a_floor():
    tight, _ = personal_threshold([.99, .98, .99, .985, .99], population=.74, spread=.31)
    assert tight == .74
    loose, stats = personal_threshold([.1, .9, .2, .8, .3], population=.74, spread=.31)
    assert math.isclose(loose, .74 - DEFAULT_CONFIG.floor_spreads * .31)
    assert stats["n"] == 5


def test_scores_are_bounded_and_missing_evidence_abstains(model, profile):
    result = score(model, profile, window("owner", 50))
    assert 0 < result.score < 1
    assert set(result.public()["modalities"]) == {"keyboard", "pointer"}
    empty = score(model, profile, window("owner", 51, keys=3, moves=4))
    assert empty.score is None
    assert empty.quality == {"keyboard": False, "pointer": False, "key_pairs": 3, "pointer_moves": 3}
    assert quality(model, window("owner", 52))["keyboard"] is True


def test_mouse_only_window_is_still_scored(model, profile):
    result = score(model, profile, window("owner", 53, keys=0))
    assert result.score is not None
    assert set(result.modalities) == {"pointer"}


def test_adaptation_is_slow_bounded_and_ignores_low_scores(model, profile):
    result = score(model, profile, window("owner", 60))
    low = type(result)(DEFAULT_CONFIG.adapt_min_score - .01, result.quality, result.modalities, result.vectors)
    assert adapt(profile, low) == (profile, False)
    high = type(result)(.99, result.quality, result.modalities, result.vectors)
    updated, changed = adapt(profile, high)
    assert changed and updated.adaptations == 1
    assert updated.thresholds == profile.thresholds
    before = torch.tensor(profile.centroids["keyboard"], dtype=torch.float64)
    after = torch.tensor(updated.centroids["keyboard"], dtype=torch.float64)
    assert abs(float(after.norm()) - 1) < 1e-9
    assert float(torch.dot(before, after)) > .99
