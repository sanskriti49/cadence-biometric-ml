"""Matched few-shot probes, simple baselines and enrollment alternatives."""
from collections import defaultdict
import random

import numpy as np
from sklearn.linear_model import LogisticRegression
import torch
from torch.nn.functional import normalize

from research.browser.bundle import reference, similarity
from research.browser.protocol import metrics, operating_threshold
from research.browser.representations import quantiles


def fit_pairs(rows, representation):
    accounts = defaultdict(list)
    for row in rows:
        accounts[row.account].append(row)
    x, y = [], []
    for group in accounts.values():
        enrolled = [row for row in group if row.phase == "enrollment"]
        for probe in group:
            if probe.phase != "probe":
                continue
            for sample in enrolled:
                difference = pair_difference(representation[sample.attempt_id], representation[probe.attempt_id])
                if difference is not None:
                    x.append(difference)
                    y.append(probe.genuine)
    return LogisticRegression(max_iter=300, class_weight="balanced").fit(x, y)


def pair_difference(left, right):
    a, ma = left
    b, mb = right
    mask = ma & mb
    if not mask.any():
        return None
    return np.concatenate((np.abs(a - b) * mask, mask.astype(float)))


def linear_pair_scorer(model, descriptors):
    def score(samples, probe):
        pairs = [pair_difference(descriptors[row.attempt_id], descriptors[probe.attempt_id]) for row in samples]
        pairs = [pair for pair in pairs if pair is not None]
        return float(model.decision_function(pairs).mean()) if pairs else None

    return score


def from_descriptors(entries):
    embeddings = {}
    for attempt, (values, present) in entries.items():
        vector = torch.from_numpy(values)
        embeddings[attempt] = normalize(vector, dim=0) if present.any() and vector.norm() > 1e-12 else None
    return embeddings


def vector_scorer(embeddings, cache, method, modality="both"):
    def score(samples, probe):
        vector = embeddings[probe.attempt_id]
        if vector is None or not samples:
            return None
        vectors = [embeddings[row.attempt_id] for row in samples]
        if method == "nearest":
            return max(similarity(vector, vec) for vec in vectors)
        if method == "trimmed" and len(vectors) >= 3:
            stack = torch.stack(vectors)
            distances = 1 - stack @ stack.T
            medoid = distances.mean(1).argmin()
            positions = torch.argsort(distances[medoid], stable=True)[:max(2, round(len(vectors) * .7))]
            vectors = [vectors[i] for i in positions.tolist()]
        if method == "quality":
            weights = torch.tensor([sum(min(len(seq), 32) for seq in cache.arrays(row, modality)) ** .5
                                    for row in samples], dtype=torch.float64)
            center = normalize((torch.stack(vectors) * weights[:, None]).sum(0), dim=0)
        else:
            center = reference(vectors)
        if method == "euclidean":
            return -float((vector - center).norm())
        return similarity(vector, center)

    return score


def matched_scores(rows, usable, score, shot, draw):
    grouped = defaultdict(list)
    for row in rows:
        grouped[row.account].append(row)
    scores = []
    for owner, group in sorted(grouped.items()):
        pool = sorted((row for row in group if row.phase == "enrollment" and usable(row)),
                      key=lambda row: row.attempt_id)
        random.Random(f"{draw}:{owner}").shuffle(pool)
        chosen = pool[:shot]
        for probe in group:
            if probe.phase == "enrollment":
                continue
            value = score(chosen, probe) if len(chosen) == shot and usable(probe) else None
            scores.append((owner, probe.genuine, np.nan if value is None else value))
    return scores


def point_summary(rows, threshold):
    result = metrics(rows, threshold)
    groups = defaultdict(list)
    for owner, label, score in rows:
        groups[owner].append((label, score))
    counts = {}
    for i, group in enumerate(groups.values()):
        genuine = sum(label for label, _ in group)
        impostors = len(group) - genuine
        counts[str(i + 1)] = {"genuine": genuine, "impostor": impostors,
                              "missed_genuine": int(sum(label and not score >= threshold for label, score in group)),
                              "accepted_impostor": int(sum(not label and score >= threshold for label, score in group))}
    classes = [[score for _, label, score in rows if label == expected and np.isfinite(score)]
               for expected in (True, False)]
    combined = classes[0] + classes[1]
    edges = np.histogram_bin_edges(combined, bins=24) if combined else np.linspace(-1, 1, 25)
    result["histogram"] = {"edges": edges.tolist(), "genuine": np.histogram(classes[0], edges)[0].tolist(),
                           "impostor": np.histogram(classes[1], edges)[0].tolist()}
    return {**result, "accounts_ordinal": counts}


