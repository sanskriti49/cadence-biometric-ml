# Cadence verification bottlenecks and no-retraining experiments

## Findings and recommendation

**Prioritize 30-second causal accumulation using the existing encoders.** At identical decision endpoints that had eligible current-window evidence, two-window scoring improved ranking and reduced false rejections in both streams. The case for a mandatory 45–60-second wait is weak because it discards most decision opportunities and delays the first score. Keyboard is the stronger identity signal. Mouse can extend coverage during keyboard inactivity, but it carries a high false-rejection cost at tight FAR. Keep the current live model and policy while these observations are checked on an independent browser cohort.

## Data and safeguards

The frozen shipped v1 checkpoint encodes KMT windows with the same preprocessing as the [completed ablation](../encoder_ablation/REPORT.md). The new runner opens only identified owner trials from the 48 training, 12 calibration and 12 tuning actors. Training actors only supply frozen reference centroids for cohort normalization. Calibration actors supply cutoffs and impostor mean/SD for fusion. The previously used tuning actors serve as exploratory assessment; the result is development evidence and the checkpoint had prior exposure to this cohort through model selection. Existing held-out metrics are read-only context. No new score or tuning pass uses the prior 16 test actors.

The assessment fold contains 163 scheduled probe windows from trials 6–10. Enrollment uses trials 1–5. Methods share the production feature gates and normalization. The raw public input is consumed by the existing timing adapter in memory. The runner saves aggregate measurements and pseudonymous participant statistics. No literal keys, text, passwords, raw streams or embeddings are written. No production code or trained weights were edited.

## Bottleneck diagnosis

- **Errors vary substantially by person.** In the archived ablation, shipped claimant EER ranged from 3.36% to 38.46% on keyboard (median 20.54%) and 9.73% to 48.05% on mouse (median 29.81%). In development it ranged from 0% to 32.7% and 20.0% to 76.7%, respectively. Each claimant has few genuine probes. The person-level values are diagnostic, and extreme point estimates are unstable.
- **Short windows are harder, and length only explains part of the problem.** For keyboard, EER was 19.70%, 16.36% and 10.34% in 8–15, 16–24 and 25–96-frame bands (30, 55 and 29 genuine comparisons). Mouse EER was 37.50%, 33.90% and 34.29% at 12–29, 30–59 and 60–96 frames (40, 59 and 35 genuine). The Spearman associations between frame count and genuine cosine were only +0.11 and +0.13. At the shared cutoff calibrated for 5% FAR, keyboard FRR was 53.3%, 47.3% and 51.7% across those three bands. Higher EER in the shortest band does not make a stricter length gate an improvement. The original quality gates already abstain on 49/163 keyboard and 29/163 mouse windows. Length comparisons are observational and may reflect task phase or actor differences.
- **Low-tail overlap limits tight-FAR performance.** The keyboard genuine 5th-percentile/median cosine was 0.403/0.807 and its impostor median/95th-percentile was 0.058/0.783. For mouse the pairs were 0.025/0.774 and 0.486/0.946. Mouse has both a weaker genuine tail and a much higher impostor tail, even though it scores more windows. Threshold tuning alone cannot improve score ranking.
- **Enrollment consistency is informative.** Mean leave-one-out enrollment cosine and claimant EER had descriptive Spearman correlations of −0.77 keyboard and −0.65 mouse across 12 profiles each. This supports testing consistency as enrollment feedback. It does not identify how to repair a profile, and selective enrollment could create usability or fairness costs.
- **Prior V2 evidence is mixed.** V2 preserves transition adjacency, changes pointer derivatives and frame sampling, and tested relative, statistics-pooling and rotation-invariant pointer representations. The selected rotation-invariant model had 17.64% keyboard and 27.15% mouse EER in its archived all-window replay versus 16.80% and 23.98% for V1 on the corresponding coverage. V2 keyboard AUC rose from 0.9007 to 0.9095, while mouse AUC fell from 0.8427 to 0.7970. In that replay dynamic-fusion EER was 18.60% for V2 and 10.58% for V1 at only 25.47% of possible comparisons. The five-distinct-trial enrollment and probe construction differ from the latest ablation. Those figures neither validate a V2 replacement nor establish the causal effect of any single feature. The prior 21.20% fused EER and 45-second median among detected simulated handovers evaluated the live voting path, a distinct protocol. [V2 evaluation](../../models/browser-human-kmt-v2/evaluation.json) · [V1 policy replay](../evidence/live-pipeline.json)

