"""Causal implementations of the six pre-registered Phase 1 factors (F1–F6).

Every factor strictly uses information available on or before decision day `t`
close, preserves explicit missingness/zero-denominator flags, and never collapses
into an arbitrary weighted 0-100 score.
"""

from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Dict, List, Optional, Sequence, Tuple
import math

import numpy as np

try:
    from box_engine import Bar, FrozenBox, TouchEvent, _fast_quantile
    from config import StrategyConfig
except ImportError:  # pragma: no cover
    from .box_engine import Bar, FrozenBox, TouchEvent, _fast_quantile
    from .config import StrategyConfig


@dataclass
class FactorSnapshot:
    """Complete factor vector for a single evaluation date `t` (zero lookahead)."""

    date: str
    symbol: str
    # F1: Box boundary drift
    f1_lower_drift: float = float("nan")
    f1_upper_drift: float = float("nan")
    f1_mid_drift: float = float("nan")
    f1_width_change: float = float("nan")
    f1_regime: str = "MISSING"
    f1_missing: bool = True
    # F2: Bounce amplitude decay
    f2_amp_slope: float = float("nan")
    f2_atr_amp_slope: float = float("nan")
    f2_mkt_adj_slope: float = float("nan")
    f2_ttm_slope: float = float("nan")
    f2_mature_count: int = 0
    f2_low_sample: bool = False
    f2_missing: bool = True
    # F3: Signed Kaufman Efficiency Ratio
    f3_sker_short: float = float("nan")
    f3_sker_long: float = float("nan")
    f3_zero_denom_short: bool = False
    f3_zero_denom_long: bool = False
    f3_missing: bool = True
    # F4: Historical support effectiveness
    f4_raw_rate: float = float("nan")
    f4_eb_rate: float = float("nan")
    f4_decayed_eb_rate: float = float("nan")
    f4_n_hist: int = 0
    f4_n_wins: int = 0
    f4_days_since_last: float = float("nan")
    f4_peer_base_rate: float = 0.50
    f4_missing: bool = True
    # F5: False breakdown recovery strength
    f5_regime: str = "NO_PIERCE"
    f5_pen_atr: float = 0.0
    f5_pen_box: float = 0.0
    f5_reclaim_atr: float = float("nan")
    f5_recovery_strength: float = 0.0
    f5_recovery_bars: float = 0.0
    f5_missing: bool = True
    # F6: Market & point-in-time sector-adjusted residual
    f6_mkt_car: float = float("nan")
    f6_mkt_z: float = float("nan")
    f6_mkt_beta: float = float("nan")
    f6_sec_car: float = float("nan")
    f6_sec_z: float = float("nan")
    f6_sec_etf: str = "NONE"
    f6_best_z: float = float("nan")
    f6_missing: bool = True

    def to_dict(self) -> Dict[str, object]:
        return asdict(self)


def compute_f1_box_drift(
    bars: Sequence[Bar],
    cfg: StrategyConfig,
) -> Tuple[float, float, float, float, str, bool]:
    """F1: Compare early half [t-60, t-31] vs recent half [t-30, t-1] normalized by early width."""
    sub = cfg.f1_subwindow
    n_pre = len(bars) - 1
    if n_pre < 2 * cfg.f1_min_sub_bars:
        return (float("nan"), float("nan"), float("nan"), float("nan"), "MISSING", True)

    total = min(n_pre, 2 * sub)
    half = total // 2
    if half < cfg.f1_min_sub_bars:
        return (float("nan"), float("nan"), float("nan"), float("nan"), "MISSING", True)

    start_idx = n_pre - 2 * half
    w1 = bars[start_idx : start_idx + half]
    w2 = bars[start_idx + half : n_pre]
    l1 = _fast_quantile([b.low for b in w1], 0.10)
    u1 = _fast_quantile([b.high for b in w1], 0.90)
    l2 = _fast_quantile([b.low for b in w2], 0.10)
    u2 = _fast_quantile([b.high for b in w2], 0.90)
    b1 = u1 - l1
    b2 = u2 - l2
    if not math.isfinite(b1) or b1 <= 1e-12:
        return (float("nan"), float("nan"), float("nan"), float("nan"), "MISSING", True)

    m1 = 0.5 * (l1 + u1)
    m2 = 0.5 * (l2 + u2)
    lower_drift = (l2 - l1) / b1
    upper_drift = (u2 - u1) / b1
    mid_drift = (m2 - m1) / b1
    width_change = (b2 - b1) / b1

    if mid_drift < -0.15 and lower_drift < -0.15 and upper_drift < -0.15:
        regime = "PARALLEL_DOWN"
    elif abs(mid_drift) <= 0.10 and width_change < -0.20 and upper_drift < -0.10 and lower_drift > 0.10:
        regime = "INWARD_COIL"
    elif upper_drift < -0.15 and lower_drift >= -0.10:
        regime = "UPPER_SAG"
    elif lower_drift < -0.15 and upper_drift >= -0.10:
        regime = "LOWER_SLIP"
    else:
        regime = "STABLE_OR_UP"

    return (lower_drift, upper_drift, mid_drift, width_change, regime, False)


