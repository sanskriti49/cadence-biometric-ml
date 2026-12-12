# Anti-spoofing, authorization and poisoning resistance

The [follow-up below](#follow-up-on-recorded-kmt-data) describes the current save policy and KMT results.
The first section preserves the historical evidence from commit `3da7ce9`.

This page describes the defenses added on top of the behavioral check and DPoP session binding, and what they were shown to do. Read it with the [threat model](THREAT_MODEL.md).

**Read the numbers correctly.** The KMT recordings could not be downloaded when this work was done (the dataset host serves an interactive bot challenge), so nothing here was re-measured on human data. Two kinds of evidence are reported:

- **API attack matrix (verified on the running code).** Each attack runs against the real FastAPI app and PostgreSQL, on the code before and after this change. Only WebAuthn signatures are stubbed. These results say what the server allows; they do not depend on any accuracy figure.
- **Simulation (mechanics only).** Behavior comes from a seeded simulator (`research/attack_sim.py`). It shows whether a mechanism works (does a shifted replay get caught, how far can poisoning move a profile). Its rates are **not** real-world error rates.

## The rule that matters most

**Behavioral similarity never authorizes anything on its own.** In the simulation, an imitator who matches the owner's average tempo and spread is accepted by the model on 98% of windows, and a bot that samples timings from the owner's aggregate statistics is accepted on 99%. A timing-only encoder that never sees which key was pressed (a deliberate privacy choice) has little left to tell them apart. So the defenses below do not try to make behavior unspoofable. They make spoofed behavior insufficient.

## What changed

### 1. Authorization: passkey required, scoped, short-lived

| Operation | Before | Now |
|---|---|---|
| Save the note | fresh non-suspicious behavior **or** a passkey within 3 min | a passkey check in **this session** within `BBA_PASSKEY_MAX_AGE_SECONDS` (default 10 min) **and** fresh, liveness-passing behavior since; **or** a single-use `note_write` grant bound to SHA-256 of the exact text |
| Write/delete profile, rotate passkey | passkey grant, 120 s, single-use, session-bound | same, 60 s, also bound to the session's DPoP key (`jkt`), refused while restricted |
| Lift a restriction | passkey | passkey (unchanged); a new password sign-in still inherits behavior **and** liveness restrictions |

- Grants and tickets record the DPoP thumbprint of the session that received them (`browser_tokens.jkt`) and are consumed with an atomic `DELETE … RETURNING`, so a grant cannot be replayed, used from another session or key, used for another purpose, or (for `note_write`) used for different text. For an operation-bound grant the WebAuthn challenge is also derived from the operation digest.
- A password sign-in alone can never save: a fresh session has no passkey verification.
- Missing, invalid or suspicious evidence fails closed: `fresh_passkey_required`, `fresh_evidence_required`, `grant_mismatch`, `fresh_proof_required`, `session_step_up_required`.
- The API no longer returns numeric window scores outside research mode. An exact score is an oracle for tuning synthetic or imitated input against the owner's profile. The UI only ever needed the coarse observation.

### 2. Liveness and replay detection (`ml/cadence/liveness.py`)

Runs on the server for every live window and for enrollment, independent of the model. Client data is untrusted throughout.

| Check | Catches | Verdict |
|---|---|---|
| Near-constant key hold or rhythm (CV < 0.05 over ≥ 12 keys), median press interval < 35 ms, straight constant-speed pointer path | scripted input, automation tools | **fail**: session restricted at once (reason `liveness`, carried to the account) |
| Replay coverage ≥ 80% (keyboard or pointer) against the user's recent windows | exact, time-shifted, rescaled, lightly jittered (≤ 5 ms), spliced and rotated replays | **fail** |
| Client reports untrusted (script-dispatched) events | naive in-page injection | **suspect**: counts as a low score, never evidence |
| Keyboard replay coverage 40–80% | partial copies | **doubt**: never fresh evidence, never adapts the profile, but not held against the user |

Replay matching compares the window's hold times and press intervals (raw and with the window's tempo removed), and its pointer turning angles and step-size ratios (unchanged by moving, rescaling, rotating, mirroring or cropping a path), against encrypted sketches of the user's enrollment windows and up to 120 recent live windows. A row counts as copied if it lies in a run of 6 keys (8 pointer steps) of near-identical consecutive values. The keyboard tolerance shrinks for very consistent typists so they don't match their own unrelated windows (a false positive found and fixed during this work). Partial pointer matches are ignored because smooth strokes resemble each other: they produced 6–19% false positives in calibration.

