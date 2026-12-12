# Cadence profile adaptation follow-up

Keep the shipped adaptation settings, including the configurable 0.97 enrollment cosine floor. The existing human data produced no valid opportunity for a hardened commit. Synthetic tests produced commits and showed a genuine acceptance benefit under drift, alongside higher false acceptance. No setting met the calibration criteria for taking that trade-off forward.

## Human eligibility audit

KMT uses fixed-form typing and pointer activity from one sitting per participant. The shipped checkpoint's original split supplies 12 calibration actors and 16 held-out actors. Fourteen held-out actors enrolled. For genuine counts each actor's windows appear once. Impostor counts are window–profile comparisons and can reuse a source window. The [saved counts](../evidence/adaptation-eligibility.json) include quantiles and the separate calibration results.

| Held-out trials 6–8 | Genuine | Impostor |
|---|---:|---:|
| Windows or window–profile comparisons | 140 | 2,380 |
| Abstained for missing evidence | 7 | 371 |
| Scored below 0.75 | 132 | 2,009 |
| Failed the anchor check after clearing 0.75 | 0 | 0 |
| Failed per-window liveness after passing the score and anchor checks | 0 | 0 |
| Staging-eligible | 1 | 0 |
| Reached a three-candidate batch | 0 | 0 |
| Scored median / p90 / p99 / max | .6222 / .7079 / .7464 / .7530 | .2764 / .6188 / .7290 / .7460 |

In isolation, the anchor check rejected 36 of 133 scored genuine windows and 1,606 of 2,009 scored impostor comparisons. Every observed recording passed the replay's per-window liveness check, which omits historical replay matching. The one held-out candidate fell short of the batch minimum. Confirming as soon as three candidates became ready gave zero opportunities. Retaining candidates across trial boundaries and extending exposure through trial 10 gave two eligible genuine windows across all owners and a maximum pending batch of one. The calibration partition had one eligible genuine window out of 114 in trials 6–8 and zero commit opportunities. These are fixed-profile counterfactual opportunity counts. The short human record cannot establish whether longer browser use would yield enough candidates.

The score ceiling is a separate constraint. Cadence applies a logistic transform to the reliability-weighted cosine margins. Even at cosine 1 and the most permissive permitted personal threshold, the shipped pointer-only score is at most **0.74787282**, so a pointer-only window cannot stage at 0.75. Among held-out profiles, 3 of 14 keyboard-only ceilings also fell below 0.75. Pointer evidence can contribute to eligible fused windows.

## Longitudinal dataset compatibility

The shipping checkpoint consumes timed key-down/up pairs and timed pointer coordinates and button presses in short windows. It needs keyboard evidence for enrollment. A candidate dataset needs ordered, aligned streams, participant and visit boundaries, sufficient activity within windows, and an evaluation that accounts for device and task differences from KMT.

