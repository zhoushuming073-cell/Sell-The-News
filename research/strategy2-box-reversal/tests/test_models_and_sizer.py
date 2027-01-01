"""Unit tests for walk-forward probability calibration, cold-start behavior, and counterfactual position sizing."""

from __future__ import annotations

import os
import sys

import numpy as np
import pytest

QC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "quantconnect"))
if QC_DIR not in sys.path:
    sys.path.insert(0, QC_DIR)

from box_models import BoxState  # noqa: E402
from config import StrategyConfig  # noqa: E402
from factors import FactorSnapshot  # noqa: E402
from position_sizer import SizingInput, compute_fixed_size, compute_position_size  # noqa: E402
from probability_model import (  # noqa: E402
    MatureEventRecord,
    ProbabilityForecast,
    WalkForwardProbabilityEngine,
    extract_feature_vector,
)
from state_machine import WarningAssessment  # noqa: E402


def _make_forecast(
    p_win: float = 0.55,
    p_loss: float = 0.25,
    p_to: float = 0.20,
    p_fail: float = 0.22,
    p_tail: float = 0.06,
    es_tail: float = -0.10,
    se_win: float = 0.04,
    n_eff: float = 80.0,
    cold_start: bool = False,
) -> ProbabilityForecast:
    return ProbabilityForecast(
        model_name="calibrated_logistic",
        p_fail=p_fail,
        se_fail=0.04,
        p_win=p_win,
        p_loss=p_loss,
        p_to=p_to,
        se_win=se_win,
        p_tail=p_tail,
        se_tail=0.03,
        es_tail=es_tail,
        g_to_est=0.005,
        n_mature=100,
        n_eff=n_eff,
        cold_start=cold_start,
    )


def _base_sizing_input(
    fc: ProbabilityForecast,
    equity: float = 100_000.0,
    cash: float = 100_000.0,
    price: float = 50.0,
    target: float = 57.5,
    stop: float = 46.0,
) -> SizingInput:
    return SizingInput(
        symbol="TEST",
        entry_price_est=price,
        target_price=target,
        stop_price=stop,
        portfolio_equity=equity,
        available_cash=cash,
        current_gross_exposure_dollars=0.0,
        open_positions_count=0,
        correlated_positions_count=0,
        market_stress_active=False,
        forecast=fc,
    )


def test_counterfactual_1_higher_p_win_increases_budget():
    """Counterfactual 1: Raising p_win with favorable payoff strictly increases risk budget & shares."""
    cfg = StrategyConfig(experiment_mode="E", max_single_weight=0.50, max_risk_budget_pct=0.05)
    fc_low = _make_forecast(p_win=0.50, p_loss=0.30, p_to=0.20)
    fc_high = _make_forecast(p_win=0.64, p_loss=0.16, p_to=0.20)

    t_low = compute_position_size(_base_sizing_input(fc_low), cfg)
    t_high = compute_position_size(_base_sizing_input(fc_high), cfg)
    assert t_low.final_shares > 0
    assert t_high.risk_budget_pct > t_low.risk_budget_pct
    assert t_high.raw_prob_shares > t_low.raw_prob_shares
    assert t_high.final_shares > t_low.final_shares


def test_counterfactual_2_higher_fail_or_tail_reduces_budget():
    """Counterfactual 2: Raising P_fail, P_tail, or |ES_tail| strictly decreases risk budget (never adds)."""
    cfg = StrategyConfig(experiment_mode="E", max_single_weight=0.50, max_risk_budget_pct=0.05)
    fc_base = _make_forecast(p_win=0.62, p_loss=0.18, p_to=0.20, p_fail=0.18, p_tail=0.04, es_tail=-0.09)
    fc_higher_fail = _make_forecast(p_win=0.62, p_loss=0.18, p_to=0.20, p_fail=0.35, p_tail=0.04, es_tail=-0.09)
    fc_higher_tail = _make_forecast(p_win=0.62, p_loss=0.18, p_to=0.20, p_fail=0.18, p_tail=0.20, es_tail=-0.16)

    t_base = compute_position_size(_base_sizing_input(fc_base), cfg)
    t_fail = compute_position_size(_base_sizing_input(fc_higher_fail), cfg)
    t_tail = compute_position_size(_base_sizing_input(fc_higher_tail), cfg)

    assert t_base.final_shares > 0
    assert t_fail.risk_budget_pct < t_base.risk_budget_pct
    assert t_fail.final_shares <= t_base.final_shares
    assert t_tail.risk_budget_pct < t_base.risk_budget_pct
    assert t_tail.final_shares <= t_base.final_shares


