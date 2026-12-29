# How well Cadence works, and how that was measured

## Current session policy

### Low scores no longer expire after 90 seconds

A session is restricted when three of its last six scored checks looked different. Until December 2026 those checks also had to fall within 90 seconds. Three checks that each start 45 seconds apart could never add up, so a person who typed in short bursts was never restricted, whatever their scores. Each low score also postponed the 10-minute idle limit.

Low scores now count for an hour (longer if the idle limit is raised), until six newer scores or a passkey check replace them. A low score no longer postpones the idle limit. The browser also submits a check that is in progress when the tab is hidden, instead of dropping it.

Measured on KMT recordings of real people, with the pauses between checks simulated. The totals cover three groups the encoders were not trained on. Two of them helped choose the checkpoint and thresholds, so only the historical test group (last row) is fully separate:

| Time between checks | Takeovers restricted, 90 seconds | Takeovers restricted, one hour |
|---|---:|---:|
| 15 s | 360/446 (81%) | 368/446 (83%) |
| 30 s | 296/446 (66%) | 368/446 (83%) |
| 45 s, 60 s and 5 min | **0/446** | **368/446 (83%)** |
| *Historical test group only, 15 s* | *148/182 (81%)* | *152/182 (84%)* |

**Cost to owners.** One of 38 owners was wrongly restricted with the one-hour memory, against none with 90 seconds. That owner is in the calibration group. The historical test group stayed at 0 of 14. These sessions last only a few minutes each, so expect more interruptions over a full working day. A passkey check clears each one.

Slow takeovers also take longer to catch, because a decision still needs three low scores. The median in the historical test group was 60 seconds with checks 15 seconds apart, 195 seconds at one minute apart, and about 15 minutes at five minutes apart.

The one-hour limit follows from the idle limit (five gaps of up to 10 minutes) and was not tuned on these results. The [full comparison](../research/evidence/vote-lifetime.json) includes intruders who could not enroll. Reproduce it with:

```bash
python -m research.compare_history --data data/raw/kmt --output vote-lifetime.json
```

### Number of checks remembered

This earlier comparison used the 90-second limit.

The frozen encoders, personal thresholds and passkey checks are unchanged. We compared four, five and six scored windows inside the same 90 seconds. Six retained the most detections on both development groups with zero observed owner restrictions. This changes how long a low score can contribute, without changing any individual prediction.

| Replay at 15-second intervals | Four | Five | Six |
|---|---:|---:|---:|
| Calibration | 101/132 | 102/132 | 103/132 |
| Tuning | 99/132 | 108/132 | 109/132 |
| Historical test, enrolled pairs | 134/182 | 146/182 | 148/182 |
| Historical test, all possible intruders | 146/210 | 158/210 | 160/210 |

No setting restricted an owner in the 14 historical test sessions. Two extra intruders could not enroll themselves. With all intruders and 18 or 22 seconds between checks, six caught 157/210 versus 146/210 for four. Gaps let older votes expire. Among enrolled pairs the median delay among detections rose from 45 to 60 seconds and the 90th percentile fell from 150 to 135 seconds. The larger history retains every earlier detection and adds cases, so the median describes a different set of detections.

The [timing comparison](../research/evidence/history.json) uses the live scorer and session policy. The [separate liveness replay](../research/evidence/history-liveness.json) also caught 148/182 with 0/14 owner restrictions. These are repeated comparisons on the same people. Longer histories may increase interruptions in everyday use. The window EER remains 21.2%.

```bash
python -m research.compare_history --output history.json
python -m research.evaluate_kmt_liveness --data data/raw/kmt --split test --output history-liveness.json
```

## The model

Each input stream has its own small encoder: a 1-D convolution, then a bidirectional GRU, mean pooling, and a 32-dimensional unit-length embedding (`ml/cadence/model.py`, `ml/cadence/encoder.py`). The encoders were trained with a triplet loss on 48 KMT participants ([training record](../research/docs/KMT_RESEARCH.md)).

