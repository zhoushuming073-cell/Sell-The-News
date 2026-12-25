"""Unit tests for corporate-action splits, gaps, same-bar conflicts, duplicate orders, exits, and 5 replay cases."""

from __future__ import annotations

import os
import sys

import pytest

QC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "quantconnect"))
TEST_DIR = os.path.dirname(os.path.abspath(__file__))
for p in (QC_DIR, TEST_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)

from box_models import Bar, BoxState  # noqa: E402
from config import StrategyConfig  # noqa: E402
from strategy_core import OpenPositionState, PortfolioSnapshot, StrategyEngine  # noqa: E402
from synthetic_cases import (  # noqa: E402
    build_benchmark_series,
    generate_trading_dates,
    get_all_five_replay_cases,
    make_case_1_stable_sideways,
    make_case_3_sharp_crash_new_lows,
)


def test_split_2_for_1_rescales_frozen_box_and_position_without_false_breakdown():
    """A 2-for-1 split (split_factor=0.5) must rescale L_ref/U_ref/M_ref and holdings cleanly without triggering fake stop."""
    cfg = StrategyConfig(experiment_mode="C_WARN")
    engine = StrategyEngine(cfg)
    bars = make_case_1_stable_sideways(95)
    dates, bench = build_benchmark_series(95)

    for i in range(75):
        day_bars = {"SPY": bench["SPY"][i], "SPLT": bars[i]}
        snap = PortfolioSnapshot(bars[i].date, 100_000.0, 100_000.0, 0.0, {}, set())
        engine.process_day(bars[i].date, day_bars, snap, allow_trading=True)

    tr = engine.trackers["SPLT"]
    assert tr.active_box is not None
    l_before = tr.active_box.l_ref
    u_before = tr.active_box.u_ref
    # Simulate open position prior to split
    engine.positions["SPLT"] = OpenPositionState(
        symbol="SPLT", touch_event_id="T1", box_id=tr.active_box.box_id,
        entry_signal_date=bars[73].date, entry_fill_date=bars[74].date,
        entry_fill_price=92.0, shares=100,
        l_ref=tr.active_box.l_ref, m_ref=tr.active_box.m_ref, b_ref=tr.active_box.b_ref,
        l_break=tr.active_box.l_break, atr_ref=tr.active_box.atr_ref, sector_proxy="NONE",
    )

    # Apply 2-for-1 split before bar 75 arrives
    engine.handle_split("SPLT", split_factor=0.5)
    assert tr.active_box.l_ref == pytest.approx(l_before * 0.5)
    assert tr.active_box.u_ref == pytest.approx(u_before * 0.5)
    assert engine.positions["SPLT"].shares == 200
    assert engine.positions["SPLT"].entry_fill_price == pytest.approx(46.0)

    # Feed post-split bar at half price -> must NOT falsely trigger invalidation!
    b75 = bars[75]
    split_bar = Bar(b75.date, b75.open * 0.5, b75.high * 0.5, b75.low * 0.5, b75.close * 0.5, b75.volume * 2.0, 75)
    snap2 = PortfolioSnapshot(b75.date, 100_000.0, 90_000.0, 9_200.0, {"SPLT": 200}, set())
    orders = engine.process_day(b75.date, {"SPY": bench["SPY"][75], "SPLT": split_bar}, snap2, allow_trading=True)
    assert tr.active_box is not None
    assert all("INVALIDATION" not in o.reason for o in orders)


def test_same_bar_conflict_conservative_vs_optimistic_and_overnight_gap():
    """Verify conservative same-bar tie-breaking picks stop first, optimistic picks target, and gap absorbs open."""
    pos_template = dict(
        symbol="CONF", touch_event_id="T1", box_id="B1",
        entry_signal_date="2022-05-01", entry_fill_date="2022-05-02",
        entry_fill_price=92.0, shares=50,
        l_ref=90.0, m_ref=100.0, b_ref=20.0, l_break=86.0, atr_ref=2.0, sector_proxy="NONE",
    )
    # Wild bar hitting BOTH target (high=102 >= 100, close=95 > 90) and panic stop (low=84 <= 86 - 1)
    wild_bar = Bar("2022-05-03", open=93.0, high=102.0, low=84.0, close=95.0, volume=3e6, bar_index=10)

    eng_cons = StrategyEngine(StrategyConfig(same_bar_tiebreak="conservative"))
    eng_cons.positions["CONF"] = OpenPositionState(**pos_template)
    exit_c = eng_cons.evaluate_exit_for_position("CONF", wild_bar)
    assert exit_c is not None and "INVALIDATION" in exit_c.reason

    eng_opt = StrategyEngine(StrategyConfig(same_bar_tiebreak="optimistic"))
    eng_opt.positions["CONF"] = OpenPositionState(**pos_template)
    exit_o = eng_opt.evaluate_exit_for_position("CONF", wild_bar)
    assert exit_o is not None and "TARGET" in exit_o.reason

    # Exit priority: Delisting warning overrides everything else
    eng_delist = StrategyEngine(StrategyConfig())
    eng_delist.positions["CONF"] = OpenPositionState(**pos_template)
    exit_d = eng_delist.evaluate_exit_for_position("CONF", wild_bar, delisting_warning=True)
    assert exit_d is not None and exit_d.reason == "EXIT_DELISTING"

    # Overnight gap down: breakdown triggers MOO sell; realized fill occurs at next bar's gapped Open (NOT stop price!)
    cfg = StrategyConfig()
    bars = make_case_3_sharp_crash_new_lows(110)
    tr = eng_cons.get_or_create_tracker("GAP")
    for b in bars:
        tr.on_bar(b)
    broken_touches = [e for e in tr.touch_events if e.matured and e.y_fail == 1]
    assert len(broken_touches) >= 1
    # Verify worst realized net return absorbs gap loss worse than naive stop threshold
    assert any(e.realized_net_ret is not None and e.realized_net_ret < -0.05 for e in broken_touches)


