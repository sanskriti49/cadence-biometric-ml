"""Fabricated fields in this module exercise data intake, never biometric accuracy."""
from datetime import date, timedelta
from hashlib import sha256
import sys

import pytest
import json
from uuid import uuid4

from research.browser.study_admin import retire_collection, study_cards
from research.browser.study_intake import assignments, compile_exports


def row_for(code, rule, number):
    typist, account, phase, condition, visit, _ = rule
    delta = number * .01
    keys = [{"start_ms": i * 80. + delta, "end_ms": i * 80. + 45. + delta} for i in range(10)]
    points = [{"at_ms": i * 30. + delta, "x": i * .01, "y": .2, "kind": "move"} for i in range(15)]
    return {"study_schema": "browser-study-v1", "evidence": "browser-research",
            "attempt_id": uuid4().hex, "typist": typist, "account": account,
            "day": (date(2025, 3, 1) + timedelta(days=visit * 2)).isoformat(),
            "phase": phase, "task": "practice-form-v1", "practice_rounds": 2, "input": condition,
            "consent": True, "consent_version": "study-consent-v2", "session_id": str(uuid4()),
            "assignment_id": code, "study_visit": visit, "window_index": 1,
            "recording": {"schema_version": "browser-timing-v1",
                          "keyboard": keys if condition not in ("pointer", "autofill") else [],
                          "pointer": points if condition not in ("keyboard", "autofill") else []}}


@pytest.fixture
def compiled_assignments(tmp_path):
    plan_dir, exports = tmp_path / "plan", tmp_path / "exports"
    exports.mkdir()
    study_cards(plan_dir, 20, 42)
    plan = json.loads((plan_dir / "split.json").read_bytes())
    cards = assignments(plan_dir, plan)
    count = 0
    records = []
    for code, rule in cards.items():
        assert plan["research_groups"][rule[0]] == plan["research_groups"][rule[1]]
        for _ in range(rule[-1]):
            count += 1
            records.append(row_for(code, rule, count))
    source = exports / "operator-fixture.jsonl"

    source.write_text("\n".join(map(json.dumps, records)), encoding="utf-8")
    ready = tmp_path / "ready"
    result = compile_exports(plan_dir, exports, ready)
    assert result["export_ready"] and result["rows"] == count and not result["missing_by_assignment"]
    assert (ready / "recordings.jsonl").exists()
    assert (ready / "split.json").exists()
    return plan_dir, plan, exports, records, source, ready


def test_research_lock_binds_policy_and_blocks_a_second_run(tmp_path, monkeypatch, compiled_assignments):
    pytest.importorskip("sklearn")
    *_, ready = compiled_assignments

    # Rehearse the coordinator's lock using stubbed development metadata; no
    # fitting, scoring, or performance evidence comes from these records.
    from research.browser import hybrid_lab
    corpus, split_path = ready / "recordings.jsonl", ready / "split.json"
    report, lock_file, final_report = (tmp_path / name for name in ("dev.json", "lock.json", "final.json"))
    report.write_text(json.dumps({"evidence": "browser-research", "test_opened": False,
        "fingerprints": {"dataset": sha256(corpus.read_bytes()).hexdigest(),
                         "plan": sha256(split_path.read_bytes()).hexdigest(),
                         "pipeline": hybrid_lab.pipeline_fingerprint()},
        "steps": 2, "threads": 1,
        "runs": [{"seed": 42, "transfer_mode": "none", "weights_sha256": "a" * 64,
                  "baseline": [{"k": 5, "target_far": .05, "draw": 201, "calibration": group,
                                "arms": {"statistical": {"cutoff": .4}}}
                               for group in ("validation_a", "validation_b")]}]}),
        encoding="utf-8")
    args = ["hybrid_lab", "--recordings", str(corpus), "--plan", str(split_path)]
    monkeypatch.setattr(sys, "argv", args + ["--output", str(lock_file), "--freeze-from", str(report)])
    hybrid_lab.main()
    seen = []
    def fake_run(parts, cache, command, evidence, fingerprints):
        seen.append(command.evaluation_lock["arm"])
        memberships = [{row.account for row in group} for group in parts.values()]
        assert len(parts["test"]) > 0
        assert sum(map(len, memberships)) == len(set.union(*memberships))
    monkeypatch.setattr(hybrid_lab, "run", fake_run)
    monkeypatch.setattr(sys, "argv", args + ["--output", str(final_report), "--locked-browser-test",
                                           "--lock", str(lock_file)])
    with monkeypatch.context() as context:
        context.setattr(hybrid_lab, "pipeline_fingerprint", lambda: "changed")
        with pytest.raises(ValueError, match="incompatible"):
            hybrid_lab.main()
    assert not lock_file.with_suffix(".json.used").exists()
    hybrid_lab.main()
    assert seen == ["statistical"]
    with pytest.raises(FileExistsError):
        hybrid_lab.main()


