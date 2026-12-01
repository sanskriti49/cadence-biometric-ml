from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import torch

from research.browser.events import Recording
from research.browser.metric_lab import make_encoder, negative_distance
from research.browser.representations import characterize, clock_derivatives
from research.browser.risk_lab import compare, trajectory
from research.browser.study_admin import study_cards
from research.browser.transfer import export_keyboard, import_keyboard


def test_mining_operates_on_one_candidate_pool():
    positive = torch.tensor([.2, .9])
    negatives = torch.tensor([[.1, .25, .8], [.2, .8, .85]])
    for strategy, expected, found in (
        ("random", [.1, .2], [True, True]), ("hard", [.1, .2], [True, True]),
        ("semi", [.25, .2], [True, False]),
    ):
        selected, valid = negative_distance(positive, negatives, strategy, .3)
        torch.testing.assert_close(selected, torch.tensor(expected))
        assert valid.tolist() == found


def test_gap_breaks_motion_derivatives_and_constant_feature_has_no_identity_share():
    points = [
        {"at_ms": t, "x": i / 10., "y": .2, "kind": "move"}
        for i, t in enumerate([0, 30, 60, 500, 530])
    ]
    recording = Recording.model_validate({"schema_version": "browser-timing-v1",
                                          "keyboard": [], "pointer": points})
    a, angle, jerk = clock_derivatives(recording)
    assert len(a) == len(angle) == 1 and not jerk
    assert angle[0] == pytest.approx(0.)
    rows = [SimpleNamespace(genuine=True, account=person, attempt_id=f"{person}{i}")
            for person in "ab" for i in range(3)]
    entries = {row.attempt_id: (["constant"], np.array([2.833213]), np.array([True])) for row in rows}
    assert characterize(rows, entries)["constant"]["between_share"] == 0


def test_transfer_load_freeze_partial_and_digest(tmp_path):
    source = make_encoder("bigru")
    path = tmp_path / "keyboard"
    export_keyboard(path, source, {"evidence": "fixture"})
    for mode in ("frozen", "partial", "full"):
        candidate = make_encoder("bigru")
        import_keyboard(path, candidate, mode)
        for from_source, from_artifact in zip(source.keyboard.parameters(), candidate.keyboard.parameters()):
            torch.testing.assert_close(from_source, from_artifact)
        assert candidate.keyboard.conv.weight.requires_grad is (mode == "full")
        assert candidate.keyboard.gru.weight_ih_l0.requires_grad is (mode != "frozen")
        assert candidate.mouse.conv.weight.requires_grad
    with (path / "keyboard.pt").open("ab") as handle:
        handle.write(b"changed")
    with pytest.raises(ValueError, match="digest"):
        import_keyboard(path, make_encoder("bigru"), "full")


def test_ordered_policy_ignores_missing_evidence_without_erasing_recent_history():
    series = ["genuine_like", "suspicious", "insufficient", "suspicious"]
    states = trajectory(series, "two_of_three")
    assert [row["prompt"] for row in states] == [False, False, False, True]
    summary = compare([(series, 1), (["genuine_like"] * 4, None)])
    assert summary["two_of_three"]["new_prompt_after_switch"] == 1
    assert summary["two_of_three"]["delay_windows"][2] == 3


def test_task_cards_keep_all_actor_pairs_in_partition(tmp_path):
    import json

    root = tmp_path / "study"
    study_cards(root, 12, 42)
    plan = json.loads((root / "split.json").read_bytes())["participants"]
    cards = list(Path(root).glob("*.task.json"))
    assert len(cards) == 12
    for file in cards:
        card = json.loads(file.read_bytes())
        assert sum(r["attempts"] for r in card["tasks"] if r["phase"] == "enrollment") == 10
        assert {row["visit"] for row in card["tasks"]} == {1, 2, 3, 4}
        assert all(plan[card["typist"]] == plan[row["account"]] for row in card["tasks"])


def test_withdrawal_filters_both_roles_in_partial_study(tmp_path):
    import json
    from research.browser.study_admin import withdraw

    original = tmp_path / "incomplete.jsonl"
    rows = [{"typist": "p-abcdefgh", "account": "p-ijklmnop"},
            {"typist": "p-ijklmnop", "account": "p-abcdefgh"},
            {"typist": "p-ijklmnop", "account": "p-ijklmnop"}]
    original.write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
    output = tmp_path / "filtered"
    withdraw(original, {"p-abcdefgh": "train", "p-ijklmnop": "train"}, "p-abcdefgh", output)
    assert (output / "recordings.jsonl").read_text(encoding="utf-8").splitlines() == [json.dumps(rows[2])]
    assert json.loads((output / "withdrawal.json").read_bytes())["removed_rows"] == 2
