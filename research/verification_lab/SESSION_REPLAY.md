# Session replay of available-history keyboard scoring

**Keep enforcement on baseline scoring.** The candidate is suitable for an isolated shadow comparison. It masked clear first-window anomalies, lost detections the baseline caught, and produced a genuine restriction in the calibration-actor replay. It also gained detections. Improved window EER did not translate into a uniformly safer voting policy.

## Exact scoring and isolation

The previous verification lab uses the current raw keyboard cosine and, if the immediately preceding 15-second slot in the same source trial has a score, averages the two original cosines equally. The previous input is never a smoothed score. If the current window is insufficient, the result is insufficient. The next window starts from its own score. A missing slot, actor change or trial boundary resets the offline lab history. The lab checks slot adjacency and does not implement wall-clock expiry in the browser.

This replay deliberately keeps history at the simulated handover. A live session cannot observe the actual actor boundary, so the owner and first impostor can contribute to a single score inside one claimed session. All other history is local to one constructed session and one reference. Replays start with fresh smoothing and policy state. They use earlier trials 1–5 for enrollment and later trials for queries, and only the current and immediately preceding slots can affect a score. Missing evidence breaks score smoothing, but past scored votes can remain in the policy's separate 90-second horizon.

Both arms use the same frozen shipped keyboard encoder, a five-window reference, the shipped leave-one-out personal threshold rule, and the shipped scale and bounded transform (0.5 + 0.5 × tanh((cosine − threshold) / (2 × spread))). Averaging precedes that nonlinear transform. Production's 0.34 suspicious cutoff and 3-of-last-4 scored windows rule are applied through the repository's SessionTracker. The latest window must be suspicious and counted votes must be strictly younger than 90 seconds. The experiment freezes centroids, disables adaptation, and uses keyboard alone. It tests the real voting function under controlled inputs rather than replicating the complete live pipeline.

## Paired results

The two development folds are shown separately. Each contains 12 participants. Genuine controls concatenate each owner's later trial windows. Takeovers use the claimant's trial 6 followed by a different participant's full probe trial, with nominal 15-second slots. An alarm before the handover is recorded separately and the pair is excluded from the common detection denominator if either method already restricted. Genuine hours are nominal slots at risk through the first restriction or session end.

| Fold | Mode | False locks / genuine hour | Takeovers detected | Missed | Detection p50 / p90 among hits |
| --- | --- | ---: | ---: | ---: | ---: |
| Tuning | Baseline | 0 / 0.679 h = 0 | 49/660 (7.42%) | 611 | 45 / 60 s |
| Tuning | History | 0 / 0.679 h = 0 | 55/660 (8.33%) | 605 | 45 / 60 s |
| Calibration | Baseline | 0 / 0.742 h = 0 | 15/605 (2.48%) | 590 | 45 / 60 s |
| Calibration | History | 1 / 0.633 h = 1.58 | 18/605 (2.98%) | 587 | 45 / 60 s |

Coverage was identical between arms. Tuning scored 69.94% of genuine and takeover slots. Calibration scored 61.24% of genuine and 60.72% of common takeover slots. On calibration, one history-only early restriction on an owner prefix repeats across 55 takeover pairings. The tuning fold had none before handover.

On tuning, history hid **64 of 502** first impostor windows that baseline marked suspicious, including **16** with baseline scores below 0.20. Two baseline detections became misses, both with first-window masking. History gained eight other detections. Calibration masked **46 of 412** first suspicious windows, including **33** below 0.20. One baseline detection became a miss with masking, and four other detections were gained. Among pairs detected by both, no detection times moved in either fold. That conditional result leaves out the lost detections.

A deterministic check confirmed the failure mode. Two high owner margins followed by four low impostor margins restrict at 45 seconds with baseline scoring and at 60 seconds with history. With only three impostor windows, the history arm would miss this takeover. Consecutive smoothed scores share a raw observation, so a single anomalous window can also affect two votes. No policy tuning was done here.

## Experimental integration criteria

Keep baseline as the sole enforcement path in shadow mode. Compare unmodified current scores, the candidate, and any future rule that preserves an immediate low-score vote on a fresh browser cohort. Keep separate one-window history keyed by authenticated session, profile revision and model version. Require the immediately previous valid window, check recorded time against a documented expiry, and clear history after a gap, insufficient evidence, a passkey check, sign-out, or a profile change. The 90-second vote horizon is separate from score expiry. These are proposed integration rules, with no backend state introduced by this experiment.

KMT contains short fixed-form trials from one sitting per person. Nominal active hours omit real idle gaps, and pairings reuse subjects and observations. Detection rates are for this keyboard-only, frozen-profile replay. Fresh multi-day browser controls and labeled handovers are needed to measure real false restrictions, time to detection including misses, and behavior across actual session transitions. The previously evaluated test fold stayed closed.

Run from the repository root in Git Bash on Windows.

~~~bash
source .venv/Scripts/activate
data="$HOME/Downloads/behaviour_biometrics_dataset/raw_kmt_dataset"
python -B -m research.verification_lab.session_replay --data "$data" --out research/verification_lab/runs/kmt-dev/session-replay.json
~~~

[Replay implementation](session_replay.py) · [Measured results](runs/kmt-dev/session-replay.json) · [Session policy](../../ml/cadence/policy.py)