def test_assignment_bound_intake_rejects_contaminated_roles_and_modalities(tmp_path, compiled_assignments):
    plan_dir, plan, exports, records, source, _ = compiled_assignments
    first = records[0]
    role = plan["research_groups"][first["account"]]
    other = next(person for person, group in plan["research_groups"].items() if group != role)
    first["typist"] = other
    records[1]["account"] = other
    missing_mouse = next(row for row in records[2:] if row["input"] == "desktop")
    missing_mouse["recording"]["pointer"] = []
    source.write_text("\n".join(map(json.dumps, records)), encoding="utf-8")
    denied = tmp_path / "denied"
    result = compile_exports(plan_dir, exports, denied, True)
    assert not result["export_ready"]
    assert [case["reason"] for case in result["defects"]] == [
        "assignment_or_consent_mismatch", "assignment_or_consent_mismatch", "incomplete_or_wrong_modality",
    ]
    assert not (denied / "recordings.jsonl").exists()


def test_missing_visit_reports_gaps_without_publishing_incomplete_corpus(tmp_path):
    plan_dir, exports = tmp_path / "plan", tmp_path / "exports"
    exports.mkdir()
    study_cards(plan_dir, 8, 42)
    plan = json.loads((plan_dir / "split.json").read_bytes())
    code, rule = next(iter(assignments(plan_dir, plan).items()))
    (exports / "one.jsonl").write_text(json.dumps(row_for(code, rule, 1)), encoding="utf-8")
    result = compile_exports(plan_dir, exports, tmp_path / "review")
    assert not result["export_ready"]
    assert result["missing_by_assignment"] and not result["defects"]


def test_progress_does_not_count_duplicate_uploads(tmp_path):
    plan_dir, exports = tmp_path / "plan", tmp_path / "exports"
    exports.mkdir()
    study_cards(plan_dir, 8, 42)
    plan = json.loads((plan_dir / "split.json").read_bytes())
    code, rule = next(iter(assignments(plan_dir, plan).items()))
    row = json.dumps(row_for(code, rule, 1))
    for name in ("first.jsonl", "second.jsonl"):
        (exports / name).write_text(row, encoding="utf-8")
    output = tmp_path / "progress"
    report = compile_exports(plan_dir, exports, output, report_only=True)
    assert report["expected_attempts"] == 8 * 27
    assert report["progress_by_visit"][rule[0]][rule[4]] == {"planned": 5, "received": 1, "remaining": 4}
    assert report["defects"][0]["reason"] == "duplicate_or_invalid_session"
    assert not report["export_ready"]
    assert not (output / "recordings.jsonl").exists()


def test_retiring_collection_preserves_remaining_tasks_and_filters_both_roles(tmp_path, compiled_assignments):
    plan_dir, plan, exports, records, source, _ = compiled_assignments
    retired = records[0]["typist"]
    output = tmp_path / "revised"
    retire_collection(plan_dir, exports, retired, output)
    remaining = json.loads((output / "plan" / "split.json").read_bytes())
    assert retired not in remaining["participants"]
    assert remaining["research_groups"] == {key: value for key, value in plan["research_groups"].items()
                                            if key != retired}
    previous = assignments(plan_dir, plan)
    assert assignments(output / "plan", remaining) == {key: value for key, value in previous.items()
                                                      if retired not in value[:2]}
    source_copy = next((output / "incoming").glob("*.jsonl"))
    filtered = [json.loads(line) for line in source_copy.read_bytes().splitlines()]
    assert filtered == [row for row in records if retired not in (row["typist"], row["account"])]
    assert len(source.read_bytes().splitlines()) == len(records)