- **Keyboard features:** log hold time, log press-to-press time, and signed log release-to-press time.
- **Pointer features:** direction, step size and speed relative to the window's median step, plus speed change and turning. These relative features make the encoder indifferent to screen size and to where the window sits on the page.

The model is deliberately small (about 10k parameters per stream). With fewer than 100 training identities, a larger network would memorise people instead of learning rhythm. The architecture is not the bottleneck; evidence is.

## From embeddings to a decision

1. **Enrollment.** About two minutes of free writing, captured as 15-second windows. A window is kept only if it adds a stream that still needs samples, until both streams have five or twelve windows are collected. Keyboard is required; the mouse stream is used when present. Each stream's centroid is the normalized mean embedding.
2. **Personal threshold.** Each enrollment window is compared with the centroid of the others (leave-one-out). The personal threshold is `mean − 1.5·sd` of those cosines, clipped so it is never stricter than the population equal-error threshold and never more than half a population spread below it.
3. **Window score.** For each stream with enough evidence, compute `(cosine − personal threshold) / population spread`. Average the streams, weighting by how much evidence each has, then map to 0–1 with `0.5 + 0.5·tanh(m/2)`. 0.5 sits on the personal threshold. A window with typing only, or mouse only, is still scored.
4. **Session policy.** A window below 0.34 counts as "looked different". The session is restricted when at least 3 of the last 6 scored windows looked different and the latest one did too. Windows without enough evidence neither count nor reset the count.
5. **Adaptation.** Windows scoring at least 0.75 that pass liveness and also clear the personal threshold against the enrollment anchor are staged. They nudge the centroids (5% each, at most six per commit) only when the same session later verifies the passkey while unrestricted. Centroids never move further than cosine 0.97 from the enrollment anchor, and thresholds never move ([anti-spoofing](ANTI_SPOOFING.md)).

## Protocol

- **Data.** 88 KMT participants, 10 genuine card-entry trials each. Only `true_data` is used. The targeted-impostor trials (`false_data`) are excluded because the person who typed them is not identified.
- **Split.** The same seeded actor split used to train the encoder: 48 train, 12 tune, 12 calibration, 16 test. No test actor was seen in training or tuning.
- **Windows.** All activity-aligned 15-second windows from every trial, including short and empty ones. A window starts at the first input after the previous window ended, exactly as in the browser. There is no best-window selection, which the original research evaluation used and which made its numbers optimistic.
- **Enrollment and probes.** Enrollment uses windows from trials 1–5, applying the live enrollment rule. Probes are all windows from trials 6–10. Impostor probes are other actors' genuine windows scored against the owner's profile.
- **Sessions.** A genuine session is the owner's probe windows in order. A takeover session is the owner's trial-6 windows followed by another actor's probe windows. Windows are 15 seconds apart.
- **Parameter selection.** The personal-threshold constants, modality weights and cutoff were chosen on the 12 calibration actors only. 156 combinations were tried. The pre-declared rule was: genuine windows flagged as different ≤ 5%, then maximize takeover detection minus false restrictions. The test actors were scored once with the frozen choice. The original four-window experiment is preserved in the [baseline report](../research/evidence/live-pipeline.json). The later history comparison reuses this test group.

## Historical four-window baseline on 16 test actors

14 of the 16 actors could be enrolled. The other 2 typed fewer than eight keys in any 15-second KMT window; in the app they would simply keep writing.

| | **Cadence 1.0** | Same model, population threshold | Previous decision model (statistical) |
|---|---|---|---|
| Windows that could be scored | 86% | 86% | 37% (needs typing *and* mouse) |
| Window ROC-AUC / EER | 0.86 / 21% | 0.86 / 22% | 0.79 / 27% |
| Owner windows flagged "looked different" | **3.5%** | 10.8% | 0% |
| Other-person windows flagged | 58% | 68% | 5% |
| Owner sessions wrongly restricted | **0 of 14** (62 active minutes) | 0 of 14 | 0 of 14 |
| Takeovers restricted | **74%** (134 of 182) | 88% | 2% |
| Time to restriction, median / 90th percentile | 45 s / 150 s | 45 s / 120 s | 218 s / 402 s |

