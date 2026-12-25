"""Probability-driven Dollar-EV position sizer and fixed-size control with full audit trace.

Design invariants (verified by counterfactual unit tests):
- Holding geometry, caps, and rounding non-binding:
  1. Raising p_win (with favorable g_win > 0) strictly increases risk budget / target shares.
  2. Raising p_fail, p_tail, or |es_tail| strictly decreases risk budget (never adds shares).
  3. Raising prediction uncertainty (se_win) or shrinking n_eff strictly decreases risk budget.
- Evaluates exact dollar buy/sell commissions on candidate integer shares `q` rather than
  approximating fixed fees as percentages, allowing `q = 0` when fees wipe out expected edge.
"""

from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Dict, Optional
import math

try:
    from config import StrategyConfig
    from probability_model import ProbabilityForecast
except ImportError:  # pragma: no cover
    from .config import StrategyConfig
    from .probability_model import ProbabilityForecast


@dataclass(frozen=True)
class SizingInput:
    """All inputs needed to compute a deterministic, auditable share order."""

    symbol: str
    entry_price_est: float
    target_price: float
    stop_price: float
    portfolio_equity: float
    available_cash: float
    current_gross_exposure_dollars: float
    open_positions_count: int
    correlated_positions_count: int
    market_stress_active: bool
    forecast: ProbabilityForecast
    existing_symbol_shares: int = 0
    has_open_order: bool = False


@dataclass
class SizingTrace:
    """Step-by-step audit record from raw probabilities to final integer share count."""

    symbol: str
    mode: str  # PROBABILITY_DYNAMIC | FIXED_BASELINE | FIXED_EXPOSURE_MATCHED
    entry_price_est: float
    g_win: float
    l_loss: float
    g_to: float
    p_win: float
    p_loss: float
    p_to: float
    p_fail: float
    p_tail: float
    es_tail: float
    se_win: float
    n_eff: float
    cold_start: bool
    gross_edge_pct: float
    adj_edge_pct: float
    risk_budget_pct: float
    risk_budget_dollars: float
    raw_prob_shares: float
    after_single_cap_shares: float
    after_gross_corr_cap_shares: float
    after_cash_cap_shares: float
    integer_shares_pre_fee: int
    est_buy_fee: float
    est_sell_fee: float
    net_ev_dollars: float
    adj_net_ev_dollars: float
    final_shares: int
    fixed_ref_shares: int
    changed_by_probability: bool
    binding_constraint: str

    def to_dict(self) -> Dict[str, object]:
        return asdict(self)


def _payoff_geometry(entry_price: float, target_price: float, stop_price: float) -> Tuple_2f:
    """Compute bounded conditional target gain and stop loss magnitudes."""
    if entry_price <= 0.0:
        return 0.0, 0.05
    g_win = max(0.0, min(0.30, (target_price - entry_price) / entry_price))
    # Include a 1.5% realistic overnight gap cushion beyond stop trigger
    raw_loss = max(0.02, (entry_price - stop_price) / entry_price + 0.015)
    l_loss = min(0.30, raw_loss)
    return float(g_win), float(l_loss)


Tuple_2f = tuple[float, float]


