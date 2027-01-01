"""Two frozen releases sharing the V0 structure check, no app or date dependencies."""

from pathlib import Path
from functools import lru_cache
from hashlib import sha256
import json
import joblib
import numpy as np
from .shared import v0_model, channel_support
from . import v18, v19

ROOT = Path(__file__).parent


@lru_cache(1)
def weights():
    data = {}
    for name, expected in json.loads((ROOT / "weights.json").read_text()).items():
        file = ROOT / name
        if sha256(file.read_bytes()).hexdigest() != expected:
            raise ValueError("模型完整性校验失败 " + name)
        if name.endswith(".joblib") and not name.startswith("v19/"):
            data[file.stem] = joblib.load(file)
    return data


def predict(x):
    """Batches of [60,5] OHLCV, ordered up through the signal close."""
    x = np.asarray(x, dtype=float)
    if x.shape[1:] != (60, 5) or not np.isfinite(x).all() or (x <= 0).any():
        raise ValueError("每个窗口必须是截至当日的 60 根有效日线")
    rows = [dict(v0="absent", v18_pass=0, v18_signal=0, v19_signal=0) for _ in x]
    move = np.diff(np.log(x[:, -40:, :4]).mean(axis=2), axis=1)
    ids = np.flatnonzero((move.min(axis=1) < 0) & (move.max(axis=1) > 0))
    if not len(ids):
        return rows
    x = x[ids]
    model = weights()
    q = v0_model.predict_many(model["v0"], x)
    lines = q["rail"]
    gate = channel_support.predict(model["support"], x, lines)
    keep = q["accepted"] & gate["present"]
    directions = np.where(keep, q["proposed"], "absent")
    proposals = v18.predict(
        x, directions, model["support"], model["v1_up"], model["v1_down"]
    )
    for i, p in proposals.items():
        rows[ids[i]].update(p)
    ok = np.flatnonzero(keep)
    if len(ok):
        scores = v19.predict(x[ok], lines[ok])
        for i, (shape, entry) in zip(ok, scores):
            lo0, lo, hi0, hi = map(float, lines[i])
            ratio = float((x[i, -1, 3] - lo) / (hi - lo))
            rows[ids[i]].update(
                v0=str(directions[i]),
                v0_lo0=lo0,
                v0_lo=lo,
                v0_hi0=hi0,
                v0_hi=hi,
                v0_score=float(q["score"][i] * 100),
                v0_close_pos=ratio,
                v19_shape=float(shape),
                v19_entry=float(entry),
                v19_signal=int(np.round([shape, entry], 4).min() >= 70 and ratio < 0.5),
            )
    return rows