def _theil_sen_slope(values: Sequence[float]) -> float:
    m = len(values)
    if m < 2:
        return float("nan")
    slopes: List[float] = []
    for i in range(m):
        for j in range(i + 1, m):
            if math.isfinite(values[i]) and math.isfinite(values[j]):
                slopes.append((values[j] - values[i]) / float(j - i))
    if not slopes:
        return float("nan")
    return float(np.median(slopes))


def compute_f2_bounce_decay(
    prior_mature_events: Sequence[TouchEvent],
    current_bar_idx: int,
    spy_vol_ratio_by_date: Optional[Dict[str, float]] = None,
) -> Tuple[float, float, float, float, int, bool, bool]:
    """F2: Theil-Sen slope of normalized bounce amplitudes and time-to-midpoint over prior mature touches."""
    # Strict causal guard: only events already matured BEFORE or AT current_bar_idx
    eligible = [
        ev
        for ev in prior_mature_events
        if ev.matured
        and ev.mature_bar_idx is not None
        and ev.mature_bar_idx <= current_bar_idx
        and ev.bounce_amp_box is not None
        and math.isfinite(ev.bounce_amp_box)
    ]
    eligible.sort(key=lambda e: e.bar_idx)
    m = len(eligible)
    if m < 2:
        return (float("nan"), float("nan"), float("nan"), float("nan"), m, False, True)

    amps = [float(e.bounce_amp_box) for e in eligible]
    atr_amps = [
        float(e.bounce_amp_atr) if e.bounce_amp_atr is not None else float("nan")
        for e in eligible
    ]
    ttms = [float(e.time_to_mid) if e.time_to_mid is not None else float("nan") for e in eligible]

    mkt_adj_amps: List[float] = []
    for e, a in zip(eligible, amps):
        vr = 1.0
        if spy_vol_ratio_by_date is not None:
            raw_vr = spy_vol_ratio_by_date.get(e.date, 1.0)
            if math.isfinite(raw_vr) and raw_vr > 0.0:
                vr = float(np.clip(raw_vr, 0.5, 2.0))
        mkt_adj_amps.append(a / vr)

    amp_slope = _theil_sen_slope(amps)
    atr_slope = _theil_sen_slope(atr_amps)
    mkt_slope = _theil_sen_slope(mkt_adj_amps)
    ttm_slope = _theil_sen_slope(ttms)
    low_sample = m == 2
    return (amp_slope, atr_slope, mkt_slope, ttm_slope, m, low_sample, False)


def compute_signed_ker(closes: Sequence[float], window: int) -> Tuple[float, bool]:
    """F3 helper: Signed Kaufman Efficiency Ratio = (C_t - C_{t-n}) / sum(|dC|)."""
    if len(closes) <= window:
        return float("nan"), False
    seg = np.asarray(closes[-(window + 1) :], dtype=float)
    if not np.all(np.isfinite(seg)):
        return float("nan"), False
    denom = float(np.sum(np.abs(np.diff(seg))))
    if denom <= 1e-12:
        return float("nan"), True
    net = float(seg[-1] - seg[0])
    return float(np.clip(net / denom, -1.0, 1.0)), False


def compute_f3_signed_ker(
    bars: Sequence[Bar],
    cfg: StrategyConfig,
) -> Tuple[float, float, bool, bool, bool]:
    """F3: Dual-scale Signed Kaufman Efficiency Ratio (short=10d, long=40d)."""
    tail_len = max(cfg.f3_short_window, cfg.f3_long_window) + 1
    tail = bars[-tail_len:] if len(bars) > tail_len else bars
    closes = [b.close for b in tail]
    short_val, zero_s = compute_signed_ker(closes, cfg.f3_short_window)
    long_val, zero_l = compute_signed_ker(closes, cfg.f3_long_window)
    missing = (not math.isfinite(short_val)) or (not math.isfinite(long_val))
    return (short_val, long_val, zero_s, zero_l, missing)