def compute_fixed_size(
    inp: SizingInput,
    cfg: StrategyConfig,
    exposure_scale: float = 1.0,
    mode_label: str = "FIXED_BASELINE",
) -> SizingTrace:
    """Fixed fractional position sizer for A, B1–B6, C, D, and E_MATCHED controls."""
    fc = inp.forecast
    g_win, l_loss = _payoff_geometry(inp.entry_price_est, inp.target_price, inp.stop_price)
    slip_rt = 2.0 * cfg.cost_model.slippage_rate
    gross_edge = fc.p_win * g_win - fc.p_loss * l_loss + fc.p_to * fc.g_to_est - slip_rt

    def _zero(reason: str) -> SizingTrace:
        return SizingTrace(
            symbol=inp.symbol,
            mode=mode_label,
            entry_price_est=inp.entry_price_est,
            g_win=g_win,
            l_loss=l_loss,
            g_to=fc.g_to_est,
            p_win=fc.p_win,
            p_loss=fc.p_loss,
            p_to=fc.p_to,
            p_fail=fc.p_fail,
            p_tail=fc.p_tail,
            es_tail=fc.es_tail,
            se_win=fc.se_win,
            n_eff=fc.n_eff,
            cold_start=fc.cold_start,
            gross_edge_pct=gross_edge,
            adj_edge_pct=gross_edge,
            risk_budget_pct=0.0,
            risk_budget_dollars=0.0,
            raw_prob_shares=0.0,
            after_single_cap_shares=0.0,
            after_gross_corr_cap_shares=0.0,
            after_cash_cap_shares=0.0,
            integer_shares_pre_fee=0,
            est_buy_fee=0.0,
            est_sell_fee=0.0,
            net_ev_dollars=0.0,
            adj_net_ev_dollars=0.0,
            final_shares=0,
            fixed_ref_shares=0,
            changed_by_probability=False,
            binding_constraint=reason,
        )

    if inp.existing_symbol_shares > 0 or inp.has_open_order:
        return _zero("ALREADY_HELD_OR_PENDING")
    if inp.entry_price_est <= 0.0 or inp.portfolio_equity <= 0.0:
        return _zero("INVALID_PRICE_OR_EQUITY")

    max_pos = cfg.stress_max_positions if inp.market_stress_active else cfg.max_concurrent_positions
    if inp.open_positions_count >= max_pos:
        return _zero("MAX_POSITIONS_CAP")

    target_weight = min(cfg.max_single_weight, cfg.fixed_position_pct * max(0.05, exposure_scale))
    target_dollars = inp.portfolio_equity * target_weight
    raw_shares = target_dollars / inp.entry_price_est

    max_gross = (
        cfg.stress_gross_exposure if inp.market_stress_active else cfg.max_gross_exposure
    ) * inp.portfolio_equity
    rem_gross = max(0.0, max_gross - inp.current_gross_exposure_dollars)
    after_gross = min(raw_shares, rem_gross / inp.entry_price_est)

    # Cash constraint with MOO overnight gap buffer + buy fee headroom
    gap_mult = 1.0 + cfg.cash_buffer_pct + cfg.cost_model.slippage_rate
    usable_cash = max(0.0, inp.available_cash - cfg.cost_model.calc_buy_fee(1, inp.entry_price_est))
    after_cash = min(after_gross, usable_cash / (inp.entry_price_est * gap_mult))
    qty = int(math.floor(max(0.0, after_cash)))

    # Re-verify exact cash + fee affordability for integer qty
    while qty > 0:
        buy_fee = cfg.cost_model.calc_buy_fee(qty, inp.entry_price_est)
        if qty * inp.entry_price_est * gap_mult + buy_fee <= inp.available_cash + 1e-9:
            break
        qty -= 1

    buy_fee = cfg.cost_model.calc_buy_fee(qty, inp.entry_price_est) if qty > 0 else 0.0
    sell_fee = cfg.cost_model.calc_sell_fee(qty, inp.entry_price_est) if qty > 0 else 0.0
    net_ev = qty * inp.entry_price_est * gross_edge - buy_fee - sell_fee

    if qty <= 0:
        if raw_shares < 1.0:
            reason = "UNEXECUTABLE_INTEGER_SHARE"
        elif after_gross < 1.0:
            reason = "GROSS_EXPOSURE_CAP"
        else:
            reason = "INSUFFICIENT_CASH_OR_FEE"
    elif after_cash < after_gross - 1e-6:
        reason = "CASH_CAP"
    elif after_gross < raw_shares - 1e-6:
        reason = "GROSS_EXPOSURE_CAP"
    else:
        reason = "FIXED_TARGET"

    return SizingTrace(
        symbol=inp.symbol,
        mode=mode_label,
        entry_price_est=inp.entry_price_est,
        g_win=g_win,
        l_loss=l_loss,
        g_to=fc.g_to_est,
        p_win=fc.p_win,
        p_loss=fc.p_loss,
        p_to=fc.p_to,
        p_fail=fc.p_fail,
        p_tail=fc.p_tail,
        es_tail=fc.es_tail,
        se_win=fc.se_win,
        n_eff=fc.n_eff,
        cold_start=fc.cold_start,
        gross_edge_pct=gross_edge,
        adj_edge_pct=gross_edge,
        risk_budget_pct=(qty * inp.entry_price_est * l_loss) / max(inp.portfolio_equity, 1e-9),
        risk_budget_dollars=qty * inp.entry_price_est * l_loss,
        raw_prob_shares=raw_shares,
        after_single_cap_shares=raw_shares,
        after_gross_corr_cap_shares=after_gross,
        after_cash_cap_shares=after_cash,
        integer_shares_pre_fee=qty,
        est_buy_fee=buy_fee,
        est_sell_fee=sell_fee,
        net_ev_dollars=net_ev,
        adj_net_ev_dollars=net_ev,
        final_shares=qty,
        fixed_ref_shares=qty,
        changed_by_probability=False,
        binding_constraint=reason,
    )