The two neural rows show a trade-off. The population threshold catches more takeovers but flags three times more of the owner's windows; personal thresholds protect the owner's experience. The calibration rule picked the personal version, and the test results agree with the calibration results (calibration: 4.8% owner windows flagged, 77% detection). That agreement suggests the choice was not fitted to noise.

The previous statistical model, which made every decision before 1.0, almost never restricted anyone, owner or intruder. That is the main reason it was replaced.

## Limits

- **Small samples.** "0 of 14" false restrictions has a 95% upper bound of about 21%. Takeover pairs reuse the same people and are not independent.
- **One sitting.** Every KMT owner was recorded in a single session, so drift across days, keyboards and moods is not measured. Expect more false restrictions in real use than these numbers show. The passkey makes each one a short interruption.
- **Different task.** KMT is a card-entry form; Cadence watches free writing in a browser. Enrollment and monitoring in the app now use the same task, but the encoders learned on KMT.
- **Not imitation.** Impostors are other people typing naturally, not someone deliberately imitating the owner. Imitation, replay, synthetic input and poisoning were evaluated only in simulation ([anti-spoofing](ANTI_SPOOFING.md)): tempo-matched imitators are usually accepted by the model, which is why behavior alone never authorizes a write.
- **Pointer channel.** The mouse stream is weaker than the keyboard stream (held-out EER about 23% against 7% on single best windows in the training report). It is useful mostly when someone avoids typing.
- **Adaptation is unevaluated.** KMT has no later sessions to test it on, which is why the step is deliberately small.

## Solo check

Use research mode only on your own local instance. It exposes scores. Restart the launcher from Git Bash with `BBA_RESEARCH_MODE=true python scripts/start_cadence.py`. Enroll once, then sign out and back in before each run.

1. Open **Research tools**, choose your pace and task and click **Start solo check** before the first check. The labels describe how you plan to work. Cadence never uses them for scoring.
2. Work normally for about ten minutes, then click **Finish run**. A restriction ends the run automatically. Verify with your passkey to see the result. Keep interrupted runs in the comparison.
3. Check **Your last 7 days**. This view includes completed solo runs on this account with the same encoder, profile revision and policy. A new enrollment or profile update starts a separate comparison. Active time counts recorded activity, so it can be shorter than elapsed time.

Try ordinary writing on days 1 and 2 with the same keyboard. On day 3 change just the pace, and on day 4 try editing at your normal pace. Repeat a difficult condition before drawing conclusions. Compare different checks as a share of scored checks. If few checks get scored, collect more activity before judging the model. An idle restriction means a pause, while a behavioral restriction means repeated mismatches. Avoid tuning thresholds on these personal runs.

For a longer history, optionally click **Download results** after each run. Save the files in `study-private/solo/` and run

```bash
python -m research.browser.takeover_evaluation solo --runs study-private/solo --output study-private/solo-report.json
```

Use a fresh output filename each time. Check scored coverage, missing windows and runs with restrictions. Restrictions include idle and liveness events. A low score alone is not a lock. One owner cannot measure other-person detection. Keep these exports separate from formal studies and restart normally after testing.

## What would establish real browser accuracy

Run a small study with the app itself. The [step-by-step plan](FRIENDS_TEST.md) covers schedule, consent, success criteria and analysis. In short: set `BBA_RESEARCH_MODE=true` to show the study controls.

1. Recruit 8–12 people. Each enrolls on their own computer.
2. **Control runs:** each owner works normally for 10 minutes on two different days.
3. **Takeover runs:** the owner works for 2 minutes, presses "Mark handover", and another participant continues.
4. Use the "Calibration" split for half the people and "Held-out test" for the rest. If any parameter is re-tuned, re-tune only on calibration.
5. Download each run and analyze them with `python -m research.browser.takeover_evaluation`.

Report false restrictions per hour of genuine use, the share of takeovers restricted, and time to restriction, with confidence intervals. Until that study exists, describe Cadence's accuracy as "measured on public human keystroke and mouse data, not yet on browser users."