def run_points(groups, usable, scorer, draws=(201, 202, 203), shots=(1, 3, 5, 7), goals=(.01, .05)):
    points = []
    for shot in shots:
        for draw in draws:
            validation = matched_scores(groups["validation"], usable, scorer, shot, draw)
            negatives = [score for _, label, score in validation if not label and np.isfinite(score)]
            if not negatives:
                continue
            test = matched_scores(groups.get("test", []), usable, scorer, shot, draw)
            for goal in goals:
                threshold = operating_threshold(negatives, goal)
                row = {"k": shot, "draw": draw, "target_far": goal, "validation_impostor_n": len(negatives),
                       "threshold": threshold, "validation": point_summary(validation, threshold)}
                if test:
                    row["test"] = point_summary(test, threshold)
                points.append(row)
    return points


def enrollment_consistency(groups, vectors, cache, minimum=3):
    """Check dispersion without changing a profile or selecting a production gate."""
    report = {}
    for role, rows in groups.items():
        enrolled = defaultdict(list)
        for row in rows:
            if row.phase == "enrollment" and vectors[row.attempt_id] is not None:
                enrolled[row.account].append(row)
        output = {}
        for width in (minimum, 5, 7):
            dispersions, counts = [], []
            for group in enrolled.values():
                group = sorted(group, key=lambda item: item.attempt_id)[:width]
                if len(group) != width:
                    continue
                embedded = [vectors[row.attempt_id] for row in group]
                center = reference(embedded)
                dispersions.append(float(np.median([1 - similarity(z, center) for z in embedded])))
                counts.append(float(np.median([sum(map(len, cache.arrays(row))) for row in group])))
            output[width] = {"eligible_accounts": len(dispersions), "dispersion_quantiles": quantiles(dispersions),
                             "event_count_quantiles": quantiles(counts)}
        report[role] = output
    return report


def adaptive_enrollment(groups, trained_vectors, measured_vectors, cache, modality):
    """Train-only consistency limit. Add samples or abstain without profile updates."""
    def enrollment_pool(rows, embedding, draw):
        cohorts = defaultdict(list)
        for row in rows:
            if row.phase == "enrollment" and embedding.get(row.attempt_id) is not None:
                cohorts[row.account].append(row)
        for owner, candidates in cohorts.items():
            candidates.sort(key=lambda row: row.attempt_id)
            random.Random(f"{draw}:{owner}").shuffle(candidates)
        return cohorts

    def dispersion(samples, embedding):
        stack = [embedding[row.attempt_id] for row in samples]
        center = reference(stack)
        return float(np.median([1 - similarity(vector, center) for vector in stack]))

    calibration = enrollment_pool(groups["train"], trained_vectors, 201)
    initial = [dispersion(rows[:3], trained_vectors) for rows in calibration.values() if len(rows) >= 3]
    if not initial:
        return {}
    limit = float(np.quantile(initial, .75))
    score = vector_scorer(measured_vectors, cache, "mean", modality)
    draws = []
    for draw in (201, 202, 203):
        scores = {}
        waiting = {}
        counts = {}
        for side in ("validation", "test"):
            rows = groups.get(side, [])
            if not rows:
                continue
            enrolled = enrollment_pool(rows, measured_vectors, draw)
            cohorts = {row.account for row in rows}
            accepted, completed = {}, []
            for owner in cohorts:
                samples = enrolled.get(owner, [])
                for size in (3, 5, 7):
                    if len(samples) >= size and dispersion(samples[:size], measured_vectors) <= limit:
                        accepted[owner] = samples[:size]
                        completed.append(size)
                        break
            waiting[side] = len(cohorts) - len(completed)
            counts[side] = {"accounts": len(cohorts), "accepted": len(completed),
                            "avg_enrollment_samples": float(np.mean(completed)) if completed else None}
            scored = []
            for row in rows:
                if row.phase != "probe":
                    continue
                value = score(accepted.get(row.account, []), row)
                scored.append((row.account, row.genuine, np.nan if value is None else value))
            scores[side] = scored
        negative = [value for _, good, value in scores["validation"] if not good and np.isfinite(value)]
        result = {"draw": draw, "waiting_for_more": waiting, "counts": counts}
        if negative:
            cutoff = operating_threshold(negative, .05)
            result["threshold"] = cutoff
            for side, comparisons in scores.items():
                result[side] = point_summary(comparisons, cutoff)
        draws.append(result)
    return {"training_account_count": len(initial), "training_limit_p75": limit, "draws": draws}