def test_counterfactual_3_higher_uncertainty_or_smaller_sample_reduces_budget():
    """Counterfactual 3: Higher se_win or smaller n_eff strictly decreases risk budget."""
    cfg = StrategyConfig(experiment_mode="E", max_single_weight=0.50, max_risk_budget_pct=0.05)
    fc_conf = _make_forecast(p_win=0.62, p_loss=0.18, p_to=0.20, se_win=0.03, n_eff=120.0)
    fc_unc = _make_forecast(p_win=0.62, p_loss=0.18, p_to=0.20, se_win=0.12, n_eff=120.0)
    fc_small_n = _make_forecast(p_win=0.62, p_loss=0.18, p_to=0.20, se_win=0.03, n_eff=15.0)

    t_conf = compute_position_size(_base_sizing_input(fc_conf), cfg)
    t_unc = compute_position_size(_base_sizing_input(fc_unc), cfg)
    t_small_n = compute_position_size(_base_sizing_input(fc_small_n), cfg)

    assert t_unc.risk_budget_pct < t_conf.risk_budget_pct
    assert t_unc.final_shares < t_conf.final_shares
    assert t_small_n.risk_budget_pct < t_conf.risk_budget_pct
    assert t_small_n.final_shares < t_conf.final_shares


def test_small_300_account_exact_fixed_fee_veto_and_cannot_afford_one_share():
    """On synthetic $300 account ($2 buy + $1.99 sell), exact dollar EV rejects negative-EV small trades."""
    cfg = StrategyConfig(
        experiment_mode="E",
        initial_cash=300.0,
        cost_scenario="small_300_synthetic",
        max_single_weight=0.90,
        max_risk_budget_pct=0.15,
    )
    # 1 share at $40 with +10% target / -8% stop -> modest positive gross edge (~$1.20), crushed by $3.99 fee!
    fc = _make_forecast(p_win=0.55, p_loss=0.25, p_to=0.20, se_win=0.03)
    trace = compute_position_size(
        _base_sizing_input(fc, equity=300.0, cash=300.0, price=40.0, target=44.0, stop=37.0),
        cfg,
    )
    assert trace.final_shares == 0
    assert trace.binding_constraint in ("FEE_EXCEEDS_EV", "INTEGER_FLOOR_BELOW_ONE")

    # Stock priced at $350 cannot buy even 1 share on $300 account
    trace_exp = compute_fixed_size(
        _base_sizing_input(fc, equity=300.0, cash=300.0, price=350.0, target=385.0, stop=320.0),
        cfg,
    )
    assert trace_exp.final_shares == 0