| Dataset | Compatibility |
|---|---|
| Buffalo | The strongest controlled multimodal candidate. The university lists both free-text/transcription keyboard data and mouse coordinates/events across sessions, with some keyboard changes. Access requires a request. A converter would need to confirm timestamp alignment and usable pointer coverage. [University at Buffalo release](https://www.buffalo.edu/cubs/research/datasets.html) |
| Clarkson II | A strong natural desktop candidate. The natural HCI study recorded timed key-down/up, pointer motion, and clicks. The collection is request-based. Verify that the released keyboard and pointer streams cover the same people and days before using it as a fused benchmark. [CITeR collection](https://citer.clarkson.edu/research-resources/biometric-dataset-collections-2/) · [Original study](https://scixplorer.org/abs/2017btas.conf...64M/abstract?ads_compat=1&fromADS=1) |
| BEACON | Timestamped keyboard and mouse files with participant/session IDs, including documented cross-day data. Download access requires approval. Gameplay has different key holds, gaps, and motion from browser typing. Check modality coverage and score shift before interpreting it as external evidence. [Dataset card](https://huggingface.co/datasets/beacon-gui/BEACON-Dataset) |
| EMAKI | Public event-level keyboard and pointer data with browser-like activity, but the release documents tasks and trials rather than separate days or visits. Suitable for an input-compatibility or task-transfer study. [Author repository](https://git.cai.simtech.uni-stuttgart.de/public-projects/EMAKI) |
| BEHACOM | Covers 55 days of desktop activity. The published vectors aggregate events into one-minute features, so Cadence's original input sequences cannot be recovered from this release. [Dataset description](https://pmc.ncbi.nlm.nih.gov/articles/PMC7270191/) |
| Balabit and DFL | Timed mouse positions and events could support a pointer-only transfer study. They lack the keyboard stream needed for shipped enrollment, and pointer-only adaptation is unreachable at the shipped cutoff. [Balabit release](https://github.com/balabit/Mouse-Dynamics-Challenge) · [DFL study](https://real-j.mtak.hu/23044/1/Acta%20Info%202020_12_1.pdf#page=44) |

No compatible, directly obtainable cross-day desktop dataset with both modalities was used in this run.

## Synthetic scoring and adaptation stress

This experiment uses generated keyboard embeddings with predetermined drift and an overlapping second population. The synthetic score spread is 0.045, which gives the score threshold room to vary in the synthetic geometry. With the shipped KMT calibration, even 0.80 exceeds both single-modality score ceilings. The experiment calls the shipped score, candidate, and commit functions with fixed synthetic inputs. It assigns confirmation outcomes, assumes liveness passes, and excludes encoder inference, event synthesis, authenticators, and HTTP. The calibration and held-out synthetic identities are disjoint. The held-out set has 32 synthetic profiles, 12 exposure sessions per profile, six exposures per session, and 384 distinct probe draws per class per day. Day-0 FAR/FRR were 63.28%/0.00% in all arms. The meaningful comparison is between variants on the same probes at each checkpoint.

| Held-out day 12 exposure | Variant | FAR | FRR | Updates over 384 blocks | Min. / mean enrollment cosine |
|---|---|---:|---:|---:|---:|
| Genuine, confirmed | Frozen | 61.72% | 55.99% | 0 | 1.0000 / 1.0000 |
| Genuine, confirmed | Legacy | 75.00% | 0.00% | 2,248 window updates in 384 blocks | .8850 / .9303 |
| Genuine, confirmed | Hardened | 76.04% | 3.91% | 336 commits (87.5% of blocks) | .9700 / .9705 |
| Borderline, unconfirmed | Frozen | 61.72% | 55.99% | 0 | 1.0000 / 1.0000 |
| Borderline, unconfirmed | Legacy | 74.74% | 32.55% | 1,195 window updates in 241 blocks | .9055 / .9642 |
| Borderline, unconfirmed | Hardened | 61.72% | 55.99% | 0, despite 600 staged candidates | 1.0000 / 1.0000 |
| Borderline, assuming confirmation | Hardened | 64.06% | 41.15% | 135 commits (35.2%) | .9700 / .9887 |

Under genuine drift, hardening reduced FRR by 52.08 percentage points relative to frozen and increased FAR by 14.32 points. For the unconfirmed borderline cohort, legacy adaptation increased final FAR by 13.02 points relative to frozen, while hardened matched frozen. Allowing synthetic confirmations after borderline exposure increased hardened FAR by 2.34 points relative to frozen even with the drift floor in force. The confirmation assignment measures what happens when the model receives authorization for a batch containing overlapping behavior. The rates describe the constructed distribution and have no field interpretation.

### Offline parameter sensitivity

The one-factor comparisons below hold all other inputs and parameters fixed. The calibration rule required a lower final FRR than frozen and at most +1 percentage point FAR in both confirmed scenarios. None of the predefined alternatives qualified on the 16 calibration identities. The 32 separate held-out identities were then evaluated with the same grid. These comparisons are descriptive.

| Parameter | Values | Genuine-confirmed held-out FRR | Genuine-confirmed commits | Borderline-confirmed FAR |
|---|---|---|---|---|
| Eligibility score | .70 / **.75** / .80 | 3.91% / 3.91% / 5.99% | 336 / 336 / 333 | 65.89% / 64.06% / 62.50% |
| Minimum candidates | 2 / **3** / 5 | 3.91% / 3.91% / 5.21% | 354 / 336 / 296 | 65.89% / 64.06% / 62.24% |
| Update weight | .025 / **.05** / .075 | 14.32% / 3.91% / 3.65% | 332 / 336 / 336 | 62.50% / 64.06% / 64.06% |
| Anchor cosine floor | .95 / **.97** / .99 | 1.82% / 3.91% / 19.01% | 336 / 336 / 331 | 64.06% / 64.06% / 64.06% |

The .95, .97, and .99 floors all bound profile movement. The synthetic results quantify how much genuine behavior each could follow in this particular geometry. They supply no basis for replacing 0.97. The [raw stress output](../evidence/adaptation-geometry-stress.json) contains both partitions and all checkpoints.

## Reproduction

```powershell
python -m research.audit_adaptation_eligibility --data PATH_TO_RAW_KMT --output research/evidence/adaptation-eligibility.json
python -m research.stress_adaptation_geometry --output research/evidence/adaptation-geometry-stress.json
```
