"""Deterministic synthetic market fixtures for unit tests, 5 replayable cases, and QC parity."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Dict, List, Tuple
import math
import os
import sys

import numpy as np

QC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "quantconnect"))
if QC_DIR not in sys.path:
    sys.path.insert(0, QC_DIR)

from box_models import Bar  # noqa: E402
from config import SECTOR_ETFS  # noqa: E402


def generate_trading_dates(n_days: int, start: date = date(2022, 1, 3)) -> List[str]:
    """Generate `n_days` weekday YYYY-MM-DD dates deterministically."""
    out: List[str] = []
    cur = start
    while len(out) < n_days:
        if cur.weekday() < 5:
            out.append(cur.strftime("%Y-%m-%d"))
        cur += timedelta(days=1)
    return out


def _make_bar(d: str, o: float, h: float, l: float, c: float, vol: float = 2_000_000.0, idx: int = 0) -> Bar:
    hi = max(o, h, l, c)
    lo = min(o, h, l, c)
    return Bar(date=d, open=round(o, 4), high=round(hi, 4), low=round(lo, 4), close=round(c, 4), volume=vol, bar_index=idx)


def build_benchmark_series(n_days: int, seed: int = 42) -> Tuple[List[str], Dict[str, List[Bar]]]:
    """Build calm synthetic SPY + 9 SPDR sector ETF daily series over `n_days` trading days."""
    rng = np.random.default_rng(seed)
    dates = generate_trading_dates(n_days)
    out: Dict[str, List[Bar]] = {}
    spy_rets = rng.normal(0.0003, 0.008, size=n_days)
    spy_px = 400.0 * np.exp(np.cumsum(spy_rets))
    spy_bars: List[Bar] = []
    for i, d in enumerate(dates):
        c = float(spy_px[i])
        o = float(spy_px[i - 1]) if i > 0 else c
        spy_bars.append(_make_bar(d, o, max(o, c) * 1.005, min(o, c) * 0.995, c, 80_000_000.0, i))
    out["SPY"] = spy_bars

    for k, etf in enumerate(SECTOR_ETFS):
        sec_rets = 0.7 * spy_rets + rng.normal(0.0, 0.006, size=n_days)
        px = (80.0 + 5.0 * k) * np.exp(np.cumsum(sec_rets))
        bars: List[Bar] = []
        for i, d in enumerate(dates):
            c = float(px[i])
            o = float(px[i - 1]) if i > 0 else c
            bars.append(_make_bar(d, o, max(o, c) * 1.006, min(o, c) * 0.994, c, 15_000_000.0, i))
        out[etf] = bars
    return dates, out


def _oscillating_box_closes(
    n_days: int,
    low_level: float = 90.0,
    high_level: float = 110.0,
    period: int = 16,
    phase: float = 0.0,
) -> np.ndarray:
    t = np.arange(n_days, dtype=float)
    mid = 0.5 * (low_level + high_level)
    amp = 0.5 * (high_level - low_level)
    return mid + amp * np.sin(2.0 * math.pi * t / period + phase)


def make_case_1_stable_sideways(n_days: int = 135) -> List[Bar]:
    """Case 1: Clean stable sideways box [90, 110] with healthy repeated bounces."""
    dates = generate_trading_dates(n_days)
    closes = _oscillating_box_closes(n_days, 90.0, 110.0, period=16, phase=0.2)
    bars: List[Bar] = []
    for i, d in enumerate(dates):
        c = float(closes[i])
        o = float(closes[i - 1]) if i > 0 else c
        h = max(o, c) + 0.9
        l = min(o, c) - 0.9
        bars.append(_make_bar(d, o, h, l, c, 2_500_000.0, i))
    return bars


def make_case_2_slow_downtrend_drift(n_days: int = 140) -> List[Bar]:
    """Case 2: Initially valid box [90, 110] that slowly tilts downward until breaking frozen L."""
    dates = generate_trading_dates(n_days)
    closes = _oscillating_box_closes(n_days, 90.0, 110.0, period=16, phase=0.2)
    # After bar 65, slowly drift both highs and lows down (~0.35/day) -> triggers F1 drift + F3 downtrend
    for i in range(65, n_days):
        drift = 0.38 * (i - 65)
        # Dampen bounce peaks progressively while sliding lower
        base = 100.0 - drift + 6.5 * math.sin(2.0 * math.pi * i / 16.0 + 0.2)
        closes[i] = max(30.0, base)
    bars: List[Bar] = []
    for i, d in enumerate(dates):
        c = float(closes[i])
        o = float(closes[i - 1]) if i > 0 else c
        h = max(o, c) + 0.9
        l = min(o, c) - 1.0
        bars.append(_make_bar(d, o, h, l, c, 2_200_000.0, i))
    return bars


def make_case_3_sharp_crash_new_lows(n_days: int = 130) -> List[Bar]:
    """Case 3: Clean box [90, 110] for 72 bars followed by sharp breakdown & continuous new lows."""
    dates = generate_trading_dates(n_days)
    closes = _oscillating_box_closes(n_days, 90.0, 110.0, period=16, phase=0.2)
    closes[72] = 90.0
    closes[73] = 82.0  # Explicit breakdown gap-down day
    for i in range(74, n_days):
        closes[i] = max(25.0, closes[i - 1] - 2.3)
    bars: List[Bar] = []
    for i, d in enumerate(dates):
        c = float(closes[i])
        o = float(closes[i - 1]) if i > 0 else c
        if i == 73:
            o = 84.5  # Overnight gap down right through L_break
            c = 82.0
        elif i == 74:
            o = 78.5  # Continuation gap down so next-open MOO exit absorbs real gap loss!
        h = max(o, c) + 0.8
        l = min(o, c) - 1.1
        bars.append(_make_bar(d, o, h, l, c, 4_000_000.0, i))
    return bars


def make_case_4_false_breakdown_recovery(n_days: int = 130) -> List[Bar]:
    """Case 4: Box [90, 110] with intraday pierce below frozen L on bar 75, closing strongly back above L."""
    dates = generate_trading_dates(n_days)
    closes = _oscillating_box_closes(n_days, 90.0, 110.0, period=16, phase=0.2)
    # Keep bar 73-74 cleanly above support band (~91.8) so bar 75 is the fresh false-breakdown touch
    closes[73] = 96.5
    closes[74] = 94.8
    closes[75] = 91.4  # Close ABOVE L (~89.3) while intraday Low plunges to 86.2!
    closes[76] = 94.8
    closes[77] = 98.2
    closes[78] = 101.8
    closes[79] = 104.5
    closes[80] = 106.8
    bars: List[Bar] = []
    for i, d in enumerate(dates):
        c = float(closes[i])
        o = float(closes[i - 1]) if i > 0 else c
        h = max(o, c) + 0.9
        l = min(o, c) - 0.9
        if i == 74:
            o = 96.2
            h = 96.8
            l = 93.8  # Strictly outside support band (L + delta ~ 91.85)
            c = 94.8
        elif i == 75:
            o = 92.0
            l = 86.2  # Deep intraday pierce below frozen L (~89.3)
            c = 91.4  # Strong same-day reclaim above frozen L
            h = 92.4
        bars.append(_make_bar(d, o, h, l, c, 3_500_000.0, i))
    return bars


def make_case_5_weakening_bounces(n_days: int = 175) -> List[Bar]:
    """Case 5: High historical win rate at support L=90, but bounce amplitudes decay 22% -> 16% -> 9% -> 4% before failing."""
    dates = generate_trading_dates(n_days)
    # First 64 bars establish clean [90, 110] box
    base = list(_oscillating_box_closes(64, 90.0, 110.0, period=16, phase=0.0))
    # Construct 4 explicit independent touches around 90 with weakening bounce amplitudes,
    # then a 5th touch that breaks down!
    segments = [
        # Touch 1 (~bar 66): bounces +22% (~90 -> 110) then returns
        [94, 91.0, 90.2, 95.0, 100.0, 105.0, 110.0, 107.0, 102.0, 98.0, 95.0, 93.0, 92.0, 93.5, 95.0, 94.0],
        # Touch 2 (~bar 82): bounces +16% (~90 -> 104.4)
        [92.5, 90.3, 93.5, 97.0, 100.5, 104.4, 102.0, 99.0, 96.5, 95.0, 93.5, 94.0, 95.5, 94.5, 93.0, 92.5],
        # Touch 3 (~bar 98): bounces +9% (~90 -> 98.1)
        [91.8, 90.4, 92.0, 94.2, 96.5, 98.1, 97.2, 96.0, 95.0, 94.0, 93.5, 94.2, 95.0, 94.5, 93.2, 92.5],
        # Touch 4 (~bar 114): bounces +4% (~90 -> 93.6) - weak repair, fails to reach midpoint 100
        [91.5, 90.2, 91.2, 92.4, 93.6, 93.0, 92.5, 92.2, 92.0, 92.5, 93.0, 93.2, 95.0, 97.5, 96.0, 93.5],
        # Touch 5 (~bar 130): breaks down hard below frozen L_break!
        [91.8, 90.0, 88.2, 85.0, 82.0, 79.5, 77.0, 75.5, 74.0, 73.0, 72.5, 71.0, 70.0, 69.5, 69.0, 68.5],
    ]
    seq = list(base)
    for seg in segments:
        seq.extend(seg)
    while len(seq) < n_days:
        seq.append(max(50.0, seq[-1] - 0.3))
    seq = seq[:n_days]

    bars: List[Bar] = []
    for i, d in enumerate(dates):
        c = float(seq[i])
        o = float(seq[i - 1]) if i > 0 else c
        h = max(o, c) + 0.7
        l = min(o, c) - 0.7
        bars.append(_make_bar(d, o, h, l, c, 2_800_000.0, i))
    return bars


def get_all_five_replay_cases() -> Dict[str, List[Bar]]:
    return {
        "case1_stable_sideways": make_case_1_stable_sideways(),
        "case2_slow_downtrend_drift": make_case_2_slow_downtrend_drift(),
        "case3_sharp_crash_new_lows": make_case_3_sharp_crash_new_lows(),
        "case4_false_breakdown_recovery": make_case_4_false_breakdown_recovery(),
        "case5_weakening_bounces": make_case_5_weakening_bounces(),
    }