def compute_position_size(inp: SizingInput, cfg: StrategyConfig) -> SizingTrace:
    """Calibrated probability-driven Dollar-EV position sizer (Experiment E)."""
    fc = inp.forecast
    fixed_ref = compute_fixed_size(inp, cfg, exposure_scale=1.0, mode_label="FIXED_REF")
    g_win, l_loss = _payoff_geometry(inp.entry_price_est, inp.target_price, inp.stop_price)
    slip_rt = 2.0 * cfg.cost_model.slippage_rate

    # Expected return per $ before fixed commissions
    gross_edge = fc.p_win * g_win - fc.p_loss * l_loss + fc.p_to * fc.g_to_est - slip_rt

    # Explicit monotonic penalties for uncertainty, box failure risk, and tail severity
    tail_loss_mag = abs(min(0.0, fc.es_tail))
    unc_pen = cfg.unc_penalty_lambda * fc.se_win * (g_win + l_loss)
    fail_pen = cfg.fail_penalty_lambda * fc.p_fail * l_loss
    tail_pen = cfg.tail_penalty_lambda * fc.p_tail * tail_loss_mag
    adj_edge = gross_edge - unc_pen - fail_pen - tail_pen

    def _reject(reason: str, risk_pct: float = 0.0, raw_sh: float = 0.0) -> SizingTrace:
        return SizingTrace(
            symbol=inp.symbol,
            mode="PROBABILITY_DYNAMIC",
            entry_price_est=inp.entry_price_est,
            g_win=g_win,
            l_loss=l_loss,
            g_to=fc.g_to_est,
            p_win=fc.p_win,
            p_loss=fc.p_loss,
            p_to=fc.p_to,
            p_fail=fc.p_fail,
            p_tail=fc.p_tail,
            es_tail=fc.es_tail,
            se_win=fc.se_win,
            n_eff=fc.n_eff,
            cold_start=fc.cold_start,
            gross_edge_pct=gross_edge,
            adj_edge_pct=adj_edge,
            risk_budget_pct=risk_pct,
            risk_budget_dollars=risk_pct * inp.portfolio_equity,
            raw_prob_shares=raw_sh,
            after_single_cap_shares=0.0,
            after_gross_corr_cap_shares=0.0,
            after_cash_cap_shares=0.0,
            integer_shares_pre_fee=0,
            est_buy_fee=0.0,
            est_sell_fee=0.0,
            net_ev_dollars=0.0,
            adj_net_ev_dollars=0.0,
            final_shares=0,
            fixed_ref_shares=fixed_ref.final_shares,
            changed_by_probability=(fixed_ref.final_shares > 0),
            binding_constraint=reason,
        )

    if inp.existing_symbol_shares > 0 or inp.has_open_order:
        return _reject("ALREADY_HELD_OR_PENDING")
    if inp.entry_price_est <= 0.0 or inp.portfolio_equity <= 0.0 or g_win <= 0.0:
        return _reject("INVALID_PRICE_OR_GEOMETRY")
    if fc.cold_start:
        return _reject("COLD_START_DEGRADED")
    if fc.p_fail >= cfg.prob_fail_max_entry:
        return _reject("PROB_FAIL_VETO")
    max_pos = cfg.stress_max_positions if inp.market_stress_active else cfg.max_concurrent_positions
    if inp.open_positions_count >= max_pos:
        return _reject("MAX_POSITIONS_CAP")
    if adj_edge <= 0.0:
        return _reject("NON_POSITIVE_ADJ_EDGE")

    # Geometry-only variance proxy guarantees strict monotonicity w.r.t. p_win, p_fail, p_tail, se_win, n_eff
    payoff_scale_var = max(0.5 * (g_win * g_win + l_loss * l_loss), 0.001)
    confidence_scale = (fc.n_eff / (fc.n_eff + cfg.confidence_prior_n)) * math.exp(-1.5 * fc.se_win)
    fail_risk_scale = 1.0 / (1.0 + 1.5 * fc.p_fail)
    tail_risk_scale = 1.0 / (1.0 + 4.0 * fc.p_tail * tail_loss_mag)

    raw_kelly_notional_frac = cfg.kelly_fraction * (adj_edge / payoff_scale_var)
    raw_risk_budget_pct = (
        raw_kelly_notional_frac * l_loss * confidence_scale * fail_risk_scale * tail_risk_scale
    )
    risk_budget_pct = float(min(cfg.max_risk_budget_pct, max(0.0, raw_risk_budget_pct)))
    risk_budget_dollars = risk_budget_pct * inp.portfolio_equity

    risk_per_share = max(inp.entry_price_est * l_loss, 1e-6)
    raw_prob_shares = risk_budget_dollars / risk_per_share

    # 1. Single-stock concentration cap
    single_cap_shares = (inp.portfolio_equity * cfg.max_single_weight) / inp.entry_price_est
    after_single = min(raw_prob_shares, single_cap_shares)

    # 2. Correlation penalty + portfolio gross exposure cap
    corr_mult = max(0.40, 1.0 - cfg.corr_penalty_per_peer * max(0, inp.correlated_positions_count))
    after_corr = after_single * corr_mult
    max_gross = (
        cfg.stress_gross_exposure if inp.market_stress_active else cfg.max_gross_exposure
    ) * inp.portfolio_equity
    rem_gross = max(0.0, max_gross - inp.current_gross_exposure_dollars)
    after_gross_corr = min(after_corr, rem_gross / inp.entry_price_est)

    # 3. Cash + MOO gap buffer cap
    gap_mult = 1.0 + cfg.cash_buffer_pct + cfg.cost_model.slippage_rate
    min_fee_1 = cfg.cost_model.calc_buy_fee(1, inp.entry_price_est)
    usable_cash = max(0.0, inp.available_cash - min_fee_1)
    after_cash = min(after_gross_corr, usable_cash / (inp.entry_price_est * gap_mult))

    # 4. Integer floor + exact cash/fee verification
    qty_pre_fee = int(math.floor(max(0.0, after_cash)))
    while qty_pre_fee > 0:
        bf = cfg.cost_model.calc_buy_fee(qty_pre_fee, inp.entry_price_est)
        if qty_pre_fee * inp.entry_price_est * gap_mult + bf <= inp.available_cash + 1e-9:
            break
        qty_pre_fee -= 1

    if qty_pre_fee <= 0:
        if raw_prob_shares < 1.0:
            reason = "INTEGER_FLOOR_BELOW_ONE"
        elif after_gross_corr < 1.0:
            reason = "GROSS_EXPOSURE_CAP"
        else:
            reason = "CASH_CAP_BELOW_ONE"
        return SizingTrace(
            symbol=inp.symbol,
            mode="PROBABILITY_DYNAMIC",
            entry_price_est=inp.entry_price_est,
            g_win=g_win,
            l_loss=l_loss,
            g_to=fc.g_to_est,
            p_win=fc.p_win,
            p_loss=fc.p_loss,
            p_to=fc.p_to,
            p_fail=fc.p_fail,
            p_tail=fc.p_tail,
            es_tail=fc.es_tail,
            se_win=fc.se_win,
            n_eff=fc.n_eff,
            cold_start=fc.cold_start,
            gross_edge_pct=gross_edge,
            adj_edge_pct=adj_edge,
            risk_budget_pct=risk_budget_pct,
            risk_budget_dollars=risk_budget_dollars,
            raw_prob_shares=raw_prob_shares,
            after_single_cap_shares=after_single,
            after_gross_corr_cap_shares=after_gross_corr,
            after_cash_cap_shares=after_cash,
            integer_shares_pre_fee=0,
            est_buy_fee=0.0,
            est_sell_fee=0.0,
            net_ev_dollars=0.0,
            adj_net_ev_dollars=0.0,
            final_shares=0,
            fixed_ref_shares=fixed_ref.final_shares,
            changed_by_probability=(fixed_ref.final_shares > 0),
            binding_constraint=reason,
        )

    # 5. Exact dollar net-EV check including fixed buy/sell fees at candidate share count `q`
    buy_fee = cfg.cost_model.calc_buy_fee(qty_pre_fee, inp.entry_price_est)
    sell_fee = cfg.cost_model.calc_sell_fee(qty_pre_fee, inp.entry_price_est)
    net_ev_dollars = qty_pre_fee * inp.entry_price_est * gross_edge - buy_fee - sell_fee
    adj_net_ev_dollars = qty_pre_fee * inp.entry_price_est * adj_edge - buy_fee - sell_fee

    if adj_net_ev_dollars <= 0.0 or net_ev_dollars <= 0.0:
        return SizingTrace(
            symbol=inp.symbol,
            mode="PROBABILITY_DYNAMIC",
            entry_price_est=inp.entry_price_est,
            g_win=g_win,
            l_loss=l_loss,
            g_to=fc.g_to_est,
            p_win=fc.p_win,
            p_loss=fc.p_loss,
            p_to=fc.p_to,
            p_fail=fc.p_fail,
            p_tail=fc.p_tail,
            es_tail=fc.es_tail,
            se_win=fc.se_win,
            n_eff=fc.n_eff,
            cold_start=fc.cold_start,
            gross_edge_pct=gross_edge,
            adj_edge_pct=adj_edge,
            risk_budget_pct=risk_budget_pct,
            risk_budget_dollars=risk_budget_dollars,
            raw_prob_shares=raw_prob_shares,
            after_single_cap_shares=after_single,
            after_gross_corr_cap_shares=after_gross_corr,
            after_cash_cap_shares=after_cash,
            integer_shares_pre_fee=qty_pre_fee,
            est_buy_fee=buy_fee,
            est_sell_fee=sell_fee,
            net_ev_dollars=net_ev_dollars,
            adj_net_ev_dollars=adj_net_ev_dollars,
            final_shares=0,
            fixed_ref_shares=fixed_ref.final_shares,
            changed_by_probability=False,
            binding_constraint="FEE_EXCEEDS_EV",
        )

    # Identify binding constraint clearly for reporting
    if after_cash < after_gross_corr - 1e-6:
        binding = "CASH_CAP"
    elif after_gross_corr < after_corr - 1e-6:
        binding = "GROSS_EXPOSURE_CAP"
    elif after_single < raw_prob_shares - 1e-6:
        binding = "SINGLE_STOCK_CAP"
    elif abs(raw_prob_shares - qty_pre_fee) >= 0.5 and qty_pre_fee == fixed_ref.final_shares:
        binding = "INTEGER_ROUNDING"
    else:
        binding = "PROBABILITY_BUDGET"

    changed = qty_pre_fee != fixed_ref.final_shares
    return SizingTrace(
        symbol=inp.symbol,
        mode="PROBABILITY_DYNAMIC",
        entry_price_est=inp.entry_price_est,
        g_win=g_win,
        l_loss=l_loss,
        g_to=fc.g_to_est,
        p_win=fc.p_win,
        p_loss=fc.p_loss,
        p_to=fc.p_to,
        p_fail=fc.p_fail,
        p_tail=fc.p_tail,
        es_tail=fc.es_tail,
        se_win=fc.se_win,
        n_eff=fc.n_eff,
        cold_start=fc.cold_start,
        gross_edge_pct=gross_edge,
        adj_edge_pct=adj_edge,
        risk_budget_pct=risk_budget_pct,
        risk_budget_dollars=risk_budget_dollars,
        raw_prob_shares=raw_prob_shares,
        after_single_cap_shares=after_single,
        after_gross_corr_cap_shares=after_gross_corr,
        after_cash_cap_shares=after_cash,
        integer_shares_pre_fee=qty_pre_fee,
        est_buy_fee=buy_fee,
        est_sell_fee=sell_fee,
        net_ev_dollars=net_ev_dollars,
        adj_net_ev_dollars=adj_net_ev_dollars,
        final_shares=qty_pre_fee,
        fixed_ref_shares=fixed_ref.final_shares,
        changed_by_probability=changed,
        binding_constraint=binding,
    )