The exact-digest check (byte-identical recordings within 24 h) is unchanged and still runs first.

**Privacy cost.** To recognize modified replays, the server now keeps timing sketches: hold times, press intervals, pointer turning angles and step ratios, never key identities or screen positions. They are Fernet-encrypted with the profile key, bound to the account, at most 240 live sketches per user, deleted after 24 h by `scripts/prune_expired.py`, and deleted with the profile. Enrollment sketches live as long as the profile.

### 3. Profile adaptation safeguards (`ml/cadence/scoring.py`)

Before, every window scoring ≥ 0.75 moved the centroids 5%, with no passkey and no cumulative bound. Now:

1. **Enrollment anchor.** New enrollments store their original centroids separately from the adaptive centroids (`cadence-profile-v3`). Legacy profiles with an explicit zero-update count can keep their original centroids as anchors. Legacy profiles with prior or unknown updates keep scoring with their existing centroids and need passkey-backed re-enrollment to resume adaptation. A v2 anchor on a previously updated profile may have come from an adapted v1 centroid.
2. **Staging, not learning.** A window becomes a *candidate* only if it scores ≥ 0.75, also clears the personal threshold against the **anchor** (no chaining), passes liveness, is `genuine_like`, and the session has already been verified with the passkey. Candidates are stored encrypted, not applied.
3. **Passkey commits.** Candidates are applied only when the same session later verifies the passkey while unrestricted, and only to the matching enrollment revision. Suspicious or inconclusive windows, detected replay, restriction and sign-out discard that session's candidates. Pruning expired sessions removes any remaining staged data. Restoring a restricted session commits nothing.
4. **Bounded.** At least 3 and at most 6 candidates per commit, 5% each. Every centroid stays within cosine 0.97 of its anchor (about 14°) however many commits happen. Thresholds never change.

### 4. Enrollment

Enrollment windows go through the same scripted-timing checks and are compared with each other; a batch with a copied or scripted window is refused (`enrollment_rejected`). Their sketches seed the replay history.

## Evidence

### Held-out human adaptation replay

Run `python -m research.evaluate_profile_adaptation --data PATH_TO_RAW_KMT --output research/evidence/profile-adaptation.json` with the 88 public KMT JSON files and the shipped model. The script verifies the dataset fingerprint and uses the existing participant-disjoint split. Fourteen of 16 test actors enrolled. The comparison covers 210 ordered owner–impostor pairs. Each pair uses trials 6–8 for three sequential exposure blocks and trials 9–10 for fixed probes. The adaptation score cutoff is 0.75 and the probe acceptance cutoff is 0.48 in every arm. The [saved result](../research/evidence/profile-adaptation.json) includes each checkpoint, counts, and minimum and mean anchor cosine by modality.

| Exposure | Variant | FAR before → after | FRR before → after | Lowest anchor cosine after |
|---|---|---:|---:|---:|
| Impostor, with or without assumed confirmation | All three | 28.51% → 28.51% | 12.24% → 12.24% | 1.00000 |
| Genuine, with confirmation | Frozen | 28.51% → 28.51% | 12.24% → 12.24% | 1.00000 |
| Genuine, with confirmation | Legacy immediate adaptation | 28.51% → 28.57% | 12.24% → 12.24% | 0.99956 |
| Genuine, with confirmation | Hardened, 0.97 limit | 28.51% → 28.51% | 12.24% → 12.24% | 1.00000 |

No impostor window cleared the shipped update threshold. Genuine input staged candidates but never supplied the three clean candidates needed in a block to commit. Sweeping the hardened limit over 0.95, 0.97 and 0.99 therefore produced identical results. A separate repeated-commit scoring regression exercises the 0.97 boundary directly. The human replay cannot select a drift limit or estimate the benefit of authorized adaptation over time.

