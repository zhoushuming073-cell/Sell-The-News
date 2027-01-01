"""Numerical inference extracted from sealed V7 1.8. See tests/channels/extract.py."""

import numpy as np

WIDTH = 40

SCHEMA = "v0-edges-1"

GLS_SCHEMA = "v0-edges-gls-1"

T = np.linspace(-0.5, 0.5, WIDTH)


def _coordinates(bars):
    a = np.asarray(bars, float)
    if a.ndim != 3 or a.shape[1] < WIDTH or a.shape[2] < 4:
        raise ValueError(f"Expected n by at least {WIDTH} observed OHLC bars")
    x = a[:, -WIDTH:, :4]
    if not (
        np.isfinite(x).all() and (x > 0).all() and (x[:, :, 1] >= x[:, :, 2]).all()
    ):
        raise ValueError("Missing or invalid prices")
    low, high = (x[:, :, 2].min(axis=1), x[:, :, 1].max(axis=1))
    span = high - low
    if (span <= 0.0).any():
        raise ValueError("No observable price range")
    mid = (low + high) / 2.0
    y = (x - mid[:, None, None]) / span[:, None, None]
    return (np.concatenate((y, -y[:, :, [0, 2, 1, 3]])), mid, span)


def _line(y):
    typ = y.mean(axis=2)
    mean = typ.mean(axis=1)
    drift = typ @ T / (T @ T)
    p = mean[:, None] + drift[:, None] * T[None, :]
    z = y - p[:, :, None]
    end = p[:, [0, -1]]
    support = end + np.quantile(z[:, :, 2], 0.1, axis=1)[:, None]
    return (p, z, support)


def _descriptor(y, z, p, family):
    base = [p[:, [0, -1]], y[:, [0, -1], :].reshape(len(y), -1)]
    wick = z[:, :, [2, 1]]
    base.extend(
        [
            np.quantile(wick, [0.1, 0.5, 0.9], axis=1)
            .transpose(1, 0, 2)
            .reshape(len(y), -1),
            z.std(axis=1),
            np.diff(z, axis=1).std(axis=1),
            wick.transpose(0, 2, 1) @ T / (T @ T),
        ]
    )
    if family in ("blocks", "mixed"):
        sections = []
        for m in (2, 4):
            part = z.reshape(len(y), m, WIDTH // m, 4)
            sections.extend(
                [
                    part.mean(axis=(2, 3)),
                    part[:, :, :, 2].min(axis=2),
                    part[:, :, :, 1].max(axis=2),
                    part.std(axis=(2, 3)),
                ]
            )
        base.extend(sections)
    if family in ("profile", "mixed"):
        base.append(z.reshape(len(y), -1))
    return np.column_stack(base)


def _restore(pred, prior, ref, span):
    n = len(span)
    rails = ref[:, None] + span[:, None] * np.column_stack((pred[:n], -pred[n:]))
    invalid = (rails <= 0).any(axis=1) | (rails[:, :2] >= rails[:, 2:]).any(axis=1)
    if invalid.any():
        safe = ref[:, None] + span[:, None] * np.column_stack((prior[:n], -prior[n:]))
        rails[invalid] = safe[invalid]
        invalid = (rails <= 0).any(axis=1) | (rails[:, :2] >= rails[:, 2:]).any(axis=1)
        if invalid.any():
            extent = ref[:, None] + span[:, None] * np.array([-0.5, -0.5, 0.5, 0.5])
            rails[invalid] = extent[invalid]
    return rails


def _gls_drift(wicks):
    d = np.diff(wicks, axis=1)
    m = d.shape[1]
    spectrum = np.fft.rfft(d, 2 * m, axis=1)
    ac = np.fft.irfft(np.sum(np.abs(spectrum) ** 2, axis=2), 2 * m, axis=1)[:, :m]
    index = np.abs(np.subtract.outer(np.arange(m), np.arange(m)))
    drift = np.zeros(len(wicks))
    live = np.flatnonzero(ac[:, 0] > 0)
    for start in range(0, len(live), 512):
        ix = live[start : start + 512]
        covariance = ac[ix][:, index]
        weights = np.linalg.solve(covariance, np.ones((len(ix), m, 1)))[:, :, 0]
        drift[ix] = (
            m * np.sum(weights * d[ix].mean(axis=2), axis=1) / weights.sum(axis=1)
        )
    return drift


def _predict_gls(bundle, bars):
    y, ref, span = _coordinates(bars)
    n = len(span)
    if not n:
        return np.empty((0, 4))
    drift = _gls_drift(y[:n, :, [2, 1]])
    drift = np.r_[drift, -drift]
    level = np.quantile(y[:, :, 2] - drift[:, None] * T, bundle["quantile"], axis=1)
    endpoints = level[:, None] + drift[:, None] * np.array([-0.5, 0.5])
    return _restore(endpoints, endpoints, ref, span)


def predict_many(bundle, bars):
    if bundle.get("schema") == GLS_SCHEMA and bundle.get("width") == WIDTH:
        return _predict_gls(bundle, bars)
    if bundle.get("schema") != SCHEMA or bundle.get("width") != WIDTH:
        raise ValueError("Wrong V0 edges model")
    y, ref, span = _coordinates(bars)
    if not len(y):
        return np.empty((0, 4))
    p, z, prior = _line(y)
    x = _descriptor(y, z, p, bundle["family"])
    params = np.asarray(bundle["params"])
    f = prior + x @ params[:-1] + params[-1]
    return _restore(f, prior, ref, span)
