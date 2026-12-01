from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace
from uuid import UUID

import pytest
import torch

from research.browser.bundle import Architecture, ShadowBrowserBundle, encode
from research.browser.events import Recording
from research.browser.neural import NeuralCandidate, cosine01
from research.browser.personal import PersonalBrowserModel
from research.browser.neural_study import SequenceRun, evaluate_held_out, fit_and_calibrate, read_sequences, replay_scores
from research.browser.transfer import export_keyboard


def scripted_recording(actor, nonce):
    slower = actor % 2
    return {"schema_version": "browser-timing-v1",
            "keyboard": [{"start_ms": i * (130 + 135 * slower) + nonce / 100,
                          "end_ms": i * (130 + 135 * slower) + (55 + 120 * slower) + nonce / 100 + i % 4}
                         for i in range(20)],
            "pointer": [{"at_ms": i * (36 + slower * 12) + nonce / 100,
                         "x": .12 + (i % 7) * (.045 + .072 * slower), "y": .2 + (i % 5) * .04, "kind": "move"}
                        for i in range(26)]}


def write_scripted_sequences(root):
    for split_index, split in enumerate(("fit", "calibration", "test")):
        directory = root / split
        directory.mkdir(parents=True)
        for actor in range(2 * split_index, 2 * split_index + 2):
            other = actor ^ 1
            for control in (True, False):
                base = datetime(2026, 4, 1, tzinfo=timezone.utc) + timedelta(days=actor * 2 + int(control))
                run_id = UUID(int=1 + actor * 2 + int(control))
                payload = {"schema": "cadence-sequences-v1", "run_id": str(run_id), "split": split,
                           "source": "scripted-fixture", "owner": f"p-owner{actor}", "account_ref": f"{actor:064x}",
                           "takeover_actor": None if control else f"p-owner{other}", "control": control,
                           "started_at": base.isoformat(), "ended_at": (base + timedelta(seconds=110)).isoformat(),
                           "handover_at": None if control else (base + timedelta(seconds=48)).isoformat(),
                           "enrollment": [scripted_recording(actor, actor * 20 + n) for n in range(5)], "windows": []}
                for i in range(6):
                    first = base + timedelta(seconds=16 * i + 1)
                    last = first + timedelta(seconds=15)
                    recording = scripted_recording(actor if control or i < 3 else other,
                                                   1000 + actor * 100 + i + 20 * int(control))
                    payload["windows"].append({"from": first.isoformat(), "until": last.isoformat(),
                                               "recorded_at": last.isoformat(), "active_seconds": 7, "recording": recording})
                (directory / f"sequence-{run_id}.json").write_text(json.dumps(payload), encoding="utf-8")


def test_scratch_transfer_holdout_and_five_shot_live_scorer(tmp_path):
    previous = torch.get_num_threads()
    torch.set_num_threads(1)
    try:
        write_scripted_sequences(tmp_path)
        source = Architecture(width=12).create()
        keyboard = tmp_path / "keyboard"
        export_keyboard(keyboard, source, {"evidence": "test-fixture"})
        artifact = tmp_path / "trial"
        fit_and_calibrate(SimpleNamespace(fit=tmp_path / "fit", calibration=tmp_path / "calibration",
                          keyboard=keyboard, output=artifact, max_control_frr=.1, steps=8, seed=42))
        transferred = ShadowBrowserBundle(artifact / "transfer").model
        scratch = ShadowBrowserBundle(artifact / "scratch").model
        assert torch.equal(transferred.keyboard.conv.weight, source.keyboard.conv.weight)
        assert not torch.equal(transferred.keyboard.conv.weight, scratch.keyboard.conv.weight)
        torch.manual_seed(42)
        initial = Architecture(width=12, embedding_dim=32).create()
        assert not torch.equal(transferred.mouse.conv.weight, initial.mouse.conv.weight)

        evaluation = SimpleNamespace(artifact=artifact, test=tmp_path / "test")
        evaluate_held_out(evaluation)
        report = json.loads((artifact / "evaluation.json").read_text())
        assert set(report["held_out"]) == {"statistical", "scratch", "transfer", "hybrid-scratch", "hybrid-transfer"}
        assert all(value["evidence"]["genuine"]["windows"] == 18 for value in report["held_out"].values())
        assert not report["promotable"]
        with pytest.raises((OSError, ValueError)):
            NeuralCandidate(artifact, promote=True)
        candidate = NeuralCandidate(artifact)
        plan = json.loads((artifact / "plan.json").read_text())
        payload = next((tmp_path / "test").glob("sequence-*.json")).read_bytes()
        run = SequenceRun.model_validate_json(payload)
        profile = candidate.enroll(run.enrollment)
        assert profile.norm().item() == pytest.approx(1.) and candidate.policy is None
        assert 0 <= candidate.score(run.windows[0].recording, profile) <= 1
        assert candidate.score(Recording(schema_version="browser-timing-v1", keyboard=[], pointer=[]), profile) is None
        shadow = candidate.bundle.model
        compared = replay_scores([run], {plan["shadow"]: shadow})[plan["shadow"]][0]
        assert candidate.score(run.windows[0].recording, profile) == pytest.approx(compared.windows[0].score, abs=1e-6)
        live = candidate.enroll_live(run.enrollment)
        assert torch.equal(live[0], profile)
        probe = run.windows[0].recording
        _, quality = PersonalBrowserModel.feature_vector(probe)
        assert candidate.score_live(probe, live, quality) == (candidate.score(probe, profile), None)
        for index, (stream, omitted) in enumerate((("keyboard", "pointer"), ("pointer", "keyboard")), start=1):
            partial = probe.model_copy(update={omitted: []})
            _, quality = PersonalBrowserModel.feature_vector(partial)
            vector, = encode(shadow, [partial], modality=stream)
            full_score, preview = candidate.score_live(partial, live, quality)
            assert full_score is None and preview["modality"] == stream
            assert preview["score"] == pytest.approx(cosine01(vector, live[index]))
            assert candidate.score_live(partial, profile, quality) == (None, None)
        with pytest.raises(ValueError, match="duplicate run|more than one split"):
            read_sequences(tmp_path / "calibration", "calibration", plan["registry"])
    finally:
        torch.set_num_threads(previous)