def compute_f4_support_efficacy(
    prior_mature_events: Sequence[TouchEvent],
    current_bar_idx: int,
    peer_base_rate: float,
    cfg: StrategyConfig,
) -> Tuple[float, float, float, int, int, float, bool]:
    """F4: Raw, Empirical-Bayes shrunk, and time-decayed support effectiveness."""
    eligible = [
        ev
        for ev in prior_mature_events
        if ev.matured
        and ev.mature_bar_idx is not None
        and ev.mature_bar_idx <= current_bar_idx
        and ev.triple_outcome is not None
    ]
    eligible.sort(key=lambda e: e.bar_idx)
    n = len(eligible)
    mu0 = float(np.clip(peer_base_rate if math.isfinite(peer_base_rate) else 0.50, 0.05, 0.95))
    m0 = float(cfg.f4_prior_weight)

    if n == 0:
        return (float("nan"), mu0, mu0, 0, 0, float("nan"), True)

    wins = sum(1 for e in eligible if e.triple_outcome == "HIT_TARGET")
    raw_rate = wins / float(n)
    eb_rate = (wins + m0 * mu0) / (n + m0)

    hl = max(1.0, float(cfg.f4_half_life_days))
    w_sum = 0.0
    w_wins = 0.0
    for e in eligible:
        age = max(0, current_bar_idx - e.bar_idx)
        w = 2.0 ** (-age / hl)
        w_sum += w
        if e.triple_outcome == "HIT_TARGET":
            w_wins += w
    decayed_eb = (w_wins + m0 * mu0) / (w_sum + m0)
    days_since_last = float(max(0, current_bar_idx - eligible[-1].bar_idx))
    return (raw_rate, eb_rate, decayed_eb, n, wins, days_since_last, False)


def compute_f5_false_break_recovery(
    cur_bar: Bar,
    l_ref: float,
    b_ref: float,
    atr_ref: float,
) -> Tuple[str, float, float, float, float, float, bool]:
    """F5: False breakdown pierce & same-day close recovery strength relative to frozen L_ref."""
    if not (math.isfinite(l_ref) and math.isfinite(atr_ref) and atr_ref > 0.0 and b_ref > 0.0):
        return ("MISSING", float("nan"), float("nan"), float("nan"), float("nan"), float("nan"), True)

    pen = max(0.0, l_ref - cur_bar.low)
    pen_atr = pen / atr_ref
    pen_box = pen / b_ref
    reclaim_atr = (cur_bar.close - l_ref) / atr_ref

    if cur_bar.low >= l_ref:
        regime = "NO_PIERCE"
        rec_strength = 0.0
        rec_bars = 0.0
    elif cur_bar.close >= l_ref:
        regime = "PIERCE_RECOVERED_SAME_DAY"
        rec_strength = (cur_bar.close - cur_bar.low) / atr_ref
        rec_bars = 1.0
    else:
        regime = "PIERCE_UNRECOVERED"
        rec_strength = -(l_ref - cur_bar.close) / atr_ref
        rec_bars = float("nan")

    return (regime, pen_atr, pen_box, reclaim_atr, rec_strength, rec_bars, False)


def _extract_aligned_returns(
    stock_bars: Sequence[Bar],
    bench_close_by_date: Dict[str, float],
) -> Tuple[List[str], np.ndarray, np.ndarray]:
    """Align daily simple returns of stock and benchmark strictly up to stock_bars[-1]."""
    dates: List[str] = []
    r_stock: List[float] = []
    r_bench: List[float] = []
    for i in range(1, len(stock_bars)):
        d_prev = stock_bars[i - 1].date
        d_cur = stock_bars[i].date
        b_prev = bench_close_by_date.get(d_prev)
        b_cur = bench_close_by_date.get(d_cur)
        c_prev = stock_bars[i - 1].close
        c_cur = stock_bars[i].close
        if b_prev is None or b_cur is None or b_prev <= 0.0 or c_prev <= 0.0:
            continue
        dates.append(d_cur)
        r_stock.append((c_cur - c_prev) / c_prev)
        r_bench.append((b_cur - b_prev) / b_prev)
    return dates, np.asarray(r_stock, dtype=float), np.asarray(r_bench, dtype=float)


