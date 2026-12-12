"""Freeze a policy on consented calibration runs, then evaluate disjoint browser takeovers."""
import argparse
import json
from collections import defaultdict
from pathlib import Path
from statistics import mean, median
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, model_validator

from research.browser.events import StrictModel
from ml.cadence.policy import RiskPolicy, WINDOW_SECONDS
from research.browser.metrics import auc, eer, roc_points


Code = Annotated[str, Field(pattern=r"^p-[a-z0-9]{4,32}$")]
Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class ScoredWindow(StrictModel):
    score: float | None = Field(ge=0, le=1)
    recorded_at: AwareDatetime
    captured_from: AwareDatetime = Field(alias="from")
    until: AwareDatetime
    active_seconds: int = Field(ge=0, le=WINDOW_SECONDS)


class StepUp(StrictModel):
    outcome: Literal["required", "requested", "failed", "abandoned", "verified", "recovered"]
    recorded_at: AwareDatetime


class SoloContext(StrictModel):
    pace: Literal["usual", "slow", "fast"]
    task: Literal["writing", "editing", "mixed"]


class Run(StrictModel):
    solo: SoloContext | None = None
    schema_version: Literal["cadence-takeover-v1"] = Field(alias="schema")
    run_id: UUID
    owner: Code
    account_ref: Digest
    takeover_actor: Code | None
    control: bool
    split: Literal["calibration", "test"]
    started_at: AwareDatetime
    handover_at: AwareDatetime | None
    ended_at: AwareDatetime
    model: Digest
    policy: RiskPolicy
    windows: list[ScoredWindow]
    step_ups: list[StepUp]

    def phase(self, window):
        if self.handover_at is None or window.until <= self.handover_at:
            return "genuine"
        return "takeover" if window.captured_from >= self.handover_at else "boundary"

    @model_validator(mode="after")
    def verify_protocol(self):
        handover = self.handover_at
        if (self.control != (self.takeover_actor is None) or self.control != (handover is None)
                or self.owner == self.takeover_actor or self.started_at >= self.ended_at
                or (handover and not self.started_at < handover < self.ended_at)):
            raise ValueError("incomplete or inconsistent control/takeover assignment")
        last = self.started_at
        for window in self.windows:
            length = (window.until - window.captured_from).total_seconds()
            if not (last <= window.captured_from < window.until <= window.recorded_at <= self.ended_at
                    and 2 <= length <= WINDOW_SECONDS + 10):
                raise ValueError("window timestamps overlap or lie outside the study run")
            last = window.recorded_at
        phases = {self.phase(window) for window in self.windows}
        if "genuine" not in phases or (handover and "takeover" not in phases):
            raise ValueError("collect complete windows for each assigned phase, including abstentions")
        last_event = self.started_at
        for event in self.step_ups:
            if not last_event <= event.recorded_at <= self.ended_at or event.outcome == "verified":
                raise ValueError("finish the run before a successful passkey recovery")
            last_event = event.recorded_at
        return self


class CalibrationReceipt(StrictModel):
    schema_version: Literal["cadence-takeover-calibration-v1"]
    model: Digest
    policy: RiskPolicy
    participants: list[Code]
    account_refs: list[Digest]
    calibration: dict


def read_runs(directory, split):
    runs = []
    run_ids, actors, accounts = set(), set(), {}
    owner_accounts = {}
    paths = [*directory.glob("takeover-*.json"), *directory.glob("cadence-run-*.json")]
    for path in sorted(paths):
        try:
            run = Run.model_validate_json(path.read_bytes())
        except ValueError as exc:
            raise ValueError(f"{path.name}: {exc}") from None
        if run.split != split or run.run_id in run_ids:
            raise ValueError(f"{path.name}: unexpected split or duplicate run")
        if (accounts.setdefault(run.account_ref, run.owner) != run.owner
                or owner_accounts.setdefault(run.owner, run.account_ref) != run.account_ref):
            raise ValueError(f"{path.name}: use one account and one participant code per owner across runs")
        run_ids.add(run.run_id)
        actors.add(run.owner)
        if run.takeover_actor:
            actors.add(run.takeover_actor)
        runs.append(run)
    if not runs or len({run.model for run in runs}) != 1:
        raise ValueError("Supply completed takeover exports from a single model version.")
    return runs, actors, set(accounts)


