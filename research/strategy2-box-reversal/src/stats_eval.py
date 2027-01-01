"""Statistical evaluation suite: 3-layer metrics, block bootstrap CIs, FDR, calibration, survival, and lead time."""

from __future__ import annotations

from typing import Dict, List, Optional, Sequence, Tuple
import math

import numpy as np
import pandas as pd
from sklearn.metrics import average_precision_score, brier_score_loss, log_loss, roc_auc_score

from portfolio_sim import BacktestResult, ClosedTrade, DailyPortfolioPoint


def block_bootstrap_diff_ci(
    dates: Sequence[str],
    vals_a: Sequence[float],
    vals_b: Sequence[float],
    block_size: int = 20,
    n_boot: int = 1000,
    seed: int = 42,
) -> Dict[str, float]:
    """20-trading-day moving-block bootstrap 95% CI & two-sided p-value for mean(vals_b - vals_a)."""
    df = pd.DataFrame({"date": dates, "a": vals_a, "b": vals_b}).dropna()
    if len(df) < 10:
        return {"diff_mean": float("nan"), "ci_low": float("nan"), "ci_high": float("nan"), "p_value": 1.0}
    diff = (df["b"] - df["a"]).to_numpy(dtype=float)
    obs = float(np.mean(diff))
    n = len(diff)
    bs = min(block_size, max(2, n // 4))
    n_blocks = int(math.ceil(n / bs))
    rng = np.random.default_rng(seed)
    boot_means = np.empty(n_boot, dtype=float)
    max_start = max(1, n - bs + 1)
    for i in range(n_boot):
        starts = rng.integers(0, max_start, size=n_blocks)
        idx = np.concatenate([np.arange(s, min(s + bs, n)) for s in starts])[:n]
        boot_means[i] = float(np.mean(diff[idx]))
    ci_low, ci_high = np.quantile(boot_means, [0.025, 0.975])
    # Two-sided bootstrap p-value around 0
    centered = boot_means - np.mean(boot_means)
    p_val = float(np.mean(np.abs(centered) >= abs(obs)))
    return {
        "diff_mean": obs,
        "ci_low": float(ci_low),
        "ci_high": float(ci_high),
        "p_value": max(p_val, 1.0 / n_boot),
    }


def benjamini_hochberg_fdr(p_values: Sequence[float]) -> List[float]:
    """Benjamini-Hochberg FDR q-values for multiple hypothesis testing."""
    m = len(p_values)
    if m == 0:
        return []
    order = np.argsort(p_values)
    ranked = np.asarray(p_values, dtype=float)[order]
    q = np.empty(m, dtype=float)
    prev = 1.0
    for i in range(m - 1, -1, -1):
        val = ranked[i] * m / float(i + 1)
        prev = min(prev, val)
        q[i] = min(1.0, prev)
    out = np.empty(m, dtype=float)
    out[order] = q
    return [float(x) for x in out]


def compute_effective_event_count(dates: Sequence[str], box_ids: Sequence[str], rho_day: float = 0.25, rho_box: float = 0.35) -> float:
    """Cluster-adjusted effective sample size N_eff accounting for same-day and same-box overlap."""
    n = len(dates)
    if n == 0:
        return 0.0
    day_counts: Dict[str, int] = {}
    box_counts: Dict[str, int] = {}
    for d, b in zip(dates, box_ids):
        day_counts[d] = day_counts.get(d, 0) + 1
        box_counts[b] = box_counts.get(b, 0) + 1
    deff_day = (1.0 - rho_day) + rho_day * (sum(c * c for c in day_counts.values()) / float(n))
    deff_box = (1.0 - rho_box) + rho_box * (sum(c * c for c in box_counts.values()) / float(n))
    return float(n / max(deff_day, deff_box, 1.0))


def summarize_portfolio(res: BacktestResult, split_start: Optional[str] = None, split_end: Optional[str] = None) -> Dict[str, object]:
    """Compute Layer-3 portfolio performance, risk, exposure, cost, and sizing-activation metrics."""
    curve = res.daily_curve
    trades = res.trades
    if split_start is not None:
        curve = [p for p in curve if p.date >= split_start]
        trades = [t for t in trades if t.entry_fill_date >= split_start]
    if split_end is not None:
        curve = [p for p in curve if p.date <= split_end]
        trades = [t for t in trades if t.entry_fill_date <= split_end]

    if len(curve) < 2:
        return {"n_days": len(curve), "n_trades": len(trades), "net_return": 0.0}

    eq = np.array([p.equity for p in curve], dtype=float)
    rets = np.diff(eq) / np.maximum(eq[:-1], 1e-9)
    n_days = len(curve)
    years = max(n_days / 252.0, 1.0 / 252.0)
    net_ret = float((eq[-1] / eq[0]) - 1.0)
    cagr = float((eq[-1] / eq[0]) ** (1.0 / years) - 1.0) if eq[-1] > 0 else -1.0
    ann_vol = float(np.std(rets, ddof=1) * math.sqrt(252.0)) if len(rets) > 1 else 0.0
    sharpe = float((np.mean(rets) * 252.0) / ann_vol) if ann_vol > 1e-12 else 0.0
    peaks = np.maximum.accumulate(eq)
    dds = (eq - peaks) / np.maximum(peaks, 1e-9)
    max_dd = float(np.min(dds))
    calmar = float(cagr / abs(max_dd)) if abs(max_dd) > 1e-9 else 0.0

    # Daily CVaR 5%
    q05 = float(np.quantile(rets, 0.05))
    cvar_5_daily = float(np.mean(rets[rets <= q05])) if np.any(rets <= q05) else q05

    avg_exposure = float(np.mean([p.exposure_pct for p in curve]))
    max_exposure = float(np.max([p.exposure_pct for p in curve]))
    avg_equity = float(np.mean(eq))

    # Trade-level stats
    n_trades = len(trades)
    if n_trades > 0:
        t_net = np.array([t.net_ret for t in trades], dtype=float)
        t_gross = np.array([t.gross_ret for t in trades], dtype=float)
        t_mae = np.array([t.mae_ret for t in trades], dtype=float)
        t_pnl = np.array([t.net_pnl for t in trades], dtype=float)
        win_rate = float(np.mean(t_net > 0.0))
        expectancy_net = float(np.mean(t_net))
        expectancy_gross = float(np.mean(t_gross))
        median_net = float(np.median(t_net))
        avg_mae = float(np.mean(t_mae))
        worst_mae = float(np.min(t_mae))
        worst_trade = float(np.min(t_net))
        t_q05 = float(np.quantile(t_net, 0.05))
        trade_cvar_5 = float(np.mean(t_net[t_net <= t_q05]))
        avg_hold = float(np.mean([t.holding_days for t in trades]))
        trade_fees = float(sum(t.buy_fee + t.sell_fee for t in trades))
        trade_slip = float(sum(t.slippage_dollars for t in trades))
        trade_notional = float(sum(t.shares * (t.entry_fill_price + t.exit_fill_price) for t in trades))
        turnover_ann = float((trade_notional / max(avg_equity, 1.0)) / years)
        prob_changed_pct = float(np.mean([1.0 if t.changed_by_prob else 0.0 for t in trades]))
        # Excluding top-5 trades by net_pnl
        sorted_pnl = np.sort(t_pnl)
        pnl_ex_top5 = float(np.sum(sorted_pnl[:-5])) if n_trades > 5 else 0.0
        ret_ex_top5 = pnl_ex_top5 / max(eq[0], 1.0)
        # Binding constraints
        bc_counts: Dict[str, int] = {}
        for t in trades:
            bc_counts[t.binding_constraint] = bc_counts.get(t.binding_constraint, 0) + 1
    else:
        win_rate = expectancy_net = expectancy_gross = median_net = 0.0
        avg_mae = worst_mae = worst_trade = trade_cvar_5 = avg_hold = 0.0
        trade_fees = trade_slip = turnover_ann = prob_changed_pct = ret_ex_top5 = 0.0
        bc_counts = {}

    return {
        "mode": res.cfg.experiment_mode,
        "cost_scenario": res.cfg.cost_model.scenario_name,
        "initial_cash": float(eq[0]),
        "final_equity": float(eq[-1]),
        "n_days": n_days,
        "n_trades": n_trades,
        "net_return": net_ret,
        "cagr": cagr,
        "ann_vol": ann_vol,
        "sharpe": sharpe,
        "max_dd": max_dd,
        "calmar": calmar,
        "daily_cvar_5": cvar_5_daily,
        "trade_cvar_5": trade_cvar_5,
        "worst_trade_ret": worst_trade,
        "avg_exposure": avg_exposure,
        "max_exposure": max_exposure,
        "turnover_ann": turnover_ann,
        "total_fees": trade_fees,
        "total_slippage": trade_slip,
        "total_costs": trade_fees + trade_slip,
        "win_rate": win_rate,
        "expectancy_gross": expectancy_gross,
        "expectancy_net": expectancy_net,
        "median_net_ret": median_net,
        "avg_mae": avg_mae,
        "worst_mae": worst_mae,
        "avg_hold_days": avg_hold,
        "ret_ex_top5": ret_ex_top5,
        "open_unrealized_pnl": float(res.open_unrealized_pnl),
        "open_positions_end": int(res.open_positions_end),
        "prob_changed_pct": prob_changed_pct,
        "binding_constraints": bc_counts,
        "rejected_cash_open": int(res.rejected_insufficient_cash_open),
    }


def summarize_spy_benchmark(curve: List[DailyPortfolioPoint], split_start: Optional[str] = None, split_end: Optional[str] = None) -> Dict[str, float]:
    pts = curve
    if split_start:
        pts = [p for p in pts if p.date >= split_start]
    if split_end:
        pts = [p for p in pts if p.date <= split_end]
    if len(pts) < 2:
        return {"net_return": 0.0, "cagr": 0.0, "sharpe": 0.0, "max_dd": 0.0}
    px = np.array([p.spy_close for p in pts], dtype=float)
    rets = np.diff(px) / px[:-1]
    years = max(len(pts) / 252.0, 1.0 / 252.0)
    net_ret = float(px[-1] / px[0] - 1.0)
    cagr = float((px[-1] / px[0]) ** (1.0 / years) - 1.0)
    vol = float(np.std(rets, ddof=1) * math.sqrt(252.0))
    sharpe = float((np.mean(rets) * 252.0) / vol) if vol > 1e-12 else 0.0
    peaks = np.maximum.accumulate(px)
    max_dd = float(np.min((px - peaks) / peaks))
    return {"net_return": net_ret, "cagr": cagr, "ann_vol": vol, "sharpe": sharpe, "max_dd": max_dd}


def evaluate_probability_calibration(
    y_true: Sequence[int],
    p_pred: Sequence[float],
    n_bins: int = 5,
) -> Dict[str, object]:
    """Compute Brier score, Brier Skill Score vs base rate, Log-Loss, ROC-AUC, PR-AUC, and reliability bins."""
    y = np.asarray(y_true, dtype=int)
    p = np.clip(np.asarray(p_pred, dtype=float), 1e-4, 1.0 - 1e-4)
    n = len(y)
    if n < 10 or len(np.unique(y)) < 2:
        return {"n": n, "base_rate": float(np.mean(y)) if n else float("nan"), "brier": float("nan"), "bss": float("nan")}

    base = float(np.mean(y))
    brier = float(brier_score_loss(y, p))
    brier_base = float(brier_score_loss(y, np.full(n, base)))
    bss = float(1.0 - brier / max(brier_base, 1e-12))
    ll = float(log_loss(y, p))
    ll_base = float(log_loss(y, np.full(n, np.clip(base, 1e-4, 1.0 - 1e-4))))
    ll_gain = float(ll_base - ll)
    roc = float(roc_auc_score(y, p))
    pr_auc = float(average_precision_score(y, p))

    # Quantile-based reliability bins so every bin has meaningful sample size
    edges = np.unique(np.quantile(p, np.linspace(0.0, 1.0, n_bins + 1)))
    bins: List[Dict[str, float]] = []
    for k in range(len(edges) - 1):
        lo, hi = edges[k], edges[k + 1]
        mask = (p >= lo) & (p <= hi if k == len(edges) - 2 else p < hi)
        if np.sum(mask) == 0:
            continue
        bins.append(
            {
                "bin": k + 1,
                "p_low": float(lo),
                "p_high": float(hi),
                "n": int(np.sum(mask)),
                "mean_pred": float(np.mean(p[mask])),
                "obs_freq": float(np.mean(y[mask])),
                "cal_err": float(np.mean(p[mask]) - np.mean(y[mask])),
            }
        )
    # Rare-event precision/recall at threshold 0.45 and top-20%
    pred_45 = p >= 0.45
    tp = int(np.sum(pred_45 & (y == 1)))
    fp = int(np.sum(pred_45 & (y == 0)))
    fn = int(np.sum((~pred_45) & (y == 1)))
    prec_45 = float(tp / max(tp + fp, 1))
    rec_45 = float(tp / max(tp + fn, 1))

    return {
        "n": n,
        "base_rate": base,
        "brier": brier,
        "brier_base": brier_base,
        "bss": bss,
        "log_loss": ll,
        "log_loss_base": ll_base,
        "log_loss_gain": ll_gain,
        "roc_auc": roc,
        "pr_auc": pr_auc,
        "precision_at_45": prec_45,
        "recall_at_45": rec_45,
        "reliability_bins": bins,
    }


def evaluate_box_survival_and_lead_time(engine) -> Dict[str, object]:
    """Compute Layer-1/Layer-2 box survival (with right-censoring) and early-warning lead times."""
    all_boxes = []
    for tr in engine.trackers.values():
        all_boxes.extend(tr.box_history)

    n_total = len(all_boxes)
    n_invalid = sum(1 for b in all_boxes if b.invalidated_date is not None)
    n_upside = sum(1 for b in all_boxes if b.upside_break_date is not None)
    n_censored = sum(1 for b in all_boxes if b.censored)

    # Kaplan-Meier style survival curve for box lifetime until breakdown (treating upside/end-of-sample as right-censored)
    durations = []
    events = []
    lead_times: List[int] = []
    warned_before_invalid = 0
    warned_never_invalid = 0

    for b in all_boxes:
        end_idx = b.invalidated_bar_idx if b.invalidated_bar_idx is not None else b.last_observed_bar_idx
        dur = max(1, end_idx - b.created_bar_idx)
        is_fail = 1 if b.invalidated_bar_idx is not None else 0
        durations.append(dur)
        events.append(is_fail)

        if b.invalidated_bar_idx is not None:
            if b.first_warning_bar_idx is not None and b.first_warning_bar_idx < b.invalidated_bar_idx:
                warned_before_invalid += 1
                lead_times.append(int(b.invalidated_bar_idx - b.first_warning_bar_idx))
        else:
            if b.first_warning_bar_idx is not None:
                warned_never_invalid += 1

    # Simple exact Kaplan-Meier median lifetime
    km_median = float("nan")
    if durations:
        order = np.argsort(durations)
        d_arr = np.asarray(durations)[order]
        e_arr = np.asarray(events)[order]
        surv = 1.0
        n_risk = len(d_arr)
        uniq_t = np.unique(d_arr)
        for t in uniq_t:
            mask = d_arr == t
            d_i = int(np.sum(e_arr[mask]))
            if n_risk > 0 and d_i > 0:
                surv *= 1.0 - d_i / float(n_risk)
            if surv <= 0.50 and math.isnan(km_median):
                km_median = float(t)
            n_risk -= int(np.sum(mask))

    lt_arr = np.asarray(lead_times, dtype=float)
    recall_ge_1 = float(np.sum(lt_arr >= 1) / max(n_invalid, 1)) if n_invalid else 0.0
    recall_ge_3 = float(np.sum(lt_arr >= 3) / max(n_invalid, 1)) if n_invalid else 0.0
    recall_ge_5 = float(np.sum(lt_arr >= 5) / max(n_invalid, 1)) if n_invalid else 0.0
    non_invalid = max(n_total - n_invalid, 1)
    fpr_box = float(warned_never_invalid / non_invalid)
    fnr_box = float(1.0 - recall_ge_1)

    return {
        "total_boxes": n_total,
        "invalidated_boxes": n_invalid,
        "upside_breakout_boxes": n_upside,
        "right_censored_boxes": n_censored,
        "km_median_lifetime_bars": km_median,
        "warned_before_breakdown_count": warned_before_invalid,
        "warned_never_broken_count": warned_never_invalid,
        "recall_lead_ge_1d": recall_ge_1,
        "recall_lead_ge_3d": recall_ge_3,
        "recall_lead_ge_5d": recall_ge_5,
        "box_fpr": fpr_box,
        "box_fnr": fnr_box,
        "lead_time_median": float(np.median(lt_arr)) if len(lt_arr) else float("nan"),
        "lead_time_mean": float(np.mean(lt_arr)) if len(lt_arr) else float("nan"),
        "lead_time_iqr_25": float(np.quantile(lt_arr, 0.25)) if len(lt_arr) else float("nan"),
        "lead_time_iqr_75": float(np.quantile(lt_arr, 0.75)) if len(lt_arr) else float("nan"),
    }