def compute_f6_residual(
    stock_bars: Sequence[Bar],
    spy_close_by_date: Dict[str, float],
    sector_closes_by_etf: Optional[Dict[str, Dict[str, float]]],
    cfg: StrategyConfig,
) -> Tuple[float, float, float, float, float, str, float, bool]:
    """F6: Pre-shock beta-adjusted pullback residual (market-only + PIT SPDR sector proxy)."""
    pb = cfg.f6_pullback_window
    gap = cfg.f6_est_gap
    est = cfg.f6_est_window
    min_needed = est + gap
    tail_bars = stock_bars[-(min_needed + 10) :] if len(stock_bars) > (min_needed + 10) else stock_bars

    dates, rs, rm = _extract_aligned_returns(tail_bars, spy_close_by_date)
    if len(dates) < min_needed:
        return (
            float("nan"),
            float("nan"),
            float("nan"),
            float("nan"),
            float("nan"),
            "NONE",
            float("nan"),
            True,
        )

    # Estimation window strictly pre-shock: [end - gap - est, end - gap)
    end_idx = len(dates)
    est_end = end_idx - gap
    est_start = est_end - est
    pb_start = end_idx - pb

    y_est = rs[est_start:est_end]
    m_est = rm[est_start:est_end]
    y_pb = rs[pb_start:end_idx]
    m_pb = rm[pb_start:end_idx]

    # 1-factor OLS (Market-only)
    m_var = float(np.var(m_est))
    if m_var <= 1e-12:
        return (
            float("nan"),
            float("nan"),
            float("nan"),
            float("nan"),
            float("nan"),
            "NONE",
            float("nan"),
            True,
        )
    beta_m = float(np.cov(y_est, m_est, ddof=0)[0, 1] / m_var)
    alpha_m = float(np.mean(y_est) - beta_m * np.mean(m_est))
    resid_est_m = y_est - (alpha_m + beta_m * m_est)
    sigma_m = float(np.std(resid_est_m, ddof=1))
    if sigma_m <= 1e-12:
        return (
            float("nan"),
            float("nan"),
            beta_m,
            float("nan"),
            float("nan"),
            "NONE",
            float("nan"),
            True,
        )
    resid_pb_m = y_pb - (alpha_m + beta_m * m_pb)
    mkt_car = float(np.sum(resid_pb_m))
    mkt_z = float(mkt_car / (sigma_m * math.sqrt(pb)))

    # 2-factor PIT Sector Proxy (select SPDR sector ETF strictly inside pre-shock window!)
    sec_car = float("nan")
    sec_z = float("nan")
    best_etf = "NONE"

    if sector_closes_by_etf:
        # Need date alignment for both est window and pullback window (using tail_bars only!)
        all_dates_bar_idx = {b.date: idx for idx, b in enumerate(tail_bars)}
        est_dates = dates[est_start:est_end]
        pb_dates = dates[pb_start:end_idx]

        best_corr = 0.15  # require non-trivial residual sector co-movement
        best_s_est: Optional[np.ndarray] = None
        best_s_pb: Optional[np.ndarray] = None

        for etf, close_map in sector_closes_by_etf.items():
            s_est_list: List[float] = []
            s_pb_list: List[float] = []
            valid = True
            for d_cur in est_dates:
                bi = all_dates_bar_idx.get(d_cur)
                if bi is None or bi == 0:
                    valid = False
                    break
                d_prev = tail_bars[bi - 1].date
                p0 = close_map.get(d_prev)
                p1 = close_map.get(d_cur)
                if p0 is None or p1 is None or p0 <= 0.0:
                    valid = False
                    break
                s_est_list.append((p1 - p0) / p0)
            if not valid or len(s_est_list) != len(est_dates):
                continue
            for d_cur in pb_dates:
                bi = all_dates_bar_idx.get(d_cur)
                if bi is None or bi == 0:
                    valid = False
                    break
                d_prev = tail_bars[bi - 1].date
                p0 = close_map.get(d_prev)
                p1 = close_map.get(d_cur)
                if p0 is None or p1 is None or p0 <= 0.0:
                    valid = False
                    break
                s_pb_list.append((p1 - p0) / p0)
            if not valid or len(s_pb_list) != len(pb_dates):
                continue

            s_est_arr = np.asarray(s_est_list, dtype=float)
            s_pb_arr = np.asarray(s_pb_list, dtype=float)
            # Orthogonalize sector ETF against SPY on pre-shock window
            b_sm = float(np.cov(s_est_arr, m_est, ddof=0)[0, 1] / m_var)
            a_sm = float(np.mean(s_est_arr) - b_sm * np.mean(m_est))
            s_orth_est = s_est_arr - (a_sm + b_sm * m_est)
            s_orth_pb = s_pb_arr - (a_sm + b_sm * m_pb)
            denom_c = float(np.std(s_orth_est) * np.std(resid_est_m))
            if denom_c <= 1e-12:
                continue
            corr = float(np.cov(resid_est_m, s_orth_est, ddof=0)[0, 1] / denom_c)
            if corr > best_corr:
                best_corr = corr
                best_etf = etf
                best_s_est = s_orth_est
                best_s_pb = s_orth_pb

        if best_s_est is not None and best_s_pb is not None:
            s_var = float(np.var(best_s_est))
            if s_var > 1e-12:
                beta_s = float(np.cov(resid_est_m, best_s_est, ddof=0)[0, 1] / s_var)
                alpha_s = float(np.mean(resid_est_m) - beta_s * np.mean(best_s_est))
                u_est = resid_est_m - (alpha_s + beta_s * best_s_est)
                sigma_u = float(np.std(u_est, ddof=2))
                if sigma_u > 1e-12:
                    u_pb = resid_pb_m - (alpha_s + beta_s * best_s_pb)
                    sec_car = float(np.sum(u_pb))
                    sec_z = float(sec_car / (sigma_u * math.sqrt(pb)))

    best_z = sec_z if math.isfinite(sec_z) else mkt_z
    return (mkt_car, mkt_z, beta_m, sec_car, sec_z, best_etf, best_z, False)


