"""Score polarity shared by research audits and the shadow API."""
from math import isfinite


def outcome(score, threshold):
    """Return an observation when higher scores indicate genuine behavior."""
    if score is None or not isfinite(score):
        return "insufficient"
    return "genuine_like" if score >= threshold else "suspicious"