def test_rejects_cross_role_participant_leak(tmp_path):
    write_scripted_sequences(tmp_path)
    registry = {"actors": {}, "owners": {}, "accounts": {}, "runs": [], "recordings": {}}
    read_sequences(tmp_path / "fit", "fit", registry)
    path = next(path for path in (tmp_path / "calibration").glob("sequence-*.json")
                if not json.loads(path.read_text())["control"])
    payload = json.loads(path.read_text())
    payload["takeover_actor"] = "p-owner0"
    path.write_text(json.dumps(payload))
    with pytest.raises(ValueError, match="including takeover roles"):
        read_sequences(tmp_path / "calibration", "calibration", registry)


def test_study_import_accepts_slower_setup_and_keeps_the_live_window_limit(tmp_path):
    write_scripted_sequences(tmp_path)
    path = next((tmp_path / "fit").glob("sequence-*.json"))
    payload = json.loads(path.read_text())
    for point in payload["enrollment"][0]["pointer"]:
        point["at_ms"] += 22_000
    payload_copy = json.dumps(payload)
    path.write_text(payload_copy)
    registry = {"actors": {}, "owners": {}, "accounts": {}, "runs": [], "recordings": {}}
    assert read_sequences(tmp_path / "fit", "fit", registry)

    payload = json.loads(payload_copy)
    for point in payload["windows"][0]["recording"]["pointer"]:
        point["at_ms"] += 22_000
    path.write_text(json.dumps(payload))
    registry = {"actors": {}, "owners": {}, "accounts": {}, "runs": [], "recordings": {}}
    with pytest.raises(ValueError, match="deployed window duration"):
        read_sequences(tmp_path / "fit", "fit", registry)


def test_human_artifact_live_parity_and_shadow_only():
    from pathlib import Path
    from research.browser.bundle import similarity
    from ml.cadence.model import MODALITIES, display_score, extract, fuse, margin, pointer_evidence
    from research.browser.neural import load_candidate

    artifact = Path(__file__).resolve().parents[2] / "models/browser-human-kmt"
    candidate = load_candidate(artifact, shadow_arm="")
    with pytest.raises(ValueError, match="only as its own shadow"):
        load_candidate(artifact, promote=True)
    assert candidate.policy is None and candidate.evidence == "human-public-pretrained"
    assert all(not model.training and not any(p.requires_grad for p in model.parameters())
               for model in candidate.models.values())
    enrollment = [Recording.model_validate(scripted_recording(0, n)) for n in range(5)]
    probe = Recording.model_validate(scripted_recording(1, 6))
    profile = candidate.enroll_live(enrollment)
    assert profile.norm(dim=1).tolist() == pytest.approx([1., 1.])
    evidence, vectors = candidate.encode([probe])
    expected = {stream: similarity(vectors[stream][0], profile[i]) for i, stream in enumerate(MODALITIES)}
    equal, dynamic = fuse({stream: margin(value, candidate.calibration[stream]) for stream, value in expected.items()},
                          evidence[0])
    assert dynamic is not None
    full, matches = candidate.score_live(probe, profile, {})
    assert full == pytest.approx(display_score(equal, candidate.calibration["equal"]))
    assert matches["cosine"] == pytest.approx(expected)
    for stream, missing in (("keyboard", "pointer"), ("pointer", "keyboard")):
        fused, partial = candidate.score_live(probe.model_copy(update={missing: []}), profile, {})
        assert fused is None and partial[missing] is None and partial["fused"] is None
        assert partial[stream] == pytest.approx(matches[stream])
    native = [(p.at_ms, p.x * 840 + 100, p.y * 840 + 300, p.kind == "press") for p in probe.pointer]
    assert torch.allclose(extract(probe)["pointer"].values, pointer_evidence(native).values, atol=1e-6)


