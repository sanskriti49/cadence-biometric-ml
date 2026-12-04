from types import SimpleNamespace

import numpy as np

from research.verification_lab.run import accumulate


def test_accumulation_is_causal_and_resets_per_actor_and_trial():
    fold = SimpleNamespace(keys=[("a", 6, 0), ("a", 6, 1), ("a", 6, 2), ("a", 7, 0),
                                 ("a", 7, 2), ("b", 6, 0), ("b", 6, 1)])
    scores = np.array([[.4], [np.nan], [.8], [.2], [.7], [.1], [.3]])
    result = accumulate(fold, scores, 2).ravel()
    np.testing.assert_allclose(result, [np.nan, .4, .8, np.nan, np.nan, np.nan, .2])
    scores[-1] = .9
    np.testing.assert_allclose(accumulate(fold, scores, 2).ravel()[:-1], result[:-1])
