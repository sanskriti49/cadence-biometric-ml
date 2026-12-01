"""Shared-input statistical, neural, and fusion scorers for Phase 3 research."""
from collections import defaultdict
from hashlib import sha256
import random

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
import torch

from research.browser.bundle import reference, similarity
from research.browser.lab_evaluation import pair_difference, point_summary
from research.browser.protocol import operating_threshold
from research.browser.representations import robust_stats, scale_training

ARMS = ("statistical", "neural", "early_hybrid", "late_hybrid", "late_modality", "quality_hybrid")


def statistical_inputs(rows, cache):
    entries = {}
    for row in rows:
        values, present = [], []
        for stream in cache.arrays(row):
            for column in stream.numpy().T:
                values.extend(robust_stats(column))
                present.extend([bool(len(stream))] * 3)
        entries[row.attempt_id] = np.asarray(values), np.asarray(present)
    return entries


def descriptors(rows, cache, fit_rows):
    return scale_training(statistical_inputs(rows, cache), [r.attempt_id for r in fit_rows])


def overlaps(row, cache):
    return tuple(bool(len(s)) for s in cache.arrays(row))


def episodes(rows, k, draw):
    owners = defaultdict(list)
    for row in rows:
        owners[row.account].append(row)
    for owner, rows in sorted(owners.items()):
        pool = sorted((r for r in rows if r.phase == "enrollment"), key=lambda r: r.attempt_id)
        random.Random(f"{draw}:{owner}").shuffle(pool)
        used = pool[:k]
        for probe in rows:
            if probe.phase != "enrollment":
                yield used, probe


def safe_logistic(x, y, scale=False):
    if set(y) != {True, False}:
        raise ValueError("both genuine and impostor examples are required to fit a research scorer")
    model = LogisticRegression(class_weight="balanced", max_iter=350, C=.5)
    return (make_pipeline(StandardScaler(), model) if scale else model).fit(x, y)


class Scorers:
    def __init__(self, base, fusion, cache, data, embeddings):
        self.cache, self.statistics, self.embeddings = cache, data, embeddings
        stat_fit = self._pairs(base, 1301)
        self.stat = safe_logistic([x[0] for x in stat_fit], [x[2] for x in stat_fit])
        matched = self._pairs(fusion, 1302)
        self.early_stat_control = safe_logistic([x[0] for x in matched], [x[2] for x in matched], scale=True)
        self.early = safe_logistic([self._concat(x[0], x[1]) for x in matched], [x[2] for x in matched], scale=True)
        observed = [(self._raw(profile, probe), probe.genuine)
                    for k in (3, 5, 7) for draw in (1302, 1303)
                    for profile, probe in episodes(fusion, k, draw)]
        observed = [(x, y) for x, y in observed if x is not None]
        self.fusion = {
            name: safe_logistic([self._fusion_features(x, name) for x, _ in observed],
                                [y for _, y in observed], scale=True)
            for name in ("late_hybrid", "late_modality", "quality_hybrid")
        }

    def _pairs(self, rows, seed):
        output = []
        for samples, probe in episodes(rows, 7, seed):
            for sample in samples:
                detected = self._diff(sample, probe)
                if detected is not None:
                    pair, branch = detected
                    output.append((pair, branch, probe.genuine))
        return output

    def _diff(self, a, b):
        pair = pair_difference(self.statistics[a.attempt_id], self.statistics[b.attempt_id])
        if pair is None:
            return None
        return pair, self._common_neural(a, b)

    def _common_neural(self, a, b):
        common = [x and y for x, y in zip(overlaps(a, self.cache), overlaps(b, self.cache))]
        scores = []
        for i, key in enumerate(("keyboard", "pointer")):
            z, q = self.embeddings[key][a.attempt_id], self.embeddings[key][b.attempt_id]
            scores.append((z - q).abs().numpy() if common[i] and z is not None and q is not None else None)
        return scores

    @staticmethod
    def _concat(stat, parts):
        learned = [part if part is not None else np.zeros(32) for part in parts]
        return np.concatenate((stat, *learned, [part is not None for part in parts]))

    def _raw(self, samples, probe):
        detected = [(row, self._diff(row, probe)) for row in samples]
        usable = [(row, pair, modalities) for row, value in detected if value is not None
                  for pair, modalities in [value]]
        if not usable:
            return None
        profile = [row for row, _, _ in usable]
        descriptors = np.stack([part for _, part, _ in usable])
        modalities = []
        for stream in ("keyboard", "pointer"):
            branch = self.embeddings[stream]
            probe_value = branch[probe.attempt_id]
            values = [branch[row.attempt_id] for row in profile if branch[row.attempt_id] is not None]
            modalities.append(similarity(probe_value, reference(values)) if probe_value is not None and values else None)
        # Use the multimodal reference only when every selected recording has
        # the same modality availability as the probe. Otherwise compare like with like.
        combo = self.embeddings["both"]
        available = [value for value in modalities if value is not None]
        same = [combo[r.attempt_id] for r in profile
                if overlaps(r, self.cache) == overlaps(probe, self.cache) and combo[r.attempt_id] is not None]
        neural = (similarity(combo[probe.attempt_id], reference(same))
                  if combo[probe.attempt_id] is not None and same else float(np.mean(available)) if available else None)
        basic = float(self.stat.decision_function(descriptors).mean())
        quality = [len(block) for block in self.cache.arrays(probe)]
        return basic, neural, modalities, quality, descriptors, [part for _, _, part in usable]

    @staticmethod
    def _fusion_features(raw, name):
        stat, neural, modes, quality, _, _ = raw
        common = [stat, neural if neural is not None else 0., float(neural is not None)]
        if name == "late_hybrid":
            return common
        common += [value if value is not None else 0. for value in modes] + [float(value is not None) for value in modes]
        if name == "quality_hybrid":
            common += [np.log1p(length) for length in quality]
        return common

    def score(self, samples, probe, selected=None):
        raw = self._raw(samples, probe)
        if raw is None:
            return {}
        stat, neural, _, _, plain, parts = raw
        if selected == "statistical":
            return {selected: stat}
        if selected == "neural":
            return {selected: neural}
        if selected == "early_stat_matched":
            return {selected: float(self.early_stat_control.decision_function(plain).mean())}
        if selected in self.fusion:
            fusion = self.fusion[selected]
            return {selected: float(fusion.decision_function([self._fusion_features(raw, selected)])[0])}
        combined = np.stack([self._concat(descriptor, pair) for descriptor, pair in zip(plain, parts)])
        if selected == "early_hybrid":
            return {selected: float(self.early.decision_function(combined).mean())}
        output = {"statistical": stat, "neural": neural,
                  "early_stat_matched": float(self.early_stat_control.decision_function(plain).mean()),
                  "early_hybrid": float(self.early.decision_function(combined).mean())}
        for name, fusion in self.fusion.items():
            output[name] = float(fusion.decision_function([self._fusion_features(raw, name)])[0])
        return output


