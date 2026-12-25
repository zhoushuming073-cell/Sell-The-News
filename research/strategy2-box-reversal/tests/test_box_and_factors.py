"""Unit tests for causal box detection, boundary freezing, deduplication, and F1–F6 factors."""

from __future__ import annotations

import copy
import math
import os
import sys

import numpy as np
import pytest

QC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "quantconnect"))
TEST_DIR = os.path.dirname(os.path.abspath(__file__))
for p in (QC_DIR, TEST_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)

from box_engine import (  # noqa: E402
    Bar,
    BoxState,
    PivotQuantileBoxDetector,
    QuantileChannelBoxDetector,
    SymbolBoxTracker,
    find_confirmed_pivots,
)
from config import StrategyConfig  # noqa: E402
from factors import (  # noqa: E402
    compute_f1_box_drift,
    compute_f2_bounce_decay,
    compute_f3_signed_ker,
    compute_f4_support_efficacy,
    compute_f5_false_break_recovery,
    compute_f6_residual,
    compute_signed_ker,
)
from synthetic_cases import (  # noqa: E402
    build_benchmark_series,
    generate_trading_dates,
    make_case_1_stable_sideways,
    make_case_2_slow_downtrend_drift,
    make_case_4_false_breakdown_recovery,
    make_case_5_weakening_bounces,
)


def test_rolling_window_truncation_and_causal_pivot_lag():
    """Confirm pivots strictly require k=2 right bars and detector ignores bars older than W."""
    cfg = StrategyConfig(box_window=60, pivot_lag=2)
    bars = make_case_1_stable_sideways(120)
    # Perturb bar at index 10 (outside last 60 bars of 120) massively -> must NOT affect candidate box at bar 120
    bars_mut = copy.deepcopy(bars)
    b10 = bars_mut[10]
    bars_mut[10] = Bar(b10.date, 500.0, 520.0, 490.0, 510.0, b10.volume, b10.bar_index)

    det = PivotQuantileBoxDetector()
    box1, r1 = det.detect_candidate("SYM", bars, cfg, "B1")
    box2, r2 = det.detect_candidate("SYM", bars_mut, cfg, "B1")
    assert r1 == "OK" and r2 == "OK" and box1 is not None and box2 is not None
    assert box1.l_ref == pytest.approx(box2.l_ref)
    assert box1.u_ref == pytest.approx(box2.u_ref)

    # Confirm pivot at index len-2 cannot be returned when lag=2 (needs 2 right bars!)
    piv_l, piv_h = find_confirmed_pivots(bars[:30], lag=2)
    assert all(idx <= 27 for idx, _ in piv_l)
    assert all(idx <= 27 for idx, _ in piv_h)


def test_future_perturbation_invariance():
    """Perturbing all bars AFTER date t0 must leave ALL past box bounds, touches, and factors bit-for-bit identical."""
    cfg = StrategyConfig(experiment_mode="C_WARN")
    bars_orig = make_case_1_stable_sideways(130)
    t0 = 90
    bars_future_crashed = list(bars_orig[: t0 + 1])
    for i in range(t0 + 1, len(bars_orig)):
        b = bars_orig[i]
        bars_future_crashed.append(Bar(b.date, b.open * 0.25, b.high * 0.30, b.low * 0.20, b.close * 0.22, b.volume * 5, i))

    tr1 = SymbolBoxTracker("TEST", cfg)
    tr2 = SymbolBoxTracker("TEST", cfg)
    snapshots_1 = []
    snapshots_2 = []
    for i in range(t0 + 1):
        ev1, _, sh1, brk1 = tr1.on_bar(bars_orig[i])
        ev2, _, sh2, brk2 = tr2.on_bar(bars_future_crashed[i])
        snapshots_1.append((
            tr1.active_box.l_ref if tr1.active_box else None,
            ev1.touch_event_id if ev1 else None,
            sh1.l_roll if sh1 else None,
            brk1,
        ))
        snapshots_2.append((
            tr2.active_box.l_ref if tr2.active_box else None,
            ev2.touch_event_id if ev2 else None,
            sh2.l_roll if sh2 else None,
            brk2,
        ))
    assert snapshots_1 == snapshots_2