KMT actors entered fixed-form data in one sitting. The blocks are simulated sessions, the passkey outcomes are assigned, and the liveness checks omit replay history. Probe rates measure behavioral scores, and probe observations reuse actors across pairs. These results cannot establish longitudinal behavior or field poisoning resistance.

### API attack matrix (verified)

`python research/attack_matrix.py`, run from each checkout against a disposable PostgreSQL. The model score is forced to 0.95, a perfect behavioral spoof. The attacker never holds the passkey. Baseline = commit `788ef77` (the code this branch starts from). Full output: [`research/evidence/api-attack-matrix.json`](../research/evidence/api-attack-matrix.json).

| Attack | Baseline | Hardened |
|---|---|---|
| Sign in with the password, spoof rhythm, save the note | **succeeds** | refused |
| Walk up to the open session 4 min after the owner's passkey check, spoof rhythm, save | **succeeds** | **succeeds** (residual, see below) |
| Same, 20 min after the owner's last passkey check | **succeeds** | refused |
| Replay a captured window shifted by 37.5 ms | **accepted** | restricted |
| Replay an enrollment window, shifted | **accepted** | restricted |
| Constant-timing scripted input scored as a perfect match | **accepted** | restricted |
| High-scoring windows without any passkey change the stored profile | **yes** | no |
| Windows staged before a restriction are committed when the owner restores | n/a | no |
| Reuse a spent grant | refused | refused |
| Use the owner's grant from another session | refused | refused |
| Sign in again to escape a restriction | refused | refused |
| **Attacks that succeed** | **7 of 11** | **1 of 11** |

### Simulation (mechanics only)

`python -m research.evaluate_attacks --output research/evidence/attack-evaluation.json`. 20 held-out simulated users (20–39); replay constants were chosen on users 0–11. Full output: [`research/evidence/attack-evaluation.json`](../research/evidence/attack-evaluation.json).

Window level. "Accepted" means not flagged; "evidence" means the window would count as fresh evidence for a save.

| | Accepted, baseline | Accepted, hardened | Evidence, hardened |
|---|---|---|---|
| Genuine windows (FRR shown as flagged) | 1.9% flagged | 1.9% flagged | — |
| Genuine liveness false positives | — | **0 of 480** | — |
| Ordinary impostor | 52% | 52% | 52% |
| Imitation (half / full tempo match) | 91% / 98% | 91% / 98% | 91% / 98% |
| Replay: older exact copy, shifted, rescaled, 2 ms jitter, spliced, rotated path | 68–99% | **0%** | 0% |
| Replay with 5 ms jitter | 96% | 51% | 14% |
| Replay with 10 ms / 20 ms jitter | 95% / 95% | 95% / 95% | 81% / 95% |
| Replay with 20% of events dropped | 98% | 84% | 5% |
| Bot: constant timing | 50% | **0%** | 0% |
| Bot: uniform random timing | 53% | 40% | 40% |
| Bot: samples the owner's aggregate statistics | 99% | 99% | 99% |
| Injected (untrusted) events reported | 50% | **0%** | 0% |

Window-score EER (genuine vs ordinary impostor) is 13% in both: the model is unchanged.

Takeover sessions (owner 2 windows, attacker 10 windows):

| | Restricted, baseline | Restricted, hardened | Median time, hardened |
|---|---|---|---|
| Genuine owner sessions (24 windows each) | 0 of 20 | 0 of 20 | — |
| Ordinary impostor | 35% | 35% | 90 s |
| Imitation, full | 0% | 0% | — |
| Exact, shifted, rescaled, spliced, rotated replay | 0% | **100%** | 15 s |
| Replay, 5 ms jitter | 0% | 85% | 30 s |
| Replay, 10 ms / 20 ms jitter | 0% / 0% | 15% / 0% | — |
| Constant bot | 50% | **100%** | 15 s |
| Statistical-mimic bot | 0% | 0% | — |
| Injected events | 50% | **100%** | 45 s |

