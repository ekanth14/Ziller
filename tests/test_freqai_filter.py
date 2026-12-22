"""Feature 3: FreqAI-style rolling retraining and the Dissimilarity Index in the meta-label filter."""
import math
import random

import numpy as np
import pytest

from core.quant.meta_ml import dissimilarity_index, evaluate_meta_label


def test_dissimilarity_index():
    rnd = np.random.default_rng(1)
    train = rnd.normal(0, 1, (200, 4))
    di = dissimilarity_index(train, [[0, 0, 0, 0], [8, 8, 8, 8]])
    assert di[0] < 1.0 < di[1]                                 # familiar point vs far-away point
    assert 0.6 < dissimilarity_index(train, train[:5]).mean() < 1.05          # its own zero distance pulls it under 1


def candles(n=3000, seed=3):
    rnd, p, out = random.Random(seed), 100.0, []
    for i in range(n):
        o = p
        p *= math.exp(rnd.gauss(0, 0.006))
        out.append({"open": o, "high": max(o, p) * 1.002, "low": min(o, p) * 0.998, "close": p, "volume": 1000 + rnd.random() * 500})
    return out


def test_report_has_window_and_outlier_fields():
    c = candles()
    pos = [1 if i % 12 in (1, 2) else 0 for i in range(len(c))]
    full = evaluate_meta_label(c, pos, 0.006, 0.006, 6, train_window=None)
    rolling = evaluate_meta_label(c, pos, 0.006, 0.006, 6, train_window=60)
    for r in (full, rolling):
        assert r["status"] == "OK" and set(r["oos_outliers"]) >= {"trades", "expectancy"} and r["di_mean"] > 0
    assert rolling["train_window"] == 60 and full["train_window"] is None
    none = evaluate_meta_label(c, pos, 0.006, 0.006, 6, di_threshold=None)
    assert none["oos_outliers"]["trades"] == 0 and none["oos_taken_inliers"]["trades"] == none["oos_taken"]["trades"]