def test_consecutive_touch_deduplication():
    """Consecutive days hugging support band must collapse into ONE touch event until re-arm recovery."""
    cfg = StrategyConfig()
    bars = make_case_1_stable_sideways(80)
    # Append 6 consecutive days hugging support ~90.5 (never recovering above L + 0.35*B ~ 97)
    last_date_idx = len(bars)
    extra_dates = generate_trading_dates(last_date_idx + 12)[last_date_idx:]
    for k in range(6):
        bars.append(Bar(extra_dates[k], 91.0, 92.0, 90.0, 90.8, 2_000_000.0, last_date_idx + k))
    # Then recover clearly above midpoint (102) for 4 days, then touch support again
    for k in range(6, 10):
        bars.append(Bar(extra_dates[k], 101.0, 103.5, 100.5, 102.5, 2_000_000.0, last_date_idx + k))
    bars.append(Bar(extra_dates[10], 93.0, 93.5, 90.1, 90.9, 2_000_000.0, last_date_idx + 10))

    tr = SymbolBoxTracker("DEDUP", cfg)
    hug_touches = []
    rearm_touch = None
    for i, b in enumerate(bars):
        ev, _, _, _ = tr.on_bar(b)
        if last_date_idx <= i < last_date_idx + 6 and ev is not None:
            hug_touches.append(ev)
        if i == last_date_idx + 10:
            rearm_touch = ev

    assert len(hug_touches) <= 1, f"Expected at most 1 touch across 6 bottom-hugging days, got {len(hug_touches)}"
    assert rearm_touch is not None, "Expected a fresh touch event AFTER clean recovery above re-arm line"


def test_boundary_freezing_vs_shadow_drift():
    """Frozen L_ref must stay immutable while shadow_l_roll tracks downward drift and detects breakdown."""
    cfg = StrategyConfig()
    bars = make_case_2_slow_downtrend_drift(140)
    tr = SymbolBoxTracker("DRIFT", cfg)
    frozen_l_first = None
    saw_shadow_below_frozen = False
    invalidated_box = None

    for b in bars:
        _, _, shadow, brk = tr.on_bar(b)
        if tr.active_box is not None and frozen_l_first is None:
            frozen_l_first = tr.active_box.l_ref
        if tr.active_box is not None and shadow is not None:
            # Frozen L must NEVER change while the same box is active
            if tr.active_box.box_id.endswith("B0001"):
                assert tr.active_box.l_ref == pytest.approx(frozen_l_first)
                if shadow.l_roll < tr.active_box.l_ref:
                    saw_shadow_below_frozen = True
        if brk and invalidated_box is None:
            invalidated_box = tr.box_history[-1]

    assert frozen_l_first is not None
    assert saw_shadow_below_frozen
    assert invalidated_box is not None
    assert invalidated_box.state == BoxState.INVALIDATED
    assert invalidated_box.l_ref == pytest.approx(frozen_l_first)
    assert invalidated_box.censored is False


def test_method2_quantile_channel_box_works():
    """Robustness Method 2 (QuantileChannelBoxDetector) identifies stable range cleanly."""
    cfg = StrategyConfig(box_method="quantile_channel")
    bars = make_case_1_stable_sideways(80)
    det = QuantileChannelBoxDetector()
    box, reason = det.detect_candidate("M2", bars, cfg, "M2_B0001")
    assert reason == "OK" and box is not None
    assert 88.0 <= box.l_ref <= 93.0
    assert 107.0 <= box.u_ref <= 112.0