def replay(run, policy):
    history = []
    state = "insufficient"
    last = -float("inf")
    for window in run.windows:
        now = window.recorded_at.timestamp()
        history.append((now, window.score))
        if now - last >= policy.horizon_seconds:
            state = "insufficient"
        state = policy.decide(history, now, state)
        if state == "suspicious":
            return window.recorded_at
        last = now
    return None


def ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def measure(runs, policy, observed=False, *, rank=True):
    controls = takeovers = control_alarms = pre_handover_alarms = 0
    delays = []
    counts = defaultdict(list)
    scores = defaultdict(lambda: defaultdict(list))
    for run in runs:
        predicted = replay(run, policy)
        if observed:
            required = [event.recorded_at for event in run.step_ups if event.outcome == "required"]
            if required != ([] if predicted is None else [predicted]):
                raise ValueError(f"{run.run_id}: live step-up history differs from frozen replay")
        if run.control:
            controls += 1
            control_alarms += predicted is not None
        else:
            takeovers += 1
            if predicted is not None and predicted < run.handover_at:
                pre_handover_alarms += 1
            elif predicted is not None:
                delays.append((predicted - run.handover_at).total_seconds())
        session_scores = defaultdict(list)
        for window in run.windows:
            phase = run.phase(window)
            counts[phase].append(window)
            if window.score is not None and phase != "boundary":
                session_scores[phase].append(window.score)
        for phase, values in session_scores.items():
            actor = run.owner if phase == "genuine" else run.takeover_actor
            scores[phase][actor].append(median(values))

    def phase_metrics(phase):
        windows = counts[phase]
        scored = sum(window.score is not None for window in windows)
        return {"windows": len(windows), "predictions": scored, "coverage": ratio(scored, len(windows)),
                "insufficient_evidence_rate": ratio(len(windows) - scored, len(windows)),
                "event_active_seconds": sum(window.active_seconds for window in windows)}

    genuine = phase_metrics("genuine")
    takeover = phase_metrics("takeover")
    cutoff = policy.suspicious_below
    far = sum(window.score is not None and window.score >= cutoff for window in counts["takeover"])
    frr = sum(window.score is not None and window.score < cutoff for window in counts["genuine"])
    gen = [1 - median(values) for values in scores["genuine"].values()]
    imp = [1 - median(values) for values in scores["takeover"].values()]
    sufficient_rank = rank and min(len(gen), len(imp)) >= 3
    return {"control_sessions": controls, "takeover_sessions": takeovers,
            "window_far_at_low_cutoff": ratio(far, takeover["predictions"]),
            "window_frr_at_low_cutoff": ratio(frr, genuine["predictions"]),
            "control_session_frr": ratio(control_alarms, controls),
            "takeover_session_far": ratio(takeovers - len(delays), takeovers),
            "takeover_detection_rate": ratio(len(delays), takeovers), "detected_takeovers": len(delays),
            "false_alarms": control_alarms + pre_handover_alarms,
            "false_alarms_per_session": ratio(control_alarms + pre_handover_alarms, len(runs)),
            "false_alarms_per_genuine_event_active_hour": ratio(
                control_alarms + pre_handover_alarms, genuine["event_active_seconds"] / 3600),
            "takeovers_already_restricted": pre_handover_alarms,
            "detection_delay_seconds": {"median": median(delays) if delays else None, "all_detected": sorted(delays)},
            "evidence": {"genuine": genuine, "takeover": takeover, "boundary": phase_metrics("boundary")},
            "participant_median_ranking": {"genuine_actors": len(gen), "takeover_actors": len(imp),
                "roc_auc": auc(roc_points(gen, imp)) if sufficient_rank else None,
                "eer": eer(gen, imp)["eer"] if sufficient_rank else None}}


def calibrate(runs, max_control_frr):
    if any(len({run.owner for run in runs if run.control == control}) < 2 for control in (True, False)):
        raise ValueError("Calibration needs at least two independent owners for controls and for takeovers.")
    if len({run.takeover_actor for run in runs if not run.control}) < 2:
        raise ValueError("Calibration needs at least two different takeover participants.")
    choices = []
    baseline = RiskPolicy()
    for cutoff in (.22, .26, .30, .34, .38, .42, .46, .50, .54, .58, .62):
        candidate = RiskPolicy(suspicious_below=cutoff, genuine_at=round(cutoff + .14, 2))
        metrics = measure(runs, candidate, rank=False)
        if metrics["control_session_frr"] <= max_control_frr:
            delay = metrics["detection_delay_seconds"]["median"]
            order = (-metrics["takeover_detection_rate"], metrics["false_alarms"],
                     delay if delay is not None else float("inf"), abs(cutoff - baseline.suspicious_below))
            choices.append((order, candidate, metrics))
    if not choices:
        raise ValueError("No evaluated cutoff met the declared control false-rejection target.")
    _, candidate, _ = min(choices, key=lambda choice: choice[0])
    return candidate, measure(runs, candidate)