Gradual poisoning with a score oracle (12 targets, 400 windows each). With the shipped 0.75 adaptation threshold **no simulated window qualified**, in either pipeline, so neither profile moved (the baseline's adaptation was nearly inert on simulated users). To exercise the mechanism the experiment was repeated with the threshold lowered to 0.6 **for both**. The hardened row assumes the worst case: every qualifying candidate is committed.

| After the campaign (threshold 0.6) | No adaptation | Baseline | Hardened (worst case) |
|---|---|---|---|
| Attacker's own windows accepted | 53% | **99%** | 57% |
| Attacker's own sessions restricted | 42% | **0%** | 42% |
| Owner's windows flagged | 2.8% | **49%** | 2.8% |
| Lowest centroid cosine to enrollment | 1.00 | 0.22 | 0.97 (the bound) |

Genuine drift (threshold 0.6; owner's tempo and fine rhythm shift, 60 windows of adaptation): owner windows flagged afterward 6.3% without adaptation, 7.1% baseline, 6.7% hardened. Adaptation gave no measurable benefit here, and the bounded version is no worse.

Latency (one CPU thread, 128 stored sketches): scoring p50 10 ms; liveness and replay matching p50 58 ms, p95 63 ms. This is within the 2 s scoring deadline.

### Model hardening (rejected, shadow only)

`python -m research.adversarial_finetune` fine-tuned the shipped keyboard encoder from its weights on simulated users 100–159. One arm used ordinary triplets with batch-hard mining. The other also used targeted-imitation hard negatives and drifted positives. Both were evaluated on simulated users 20–39 ([`research/evidence/imitation-hardening.json`](../research/evidence/imitation-hardening.json)):

| Keyboard encoder | EER (ordinary) | Imitation accepted at 5% FRR | Ordinary accepted at 5% FRR |
|---|---|---|---|
| Shipped | 13.7% | 96% | 19% |
| Fine-tuned, control | 12.3% | 96% | 22% |
| Fine-tuned with imitation negatives | 14.1% | 95% | 27% |

Imitation negatives did not help and hurt ordinary rejection, so the shipped encoder is kept. The likely reason is structural: in the simulator a person's fine rhythm is tied to *which* keys are pressed, which Cadence deliberately never records. Whether real KMT or browser data behaves the same is untested. The script is ready to rerun once real data is available. Any encoder trained on the simulator must not be shipped.

## Remaining vulnerabilities

- **Walk-up within the passkey window.** Someone who reaches the owner's unlocked session within `BBA_PASSKEY_MAX_AGE_SECONDS` (default 10 min) of the owner's last passkey check, and whose behavior is not flagged, can save the note until that window ends. Lower the setting to shrink this, at the cost of more passkey prompts.
- **Synthetic input from the owner's statistics.** A generator that samples fresh timings from the owner's aggregate distribution, or a replay with ≥ 10 ms of added noise, passes both the model and liveness in simulation. Only the passkey requirement stops it from authorizing anything.
- **Imitation.** In simulation, tempo-matched imitators are rarely restricted. Real-world imitation resistance is unmeasured.
- **Replay history is per user and recent.** A recording the server never saw (captured on another site) cannot be recognized as a replay; only the scripted-timing checks and the passkey apply to it.
- **Liveness false positives on real people are unmeasured.** Thresholds were set far from simulated human behavior and partial pointer matches are ignored, but assistive input tools (dictation, on-screen keyboards) may trip the scripted-timing checks. A false `liveness` restriction costs one passkey check.
- **Client signals are hints.** `untrusted_events` only catches naive page scripts. Malicious code in the page, or OS-level injection, is out of scope ([threat model](THREAT_MODEL.md)).


## Follow-up on recorded KMT data

This section records the four-window baseline. The [six-window follow-up](ML_EVALUATION.md#current-session-policy) includes a new replay with liveness enabled.

Each protected save now requires a user-verified WebAuthn confirmation bound to the exact note text. Its grant expires after 60 seconds and is consumed within the PostgreSQL write transaction. Typing, editing, and monitoring continue independently of the save ceremony. A save confirmation leaves the existing capture and session risk votes intact.

A high-confidence replay still restricts the submitting login immediately. Script-like timing and reported injected events contribute individual low-confidence votes. Partial replay matches and insufficient behavior abstain. A second login cannot impose an account-wide behavioral restriction or erase the owner's staged profile data. Password-only sessions keep their recent replay sketches local to that login. The shared history receives clean, genuine-like windows from passkey-verified sessions.

The offline comparison used all 88 KMT files to recreate the established 48/12/12/16 actor split with seed 2026. It uses only identified owner recordings (`true_data`), trials 1–5 for enrollment and 6–10 for probes. The shipped model and risk thresholds stayed fixed. Replay settings were checked on 12 calibration participants before evaluating the 16 held-out participants. Two held-out participants had insufficient enrollment data for the model, leaving 14 paired profiles. This reuses the previously evaluated KMT cohort and is a follow-up on the same dataset.

| Held-out outcome | Before anti-spoofing | Previous hardened version | Current |
| --- | ---: | ---: | ---: |
| Genuine liveness failures | 0/249 (no detector) | 0/249 | 0/249 |
| Genuine session restrictions and inferred recovery prompts | 0/14 | 0/14 | 0/14 |
| Genuine scored windows flagged at the live suspicious cutoff | 8/231 (3.5%) | 8/231 (3.5%) | 8/231 (3.5%) |
| Model FRR at the personal similarity threshold | 16.5% | 16.5% | 16.5% |
| Model EER | 21.2% | 21.2% | 21.2% |
| Takeovers detected after handover | 134/182 (73.6%) | 134/182 (73.6%) | 134/182 (73.6%) |
| Median detection delay among detected takeovers | 45 s | 45 s | 45 s |

The takeover sessions are constructed offline by joining two people's genuine KMT windows. The replay cases are synthetic modifications of recorded keyboard windows long enough for the aligned detector. On 25 eligible held-out windows per condition, replay detections changed from **1 to 25** for the mild fixture, **0 to 24** for the middle fixture, and **0 to 0** for the strongest fixture. High-confidence detection compares aligned dwell times and inter-key intervals using both the shape and absolute size of the differences. This retains the existing detector for exact and near-exact matches.

KMT includes recorded desktop pointer events during its repeated card-entry task. The comparison uses those events as mapped offline windows. The modified-replay experiment is keyboard-only. KMT contains no app saves, actual handovers, browser passkey prompts, longitudinal device changes, or measured accessibility scenarios. A restriction implies a recovery prompt under the policy. This evaluation does not estimate real browser prompt or interruption rates. The new save policy adds one confirmation per changed protected save.

The [unchanged API matrix rerun](../research/evidence/api-attack-matrix-current.json) used the FastAPI app and PostgreSQL with a forced model score and stubbed passkey signatures. All three direct unconfirmed-save scenarios were refused, including the previously successful walk-up case. The raw matrix flags two cases under its older definitions: one scripted window stays below the restriction threshold, and a fresh password login has its own restriction state. Regression tests separately check that repeated scripted windows do restrict the submitting login, another login cannot lock out the owner or clear their staged samples, and no password-only login can save. The signature tests use the real WebAuthn verifier, including rejection of missing user verification and an incorrect signature.

Reproduce the held-out evaluation and PostgreSQL regression suite from the repository root:

```powershell
python -m research.evaluate_kmt_liveness --data C:/Users/sansk/Downloads/behaviour_biometrics_dataset/raw_kmt_dataset --split test --output research/evidence/kmt-liveness-held-out.json
# Point TEST_DATABASE_URL at an isolated, disposable PostgreSQL database.
python -m pytest -q
python research/attack_matrix.py --output research/evidence/api-attack-matrix-current.json
npm --prefix frontend test
npm --prefix frontend run build
```

For the virtual-authenticator browser smoke test, start `python scripts/start_cadence.py` and run `python scripts/e2e_smoke.py --save-only` in a second terminal. The smoke test drives account setup, WebAuthn, enrollment, protected save, and reload in Chromium. The browser input is generated by the test.