## Evidence accumulation

A causal arithmetic mean uses the last 1–4 consecutive 15-second slots within the same actor and source trial. A slot without a score advances the clock. A missing preceding slot breaks the chain. No future observations, cross-trial windows, mixed actors, profile updates or session voting enter this scorer.

### Matched at each budget

Each row compares the same eligible current endpoints and claims within its modality, including the same matched mask when fitting the cutoff on calibration actors. FAR/FRR are achieved assessment percentages at the cutoff targeting 5% on calibration. Intervals are paired two-sided participant bootstrap EER deltas, exploratory and conditional on these actors and fitted cutoffs.

| Stream | Budget | Matched genuine | EER 15s → budget | AUC 15s → budget | Actual FAR/FRR 15s → budget | EER delta 95% interval, pp |
| --- | ---: | ---: | ---: | ---: | --- | --- |
| Keyboard | 30s | 57 | 22.81 → 11.16% | .885 → .953 | 6.22/52.63 → 3.19/38.60 | −17.68 to −3.58 |
| Keyboard | 45s | 8 | 12.50 → 12.50% | .938 → .974 | 2.27/25.00 → 1.14/25.00 | −37.06 to 0.00 |
| Keyboard | 60s | 4 | 0.00 → 0.00% | 1.000 → 1.000 | 6.82/0.00 → 0.00/0.00 | Degenerate sample |
| Mouse | 30s | 74 | 35.14 → 31.08% | .695 → .762 | 5.16/94.59 → 5.04/86.49 | −11.47 to −0.73 |
| Mouse | 45s | 37 | 33.17 → 23.10% | .745 → .851 | 5.90/83.78 → 5.65/72.97 | −15.34 to −3.54 |
| Mouse | 60s | 15 | 34.55 → 13.33% | .706 → .903 | 0.61/100.00 → 3.64/86.67 | −30.27 to +11.11 |
| Quality fusion | 30s | 94 | 24.18 → 15.57% | .830 → .931 | 4.93/75.53 → 3.38/53.19 | −14.30 to −1.34 |
| Quality fusion | 45s | 39 | 30.77 → 11.89% | .793 → .960 | 7.93/69.23 → 3.03/41.03 | −29.27 to −10.62 |
| Quality fusion | 60s | 15 | 29.70 → 4.24% | .800 → .984 | 6.06/73.33 → 0.61/73.33 | −33.06 to +11.11 |

### All decision opportunities and delay

| Stream | 15s coverage / EER | 30s coverage / EER | 45s coverage / EER | 60s coverage / EER |
| --- | --- | --- | --- | --- |
| Keyboard | 69.94 / 17.54% | 55.21 / 14.34% | 22.70 / 9.83% | 6.13 / 6.36% |
| Mouse | 82.21 / 35.07% | 60.12 / 30.43% | 27.61 / 23.64% | 9.82 / 12.50% |
| Quality fusion | 94.48 / 20.78% | 61.35 / 15.55% | 27.61 / 11.11% | 9.82 / 3.98% |

Coverage is the fraction of possible window/claim pairs that get a score. The complementary fraction abstains. Aggregation can restore a missing current modality from older evidence in the rigid-budget analysis, which is why matched 15-second comparisons use fewer rows than the rigid pair coverage. As the horizon grows, later and longer trials dominate scored cases. The 3.98% fused EER at 60s describes 16 genuine comparisons and under 10% coverage. It is not an improvement estimate for the full stream.

The cold-start onset replay uses another person's entire probe trial against a claimant and records the first score below the calibration 5%-FAR cutoff. The median nominal delay among detected cases was **15/30/45/60 seconds**, respectively, for each stream. Across 660 impostor trial/claim replays, quality fusion flagged 660/613/321/77 in budget order. These counts fall with available trial duration. The replay uses nominal slots and excludes inter-window timing, existing owner evidence and live voting. A rejection here is a window flag, with aggressive cutoffs that also flag many owner trials. It cannot estimate live takeover detection or justify restriction.

### Available-history scoring at unchanged coverage

This exploratory follow-up retains a decision wherever the current 15-second baseline can score. It averages the current and previous scores when both are available in the same trial, and otherwise uses the current score. It adds no mandatory wait. The operating cutoff is fitted on calibration actors for this rule. The nominal replay above measures the rigid budgets; adaptive-rule handover delay remains unmeasured.

