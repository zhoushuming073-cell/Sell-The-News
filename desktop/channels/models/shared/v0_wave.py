"""Numerical inference extracted from sealed V7 1.8. See tests/channels/extract.py."""

import numpy as np


def tilt(rails):
    q = np.asarray(rails)
    return (q[:, 1::2] - q[:, ::2]).sum(axis=1) / (q[:, 2:] - q[:, :2]).sum(axis=1)


def direction(model, rails):
    slope = tilt(rails)
    tilted = model["classifier"].predict(np.abs(slope[:, None]))
    return np.where(tilted, np.where(slope > 0, "up", "down"), "range")