def test_breakdown_veto_no_averaging_down_and_duplicate_order_prevention():
    """Confirm hard veto blocks buying broken boxes, blocks adding to losing position, and blocks duplicate orders."""
    cfg = StrategyConfig(experiment_mode="C_WARN")
    engine = StrategyEngine(cfg)
    bars = make_case_3_sharp_crash_new_lows(110)
    dates, bench = build_benchmark_series(110)

    buy_orders_after_crash = []
    for i in range(len(bars)):
        day_bars = {"SPY": bench["SPY"][i], "CRASH": bars[i]}
        snap = PortfolioSnapshot(bars[i].date, 100_000.0, 100_000.0, 0.0, {}, set())
        orders = engine.process_day(bars[i].date, day_bars, snap, allow_trading=True)
        if i >= 73:
            buy_orders_after_crash.extend([o for o in orders if o.side == "BUY"])

    assert len(buy_orders_after_crash) == 0, "Hard risk veto MUST forbid buying once box breaks down!"

    # Duplicate order / existing holding guard
    engine2 = StrategyEngine(StrategyConfig(experiment_mode="A"))
    bars_ok = make_case_1_stable_sideways(95)
    for i in range(95):
        day_bars = {"SPY": bench["SPY"][i], "DUP": bars_ok[i]}
        # Mark DUP as already pending or already held on every bar -> MUST emit zero buys!
        snap = PortfolioSnapshot(bars_ok[i].date, 100_000.0, 100_000.0, 10_000.0, {"DUP": 100}, {"DUP"})
        orders = engine2.process_day(bars_ok[i].date, day_bars, snap, allow_trading=True)
        assert all(o.side != "BUY" for o in orders)


def test_all_five_replayable_cases_behave_as_specified():
    """Verify all 5 deterministic replay cases exercise distinct structural regimes cleanly."""
    cases = get_all_five_replay_cases()
    assert len(cases) == 5
    _, bench = build_benchmark_series(180)
    results = {}

    for name, bars in cases.items():
        eng = StrategyEngine(StrategyConfig(experiment_mode="C_WARN"))
        buys = 0
        warnings = 0
        invalidations = 0
        for i, b in enumerate(bars):
            day_bars = {"SPY": bench["SPY"][i], name: b}
            for etf in bench:
                if etf != "SPY":
                    day_bars[etf] = bench[etf][i]
            snap = PortfolioSnapshot(b.date, 100_000.0, 100_000.0, 0.0, {}, set())
            orders = eng.process_day(b.date, day_bars, snap, allow_trading=True)
            buys += sum(1 for o in orders if o.side == "BUY")
        tr = eng.trackers[name]
        warnings = sum(1 for w in eng.daily_warning_log if w["early_warning_active"])
        invalidations = sum(1 for bx in tr.box_history if bx.state == BoxState.INVALIDATED)
        results[name] = {
            "boxes": len(tr.box_history),
            "touches": len(tr.touch_events),
            "buys": buys,
            "warnings": warnings,
            "invalidations": invalidations,
            "f5_recovered": any(r.factors.f5_regime == "PIERCE_RECOVERED_SAME_DAY" for r in eng.event_records),
            "f2_decay_seen": any(
                (not r.factors.f2_missing) and r.factors.f2_amp_slope < -0.05 for r in eng.event_records
            ),
        }

    # Case 1: Stable sideways forms box, emits healthy buys, zero breakdowns
    assert results["case1_stable_sideways"]["boxes"] >= 1
    assert results["case1_stable_sideways"]["buys"] >= 1
    assert results["case1_stable_sideways"]["invalidations"] == 0

    # Case 2: Slow downtrend triggers early warning BEFORE invalidation
    assert results["case2_slow_downtrend_drift"]["warnings"] >= 1
    assert results["case2_slow_downtrend_drift"]["invalidations"] >= 1

    # Case 3: Sharp crash invalidates box
    assert results["case3_sharp_crash_new_lows"]["invalidations"] >= 1

    # Case 4: False breakdown records PIERCE_RECOVERED_SAME_DAY
    assert results["case4_false_breakdown_recovery"]["f5_recovered"] is True

    # Case 5: Weakening bounces triggers F2 negative decay slope and subsequent invalidation
    assert results["case5_weakening_bounces"]["f2_decay_seen"] is True
    assert results["case5_weakening_bounces"]["invalidations"] >= 1
