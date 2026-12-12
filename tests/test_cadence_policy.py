"""Session decisions: restrict on repeated low scores, never on a single odd window."""
import pytest

from ml.cadence.policy import RiskPolicy, SessionTracker


def replay(scores, gap=15, policy=None):
    tracker = SessionTracker(policy or RiskPolicy())
    return [tracker.observe(index * gap, value) for index, value in enumerate(scores)]


def test_single_low_window_does_not_restrict():
    assert "suspicious" not in replay([.8, .1, .8, .8, .1, .8])


def test_three_low_windows_out_of_four_restrict():
    assert replay([.8, .1, .1, .1])[-1] == "suspicious"
    assert replay([.1, .8, .1, .1])[-1] == "suspicious"


def test_intermittent_lows_expire_by_time_even_when_history_has_room():
    scores = [.1, .8, .8, .1, .8, .1]
    assert replay(scores)[-1] == "suspicious"
    assert replay(scores, gap=18)[-1] == "uncertain"  # exactly 90s
    assert replay(scores, policy=RiskPolicy(history_size=4))[-1] == "uncertain"
    assert replay([.1, .8, .1, None, .8, .8])[-1] == "genuine_like"


def test_insufficient_windows_neither_reset_nor_count():
    states = replay([.1, None, .1, None, .1])
    assert states[1] == "insufficient"
    assert states[-1] == "suspicious"


def test_old_scores_expire_after_the_horizon():
    policy = RiskPolicy()
    tracker = SessionTracker(policy)
    tracker.observe(0, .1)
    tracker.observe(15, .1)
    assert tracker.observe(15 + policy.horizon_seconds + 1, .1) == "uncertain"


def test_genuine_state_needs_two_recent_high_scores():
    assert replay([.9])[-1] == "uncertain"
    assert replay([.9, .9])[-1] == "genuine_like"
    assert replay([.9, .9, .4])[-1] == "uncertain"


def test_policy_validation_rejects_incoherent_settings():
    with pytest.raises(ValueError):
        RiskPolicy(suspicious_below=.6, genuine_at=.5)
    with pytest.raises(ValueError):
        RiskPolicy(low_votes=4, history_size=3)
