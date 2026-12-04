# Cadence encoder ablation

## Existing implementation and evidence

- **Input.** The browser records key-down/up timing without exporting key identity or text and captures region-normalized pointer movements and presses. The KMT adapter pairs raw events and emits the same recording schema for activity-aligned, nonoverlapping 15-second windows. Key pairs crossing a window boundary are dropped. The keyboard stream uses log dwell, log press interval, and signed log release-to-press time. Version 1 requires at least eight valid holds and six eligible transitions. The pointer stream uses two direction components, log sampling interval, log relative step and speed, adjacent speed change, and two turning components. It requires at least 12 valid moving steps. Each modality caps the representation at 96 event frames. Pointer distance and speed are relative to the window's median moving step. Direction can still change with the task or device. [Browser capture](../../frontend/src/lib/browserTiming.js) · [Feature extraction](../../ml/cadence/model.py) · [KMT replay adapter](../evaluate_live_pipeline.py)
- **Encoder and training.** The current model uses one width-24 Conv1d per modality with kernel 3 for keyboard and 5 for pointer, frame-wise layer normalization, ReLU, dropout 0.12, and a width-24-per-direction BiGRU. It packs valid frames, mean-pools them, projects to width 24, then applies the common 32-dimensional projection, normalization and unit-vector head. The shared encoder embeds anchors, positives, and negatives. The current KMT trainer uses Euclidean triplet loss with the hardest in-batch distinct-trial positive, a semi-hard negative where available, and the closest negative otherwise. Shipped weights were trained on identified KMT owners then frozen for app use. [Encoder](../../ml/cadence/encoder.py) · [Model and checkpoint loader](../../ml/cadence/model.py) · [Triplet training](../kmt/human_pretrain.py) · [Shipped training record](../../models/browser-human-kmt/evaluation.json)
- **Enrollment and decision.** Cadence keeps up to 12 enrollment windows, requires at least five usable keyboard windows, and can enroll pointer as a second stream. Each reference is a unit-normalized mean embedding. The live scorer uses leave-one-out enrollment consistency to set a bounded personal cosine threshold, scales each margin with a population spread, reliability-weights available streams, and maps the result through `0.5 + 0.5 * tanh(margin / 2)`. The deployed policy uses a 0.34 suspicious cutoff and three suspicious votes among the last four scored windows within 90 seconds, with the latest scored window also suspicious. Insufficient evidence supplies no vote. High-confidence scores can move centroids by 5 percent without updating neural weights. [Scoring](../../ml/cadence/scoring.py) · [Session policy](../../ml/cadence/policy.py)
- **Prior architecture evidence.** EXP-01/02/03 are separate KMT research checkpoints. The frozen EXP-03 matched-probe experiment moved EER from 9.00% to 8.78% when applying packed inference with the same checkpoint. The exploratory V2 versus packed retraining runs changed several factors at once. The earlier keyboard transfer lab included standalone CNN and BiGRU arms on a different adapter and protocol and exported BiGRU keyboard weights for scripted browser work. The later human-KMT v2 research artifact changed the feature schema and selected a rotation-invariant pointer variant. The backend defaults to the v1 `models/browser-human-kmt` checkpoint. Its archived training report gives 7.27% keyboard and 22.63% pointer EER under best-window-per-trial selection. None of these earlier studies estimated the effect of removing a component from the current hybrid under the locked protocol below. [Earlier KMT results](../docs/KMT_RESEARCH.md) · [Backend default](../../backend/app/config.py) · [Shipped training record](../../models/browser-human-kmt/evaluation.json)
- **Prior session evidence.** The archived production-policy KMT replay reports 21.20% fused window EER and 0.860 ROC-AUC, with 134 of 182 synthetic handovers restricted, a 45-second median among detected replays, and no false restriction in 14 genuine replay sessions. Those sequences splice existing trials and reuse participants. Browser study exports in the current application contain scores and labels, which cannot be re-embedded with a different encoder. Scripted browser fixtures demonstrate functionality. The matched encoder study has no suitable real-user browser recordings for restriction, takeover, detection-delay, or sparse-activity comparisons. [Archived policy replay](../evidence/live-pipeline.json) · [Browser study export](../../backend/app/repositories/study.py) · [Existing evaluation limits](../../docs/ML_EVALUATION.md)

