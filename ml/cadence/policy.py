"""Session-level decisions from a sequence of window scores.

Window scores are calibrated: 0.5 sits on the user's personal threshold
(``ml.cadence.scoring``). The policy restricts a session only after repeated
low scores within a short horizon, so one odd window never locks the user out.
``next_state`` is the single transition function used by the API repository
and by the offline replay in ``research/evaluate_live_pipeline.py``.
"""
from pydantic import Field, model_validator

from ml.cadence.events import StrictModel


WINDOW_SECONDS = 15


class RiskPolicy(StrictModel):
    # Selected together with ScoringConfig on the KMT calibration actors.
    suspicious_below: float = Field(default=.34, gt=0, lt=1)
    genuine_at: float = Field(default=.48, gt=0, lt=1)
    low_votes: int = Field(default=3, ge=2, le=6)
    # Keep a full 90 s of continuous 15 s checks. The time cutoff still
    # expires older votes when the user pauses. See research/compare_history.py.
    history_size: int = Field(default=6, ge=3, le=8)
    horizon_seconds: int = Field(default=90, ge=45, le=240)

    @model_validator(mode="after")
    def ordered(self):
        if self.suspicious_below >= self.genuine_at or self.low_votes > self.history_size:
            raise ValueError("invalid session thresholds or vote counts")
        if self.horizon_seconds < self.low_votes * WINDOW_SECONDS:
            raise ValueError("risk history too short for the configured number of votes")
        return self

    def observation(self, score):
        if score is None:
            return "insufficient"
        if score < self.suspicious_below:
            return "suspicious"
        return "genuine_like" if score >= self.genuine_at else "uncertain"

    def decide(self, history, now, previous="insufficient"):
        """Ordered (time in seconds, score) pairs, restricted to one profile."""
        recent = [self.observation(score) for at, score in history if 0 <= now - at < self.horizon_seconds]
        if not recent or recent[-1] == "insufficient":
            return "insufficient"
        eligible = [value for value in recent if value != "insufficient"][-self.history_size:]
        if recent[-1] == "suspicious" and eligible.count("suspicious") >= self.low_votes:
            return "suspicious"
        if recent[-1] == "genuine_like" and (eligible[-3:].count("genuine_like") >= 2
                                              or previous == "genuine_like"):
            return "genuine_like"
        return "uncertain"

    def next_state(self, prior, at, score, previous, last_at):
        """Advance a session by one window.

        ``prior`` holds earlier scored (time, score) pairs since the last
        passkey check, oldest first. ``previous`` and ``last_at`` describe the
        state after the previous window. Insufficient windows are passed with
        ``score=None`` and are not added to ``prior`` by callers.
        """
        cutoff = at - self.horizon_seconds
        rows = [(stamp, value) for stamp, value in prior if stamp > cutoff][-(self.history_size - 1):]
        rows.append((at, score))
        warm = last_at is not None and last_at > cutoff and len(rows) > 1
        return self.decide(rows, at, previous if warm else "insufficient")


class SessionTracker:
    """In-memory replay of the server's per-session state, for offline evaluation."""

    def __init__(self, policy):
        self.policy = policy
        self.prior = []
        self.state = "insufficient"
        self.last_at = None

    def observe(self, at, score):
        self.state = self.policy.next_state(self.prior, at, score, self.state, self.last_at)
        if score is not None:
            self.prior.append((at, score))
        self.last_at = at
        return self.state