def compute_all_factors(
    symbol: str,
    bars: Sequence[Bar],
    l_ref: float,
    b_ref: float,
    atr_ref: float,
    prior_mature_events: Sequence[TouchEvent],
    peer_base_rate: float,
    spy_close_by_date: Dict[str, float],
    sector_closes_by_etf: Optional[Dict[str, Dict[str, float]]],
    spy_vol_ratio_by_date: Optional[Dict[str, float]],
    cfg: StrategyConfig,
    require_f6: bool = True,
) -> FactorSnapshot:
    """Compute full F1–F6 causal snapshot as of bars[-1] close."""
    cur_bar = bars[-1]
    snap = FactorSnapshot(date=cur_bar.date, symbol=symbol, f4_peer_base_rate=peer_base_rate)

    # F1
    f1 = compute_f1_box_drift(bars, cfg)
    (
        snap.f1_lower_drift,
        snap.f1_upper_drift,
        snap.f1_mid_drift,
        snap.f1_width_change,
        snap.f1_regime,
        snap.f1_missing,
    ) = f1

    # F2
    f2 = compute_f2_bounce_decay(prior_mature_events, cur_bar.bar_index, spy_vol_ratio_by_date)
    (
        snap.f2_amp_slope,
        snap.f2_atr_amp_slope,
        snap.f2_mkt_adj_slope,
        snap.f2_ttm_slope,
        snap.f2_mature_count,
        snap.f2_low_sample,
        snap.f2_missing,
    ) = f2

    # F3
    f3 = compute_f3_signed_ker(bars, cfg)
    (
        snap.f3_sker_short,
        snap.f3_sker_long,
        snap.f3_zero_denom_short,
        snap.f3_zero_denom_long,
        snap.f3_missing,
    ) = f3

    # F4
    f4 = compute_f4_support_efficacy(prior_mature_events, cur_bar.bar_index, peer_base_rate, cfg)
    (
        snap.f4_raw_rate,
        snap.f4_eb_rate,
        snap.f4_decayed_eb_rate,
        snap.f4_n_hist,
        snap.f4_n_wins,
        snap.f4_days_since_last,
        snap.f4_missing,
    ) = f4

    # F5
    f5 = compute_f5_false_break_recovery(cur_bar, l_ref, b_ref, atr_ref)
    (
        snap.f5_regime,
        snap.f5_pen_atr,
        snap.f5_pen_box,
        snap.f5_reclaim_atr,
        snap.f5_recovery_strength,
        snap.f5_recovery_bars,
        snap.f5_missing,
    ) = f5

    # F6 (always computed when require_f6=True or when F3 short < -0.40 can fire F6 warning)
    if require_f6 or ((not snap.f3_missing) and snap.f3_sker_short < -0.40):
        f6 = compute_f6_residual(bars, spy_close_by_date, sector_closes_by_etf, cfg)
        (
            snap.f6_mkt_car,
            snap.f6_mkt_z,
            snap.f6_mkt_beta,
            snap.f6_sec_car,
            snap.f6_sec_z,
            snap.f6_sec_etf,
            snap.f6_best_z,
            snap.f6_missing,
        ) = f6

    return snap