def test_f1_box_drift_direction_and_inward_coil():
    cfg = StrategyConfig()
    # Downward drift -> negative lower_drift & mid_drift
    bars_down = make_case_2_slow_downtrend_drift(115)
    ld, ud, md, wc, reg, miss = compute_f1_box_drift(bars_down, cfg)
    assert not miss
    assert ld < -0.15 and md < -0.15

    # Inward compression with unchanged midpoint -> mid_drift ~ 0, width_change < -0.20
    dates = generate_trading_dates(70)
    coil_bars = []
    for i, d in enumerate(dates):
        amp = 10.0 if i < 35 else 4.0
        c = 100.0 + amp * math.sin(2.0 * math.pi * i / 8.0)
        coil_bars.append(Bar(d, c, c + 0.5, c - 0.5, c, 1_000_000.0, i))
    ld2, ud2, md2, wc2, reg2, miss2 = compute_f1_box_drift(coil_bars, cfg)
    assert not miss2
    assert abs(md2) <= 0.10
    assert wc2 < -0.20
    assert reg2 == "INWARD_COIL"


def test_f2_bounce_decay_slope_and_maturity_guard():
    """F2 detects negative amplitude slope on weakening bounces and strictly excludes immature events."""
    cfg = StrategyConfig()
    bars = make_case_5_weakening_bounces(140)
    tr = SymbolBoxTracker("DECAY", cfg)
    for b in bars[:130]:
        tr.on_bar(b)
    mature = [e for e in tr.touch_events if e.matured]
    assert len(mature) >= 3
    slope, atr_s, mkt_s, ttm_s, m_cnt, low_s, miss = compute_f2_bounce_decay(mature, current_bar_idx=129)
    assert not miss and m_cnt >= 3 and not low_s
    assert slope < -0.05, f"Expected clearly negative amplitude slope on weakening bounces, got {slope}"

    # Strict causal guard: if we evaluate at an early bar_idx before events matured, count must be 0 -> missing
    _, _, _, _, m_early, _, miss_early = compute_f2_bounce_decay(mature, current_bar_idx=50)
    assert miss_early and m_early == 0


def test_f3_signed_ker_zero_denominator_and_multiscale():
    cfg = StrategyConfig()
    # Flat constant price -> zero denominator MUST be flagged NaN + zero_denom=True
    flat = [100.0] * 50
    val, zflag = compute_signed_ker(flat, 10)
    assert math.isnan(val) and zflag is True

    # Straight downtrend -> SKER = -1.0
    down = [100.0 - 0.5 * i for i in range(50)]
    val_d, zflag_d = compute_signed_ker(down, 10)
    assert not zflag_d and val_d == pytest.approx(-1.0)

    # Normal range pullback: short SKER negative, long SKER near zero (reduces false vetoes!)
    bars = make_case_1_stable_sideways(100)
    # Find a bar at a local trough after bar 60
    trough_i = min(range(60, 85), key=lambda i: bars[i].close)
    s_short, s_long, zs, zl, miss = compute_f3_signed_ker(bars[: trough_i + 1], cfg)
    assert not miss and not zs and not zl
    assert s_short < -0.25
    assert abs(s_long) < 0.30


def test_f4_support_efficacy_shrinkage_and_decay():
    cfg = StrategyConfig(f4_prior_weight=6.0, f4_half_life_days=60.0)
    bars = make_case_1_stable_sideways(125)
    tr = SymbolBoxTracker("F4TEST", cfg)
    for b in bars:
        tr.on_bar(b)
    mature = [e for e in tr.touch_events if e.matured]
    assert len(mature) >= 2
    raw, eb, dec, n_h, n_w, d_last, miss = compute_f4_support_efficacy(mature, 124, peer_base_rate=0.40, cfg=cfg)
    assert not miss and n_h == len(mature)
    # Empirical Bayes MUST shrink 100% small-sample win rate toward peer prior 0.40
    if raw == 1.0:
        assert 0.40 < eb < 1.0
    assert math.isfinite(dec) and d_last >= 0.0


