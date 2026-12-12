from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from research.browser.events import Recording
from research.browser.personal import PersonalBrowserModel
from ml.cadence.policy import RiskPolicy, WINDOW_SECONDS
from research.browser.takeover_evaluation import Run, StepUp, main, measure, replay


def recording(press_gap=145, dwell=75, distance=.044, *, pointer=True):
    return Recording.model_validate({
        "schema_version": "browser-timing-v1",
        "keyboard": [{"start_ms": index * press_gap, "end_ms": index * press_gap + dwell} for index in range(22)],
        "pointer": [{"at_ms": index * 35, "x": .1 + (index % 9) * distance, "y": .5, "kind": "move"}
                    for index in range(30)] if pointer else [],
    })


def test_personal_model_fits_own_enrollment_and_abstains_without_both_streams():
    model = PersonalBrowserModel()
    own = [recording(press_gap=145 + index, dwell=70 + index, distance=.04 + .002 * index) for index in range(5)]
    profile = model.enroll(own)
    genuine, qualified = model.infer(recording(146, 73, .045), profile)
    changed, _ = model.infer(recording(400, 275, .1), profile)
    missing, partial = model.infer(recording(pointer=False), profile)
    legacy = RiskPolicy(suspicious_below=.42, genuine_at=.56)  # cutoffs the retired statistical model used
    assert genuine > legacy.genuine_at and changed < legacy.suspicious_below
    assert qualified["pointer"] and qualified["key_pairs"] == 22
    assert missing is None and partial["keyboard"] and not partial["pointer"]
    with pytest.raises(ValueError, match="insufficient enrollment evidence"):
        model.enroll([*own[:4], recording(pointer=False)])


def test_session_votes_hysteresis_and_freshness():
    policy = RiskPolicy()
    history = [(0, .85), (15, .81)]
    assert policy.decide(history, 15) == "genuine_like"
    history.extend([(30, .24), (45, None), (60, .20)])
    assert policy.decide(history[:3], 30) == "uncertain"
    assert policy.decide(history[:4], 45) == "insufficient"
    assert policy.decide(history, 60) == "uncertain"
    assert policy.decide([*history, (75, .15)], 75) == "suspicious"
    assert policy.decide(history, 160, "genuine_like") == "insufficient"
    with pytest.raises(ValueError, match="invalid session thresholds"):
        RiskPolicy(suspicious_below=.8, genuine_at=.6)


def example_run(owner, split, control, policy, *, actor=None):
    start = datetime(2026, 4, 1, tzinfo=timezone.utc)
    seconds = lambda offset: start + timedelta(seconds=offset)
    scores = [.8, .8, None] if control else [.8, .75, None, .22, .20, .15, None]
    run = Run.model_validate({
        "schema": "cadence-takeover-v1", "run_id": uuid4(), "owner": f"p-owner{owner}",
        "account_ref": f"{owner:064x}", "takeover_actor": None if control else f"p-guest{actor or owner}",
        "control": control, "split": split, "started_at": start, "handover_at": None if control else seconds(47),
        "ended_at": seconds(125), "model": "1" * 64, "policy": policy,
        "windows": [{"score": score, "recorded_at": seconds(index * 16 + 16), "from": seconds(index * 16 + 1),
                     "until": seconds(index * 16 + 16), "active_seconds": 4 if score is not None else 0}
                    for index, score in enumerate(scores)],
        "step_ups": [],
    })
    at = replay(run, policy)
    if at:
        run.step_ups.append(StepUp(outcome="required", recorded_at=at))
    return run


def test_replay_covers_boundary_and_abstentions_without_treating_them_as_predictions():
    policy = RiskPolicy()
    result = measure([example_run(1, "test", True, policy), example_run(1, "test", False, policy)], policy, observed=True)
    assert result["control_session_frr"] == result["takeover_session_far"] == 0
    assert result["takeover_detection_rate"] == 1
    assert result["detection_delay_seconds"]["median"] == 49
    assert result["evidence"]["boundary"]["windows"] == 1
    assert result["evidence"]["takeover"]["coverage"] == .75
    assert result["participant_median_ranking"]["roc_auc"] is None


def test_cli_freezes_policy_before_held_out_collection_and_rejects_actor_leakage(tmp_path, monkeypatch, capsys):
    calibration = tmp_path / "calibration"
    test = tmp_path / "test"
    calibration.mkdir()
    test.mkdir()

    def save(run, directory):
        path = directory / f"takeover-{run.run_id}.json"
        path.write_text(run.model_dump_json(by_alias=True), encoding="utf-8")
        return path

    receipt = tmp_path / "receipt.json"
    policy_path = tmp_path / "policy.json"
    report = tmp_path / "report.json"
    for owner in (1, 2):
        for control in (True, False):
            save(example_run(owner, "calibration", control, RiskPolicy()), calibration)
    monkeypatch.setattr("sys.argv", ["takeover", "calibrate", "--runs", str(calibration), "--max-control-frr", "0.1",
                                    "--policy-out", str(policy_path), "--output", str(receipt)])
    main()
    frozen = RiskPolicy.model_validate_json(policy_path.read_bytes())
    for owner in (3, 4, 5):
        for control in (True, False):
            save(example_run(owner, "test", control, frozen), test)
    leaked = save(example_run(5, "test", False, frozen, actor=1), test)
    monkeypatch.setattr("sys.argv", ["takeover", "evaluate", "--runs", str(test),
                                    "--calibration", str(receipt), "--output", str(report)])
    with pytest.raises(SystemExit):
        main()
    assert "participant or account overlap" in capsys.readouterr().err
    leaked.unlink()
    main()
    assert '"roc_auc": 1.0' in report.read_text(encoding="utf-8")


def test_solo_reads_browser_download_and_rejects_takeovers(tmp_path, monkeypatch):
    import json

    control = example_run(1, "test", True, RiskPolicy())
    control.step_ups.append(StepUp(outcome="required", recorded_at=control.windows[-1].recorded_at))
    source = tmp_path / "cadence-run-owner.json"
    source.write_text(control.model_dump_json(by_alias=True), encoding="utf-8")
    report = tmp_path / "solo.json"
    monkeypatch.setattr("sys.argv", ["takeover", "solo", "--runs", str(tmp_path), "--output", str(report)])
    main()
    data = json.loads(report.read_text())
    assert data["runs_with_restriction"] == data["runs"] == 1
    assert data["scored"] == 2 and data["insufficient"] == 1 and data["coverage"] == 2 / 3
    assert data["low_scores"] == 0 and data["active_seconds"] == 8
    guest = example_run(1, "test", False, RiskPolicy())
    source.write_text(guest.model_dump_json(by_alias=True), encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2
