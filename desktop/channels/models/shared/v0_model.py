"""Numerical inference extracted from sealed V7 1.8. See tests/channels/extract.py."""

import numpy as np

WIDTH = 40

HISTORY = 60

from . import v0_edges as edges

from . import v0_preference as preference

from . import v0_sequence as seq_extra

from . import v0_wave as wave

SCHEMA = "daily-channel-v0-1"


def readable(bars):
    b = np.asarray(bars, float)
    if b.ndim != 3 or b.shape[1] < HISTORY or b.shape[2] not in (4, 5) or (not len(b)):
        raise ValueError("Expected [batch, >=60 trading days, OHLC(V)]")
    x = b[:, -HISTORY:, :4]
    if not np.isfinite(x).all() or np.min(x) <= 0:
        raise ValueError("Invalid price")
    o, h, l, c = x.transpose(2, 0, 1)
    if np.any(l > np.minimum(o, c)) or np.any(h < np.maximum(o, c)):
        raise ValueError("Invalid high/low")
    return x


def score_one_component(key, mdl, x, rails):
    if key == "sequence":
        return seq_extra.predict_many(mdl, x)["shape"]
    return preference.predict_many(mdl, x, rails)["shape"]


def predict_many(bundle, bars):
    if bundle["schema"] != SCHEMA or (bundle["context"], bundle["width"]) != (
        HISTORY,
        WIDTH,
    ):
        raise ValueError("Wrong V0 checkpoint")
    x = readable(bars)
    live = (np.ptp(x[:, -WIDTH:], axis=1) != 0).any(axis=1)
    rail = np.full((len(x), 4), np.nan)
    scores = np.zeros(len(x))
    tilt = np.zeros(len(x))
    direction = np.full(len(x), "none", dtype="<U8")
    if live.any():
        q = edges.predict_many(bundle["geometry"], x[live])
        if (
            not np.all(q > 0)
            or not np.all(q[:, :2] < q[:, 2:])
            or (not np.isfinite(q).all())
        ):
            raise ValueError("Invalid rail pair")
        rail[live] = q
        scores[live] = np.mean(
            [
                score_one_component(k, m, x[live], q)
                for k, m in bundle["models"].items()
            ],
            axis=0,
        )
        tilt[live] = wave.tilt(q)
        if bundle["direction"] is not None:
            direction[live] = wave.direction(bundle["direction"], q)
    if not np.isfinite(scores).all() or (scores < 0).any() or (scores > 1).any():
        raise ValueError("Bad score")
    accepted = live & (scores >= 0.5)
    state = np.where(accepted, direction, "unclear")
    low = x[:, -1, 2]
    high = x[:, -1, 1]
    close = x[:, -1, 3]
    where = np.select(
        [~live, low > rail[:, 1], high < rail[:, 1]],
        ["none", "above", "below"],
        default="touch",
    )
    return dict(
        score=scores,
        rail=rail,
        tilt=tilt,
        proposed=direction,
        state=state,
        accepted=accepted,
        low=low,
        high=high,
        close=close,
        contact=where,
        low_gap=low - rail[:, 1],
        close_position=(close - rail[:, 1]) / (rail[:, 3] - rail[:, 1]),
    )
