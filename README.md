# Cadence

**Behavioral biometric verification from keystroke timing and mouse movement.**

Cadence studies whether a short sample of typing and pointer activity can help assess whether an interaction resembles an enrolled account owner's behavior. The project has two parts.

- **KMT research pipeline (this repository).** Train and evaluate few-shot verification models on a public keyboard-and-mouse dataset. Reproduce frozen checkpoints and compare enrollment sizes, calibration policies, and missing-modality behavior.
- **Browser prototype (separate repository).** A React interface, FastAPI service, and PostgreSQL database support passkeys, behavioral enrollment, session risk assessment, and an opt-in participant study. Behavioral assessments run in **shadow mode**. The app can log an assessment for research while sensitive actions independently require a WebAuthn passkey. Collection uses timing and pointer dynamics and excludes typed text and passwords.

The offline KMT benchmark has been reproduced locally. The browser pilot and study workflow are implemented, and browser-native accuracy still needs validation on genuine volunteer recordings. The browser uses a separate feature schema, model artifacts, and calibration policy.

## How the offline verifier works

1. **Extract two streams of features.** The KMT loader extracts key dwell time, release-to-press and press-to-press intervals, and correction-key activity. The mouse stream uses position changes, speed, acceleration, and a click indicator. EXP-03 uses windows of up to 96 keyboard rows and 256 mouse rows.
2. **Learn a shared embedding space.** A Siamese encoder processes each trial with separate 1D-CNN and bidirectional GRU branches. It pools over valid time steps, weights the two branches with a learned gate, and applies LayerNorm and L2 normalization to produce a 128-dimensional embedding. The historical model masks at pooling. Packed recurrent inference is evaluated separately in the [research protocol](RESEARCH_PROTOCOL.md).
3. **Train with triplets.** An anchor and positive come from the same owner's genuine trials. Negatives can be targeted impostors performing the same card task or genuine trials from another owner. EXP-03 mines semi-hard negatives when available and trains with Euclidean triplet-margin loss.
4. **Enroll and score with frozen weights.** For five-shot enrollment, average the five genuine embeddings and normalize the result to form an account centroid. Score a new trial by cosine similarity to that centroid. Higher scores indicate a closer match, and validation data determine the acceptance threshold. New owners can enroll without per-owner model retraining.

## Dataset and evaluation

The [Behaviour Biometrics Dataset](https://doi.org/10.17632/fnf8b85kr6.1), published by Nnamoko and colleagues as part of CyberSignature, contains **1,760 trials from 88 participants**. Each fictitious card has 10 genuine trials and 10 targeted impostor trials. The seed-42 split groups trials by claimed card owner and uses **52 training, 16 validation, and 20 held-out account owners**. The public files lack actual typist IDs for individual impostor trials, so actual typist overlap across partitions is unknown. [Edge Hill University dataset record](https://research.edgehill.ac.uk/en/datasets/behaviour-biometrics-dataset/).

### Verified EXP-03 results

Both rows use the original EXP-03 V2 checkpoint and five enrollment samples. EER means equal error rate. FAR and FRR are the false acceptance and false rejection rates at the listed validation-selected operating points.

| Evaluation protocol | EER | ROC-AUC | Test FAR / FRR |
| --- | ---: | ---: | --- |
| Historical first-five enrollment, reproduced locally | **7.25%** | **0.97590** | 14.50% / 3.00% at the validation EER cutoff (0.61728) |
| Revised matched-probe benchmark, mean across five enrollment draws | **9.00%** | **0.97043** | 3.70% / 18.00% at a 5% validation FAR target. 0.70% / 44.33% at a 1% target. |

The revised benchmark holds probes fixed as enrollment size changes, with 60 genuine and 200 targeted impostor comparisons per test draw. It makes the enrollment trade-off easier to compare and shows the cost of stricter thresholds. Both protocols have used the same 20-owner test partition. The low-FAR results have limited sample support and are specific to KMT. [Evaluation details and local results](RESEARCH_PROTOCOL.md#local-results).

The frozen EXP-01 baseline reproduced **16.00% EER** under the historical protocol, but its local ROC-AUC and operating-point results differed from the original report. EXP-03 combines changes in the encoder, input windows, and mining strategy. The aggregate EER difference cannot isolate the contribution of any one change. [Original benchmark tables](https://github.com/sanskriti49/kmt-training-pipeline/blob/550265dd1f6392e5ae193cb1ee7db2dea1b033f3/README.md).

Development-only comparisons cover statistical, neural, and hybrid scoring. A clean fusion threshold admitted every targeted impostor comparison in the pointer-only stress condition. Modality-specific recalibration reduced false accepts at the cost of rejecting many genuine trials. The browser pilot records insufficient evidence when a required stream is missing. [Development comparisons and closure study](RESEARCH_PROTOCOL.md#closure-study).

## Run locally

Clone the repository and install the dependencies in a Python environment. These PowerShell commands use CPU PyTorch.

```powershell
git clone https://github.com/sanskriti49/kmt-training-pipeline.git
cd kmt-training-pipeline
python -m pip install torch --index-url https://download.pytorch.org/whl/cpu
python -m pip install -r requirements.txt
```

Download and extract the [dataset](https://doi.org/10.17632/fnf8b85kr6.1). Set `$data` to the directory containing the 88 `raw_kmt_user_*.json` files. The download and frozen weights are separate from the Git checkout.

To train a fresh V2 model and record its configuration, dataset fingerprint, validation history, and checkpoint hash, use a new output directory. The trainer reports validation results by default.

```powershell
$data = 'C:/path/to/raw_kmt_dataset'
python -B train_exp03.py --data $data --architecture v2 --seed 42 --output-dir runs/cadence-v2
```

For frozen checkpoint replay, set `$weights` to the directory containing `kmt_multimodal_siamese.pth`, `kmt_multimodal_siamese_exp02.pth`, and `kmt_multimodal_siamese_exp03_best.pth`. The matched-probe benchmark also needs a compatible checkout of the separate browser app containing `ml/browser_v1`. Use fresh report filenames for each run.

```powershell
$weights = 'C:/path/to/historical-checkpoints'
$app = 'C:/path/to/behavioral-biometric-authentication'
New-Item -ItemType Directory -Force runs | Out-Null
python -B reproduce_legacy.py --data $data --weights $weights --output runs/historical.json
python -B benchmark.py --data $data --checkpoint "$weights/kmt_multimodal_siamese_exp03_best.pth" --app-repo $app --output runs/matched-probes.json
python -B plot_benchmark.py --report runs/matched-probes.json --output runs/matched-probes.png
```

## Repository guide

| Entry point | Purpose |
| --- | --- |
| [dataset_v2.py](dataset_v2.py) and [dataset.py](dataset.py) | Parse KMT recordings and construct keyboard and mouse tensors with valid sequence lengths in V2. |
| [model_v2.py](model_v2.py) and [train_exp03.py](train_exp03.py) | Multimodal encoder, triplet mining, and reproducible training. |
| [reproduce_legacy.py](reproduce_legacy.py) | Replay the historical three-checkpoint comparison. |
| [benchmark.py](benchmark.py) and [plot_benchmark.py](plot_benchmark.py) | Compare enrollment sizes on fixed probes, calibrate on validation, and plot ROC and DET curves. |
| [keyboard_transfer_lab.py](keyboard_transfer_lab.py) and [phase3_kmt.py](phase3_kmt.py) | Run feature, transfer, fusion, and modality ablations using development partitions. |
| [RESEARCH_PROTOCOL.md](RESEARCH_PROTOCOL.md) | Reproduction commands, experimental results, and methodological limits. |
