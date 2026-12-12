"""Unit tests for the live scoring path (ml.cadence.scoring) with the shipped encoder."""
import math
from dataclasses import replace

import pytest
import torch

from ml.cadence.model import load_model
from ml.cadence.scoring import (
    DEFAULT_CONFIG, MIN_ENROLL_WINDOWS, InsufficientEnrollment, Profile, candidate, commit, drift, enroll, needs,
    personal_threshold, quality, score,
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


def test_adaptation_candidates_need_a_high_score_and_the_enrollment_anchor(model, profile):
    result = score(model, profile, window("owner", 60))
    low = type(result)(DEFAULT_CONFIG.adapt_min_score - .01, result.quality, result.modalities, result.vectors)
    assert candidate(profile, low) is None
    high = type(result)(.99, result.quality, result.modalities, result.vectors)
    staged = candidate(profile, high)
    assert staged and set(staged) <= {"keyboard", "pointer"}
    # A window far from the enrollment anchor never qualifies, whatever score it was given.
    other = score(model, profile, window("other", 61))
    assert candidate(profile, type(other)(.99, other.quality, other.modalities, other.vectors)) is None


def test_commit_is_slow_needs_several_candidates_and_keeps_thresholds(model, profile):
    result = score(model, profile, window("owner", 60))
    staged = candidate(profile, type(result)(.99, result.quality, result.modalities, result.vectors))
    assert commit(profile, [staged] * (DEFAULT_CONFIG.adapt_min_candidates - 1)) == (profile, False)
    updated, changed = commit(profile, [staged] * DEFAULT_CONFIG.adapt_min_candidates)
    assert changed and updated.adaptations == 1
    assert updated.thresholds == profile.thresholds and updated.anchor == profile.anchor
    before = torch.tensor(profile.centroids["keyboard"], dtype=torch.float64)
    after = torch.tensor(updated.centroids["keyboard"], dtype=torch.float64)
    assert abs(float(after.norm()) - 1) < 1e-9
    assert float(torch.dot(before, after)) > .97
    assert not torch.allclose(before, after)


@pytest.mark.parametrize("limit", [.95, .97, .99])
def test_cumulative_drift_stays_bounded_by_the_enrollment_anchor(profile, limit):
    # Drive the commit's geometry directly with a fixed orthogonal direction.
    anchor = torch.tensor(profile.anchor["keyboard"], dtype=torch.float64)
    target = torch.zeros_like(anchor)
    target[0] = 1.
    target = torch.nn.functional.normalize(target - torch.dot(target, anchor) * anchor, dim=0)
    rows = [{"keyboard": target.tolist()}] * 6
    config = replace(DEFAULT_CONFIG, max_drift_cosine=limit)
    current = profile
    for _ in range(200):
        current, _ = commit(current, rows, config)
        assert min(drift(current).values()) >= limit - 1e-9
    assert drift(current)["keyboard"] == pytest.approx(limit, abs=1e-9)
    assert current.anchor == profile.anchor


@pytest.mark.parametrize("schema", ["cadence-profile-v1", "cadence-profile-v2"])
def test_legacy_adapted_profiles_keep_scoring_but_cannot_adapt(model, profile, schema):
    data = profile.to_dict() | {"schema": schema}
    if schema.endswith("v1"):
        data.pop("anchor")
    unadapted = Profile.from_dict(data)
    assert unadapted.anchor == unadapted.centroids
    assert unadapted.anchor["keyboard"] is not unadapted.centroids["keyboard"]

    loaded = Profile.from_dict(data | {"adaptations": 3})
    recording = window("owner", 60)
    result = score(model, loaded, recording)
    assert result.score == score(model, profile, recording).score
    high = type(result)(.99, result.quality, result.modalities, result.vectors)
    assert loaded.anchor is None and drift(loaded) == {}
    assert Profile.from_dict(loaded.to_dict()).anchor is None
    assert candidate(loaded, high) is None
    assert commit(loaded, [candidate(profile, high)] * 6) == (loaded, False)


def test_invalid_enrollment_anchor_is_rejected(profile):
    with pytest.raises(ValueError):
        Profile.from_dict(profile.to_dict() | {"anchor": {"keyboard": None, "pointer": None}})