def test_human_round_robin_counts_unique_windows_and_rejects_fixture_publication(tmp_path):
    from pathlib import Path
    from ml.cadence.model import HumanCandidate
    from research.browser.human_study import fusion_scores, round_robin, run_study, summarize

    root = Path(__file__).resolve().parents[2] / "models"
    artifacts = root / "browser-human-kmt", root / "browser-scripted"
    candidate, comparator = HumanCandidate(artifacts[0]), NeuralCandidate(artifacts[1])
    runs = []
    for actor in range(3):
        base = datetime(2026, 4, 1, tzinfo=timezone.utc) + timedelta(days=actor)
        payload = {"schema": "cadence-sequences-v1", "run_id": str(UUID(int=actor + 1)), "split": "test",
                   "source": "scripted-fixture", "owner": f"p-round{actor}", "account_ref": f"{actor:064x}",
                   "takeover_actor": None, "control": True, "started_at": base.isoformat(),
                   "ended_at": (base + timedelta(seconds=130)).isoformat(), "handover_at": None,
                   "enrollment": [scripted_recording(actor, 100 * actor + n) for n in range(5)], "windows": []}
        for index in range(8):
            first = base + timedelta(seconds=index * 16)
            last = first + timedelta(seconds=15)
            payload["windows"].append({"from": first.isoformat(), "until": last.isoformat(),
                                       "recorded_at": last.isoformat(), "active_seconds": 3,
                                       "recording": scripted_recording(actor, 1000 + actor * 10 + index)})
        path = tmp_path / f"sequence-{actor}.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        runs.append(SequenceRun.model_validate_json(path.read_bytes()))
    data = round_robin(runs, candidate, comparator)
    scores, _ = fusion_scores(data, candidate.calibration)
    result = summarize(data, scores, {})
    assert result["counts"]["unique_genuine_windows"] == 24
    assert result["counts"]["impostor_comparisons"] == 48
    assert result["matched_comparisons"] == 72
    assert result["metrics"]["equal"]["genuine"]["count"] == 24
    assert "far" not in result["metrics"]["equal"]
    with pytest.raises(ValueError, match="only accepts consented"):
        run_study(descriptives=tmp_path, artifact=artifacts[0], scripted_path=artifacts[1])


def test_revised_human_artifact_supports_independent_five_shot_shadow_enrollment():
    from pathlib import Path
    from ml.cadence.model import REVISED_SCHEMA
    from research.browser.neural import compose_score, load_candidate

    artifact = Path(__file__).resolve().parents[2] / "models/browser-human-kmt-v2"
    with pytest.raises(ValueError, match="only as its own shadow"):
        load_candidate(artifact, promote=True)
    candidate = load_candidate(artifact)
    assert candidate.schema == REVISED_SCHEMA and candidate.policy is None
    enrollment = [Recording.model_validate(scripted_recording(0, n)) for n in range(5)]
    probe = Recording.model_validate(scripted_recording(1, 6))
    profile = candidate.enroll_live([*enrollment[:4], enrollment[4].model_copy(update={"pointer": []})])
    assert profile.norm(dim=1).tolist() == pytest.approx([1., 0.])
    combined, display = candidate.score_live(probe, profile, {})
    assert combined is None and display["fused"] is None and display["pointer"] is None
    assert display["enrolled"] == {"keyboard": True, "pointer": False}
    assert 0 <= display["keyboard"] <= 1
    assert compose_score("statistical", None, combined) is None
    full = candidate.enroll_live(enrollment)
    combined, display = candidate.score_live(probe, full, {})
    assert combined == display["fused"] and 0 <= combined <= 1
    for stream, missing in (("keyboard", "pointer"), ("pointer", "keyboard")):
        combined, display = candidate.score_live(probe.model_copy(update={missing: []}), full, {})
        assert combined is None and display[missing] is None and 0 <= display[stream] <= 1
    with pytest.raises(ValueError, match="centroids"):
        candidate.score_live(probe, full * 2, {})
