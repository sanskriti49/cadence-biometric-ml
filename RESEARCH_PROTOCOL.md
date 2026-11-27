# Reproducing and extending KMT results

The original EXP-03 benchmark measures **held-out account owners**, with actual typist overlap unresolved. The open dataset groups recordings by fictitious card. Each card file has ten genuine registrations of the same task by the assigned owner and ten impostor samples typed by other participants. The public raw impostor records lack per-try typist IDs. An owner-disjoint split cannot establish actual-typist-disjoint generalization.

The original checkpoint and recording caches remain available independently of the new runner. The original reported numbers are for the V2 checkpoint named `kmt_multimodal_siamese_exp03_best.pth`. The unqualified EXP-03 filename was shared with a legacy script and can contain incompatible weights. The current trainer reparses authoritative raw data, fingerprints it, writes to an exclusive directory, and records run settings, the split, validation history and checkpoint digest. The legacy mining script now uses a separate filename.

## Local workflow

Use Python with CPU PyTorch. Clone the app repo beside this repo or pass `--app-repo` explicitly. The packed candidate imports the shared architecture from the app repo. The KMT feature schema still differs from the browser schema. Browser-native research uses the separate app workflow in `docs/BROWSER_RISK_PILOT.md`.

```powershell
python -m pip install torch --index-url https://download.pytorch.org/whl/cpu
python -m pip install -r requirements.txt
$kmtData = "C:/path/to/raw_kmt_dataset"
New-Item -ItemType Directory -Force runs | Out-Null
python -B reproduce_legacy.py --data $kmtData --output runs/historical.json
python -B train_exp03.py --data $kmtData --output-dir runs/kmt-v2-42 --architecture v2 --seed 42
python -B train_exp03.py --data $kmtData --output-dir runs/kmt-packed-42 --architecture packed --seed 42
python -B benchmark.py --data $kmtData --checkpoint kmt_multimodal_siamese_exp03_best.pth --output runs/frozen-matched-probes.json
python -B benchmark.py --data $kmtData --checkpoint kmt_multimodal_siamese_exp03_best.pth --architecture v2-packed-inference --output runs/frozen-padding-ablation.json
```

Create the report output parent when needed. Plot the predeclared K=5 draw with
`python plot_benchmark.py --report runs/frozen-matched-probes.json --report runs/frozen-padding-ablation.json --output runs/kmt-roc-det.png`. For a trained packed candidate supply `--architecture packed --fusion <uniform|quality>` and the matching `best.pth`. For a checkpoint trained with a different split seed, supply its recorded `--split-seed`. Re-scoring the historical checkpoint on a different split would mix its training and held-out owners.

The matched-probe evaluator uses three fixed genuine probes per account, keeps targeted impostor trials fixed, and draws nested enrollment sets for K of 1, 3, 5 and 7. It calibrates each draw at stated FAR targets on the validation partition. Reports include per-draw scores summarized as ROC and DET arrays and quantiles, test errors, projected step-up, account-cluster intervals, classifier size and batch encoding time. Account bootstrapping cannot model actor overlap in the public impostor trials. The 1% validation target is a research operating point with sparse sample support. None of the KMT thresholds apply to the web app.

Use paired exploratory training budgets and several predeclared seeds for ablation. For example, run both architectures with `--epochs 2 --steps 6 --P 8 --G 3`, changing one candidate setting at a time. The V2 versus packed retraining comparison changes normalization, packing, model dimensions and fusion together. The frozen `v2-packed-inference` diagnostic isolates the effect of applying packed inference to V2 weights. It is for analysis only and inherits V2's training-time BatchNorm statistics. `--target_frac 0.5` is the desired per-anchor probability of selecting the targeted pool. The actual fraction is logged and may differ.

Use validation to investigate methods. Record fixed K, training seed, split, and artifact hash before reading final test metrics. The trainer defaults to validation-only reporting. Its `--eval-test` path preserves the historical first-K protocol, while `benchmark.py` uses the matched-probe protocol.