def test_walk_forward_embargo_maturity_and_calibration_sanity():
    """Probability engine enforces causal maturity, cold-start conservatism, and learns real separation."""
    cfg = StrategyConfig(min_mature_samples=30, prob_model="calibrated_logistic")
    engine = WalkForwardProbabilityEngine(cfg, refit_every_n_events=10)

    # Cold start must refuse confident predictions
    dummy_f = FactorSnapshot(date="2022-01-10", symbol="A")
    dummy_w = WarningAssessment(prev_state=BoxState.STABLE, new_state=BoxState.STABLE)
    fc_cold, eb_cold = engine.predict(dummy_f, dummy_w)
    assert fc_cold.cold_start is True and eb_cold.cold_start is True
    t_cold = compute_position_size(_base_sizing_input(fc_cold), cfg)
    assert t_cold.final_shares == 0 and t_cold.binding_constraint == "COLD_START_DEGRADED"

    # Attempting to ingest an immature record (mature_date > current_date) MUST raise ValueError
    bad_rec = MatureEventRecord(
        touch_event_id="BAD",
        symbol="A",
        box_id="B1",
        touch_date="2022-02-01",
        mature_date="2022-02-18",
        box_state=BoxState.STABLE,
        warning_count=0,
        features=extract_feature_vector(dummy_f, 0),
        y_fail=0,
        triple_outcome="HIT_TARGET",
        realized_net_ret=0.06,
        realized_gross_ret=0.062,
        y_tail_exit=0,
    )
    with pytest.raises(ValueError, match="Lookahead violation"):
        engine.add_mature_record(bad_rec, current_date="2022-02-10")

    # Feed 120 synthetic mature records where negative F1 drift + high warnings strongly predict breakdown
    rng = np.random.default_rng(123)
    for k in range(120):
        bad_regime = (k % 2 == 1)
        f = FactorSnapshot(
            date=f"2022-{(k // 20) + 1:02d}-{(k % 20) + 1:02d}",
            symbol=f"S{k % 5}",
            f1_lower_drift=-0.35 if bad_regime else 0.02,
            f1_mid_drift=-0.30 if bad_regime else 0.01,
            f1_width_change=0.0,
            f1_missing=False,
            f3_sker_short=-0.65 if bad_regime else -0.20,
            f3_sker_long=-0.50 if bad_regime else 0.05,
            f3_missing=False,
            f4_eb_rate=0.25 if bad_regime else 0.65,
            f4_n_hist=3,
            f4_missing=False,
            f5_regime="PIERCE_UNRECOVERED" if bad_regime else "NO_PIERCE",
            f5_recovery_strength=-0.6 if bad_regime else 0.0,
            f5_missing=False,
            f6_best_z=-2.2 if bad_regime else 0.1,
            f6_missing=False,
        )
        w_cnt = 3 if bad_regime else 0
        # Noisy labels correlated with regime
        fail = int(rng.random() < (0.80 if bad_regime else 0.12))
        outcome = "HIT_STOP" if fail else ("HIT_TARGET" if rng.random() < 0.78 else "TIMEOUT")
        ret = -0.10 if fail else (0.08 if outcome == "HIT_TARGET" else 0.01)
        rec = MatureEventRecord(
            touch_event_id=f"E{k}",
            symbol=f.symbol,
            box_id=f"B{k}",
            touch_date=f.date,
            mature_date=f.date,
            box_state=BoxState.DECAYING if bad_regime else BoxState.STABLE,
            warning_count=w_cnt,
            features=extract_feature_vector(f, w_cnt),
            y_fail=fail,
            triple_outcome=outcome,
            realized_net_ret=ret,
            realized_gross_ret=ret + 0.002,
            y_tail_exit=int(ret <= -0.08),
        )
        engine.add_mature_record(rec, current_date="2022-12-31")

    engine.refit()
    good_f = FactorSnapshot(
        date="2023-01-05", symbol="S0", f1_lower_drift=0.03, f1_mid_drift=0.02, f1_width_change=0.0, f1_missing=False,
        f3_sker_short=-0.15, f3_sker_long=0.05, f3_missing=False, f4_eb_rate=0.65, f4_n_hist=3, f4_missing=False,
        f5_regime="NO_PIERCE", f5_recovery_strength=0.0, f5_missing=False, f6_best_z=0.1, f6_missing=False,
    )
    bad_f = FactorSnapshot(
        date="2023-01-05", symbol="S1", f1_lower_drift=-0.35, f1_mid_drift=-0.32, f1_width_change=0.0, f1_missing=False,
        f3_sker_short=-0.70, f3_sker_long=-0.55, f3_missing=False, f4_eb_rate=0.25, f4_n_hist=3, f4_missing=False,
        f5_regime="PIERCE_UNRECOVERED", f5_recovery_strength=-0.7, f5_missing=False, f6_best_z=-2.3, f6_missing=False,
    )
    fc_good, _ = engine.predict(good_f, WarningAssessment(BoxState.STABLE, BoxState.STABLE, [], 0, False))
    fc_bad, _ = engine.predict(bad_f, WarningAssessment(BoxState.DECAYING, BoxState.DECAYING, ["F1", "F3", "F5"], 3, True))

    assert not fc_good.cold_start and not fc_bad.cold_start
    assert abs((fc_good.p_win + fc_good.p_loss + fc_good.p_to) - 1.0) < 1e-9
    assert abs((fc_bad.p_win + fc_bad.p_loss + fc_bad.p_to) - 1.0) < 1e-9
    assert fc_bad.p_fail > fc_good.p_fail + 0.30
    assert fc_good.p_win > fc_bad.p_win + 0.25