def solo_summary(runs):
    """Report observed interruptions for one owner, without fitting any thresholds."""
    if not runs or any(not run.control or run.account_ref != runs[0].account_ref
                       or run.policy != runs[0].policy for run in runs):
        raise ValueError("Use only owner-only runs for one account with the same policy.")
    scored = [w for run in runs for w in run.windows if w.score is not None]
    total = sum(len(run.windows) for run in runs)
    return {
        "scope": "One owner only. Cannot estimate takeover detection or population accuracy.",
        "model": runs[0].model, "policy": runs[0].policy.model_dump(),
        "runs": len(runs),
        "runs_with_restriction": sum(any(e.outcome == "required" for e in r.step_ups) for r in runs),
        "active_seconds": sum(w.active_seconds for r in runs for w in r.windows),
        "windows": total, "scored": len(scored), "insufficient": total - len(scored),
        "coverage": ratio(len(scored), total),
        "low_scores": sum(w.score < runs[0].policy.suspicious_below for w in scored),
        "sessions": [
            {"started_at": run.started_at.isoformat(),
             "context": run.solo.model_dump() if run.solo else None,
             "active_seconds": sum(w.active_seconds for w in run.windows),
             "windows": len(run.windows),
             "scored": sum(w.score is not None for w in run.windows),
             "low_scores": sum(w.score is not None and w.score < run.policy.suspicious_below
                               for w in run.windows),
             "restricted": any(e.outcome == "required" for e in run.step_ups)}
            for run in sorted(runs, key=lambda item: item.started_at)
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    fit = commands.add_parser("calibrate")
    fit.add_argument("--max-control-frr", required=True, type=float)
    fit.add_argument("--policy-out", required=True, type=Path)
    held_out = commands.add_parser("evaluate")
    held_out.add_argument("--calibration", required=True, type=Path)
    solo = commands.add_parser("solo", help="Summarize your own control runs without a second participant")
    solo.add_argument("--split", choices=("calibration", "test"), default="test")
    for command in (fit, held_out, solo):
        command.add_argument("--runs", required=True, type=Path)
        command.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    try:
        split = args.split if args.command == "solo" else ("calibration" if args.command == "calibrate" else "test")
        runs, participants, accounts = read_runs(args.runs, split)
        if args.command != "solo" and any(run.solo for run in runs):
            raise ValueError("Keep solo checks separate from formal studies.")
        if args.command == "solo":
            result = solo_summary(runs)
        elif split == "calibration":
            if not 0 <= args.max_control_frr < 1 or args.policy_out == args.output:
                raise ValueError("Choose a control FRR target in [0,1) and distinct output paths.")
            if args.policy_out.exists() or args.output.exists():
                raise ValueError("Choose fresh calibration output paths.")
            policy, metrics = calibrate(runs, args.max_control_frr)
            result = {"schema_version": "cadence-takeover-calibration-v1", "model": runs[0].model,
                      "policy": policy.model_dump(), "participants": sorted(participants), "account_refs": sorted(accounts),
                      "calibration": {"target_control_frr": args.max_control_frr, **metrics}}
            with args.policy_out.open("x", encoding="utf-8") as stream:
                stream.write(policy.model_dump_json(indent=2) + "\n")
        else:
            receipt = CalibrationReceipt.model_validate_json(args.calibration.read_bytes())
            if accounts.intersection(receipt.account_refs) or participants.intersection(receipt.participants):
                raise ValueError("Calibration/test participant or account overlap, including takeover actors.")
            if any(run.model != receipt.model or run.policy != receipt.policy for run in runs):
                raise ValueError("Held-out sessions must run the model and policy frozen by calibration.")
            if {run.control for run in runs} != {False, True}:
                raise ValueError("Held-out testing requires genuine-only controls and takeovers.")
            result = {"schema_version": "cadence-takeover-evaluation-v1", "model": receipt.model,
                      "policy": receipt.policy.model_dump(), "participant_count": len(participants),
                      **measure(runs, receipt.policy, observed=True)}
        with args.output.open("x", encoding="utf-8") as stream:
            json.dump(result, stream, indent=2, allow_nan=False)
            stream.write("\n")
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