def test_f5_false_breakdown_regimes():
    # NO_PIERCE
    b1 = Bar("2022-05-01", 92.0, 93.0, 90.5, 91.5, 1e6, 70)
    reg1, pen1, _, rec1, str1, rb1, m1 = compute_f5_false_break_recovery(b1, l_ref=90.0, b_ref=20.0, atr_ref=2.0)
    assert not m1 and reg1 == "NO_PIERCE" and pen1 == 0.0 and str1 == 0.0 and rb1 == 0.0

    # PIERCE_RECOVERED_SAME_DAY
    b2 = Bar("2022-05-02", 91.0, 92.0, 86.0, 91.2, 1e6, 71)
    reg2, pen2, _, rec2, str2, rb2, m2 = compute_f5_false_break_recovery(b2, l_ref=90.0, b_ref=20.0, atr_ref=2.0)
    assert not m2 and reg2 == "PIERCE_RECOVERED_SAME_DAY"
    assert pen2 == pytest.approx(2.0) and rec2 == pytest.approx(0.6) and str2 == pytest.approx(2.6) and rb2 == 1.0

    # PIERCE_UNRECOVERED
    b3 = Bar("2022-05-03", 90.5, 91.0, 87.0, 88.0, 1e6, 72)
    reg3, pen3, _, rec3, str3, rb3, m3 = compute_f5_false_break_recovery(b3, l_ref=90.0, b_ref=20.0, atr_ref=2.0)
    assert not m3 and reg3 == "PIERCE_UNRECOVERED" and str3 < 0.0 and math.isnan(rb3)


def test_f6_residual_preshock_and_market_only_fallback():
    cfg = StrategyConfig()
    dates, bench = build_benchmark_series(120, seed=7)
    spy_map = {b.date: b.close for b in bench["SPY"]}
    sec_maps = {etf: {b.date: b.close for b in bench[etf]} for etf in bench if etf != "SPY"}

    # Construct a stock tightly tracking XLK + small idiosyncratic noise during pre-shock, then -12% drop in last 5 days
    rng = np.random.default_rng(17)
    xlk_bars = bench["XLK"]
    stock_bars = []
    px = 100.0
    for i, d in enumerate(dates):
        if i == 0:
            r = 0.0
        else:
            r_xlk = (xlk_bars[i].close - xlk_bars[i - 1].close) / xlk_bars[i - 1].close
            noise = float(rng.normal(0.0, 0.003))
            r = 1.1 * r_xlk + noise + (-0.025 if i >= 115 else 0.0)
        prev = px
        px = px * (1.0 + r)
        stock_bars.append(Bar(d, prev, max(prev, px) * 1.005, min(prev, px) * 0.995, px, 2e6, i))

    mkt_car, mkt_z, beta_m, sec_car, sec_z, best_etf, best_z, miss = compute_f6_residual(
        stock_bars, spy_map, sec_maps, cfg
    )
    assert not miss
    assert best_etf == "XLK"
    assert mkt_z < -2.0 and sec_z < -2.0 and best_z == pytest.approx(sec_z)

    # Market-only fallback when sector map is None
    mkt_car2, mkt_z2, _, sec_car2, sec_z2, best_etf2, best_z2, miss2 = compute_f6_residual(
        stock_bars, spy_map, None, cfg
    )
    assert not miss2 and best_etf2 == "NONE" and math.isnan(sec_z2) and best_z2 == pytest.approx(mkt_z2)


def test_f4_rolling_252_day_stationarity():
    """Events older than 252 trading days must expire out of F2/F4 rolling history so counts stay stationary."""
    from strategy_core import PortfolioSnapshot, StrategyEngine

    cfg = StrategyConfig(experiment_mode="A")
    eng = StrategyEngine(cfg)
    # Build 400 oscillating bars (~1.6 trading years)
    bars = make_case_1_stable_sideways(400)
    _, bench = build_benchmark_series(400)
    for i, b in enumerate(bars):
        snap = PortfolioSnapshot(b.date, 100_000.0, 100_000.0, 0.0, {}, set())
        eng.process_day(b.date, {"SPY": bench["SPY"][i], "STAT": b}, snap, allow_trading=True)
    # Verify f4_n_hist stays bounded by 252-day window rather than growing unboundedly
    late_records = [r for r in eng.event_records if r.touch_event.bar_idx >= 320]
    assert len(late_records) >= 1
    total_mature_all_time = sum(1 for e in eng.trackers["STAT"].touch_events if e.matured)
    assert late_records[-1].factors.f4_n_hist < total_mature_all_time