| Stream | Unchanged coverage | EER 15s → available history | ROC-AUC 15s → available history | Actual FAR/FRR at calibration 5% | EER delta 95% interval, pp |
| --- | ---: | ---: | ---: | --- | --- |
| Keyboard | 69.94% | 17.54 → **11.80%** | .924 → .957 | 3.75/50.00 → **2.87/39.47** | −9.37 to −1.75 |
| Mouse | 82.21% | 35.07 → 32.63% | .701 → .731 | 6.04/85.82 → 6.58/81.34 | −6.44 to 0.00 |
| Quality fusion | 94.48% | 20.78 → **15.23%** | .873 → .929 | 4.72/65.58 → **2.95/50.65** | −8.86 to 0.00 |

At the 1% calibration target, adaptive FRR still reached **80.70% keyboard, 96.27% mouse and 75.97% fused**, with actual FAR **0.00%, 0.47% and 0.77%**. This result supports validation of available-history scoring, particularly keyboard. It leaves the low-FAR problem unresolved. The rigid 15-second fusion replay also flagged **54 of 60 genuine trials at least once**, which explains why its rapid impostor flags cannot serve as evidence of safe session restriction. [Keyboard](runs/kmt-dev/keyboard-full-coverage.json) · [Mouse](runs/kmt-dev/pointer-full-coverage.json) · [Quality fusion](runs/kmt-dev/quality-full-coverage.json)

## Enrollment and scoring with unchanged encoders

Each strategy uses the chronological enrollment pool and natural probe coverage. For counts, EERs also compare all variants on the shared subset eligible for eight windows. A trial-balanced arm takes one eligible window per distinct trial before allowing seconds. Quality weighting uses Cadence's existing bounded reliability score. Cohort normalization measures a probe relative to the fixed distribution of train-actor centroid similarities; it changes ranking across probes, beyond changing a global threshold.

| Variant | Keyboard EER % | Mouse EER % | Keyboard / mouse enrollment failures out of 12 |
| --- | ---: | ---: | ---: |
| First 3 | 20.18 | 33.18 | 0 / 0 |
| First 5 | 17.54 | 35.07 | 0 / 0 |
| First 8 | 16.04 | 33.86 | 1 / 1 |
| Trial-balanced 5 | 22.81 | 35.82 | 0 / 0 |
| Quality-weighted first 5 | 17.78 | 35.21 | 0 / 0 |
| Cohort-normalized first 5 | 17.54 | 34.33 | 0 / 0 |

For keyboard at 3/5/8 shots, matched EER was 19.63/17.00/16.04%, and eight-shot coverage was 64.11% versus 69.94% for five. Four keyboard calibration actors failed eight-shot enrollment. At 5% calibration FAR, the matched five-to-eight keyboard result moved from FAR/FRR 4.27/47.66% to 4.80/46.73%. Mouse matched EER was 33.86/35.86/33.86%, so there was no consistent count benefit. Five-shot balancing increased median distinct assessment trials from three to five for keyboard and two to five for mouse. Keyboard EER rose, while its 5%-target FRR fell from 50.00% to 36.84% at achieved FAR 3.75% and 4.31%, respectively. That is an operating-point trade-off. Quality weighting and cohort normalization did not show a stable discrimination gain. Cohort normalization reduced AUC in both streams.

## Fusion

Scores are standardized using calibration impostor statistics. Fusion uses any available profiled modality, giving equal weights or Cadence's per-window reliability weights when both are present. This comparison uses population calibration rather than production personal cutoffs or adaptation.

| Method | All coverage % | All EER % / AUC | Both-present EER % / AUC | Actual all FAR/FRR % at calibration 5% |
| --- | ---: | --- | --- | --- |
| Keyboard | 69.94 | 17.54 / .924 | 14.89 / .942 | 3.75 / 50.00 |
| Mouse | 82.21 | 35.07 / .701 | 34.91 / .688 | 6.04 / 85.82 |
| Equal fusion | 94.48 | 20.37 / .872 | 13.83 / .926 | 4.60 / 66.23 |
| Quality fusion | 94.48 | 20.78 / .873 | 14.02 / .927 | 4.72 / 65.58 |

