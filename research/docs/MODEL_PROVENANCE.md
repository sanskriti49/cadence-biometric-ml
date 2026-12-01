# Cadence model provenance

| Artifact | Training evidence | Intended use |
| --- | --- | --- |
| `models/kmt/kmt_multimodal_siamese.pth` and `kmt_multimodal_siamese_exp02.pth` | Human KMT recordings, legacy V1 encoder, frozen EXP-01 and EXP-02 | Offline historical replay |
| `models/kmt/kmt_multimodal_siamese_exp03_best.pth` | Human KMT recordings, V2 encoder | Frozen EXP-03 historical replay and matched-probe benchmarking |
| `models/kmt/kmt_multimodal_siamese_exp03.pth` | Archived legacy V1-format file with a conflicting historical name | Provenance only. Use the `_best` file for V2 EXP-03 |
| `models/kmt-keyboard/` | Public human KMT press/release timing adapted to the browser feature contract, 48 steps, seed 42 | Initialize the compatible width-12 keyboard branch. Learn pointer weights from browser data |
| `models/browser-scripted/` | Scripted browser fit and calibration, 48 steps, seed 42. The transfer variant starts from the KMT keyboard artifact | Experimental browser shadow scoring with real inference. Ineligible for neural enforcement |
| `models/browser-human-kmt/` | Independent keyboard and pointer CNN–BiGRUs fit from scratch on identified human KMT owner trials. Seed 2026, 48 fit, 12 checkpoint selection, 12 calibration, and 16 held-out participants | Default browser shadow candidate. Public-data calibration is provisional. Ineligible for enforcement |
| `models/browser-human-kmt-v2/` | Same identified KMT owner split. Training samples qualified windows from distinct trials and logs active triplets. Separate calibration uses ordinary 15-second windows | Versioned browser shadow candidate. Supports a five-shot reference for either modality. Ineligible for enforcement |
| `models/siamese_behavioral_encoder.pt` and root JSON sidecars | Legacy synthetic development artifact | Historical capstone demonstration |

The four KMT checkpoints were copied byte-for-byte from the local KMT checkout at source revision `a1d3f7ab6516c52910c9d189c231b493a99b58f9`. Some of those artifacts were present locally outside version control. Hashes are recorded in [provenance.json](../models/provenance.json). The scripted pack keeps both original manifests and weights. The serving plan defaults to the transfer arm and omits the study intake registry. The shipped project has no promoted browser checkpoint. A candidate needs a matching held-out report from real browser participants and explicit activation.

## Public recordings

- **CyberSignature KMT**, by Nnamoko, Barrowclough, Liptrott, and Korkontzelos, supplies the identified owner trials for both encoders. The dataset is CC BY 4.0. The keyboard inputs include dwell, press interval and signed flight time. The pointer inputs include time, geometry and speed relative to the median step, the change in log speed, and signed turning components. Each encoder fits median and interquartile scaling on training sequences. V2 masks missing transitions and tests pointer feature and pooling variants. Its replay evaluates both ordinary and evidence-selected probes in the repeated card-entry task, which has one collection session per participant. [Dataset](https://doi.org/10.17632/fnf8b85kr6.1) · [V2 replay](../models/browser-human-kmt-v2/evaluation.json)
- **SapiMouse** contains browser pointer events from 120 people in two sessions. Its identity folders and event fields fit pointer-only research. The public download page does not state reuse terms for distributing derived weights, so it was left out of the shipped model. [Dataset and collection protocol](https://www.ms.sapientia.ro/~manyi/sapimouse/sapimouse.html)
- **University at Buffalo CITeR** lists keystrokes and mouse events under a research agreement, with transcription and free text. Access and event synchronization would need verification before building an adapter. [Dataset description](https://github.com/CITeR-Research/Dataset-for-Keystroke-Dynamics-and-Mouse-Movements)

Keep external raw datasets under ignored data directories. Use external data for initialization and use consenting Cadence participants for calibration and held-out promotion.
