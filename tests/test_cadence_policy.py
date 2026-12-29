"""Session decisions: restrict on repeated low scores, never on a single odd window."""
import pytest

from backend.app.config import Settings
from backend.app.services.scoring import ScoringService
from ml.cadence.policy import RiskPolicy, SessionTracker


def replay(scores, gap=15, policy=None):
    tracker = SessionTracker(policy or RiskPolicy())
    return [tracker.observe(index * gap, value) for index, value in enumerate(scores)]


def test_single_low_window_does_not_restrict():
    assert "suspicious" not in replay([.8, .1, .8, .8, .1, .8])


def test_three_low_windows_out_of_four_restrict():
    assert replay([.8, .1, .1, .1])[-1] == "suspicious"
    assert replay([.1, .8, .1, .1])[-1] == "suspicious"


@pytest.mark.parametrize("gap", [15, 18, 46, 120, 590])
def test_working_slowly_does_not_outwait_low_scores(gap):
    assert replay([.1, .1, .1], gap=gap)[-1] == "suspicious"
    assert replay([.1, .8, .8, .1, .8, .1], gap=gap)[-1] == "suspicious"
    assert "suspicious" not in replay([.8, .1, .8, .8, .8, .8, .8, .1, .8, .8], gap=gap)


def test_vote_memory_outlasts_the_idle_limit():
    policy = RiskPolicy()
    assert policy.horizon_seconds > (policy.history_size - 1) * Settings().idle_timeout_seconds


def test_a_longer_idle_limit_extends_the_vote_memory():
    settings = Settings(idle_timeout_seconds=7200)
    service = ScoringService(settings)
    try:
        assert service.policy.horizon_seconds > (service.policy.history_size - 1) * 7200
    finally:
        service.close()


def test_intermittent_lows_leave_a_shorter_history():
    scores = [.1, .8, .8, .1, .8, .1]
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
    assert replay([.9, .9], gap=120)[-1] == "uncertain"
    assert replay([.9])[-1] == "uncertain"
    assert replay([.9, .9])[-1] == "genuine_like"
    assert replay([.9, .9, .4])[-1] == "uncertain"


def test_policy_validation_rejects_incoherent_settings():
    with pytest.raises(ValueError):
        RiskPolicy(suspicious_below=.6, genuine_at=.5)
    with pytest.raises(ValueError):
        RiskPolicy(low_votes=4, history_size=3)