def comparisons(scorers, rows, k, draw, selected=None):
    output = {name: [] for name in ((selected,) if selected else (*ARMS, "early_stat_matched"))}
    for samples, probe in episodes(rows, k, draw):
        # Every arm gets identical selected recordings and probes. A branch may abstain.
        result = scorers.score(samples, probe, selected) if len(samples) == k else {}
        for name, values in output.items():
            score = result.get(name)
            values.append((probe.account, probe.genuine, np.nan if score is None else score))
    return output


def partition_owners(rows, fraction, seed, identity=None):
    identity = identity or (lambda row: row.account)
    owners = sorted({identity(r) for r in rows})
    if len(owners) < 4:
        raise ValueError("research comparisons need at least four independent groups per subdivided partition")
    random.Random(seed).shuffle(owners)
    n = min(len(owners) - 2, max(2, round(len(owners) * fraction)))
    first = set(owners[:n])
    return ([r for r in rows if identity(r) in first], [r for r in rows if identity(r) not in first])


def calibrate_assess(calibration, assessment, target, policy_cutoffs=None):
    results = {}
    for name, rows in assessment.items():
        impostors = [score for _, genuine, score in calibration[name] if not genuine and np.isfinite(score)]
        if policy_cutoffs is None:
            cutoff = operating_threshold(impostors, target) if impostors else None
        else:
            cutoff = policy_cutoffs.get(name)
        results[name] = {"validation_impostor_n": len(impostors), "cutoff": cutoff}
        if cutoff is not None:
            results[name]["assessment"] = point_summary(rows, cutoff)
    return results


def perturb_cache(cache, rows, condition, seed):
    """Perturb only probes, keeping enrollment and calibration unchanged."""
    class View:
        def arrays(self, row, modality="both", cut=1.):
            if row.attempt_id not in transformed:
                return cache.arrays(row, modality, cut)
            key, mouse = transformed[row.attempt_id]
            if modality == "keyboard":
                mouse = mouse[:0]
            if modality == "pointer":
                key = key[:0]
            return key[:max(1, int(cut * len(key)))], mouse[:max(1, int(cut * len(mouse)))]

        batch = type(cache).batch

    transformed = {}
    for row in rows:
        if row.phase == "enrollment":
            continue
        result = []
        for i, matrix in enumerate(cache.arrays(row)):
            clean = matrix.clone()
            rng = np.random.default_rng(int.from_bytes(sha256(
                f"{seed}:{row.attempt_id}:{i}".encode()).digest()[:8], "big"))
            if condition == "half":
                clean = clean[:len(clean) // 2]
            elif condition == "dropout":
                clean = clean[rng.random(len(clean)) >= .25]
            elif condition == "timing_jitter" and len(clean):
                noise = torch.tensor(rng.uniform(-.008, .008, len(clean)), dtype=clean.dtype)
                if i == 0:
                    clean[:, 0] = (clean[:, 0] + noise).clamp(0, 1.5)
                    clean[1:, 1] = (clean[1:, 1] + noise[1:]).clamp(0, 2)
                    clean[1:, 2] = (clean[1:, 2] + noise[1:]).clamp(-1.5, 2)
                else:
                    original = clean[:, 2].clone()
                    clean[:, 2] = (original + noise).clamp(.001, 2)
                    clean[:, 3] *= original / clean[:, 2]
            elif condition == "no_keyboard" and i == 0 or condition == "no_pointer" and i == 1:
                clean = clean[:0]
            elif condition == "sparse":
                clean = clean[:5]
            minimum = (8, 12)[i]
            result.append(clean if len(clean) >= minimum else clean[:0])
        transformed[row.attempt_id] = tuple(result)
    return View()