Dataset: [CyberSignature KMT dataset, Edge Hill University](https://research.edgehill.ac.uk/en/datasets/behaviour-biometrics-dataset/).

## Local results

The baseline is seed 42, 52/16/20 account owners, 1,760 recordings, historical first five enrollment trials and validation EER-derived thresholds. CPU PyTorch 2.6.0+cpu, two intra-op threads. No training or cache writes occurred during frozen checkpoint reproduction.

| Frozen artifact | Local EER | Local ROC-AUC | Local FAR | Local FRR | Local threshold |
| --- | ---: | ---: | ---: | ---: | ---: |
| EXP-01 | 16.00% | 0.91845 | 23.00% | 9.00% | 0.69417 |
| EXP-02 | 12.75% | 0.95705 | 10.00% | 14.00% | 0.70434 |
| EXP-03 best | 7.25% | 0.97590 | 14.50% | 3.00% | 0.61728 |

EXP-03 matches its historical README row at the published precision. EXP-01 and EXP-02 differ in several figures. The local files and historical table lack enough common run metadata to establish the cause.

The matched-probe study used five enrollment seeds and 60 genuine plus 200 targeted comparisons per test draw. The frozen diagnostic uses the same exact V2 weights and owner split for both arms.

| K=5 measured on the same probes | Mean EER | Mean AUC | FAR / FRR at 1% validation FAR | FAR / FRR at 5% validation FAR |
| --- | ---: | ---: | ---: | ---: |
| Frozen V2 | 9.00% | 0.97043 | 0.70% / 44.33% | 3.70% / 18.00% |
| Frozen V2 with packed inference | 8.78% | 0.97047 | 0.90% / 40.33% | 3.50% / 19.33% |

At the 1% calibration target, V2 mean FRR across K=1, 3, 5 and 7 was 62.0%, 51.7%, 44.3% and 36.7%. This supports the enrollment trade-off on KMT. A generally sufficient enrollment size remains an empirical question for real browser data.

A separate two-epoch, six-steps-per-epoch paired development run used fixed run settings within each seed and retained both seeds. No final test metrics were computed for these candidates.

| Architecture | Seed 42 validation AUC / EER | Seed 43 validation AUC / EER |
| --- | ---: | ---: |
| V2 | 0.76539 / 28.44% | 0.77039 / 28.44% |
| Packed encoder | 0.82039 / 24.06% | 0.81859 / 23.44% |

These are small exploratory runs. The V2 frozen artifact remains the historical reference. The browser pilot uses a browser-native bundle in a distinct embedding space.

## Phase two shared keyboard experiments

The adapter maps correctly paired KMT key intervals into the browser timing contract. Only relative down/up offsets survive the conversion. It exports an offline, hashed BiGRU keyboard branch at width 12. Original v1 and v2 KMT checkpoints remain separate. Mouse dynamics are explored in native coordinates with a statistics baseline. The browser pointer schema is viewport-relative, so this experiment transfers no KMT pointer weights.

With the same research output directory created by the app guide, run:

```powershell
$kmt = 'C:/path/to/raw_kmt_dataset'
python -B keyboard_transfer_lab.py --data $kmt --domain-report "$run/kmt-domain.json" --mouse-report "$run/kmt-native.json" --output "$run/kmt.json" --export-keyboard "$run/kmt-keyboard" --steps 16 --seeds 42 43 --arms bigru-random bigru-hard bigru-semi bigru-contrastive cnn-random
python -B keyboard_transfer_lab.py --data $kmt --domain-report "$run/kmt-adaptive-domain.json" --output "$run/kmt-adaptive.json" --steps 16 --seeds 42 43 --arms bigru-random --adaptive
```

The original 52/16/20 card-owner grouping remains fixed. The first seven genuine trials are the enrollment pool and the last three genuine trials are fixed probes. These comparisons use only training and validation. Validation scores set operating points. Earlier experiments used the historical 20-owner test split, so independent confirmation requires a fresh cohort.

At five enrolled trials, across three enrollment draws, the logistic baseline reached **0.893 keyboard-only**, **0.846 mouse-only**, and **0.931 combined** validation AUC. At the 5% validation FAR budget, the corresponding FRRs were **41.0%**, **81.9%**, and **31.9%**. The short neural keyboard runs reached roughly **0.80–0.83 AUC**. Combining native features showed complementary signal in this controlled task. It provides no estimate of browser or multi-day performance. The keyboard adapter recorded a median **43 key pairs** per training trial and the original raw mouse stream a median **323 pointer events**. The synthetic browser fixture contains only 16 pairs and 30 points when those modes are present.

## Phase 3 development-only comparisons

Run the shared-input statistical, neural and hybrid matrix from this repository. The runner lists the 88 file names and opens only the original development owners for these experiments. It imports the app's shared experiment implementation while deriving native KMT coordinate features locally. It adds no production checkpoint.

```powershell
$kmt = 'C:/path/to/raw_kmt_dataset'
$run = 'C:/path/to/fresh-phase3-results'
New-Item -ItemType Directory -Path $run | Out-Null
python -B phase3_kmt.py --data $kmt --steps 36 --seeds 42 43 --output "$run/kmt-hybrid.json"
```

Forty training owners fit the backbone and scaling. Twelve separate training owners fit the fusion components. Two validation owner halves alternate calibration and assessment. Robustness modifies assessment-probe tensors only, holding enrolled recordings and clean-calibrated thresholds fixed. These are controlled perturbations of real KMT data. Longitudinal and changed-device conclusions need real separate browser visits.

## Closure study

Run the fixed protocol below from this repository. The experimental arms include independently calibrated modality scores, fusion-head training with held-out streams, an explicit abstention reference, and train-only PCA projections. Every arm shares five enrollment recordings and the same probe draw. The reused development owner groups support exploratory comparisons. The browser pilot remains separate from these native KMT scores.

```powershell
python -B phase3_kmt.py --closure --data $kmt --steps 36 --seeds 42 43 --output "$run/kmt-closure.json"
```

At the 5% calibration budget, the clean fusion cutoff had 100% pointer-only FAR. Calibration on pointer-only comparisons reduced it to 7.19%, with 54.51% FRR. Head dropout had 7.29% FAR and 57.64% FRR in that condition. At the same enrollment and probe counts, uncentered full-embedding AUC was 0.8271, centered full was 0.7261, PCA-2 was 0.6886, PCA-8 was 0.7261, and the statistical baseline was 0.8895. These trade-offs support abstention for unsupported browser capture conditions. See the app research guide for the full results and rationale.
