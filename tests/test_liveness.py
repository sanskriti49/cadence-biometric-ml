"""Anti-spoofing checks (ml.cadence.liveness) on simulated windows and their attacks."""
import pytest

from ml.cadence import liveness as L
from research import attack_sim as S
from tests.test_anti_spoof_api import dense
from ml.cadence.events import Recording


@pytest.fixture(scope="module")
def owner():
    person = S.person(3)
    return person, S.windows(person, range(30)), [L.sketch(w) for w in S.windows(person, range(30))]


def test_genuine_windows_pass(owner):
    person, _, history = owner
    for recording in S.windows(person, range(500, 510)):
        assert L.assess(recording, history).verdict == "pass"


@pytest.mark.parametrize("modify", [
    lambda r, _: r,
    lambda r, _: S.shifted(r),
    lambda r, _: S.scaled(r, .9),
    lambda r, _: S.scaled(r, 1.1),
    lambda r, _: S.jittered(r, 2),
    lambda r, other: S.spliced(r, other),
    lambda r, _: S.rotated(r),
], ids=["exact", "shifted", "slower", "faster", "jitter-2ms", "spliced", "rotated-path"])
def test_modified_replays_fail(owner, modify):
    _, recordings, history = owner
    result = L.assess(modify(recordings[4], recordings[9]), history)
    assert result.verdict == "fail" and "replay" in result.flags


def test_aligned_keyboard_match_handles_moderate_timing_noise(owner):
    _, recordings, _ = owner
    source = recordings[4].model_copy(update={"pointer": []})
    history = [L.sketch(source)]
    result = L.assess(S.jittered(source, 10, seed=17), history)
    assert result.verdict == "fail" and "aligned_keyboard_replay" in result.flags


def test_heavily_jittered_replay_is_not_detected(owner):
    # Documented limit: 20 ms of noise per event turns a replay into fresh synthetic input.
    _, recordings, history = owner
    assert "replay" not in L.assess(S.jittered(recordings[4], 20), history).flags


def test_scripted_input_votes_low_without_any_history():
    result = L.assess(S.bot("constant", 1))
    assert result.verdict == "suspect"
    assert {"constant_key_hold", "constant_key_rhythm", "scripted_pointer_path"} <= set(result.flags)


def test_superhuman_typing_is_flagged():
    keys = [{"start_ms": 10. + i * 20.3 + (i % 3), "end_ms": 10. + i * 20.3 + (i % 3) + 40 + (i % 5) * 7}
            for i in range(40)]
    recording = Recording.model_validate({"schema_version": "browser-timing-v1", "keyboard": keys, "pointer": []})
    assert "superhuman_typing" in L.assess(recording).flags


def test_untrusted_events_are_suspect_and_zero_proves_nothing(owner):
    person, _, _ = owner
    recording = S.window(person, 700)
    assert L.assess(recording, untrusted_events=2).verdict == "suspect"
    assert L.assess(recording, untrusted_events=0).verdict == "pass"


def test_very_consistent_typists_do_not_match_their_own_unrelated_windows():
    # Regression: a fixed tolerance flagged unrelated windows of a low-variance typist as partial replays.
    history = [L.sketch(Recording.model_validate(dense(seed))) for seed in range(40)]
    for seed in range(100, 120):
        assert L.assess(Recording.model_validate(dense(seed)), history).verdict == "pass"


def test_enrollment_batch_rejects_a_copied_window(owner):
    _, recordings, _ = owner
    verdicts = [item.verdict for item in L.mutual_replay(recordings[:5] + [S.shifted(recordings[0], 40.)])]
    assert verdicts.count("fail") == 2  # the original and its copy each match the other


def test_sketches_hold_no_positions_or_key_identities(owner):
    _, recordings, _ = owner
    item = L.sketch(recordings[0])
    assert set(item) == {"v", "k", "p"}
    assert all(len(row) == 2 for row in item["k"] + item["p"])
