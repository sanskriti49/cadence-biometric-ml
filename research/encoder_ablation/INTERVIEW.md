# Cadence architecture interview answers

### Why did you originally choose CNN–BiGRU?

“The idea was to combine two kinds of sequence information in a small model. A convolution can learn short-run patterns, like how a few adjacent key timings change. A BiGRU can use earlier and later events in the completed 15-second window. The model turns that window into a fixed-size vector, so I can enroll a new user by averaging a few vectors.”

That is the architectural motivation. The project documentation records a small-model design, and the controlled evidence for individual components comes from this study. [Existing encoder](../../ml/cadence/encoder.py) · [Study report](REPORT.md)

### What alternative architectures did you investigate?

“I compared the original CNN–BiGRU with a standalone 1D CNN, a standalone BiGRU, a CNN with a one-way GRU, and a TCN. All five still learned 32-dimensional embeddings with the same triplet objective. I ran the comparison independently for keyboard and mouse.”

### What does the convolutional component contribute?

“It learns combinations of neighboring event frames. The keyboard kernel sees three adjacent frames and the mouse kernel sees five. For example, it can respond to how hold time and the gap to the next key change together over a few presses.”

A convolution's learned filters are latent. The timing example explains what the layer can represent. The study measures the effect of removing the convolutional block as a whole.

### What does the recurrent component contribute?

“A GRU builds a running summary that can respond to patterns spanning several events. The bidirectional version summarizes the sequence in both directions before we pool its outputs. That gives a window embedding the ability to use broader context than the single convolution's kernel.”

That is a statement about receptive context. A component's impact on verification comes from the ablation.

### How did you conduct the ablation study?

“Starting from the current encoder, I removed the convolution, removed the recurrence, and removed the backward GRU direction in three separate comparisons. I kept the remaining layers at the original width, so those removals also reduced parameter count. I treated the TCN as a broader comparison because it uses several dilated residual convolutional blocks.”

### How did you ensure the comparison was fair?

“I kept the data, input features, training batches, optimizer, update budget, embedding size and five-window enrollment the same for every encoder within a modality. I trained each one from scratch with three seeds. Training, checkpoint selection, threshold calibration and final testing used four disjoint groups of people. An enrollment window was always from an earlier trial than its query. I evaluated the shipped checkpoint separately because it had a different training history.”

### Why not use only a CNN?

“I would consider it if CPU cost became the main constraint. The single-layer CNN was about 15 times faster than the hybrid. Its keyboard EER was 24.04%, compared with 22.37% for the hybrid, and its false rejection rate was higher at the cutoff calibrated for 5% FAR. The EER difference varied by seed, so that is a trade-off I would check on browser data.”

### Why not use only a BiGRU?

“For mouse, I would test that next. It had the best mouse EER and AUC and used fewer parameters than the hybrid, although its inference latency was similar. Keyboard was different. The standalone BiGRU had a higher mean EER, and the uncertainty was wide enough that I would keep the existing keyboard encoder for now.”

### Does bidirectionality actually improve performance?

“I couldn't establish a consistent gain. The forward-only version had slightly higher keyboard EER and slightly higher keyboard AUC. On mouse its mean EER was lower. Cutting the backward direction reduced median encoder latency by about 45% in both streams.”

### Could a TCN replace the hybrid?

“On keyboard, the TCN reached 22.29% EER versus 22.37% for the hybrid and ran about 3.7 times faster. That EER gap is too small to call a win, and the TCN rejected more genuine keyboard probes at the stricter calibration thresholds. Its mean mouse EER was worse. I'd treat it as a keyboard candidate for further validation.”

### Which architecture performed best, and according to which metrics?

“On held-out keyboard data, the TCN had the lowest mean EER, and CNN–GRU had the highest AUC. Both leads over the hybrid were tiny. On mouse, the standalone BiGRU led both EER and AUC at 26.17% and 0.8161. The 1D CNN was the fastest for both streams. My predeclared tuning rule selected BiGRU for both streams, so I report those held-out rankings as observations and keep the tuning decision visible.”

### What did you learn from the experiments?

“The two input streams responded differently to the same changes. Removing the convolution gave the clearest improvement on mouse. The keyboard alternatives were close enough that the answer depended on the metric and on how much latency mattered. I also saw that an encoder can rank genuine and other-person windows reasonably well overall and still reject most genuine windows when the cutoff is set for very low false acceptance.”

### Would you retain or change the existing architecture?

“I'd retain the shipped model for now. I'd take the standalone BiGRU into a separate browser comparison for mouse, with the hybrid as the reference. If keyboard latency becomes a bottleneck, I'd compare the forward-only hybrid because it cuts a lot of compute while keeping verification close in this study.”

### What are the limitations of your findings?

“The test fold had 16 people, collected in one sitting per person while entering fixed card details. Different people repeated different content, so the model could partly recognize the typing task. The impostor probes are other participants' natural entries. I can talk about KMT verification for unseen people, but I need longitudinal browser data to estimate real takeover detection or false restrictions. I also only tested one configuration of each encoder.”

### What about LSTM, Transformers, or classical models?

“An LSTM could also summarize a sequence, and a Transformer could learn relationships between distant frames using attention. I evaluated neither in this study. The comparison was between five neural encoders, so its results do not establish an advantage over classical models.”
