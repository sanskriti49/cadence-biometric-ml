"""Browser-native, enrollment-fitted, regularized distance model."""
from hashlib import sha256
from types import SimpleNamespace

import numpy as np


class PersonalBrowserModel:
    id = sha256(b"browser-personal-robust-diagonal-v1").hexdigest()
    manifest = SimpleNamespace(evidence="personal-browser-v1", calibration=SimpleNamespace(k=5))

    # Floors prevent five similar samples from fitting near-zero variances.
    # Timing and movement distributions use log units. Overlap and turning use fractions/cosines.
    scale_floor = np.array([.34, .45, .38, .48, .15, .50, .60, .48, .58, .26])

    @staticmethod
    def feature_vector(recording):
        keys = np.asarray([(key.start_ms, key.end_ms) for key in recording.keyboard]).reshape(-1, 2)
        dwell = np.diff(keys, axis=1).ravel()
        valid_keys = keys[(dwell >= 15) & (dwell <= 500)]
        press = np.diff(valid_keys[:, 0])
        contiguous = (press >= 20) & (press <= 1000)
        flight = valid_keys[1:, 0] - valid_keys[:-1, 1]
        keyboard = len(valid_keys) >= 8 and contiguous.sum() >= 6

        points = np.asarray([(p.at_ms, p.x, p.y) for p in recording.pointer]).reshape(-1, 3)
        steps = np.diff(points, axis=0)
        distance = np.linalg.norm(steps[:, 1:], axis=1)
        moving = (steps[:, 0] >= 12) & (steps[:, 0] <= 250) & (distance >= .001)
        pointer = moving.sum() >= 12 and distance[moving].sum() >= .045
        quality = {"keyboard": bool(keyboard), "pointer": bool(pointer),
                   "key_pairs": len(valid_keys), "pointer_moves": int(moving.sum())}
        if not (keyboard and pointer):
            return None, quality

        def log_distribution(samples, minimum):
            q25, median, q75 = np.quantile(samples, [.25, .5, .75])
            return np.log(max(median, minimum)), np.log(max(q75 - q25, minimum))

        velocity = steps[moving, 1:] / distance[moving, None]
        adjacent = np.diff(np.flatnonzero(moving)) == 1
        turns = (velocity[1:] * velocity[:-1]).sum(axis=1)[adjacent]
        vector = np.array([
            *log_distribution(np.diff(valid_keys, axis=1).ravel() / 1000, .012),
            *log_distribution(press[contiguous] / 1000, .025),
            (flight[contiguous] < 0).mean(),
            *log_distribution(distance[moving] * 1000 / steps[moving, 0], .03),
            *log_distribution(distance[moving], .001),
            np.quantile(turns, .25) if len(turns) else 0.,
        ])
        return vector, quality

    def enroll(self, recordings):
        if len(recordings) < self.manifest.calibration.k:
            raise ValueError("insufficient enrollment samples")
        vectors = [self.feature_vector(recording)[0] for recording in recordings]
        if any(vector is None for vector in vectors):
            raise ValueError("insufficient enrollment evidence")
        samples = np.stack(vectors)
        center = np.median(samples, axis=0)
        mad = 1.4826 * np.median(np.abs(samples - center), axis=0)
        return np.stack((center, np.hypot(self.scale_floor, mad)))

    def infer(self, recording, profile):
        vector, quality = self.feature_vector(recording)
        if vector is None:
            return None, quality
        profile = np.asarray(profile)
        if profile.shape != (2, len(self.scale_floor)) or not np.isfinite(profile).all():
            raise ValueError("invalid personal model profile")
        center, scales = profile
        if (scales < self.scale_floor - 1e-10).any():
            raise ValueError("invalid personal model scales")
        squared = np.square((vector - center) / scales)
        distance = np.sqrt((squared[:5].mean() + squared[5:].mean()) / 2)
        return float(1 / (1 + distance)), quality