## Locked study methodology

The local CyberSignature KMT v1 archive contains one collection session for each of 88 participants. The experiment uses 880 identified owner trials while excluding the 880 impostor trials whose actual typist IDs are missing from the public files. The task is entry of fictitious card details into a fixed form. The owner generally repeats the same card, so typed content and field navigation can help distinguish participants even though the input tensors omit literal keys and absolute screen position. An impostor in this experiment is another participant performing their own genuine task. [Dataset and collection protocol](https://research.edgehill.ac.uk/en/datasets/behaviour-biometrics-dataset/)

- Participant split seed **2026**, with **48 train / 12 checkpoint tuning / 12 threshold calibration / 16 final test**. This matches the shipped artifact's participant partition. All trials and source-session windows for an identity stay in one fold. Exact owner-trial event digests, per-owner timestamp reuse, chronological trial ranges and unique window keys are audited. The development stage opens only training and tuning files. The calibration stage opens only calibration files. The final stage validates the dataset and provenance before matching test probes. The 16 participants are unseen by each fitted encoder. They are a previously used benchmark cohort in the project's history.
- Every run learns the same schema-v1 features and train-only robust median/IQR scaling with clipping. Only train-fold usable windows contribute to scaling. Training samples ten participants and three distinct trials per participant, then one usable window from each selected trial. Within a modality and seed the sampler presents the same examples in the same order to all architectures. Encoder optimization uses the same triplet mining and margin 0.25, AdamW at 0.002 with 0.0005 weight decay, gradient-norm cap 2.0, and 20 epochs of 22 steps. Each arm starts from PyTorch's standard layer initialization without importing learned weights. Seeds **2026, 2027 and 2028** are used independently of the fixed participant partition.
- Within each seed, the highest tuning ROC-AUC selects a checkpoint, with the earlier epoch breaking exact ties. The highest mean selected tuning AUC identifies the validation winner in each modality. All test arms are reported against the same frozen selection. An absolute EER difference of two percentage points is a descriptive benchmark for practical size. The experiment also reports paired uncertainty and operating-point trade-offs.
- Each claimant enrolls from the first five eligible windows in trials 1–5 of that modality. Later trials 6–10 supply every eligible probe window in chronological order. Each probe compares to each eligible claimant with cosine similarity, including probes from people whose own enrollment failed. Identical eligible windows and profile counts apply across all five models within each modality. Enrollment updates centroids only. Preprocessing, enrollment and queries stay fixed while the encoder changes.
- EER is the linear interpolation at the FAR/FRR crossing. ROC-AUC integrates the empirical ROC. Operating FAR/FRR uses the calibration ROC's nearest equal-error cutoff, with acceptance at `cosine >= cutoff`. The 1% and 5% FAR cutoffs maximize calibration true acceptance under the target, favoring the stricter threshold for ties. They are carried unchanged into the test fold, where achieved FAR can differ. The shared protocol uses raw modality cosine and a population cutoff, with no personal threshold adjustment, fusion, adaptation, or session voting in the ablation.
- Seed variability is the sample SD over the three fitted models on the same cohort. The paired percentile bootstrap resamples test participants jointly as both claimants and probes for 1,000 draws, keeping each person's windows together and using the same draws across architectures and seeds. A genuine comparison has its actor's draw multiplicity and a different-actor comparison has the product of both multiplicities. The intervals describe uncertainty across this cohort conditional on the trained models and threshold choices. New-dataset, split, and calibration uncertainty lie outside their scope. Nominal impostor comparison counts greatly exceed the number of independent people.
- CPU latency uses a fixed seeded input at 96 frames, batch size one, one intra-op thread and one inter-op thread. It covers model forward, including normalization and pooling, with `torch.inference_mode`. Each fitted model receives 40 warm-up forwards and 200 timed forwards in randomized interleaved rounds. The 600 samples per architecture and modality supply p50/p95. The test excludes event capture, preprocessing, scoring, API and database overhead. Training time covers all 440 updates plus tuning during each epoch, excluding file parsing and checkpoint I/O. Checkpoint KiB measures the standalone PyTorch state dictionary, whose metadata overhead depends on tensor count.

## Encoder configurations

Every arm uses masked mean pooling, projection to 24, and the existing normalized 32-dimensional embedding head. The component removals keep the reference's width for layers that survive. This gives a direct removal comparison whose parameter count also changes. The TCN comparison evaluates a different temporal design close to reference capacity. A fully parameter-matched factorial study would answer a different question about equal-capacity substitution.

| Encoder | Configuration | Keyboard parameters | Mouse parameters |
| --- | --- | ---: | ---: |
| CNN–BiGRU | Existing 24-channel convolution and 24 units in each GRU direction | 9,528 | 10,272 |
| Standalone 1D CNN | Existing local convolution, pool and project after convolution | 1,752 | 2,496 |
| Standalone BiGRU | Raw normalized frames into a 24-unit GRU in each direction, with the convolution block's normalization and dropout removed | 6,216 | 6,936 |
| CNN–GRU | Same convolution and 24 units in the forward direction, with a narrower projection input | 5,352 | 6,096 |
| TCN | 16-channel convolutional stem and four residual blocks, each with two centered size-3 convolutions at dilations 1, 2, 4 and 16. A pooled frame has a nominal 95-frame keyboard or 97-frame mouse receptive field before boundary truncation | 7,992 | 8,488 |

The TCN uses dilated residual convolutions with symmetric padding for classification of a completed window. The original TCN paper uses causal padding for sequence modeling. The CNN–GRU arm also keeps the reference's centered convolution. Its recurrent layer is unidirectional and its full encoder processes completed windows. [Encoder implementation](encoders.py) · [Bai, Kolter and Koltun, 2018](https://arxiv.org/abs/1803.01271)

## Recommendation

**Retain the shipped CNN–BiGRU for now.** The controlled keyboard results give little reason to replace it on verification alone. A simpler standalone BiGRU is the strongest **mouse** candidate for an independent browser comparison. It won mouse tuning AUC and held-out EER and AUC, with a 2.74 percentage-point mean EER improvement over the scratch-trained hybrid. CPU inference was about the same. If encoder latency becomes a constraint, CNN–GRU offers a useful keyboard trade-off, and the standalone CNN sets the lowest compute cost for either stream. The study supports those candidates for validation, with the live deployment decision still dependent on browser data.

## Measured verification results

The leakage checks found zero duplicate owner-event trials, zero per-owner timestamp reuse, zero overlapping or out-of-order trial ranges, and disjoint participant folds. The raw owner-data fingerprint matched the shipped model manifest. The train, tuning, calibration and test folds contain **1,769 / 371 / 413 / 752** windows. Keyboard scaling used 978 training windows and mouse scaling used 1,440. On the test fold, eligible keyboard and mouse windows had median lengths of 16 and 43 frames. Five enrollment windows came from two to four distinct trials for keyboard and one to three for mouse.

| Test evidence | Keyboard | Mouse |
| --- | ---: | ---: |
| Participants enrolled out of 16 | 14 | 16 |
| Eligible probes out of 315 | 156 (49.5%) | 241 (76.5%) |
| Genuine / impostor comparisons per seed | 150 / 2,034 | 241 / 3,615 |
| Calibration genuine / impostor comparisons | 109 / 1,199 | 153 / 1,683 |

Tables give the mean across three seeds. EER and AUC include sample SD. The last three columns give **achieved test FAR / FRR in percent** at cutoffs fixed on calibration participants.

### Keyboard

| Encoder | EER % ± SD | ROC-AUC ± SD | Cal. EER cutoff | Cal. FAR 1% | Cal. FAR 5% |
| --- | ---: | ---: | ---: | ---: | ---: |
| CNN–BiGRU | 22.37 ± 2.07 | 0.8642 ± 0.0182 | 18.04 / 27.56 | 0.36 / 92.22 | 3.51 / 66.22 |
| 1D CNN | 24.04 ± 0.61 | 0.8623 ± 0.0034 | 16.81 / 30.00 | 0.20 / 94.67 | 1.72 / 74.00 |
| BiGRU | 23.95 ± 1.34 | 0.8483 ± 0.0065 | 17.81 / 30.67 | 0.21 / 95.33 | 2.34 / 76.00 |
| CNN–GRU | 23.30 ± 1.32 | **0.8649 ± 0.0185** | 23.24 / 22.00 | 0.49 / 88.89 | 3.88 / 64.44 |
| TCN | **22.29 ± 0.93** | 0.8602 ± 0.0058 | 18.52 / 28.00 | 0.41 / 94.67 | 2.77 / 72.44 |

### Mouse

| Encoder | EER % ± SD | ROC-AUC ± SD | Cal. EER cutoff | Cal. FAR 1% | Cal. FAR 5% |
| --- | ---: | ---: | ---: | ---: | ---: |
| CNN–BiGRU | 28.91 ± 2.36 | 0.7777 ± 0.0290 | 27.28 / 32.50 | 1.05 / 94.88 | 5.96 / 80.77 |
| 1D CNN | 28.43 ± 0.40 | 0.7996 ± 0.0088 | 21.87 / 39.14 | 0.40 / 97.93 | 3.99 / 80.50 |
| BiGRU | **26.17 ± 0.87** | **0.8161 ± 0.0120** | 24.39 / 29.88 | 0.60 / 95.02 | 4.24 / 77.73 |
| CNN–GRU | 27.54 ± 1.21 | 0.8003 ± 0.0070 | 26.10 / 30.57 | 0.82 / 96.27 | 5.18 / 77.46 |
| TCN | 30.32 ± 1.65 | 0.7654 ± 0.0073 | 28.72 / 33.06 | 0.62 / 97.37 | 4.80 / 85.34 |

BiGRU led the predeclared **tuning** ranking for both modalities (0.9441 keyboard, 0.7438 mouse). On keyboard **test**, TCN had the lowest mean EER by 0.08 pp and CNN–GRU the highest AUC by 0.0007, both relative to CNN–BiGRU. BiGRU led both mouse test metrics. The 1% calibration cutoff rejected roughly 89–98% of genuine test probes across the matrix. Even the 5% calibration cutoff rejected roughly 64–85%. These window-level operating points have limited utility as direct access switches. The test FARs differ across arms, so FRRs at a shared calibration target are not comparisons at identical achieved test FAR.

### Shipped weights under the same protocol

The checksum-verified production checkpoint was scored separately on the same modality-specific enrollment and probes, with cutoffs freshly fitted on the same calibration fold. Its original training and selection history differs from the scratch matrix. The table measures raw encoder verification with the study protocol, with the live personal thresholds and session policy outside its scope.

| Shipped branch | EER % | ROC-AUC | Cal. EER FAR / FRR % | Cal. 1% FAR / FRR % | Cal. 5% FAR / FRR % | CPU p50 / p95 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Keyboard | 21.34 | 0.8707 | 18.78 / 25.33 | 0.59 / 92.67 | 5.95 / 58.67 | 11.638 / 18.236 |
| Mouse | 27.80 | 0.7979 | 29.13 / 25.31 | 0.50 / 96.68 | 5.37 / 77.59 | 11.585 / 16.936 |

## Ablations and uncertainty

Each delta is alternative minus scratch CNN–BiGRU. Positive EER deltas mean higher error. Intervals are paired 95% participant bootstrap percentiles conditional on the three trained seeds, with no multiple-comparison adjustment. Seed EERs are in order 2026, 2027, 2028. Participant EER quantiles use each enrolled claimant's mean EER across seeds.

| Change | Keyboard EER delta pp [95% interval] | Mouse EER delta pp [95% interval] |
| --- | ---: | ---: |
| Remove the convolution block → BiGRU | +1.58 [−1.05, +4.30] | **−2.74 [−5.21, −0.46]** |
| Remove recurrence → 1D CNN | +1.67 [−1.42, +3.07] | −0.48 [−2.39, +1.72] |
| Remove the backward GRU → CNN–GRU | +0.93 [−1.32, +2.80] | −1.36 [−3.09, +0.41] |
| Replace the temporal backbone → TCN | −0.08 [−2.00, +2.61] | +1.41 [−0.89, +4.02] |

| Encoder | Keyboard seed EER % | Keyboard participant p10 / median / p90 % | Mouse seed EER % | Mouse participant p10 / median / p90 % |
| --- | --- | --- | --- | --- |
| CNN–BiGRU | 20.65 / 24.67 / 21.78 | 7.44 / 18.50 / 33.64 | 28.22 / 26.97 / 31.54 | 19.00 / 27.91 / 38.21 |
| 1D CNN | 24.00 / 23.45 / 24.67 | 7.83 / 19.20 / 34.38 | 28.49 / 28.80 / 27.99 | 17.88 / 31.25 / 40.63 |
| BiGRU | 25.33 / 22.67 / 23.84 | 4.96 / 20.73 / 37.97 | 25.31 / 27.05 / 26.14 | 16.29 / 25.36 / 37.94 |
| CNN–GRU | 23.25 / 24.63 / 22.00 | 6.73 / 19.70 / 33.56 | 26.61 / 28.91 / 27.11 | 16.07 / 28.34 / 38.12 |
| TCN | 21.53 / 23.33 / 22.00 | 8.29 / 19.58 / 30.24 | 28.88 / 29.96 / 32.12 | 20.48 / 30.28 / 38.56 |

- **Convolution.** Removing it slightly worsened mean keyboard verification and improved mean mouse verification. The mouse BiGRU improved EER in two seeds and tied closely in the third (+0.08 pp). Its interval excludes zero in this exploratory analysis but includes benefits smaller than the 2 pp practical benchmark. The result applies to removing the whole block, including its normalization and dropout.
- **Recurrence and combining components.** Removing recurrence cost 1.67 pp mean keyboard EER and reduced mouse EER by 0.48 pp. Both intervals include zero. The hybrid had lower mean keyboard EER than either standalone component, but the study does not establish a reliable gain from combining them. The hybrid had higher mean mouse EER than either component.
- **Bidirectionality.** The forward-only hybrid traded a small mean keyboard EER increase for a numerical AUC lead, while both mouse ranking metrics improved. The EER intervals cover gains and losses in both streams. The data give weak evidence for a directional benefit at this width and budget.
- **TCN.** The dilated TCN essentially matched keyboard EER and reduced mouse verification quality by the point estimates. It also had higher keyboard FRR at both calibration FAR targets. It is a credible recurrence-free keyboard contender if EER and CPU cost dominate. These results leave its reliability at low FAR and on mouse open.

## Computational trade-offs

Measured on Windows 11, Intel Core i5-1135G7 (4 cores, 8 logical threads), approximately 16 GB system RAM, Python 3.12.6 and PyTorch 2.15.0+cpu. All fits used two intra-op threads and no GPU. The 30 fits sum to 37.9 minutes for updates and epoch validation, excluding shared preprocessing and disk I/O. Fit times below show mean ± sample SD in seconds. Background CPU load varied during training, so the interleaved inference timings provide the cleaner speed comparison.

| Encoder | Keyboard KiB | Keyboard fit s | Keyboard p50 / p95 ms | Mouse KiB | Mouse fit s | Mouse p50 / p95 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| CNN–BiGRU | 43.35 | 76.61 ± 15.55 | 11.559 / 18.140 | 46.23 | 172.00 ± 50.20 | 11.362 / 16.218 |
| 1D CNN | 10.94 | 10.49 ± 3.82 | 0.759 / 1.676 | 13.81 | 14.06 ± 5.74 | 0.753 / 1.574 |
| BiGRU | 29.42 | 73.29 ± 9.99 | 11.450 / 17.814 | 32.17 | 172.74 ± 50.34 | 11.146 / 15.676 |
| CNN–GRU | 25.99 | 45.93 ± 20.20 | 6.356 / 9.762 | 28.86 | 89.52 ± 49.08 | 6.235 / 9.637 |
| TCN | 44.22 | 41.99 ± 18.98 | 3.114 / 5.403 | 46.16 | 60.87 ± 15.53 | 3.179 / 5.789 |

The standalone CNN used about one-quarter or less of the hybrid's parameters and ran about 15× faster at p50, with a keyboard EER and low-FAR FRR trade-off. The standalone BiGRU shrank both weight files while retaining nearly the full recurrent latency. CNN–GRU cut p50 by about 45% in both modalities with a smaller checkpoint. TCN ran about 3.6–3.7× faster than the hybrid with a similarly sized weight file. The reference completed a 96-frame forward in roughly 11 ms median on this machine, so the absolute latency savings are several milliseconds within a 15-second window schedule. These are encoder timings. Their effect on whole-application latency, energy and throughput is unverified.

[ROC curves](runs/kmt-v1/roc.png) · [Training and tuning curves](runs/kmt-v1/learning.png) · [Latency versus EER](runs/kmt-v1/latency-vs-eer.png)

## Interpretations, limitations and remaining evidence

- **Plausible interpretation.** The keyboard convolution may supply a helpful local bias. The mouse stream may already get much of its local structure from engineered direction, speed-change and turning features. The experiment changes the architecture as implemented and cannot isolate these explanations from capacity or regularization.
- **Unverified hypotheses.** The best arm may change with content, pointer device, day-to-day drift, alternative capacity budgets or modality fusion. The test cohort had 16 people, one sitting each and repeated fixed-form entries. Participant-disjoint evaluation controls actor leakage in training and calibration. It still allows within-owner content and session effects between enrollment and probes.
- **Coverage and tail uncertainty.** EER and ROC-AUC are conditional on usable evidence and eligible claimant references. Two keyboard participants did not enroll, and about half of keyboard probe windows were excluded by the common input gate. Low-FAR estimates come from about 12 nominal keyboard or 17 mouse false accepts in calibration at a 1% target. The comparisons share participants and are correlated. Repeated seeds on one split do not simulate new cohorts.
- **Experiments outside the available evidence.** There was no suitable browser cohort for a matched encoder test of false restrictions, takeover detection, time to detection or sparse-activity behavior. Multimodal fusion, adaptive centroid updates, device changes, deliberate imitation and cross-session drift also remain untested by this matrix. The older KMT policy replay is separate evidence.
- **Verification.** All 30 locked fits and both shipped-branch checks completed. The smoke runs exercised valid normalized embeddings and padding behavior for all arms, and the reference matched the production class. Three metric tests passed. A short interrupted fit resumed to bitwise-identical final and selected weights.

## Reproduce the study

Run from the Cadence repository root with CPU PyTorch and the repository dependencies. The `--data` directory must contain all 88 `raw_kmt_user_*.json` files. The commands below use the local archive in Git Bash on Windows. Repeating `train` with the same directory resumes from the last finished epoch and skips completed arms. A clean replication can use a new run directory.

```bash
source .venv/Scripts/activate
data="$HOME/Downloads/behaviour_biometrics_dataset/raw_kmt_dataset"
run=research/encoder_ablation/runs/kmt-v1
python -B -m research.encoder_ablation.train --data "$data" --run research/encoder_ablation/runs/smoke --smoke
python -B -m research.encoder_ablation.train --data "$data" --run "$run"
python -B -m research.encoder_ablation.evaluate --data "$data" --run "$run" --phase calibrate
python -B -m research.encoder_ablation.evaluate --data "$data" --run "$run" --phase test
python -B -m research.encoder_ablation.present --run "$run"
python -B -m pytest -q -p no:cacheprovider research/encoder_ablation/test_metrics.py
```

- [Locked protocol](protocol.json) and [run configuration](runs/kmt-v1/run.json) contain the full settings, split manifest, environment and source hashes.
- [Frozen selection](runs/kmt-v1/selection.json) records checkpoint selection and thresholds before any final test scoring. Each modality, architecture and seed directory holds `training.json`, `weights.pt` and `resume.pt`. The [training log](runs/kmt-v1/train.log) records every epoch.
- [Raw results](runs/kmt-v1/test.json) include per-seed and per-participant results, ROC points, calibration, and latency samples. [Aggregate results](runs/kmt-v1/summary.json), [participant table](runs/kmt-v1/participants.csv), [keyboard score matrix](runs/kmt-v1/keyboard-scores.npz), and [mouse score matrix](runs/kmt-v1/pointer-scores.npz) provide analysis-ready data. Run directories are ignored by Git.