On the 94 both-present genuine endpoints, quality fusion changed EER versus keyboard by −0.87 pp (95% interval −5.56 to +5.02), had lower AUC and gave 46.81% FRR at 3.77% FAR versus keyboard's 45.74% at 3.00% FAR. The clear benefit is coverage, not discrimination over keyboard. A browser trial should distinguish trusted keyboard evidence from uncertain pointer-only observations.

## Latency

CPU encoder forward p50/p95 was **7.12/10.00 ms keyboard**, **13.74/20.06 ms mouse**, and **20.96/27.76 ms for both** on the local i5-1135G7. Batch size one, one Torch thread, 18 keyboard frames and 45 pointer frames, 30 warmups and 200 timed forwards per arm. These are local model-only measurements; an earlier pass was faster under different host load, so absolute timings should be treated as indicative. Cached scores suffice for accumulation. A 30-second budget adds evidence wait, not a second batch of encoding work at the decision endpoint. Event parsing, score arithmetic, network and application latency were outside this microbenchmark.

## Priorities for future validation and training

1. **Evaluate causal two-window scoring on a fresh, consented browser cohort.** Retain the fast current-window decision opportunity and use valid preceding evidence when available. Predeclare common endpoints, actual FAR/FRR, abstention, false restrictions per genuine hour and handover delay including misses. Include multi-day visits and genuine sparse activity. Cold-start replay cannot measure recovery after a true mid-session handover. Test stale-evidence expiry and whether old owner evidence delays actual detection.
2. **Test enrollment feedback and a five-to-eight optional keyboard top-up.** Check whether low consistency predicts failure across visits and whether an additional *distinct visit* improves profiles at matched FAR. The KMT result supports an association and a small eight-shot EER gain on eligible people, with a clear recruitment and coverage cost. Keep the current enrollment minimum pending independent evidence.
3. **If retraining becomes warranted, prioritize matched features and an episodic objective.** Test a single privacy-preserving keyboard transition-mask change and a pointer geometry change independently using identical eligible windows. Existing V2 bundled changes, with worse pointer discrimination in its archive. Next test a prototypical loss with earlier-trial support and later-trial queries from training identities. That objective matches the deployed few-shot centroid scorer and targets the observed within-user overlap. Supervised contrastive loss is a reasonable second comparison using cross-trial positives and the same participant batches and updates. It may improve use of multiple positives or overfit same-session cues. [Prototypical Networks](https://papers.neurips.cc/paper_files/paper/2017/hash/cb8da6767461f2812ae4290eac7cbc42-Abstract.html) · [Supervised Contrastive Learning](https://papers.nips.cc/paper/2020/hash/d89a66c7c80a29b1bdbab0f2a1a94af8-Abstract.html)
4. **Use a small budget check before a learning-rate sweep.** The ablation selected several scratch checkpoints late, especially on mouse. That gives a reason to compare the existing AdamW schedule with one longer or decayed schedule on training and tuning identities under a fixed update budget, after the data and scoring changes. It does not establish that the shipped checkpoint is undertrained. No training experiment was launched here.

All estimates are fixed-form KMT development results with shared actors, probes and references. Actor-level bootstrap estimates describe sample uncertainty, not a new browser population. Sparse FAR tails and the short source trials limit both calibration and delay inference. A new independently recruited cohort is needed for a deployment decision.

## Reproduce

From the repository root in Git Bash on Windows:

```bash
source .venv/Scripts/activate
data="$HOME/Downloads/behaviour_biometrics_dataset/raw_kmt_dataset"
python -B -m research.verification_lab.run --data "$data" --output research/verification_lab/runs/kmt-dev
python -B -m pytest -q -p no:cacheprovider research/verification_lab/test_run.py
```

[Runner](run.py) · [Fold and checkpoint manifest](runs/kmt-dev/manifest.json) · [Matched 30s keyboard](runs/kmt-dev/keyboard-matched-15-vs-30.json) · [Matched 30s mouse](runs/kmt-dev/pointer-matched-15-vs-30.json) · [Fusion metrics and actual cutoffs](runs/kmt-dev/fusion.json) · [Per-claimant keyboard](runs/kmt-dev/keyboard-diagnosis.json) · [Per-claimant mouse](runs/kmt-dev/pointer-diagnosis.json) · [Latency samples summary](runs/kmt-dev/latency.json). The run directory contains the other paired budgets, per-method enrollment failures and delay results, including genuine trial flags. Files are written incrementally.
