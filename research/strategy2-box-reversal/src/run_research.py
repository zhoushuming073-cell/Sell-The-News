"""End-to-end reproducible runner for Strategy 2 empirical experiments (A -> E, ablations, stress tests, and 5 replay cases).

Writes publishable aggregate JSON and Markdown reports into `research/strategy2-box-reversal/reports/`.
Never commits raw third-party OHLCV data.
"""

from __future__ import annotations

from dataclasses import asdict
import json
import os
import subprocess
import sys
from typing import Dict, List, Tuple

import numpy as np
import pandas as pd

SRC_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.abspath(os.path.join(SRC_DIR, ".."))
QC_DIR = os.path.join(ROOT_DIR, "quantconnect")
TEST_DIR = os.path.join(ROOT_DIR, "tests")
REPORTS_DIR = os.path.join(ROOT_DIR, "reports")

for p in (SRC_DIR, QC_DIR, TEST_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)

from config import StrategyConfig  # noqa: E402
from data_loader import load_research_panel  # noqa: E402
from portfolio_sim import BacktestResult, run_portfolio_backtest  # noqa: E402
from stats_eval import (  # noqa: E402
    benjamini_hochberg_fdr,
    block_bootstrap_diff_ci,
    compute_effective_event_count,
    evaluate_box_survival_and_lead_time,
    evaluate_probability_calibration,
    summarize_portfolio,
    summarize_spy_benchmark,
)
from strategy_core import EventDecisionRecord, PortfolioSnapshot, StrategyEngine  # noqa: E402
from synthetic_cases import build_benchmark_series, get_all_five_replay_cases  # noqa: E402


SPLITS = {
    "dev": ("2016-01-01", "2020-12-31"),
    "val": ("2021-01-01", "2022-12-31"),
    "holdout": ("2023-01-01", "2025-12-31"),
    "full": ("2016-01-01", "2025-12-31"),
}


def _git_sha() -> str:
    try:
        return subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT_DIR).decode().strip()
    except Exception:
        return "unknown"


def extract_event_dataframe(records: List[EventDecisionRecord]) -> pd.DataFrame:
    rows = []
    for rec in records:
        ev = rec.touch_event
        f = rec.factors
        w = rec.warning
        fc = rec.forecast
        eb = rec.eb_forecast
        if not ev.matured or ev.y_fail is None or ev.realized_net_ret is None:
            continue
        rows.append(
            {
                "touch_event_id": ev.touch_event_id,
                "box_id": ev.box_id,
                "symbol": ev.symbol,
                "date": ev.date,
                "year": int(ev.date[:4]),
                "mature_date": ev.mature_date,
                "l_ref": ev.l_ref,
                "m_ref": ev.m_ref,
                "b_ref": ev.b_ref,
                "rel_width": ev.b_ref / max(ev.m_ref, 1e-12),
                "atr_pct": ev.atr_ref / max(ev.touch_close, 1e-12),
                "touch_seq_in_box": ev.touch_seq_in_box,
                "confirmed_broken_at_touch": ev.confirmed_broken_at_touch,
                "box_state": w.new_state,
                "early_warning_active": w.early_warning_active,
                "warning_count": w.warning_count,
                "warning_flags": ",".join(w.warning_flags),
                "gate_passed": rec.gate_passed,
                "gate_reason": rec.gate_reason,
                "prob_filter_passed": rec.prob_filter_passed,
                "prob_filter_reason": rec.prob_filter_reason,
                "executed": rec.executed,
                "error_category": ev.error_category,
                "same_bar_conflict": ev.same_bar_conflict,
                # Factors F1-F6
                "f1_lower_drift": f.f1_lower_drift,
                "f1_upper_drift": f.f1_upper_drift,
                "f1_mid_drift": f.f1_mid_drift,
                "f1_width_change": f.f1_width_change,
                "f1_regime": f.f1_regime,
                "f2_amp_slope": f.f2_amp_slope,
                "f2_mkt_adj_slope": f.f2_mkt_adj_slope,
                "f2_ttm_slope": f.f2_ttm_slope,
                "f2_mature_count": f.f2_mature_count,
                "f3_sker_short": f.f3_sker_short,
                "f3_sker_long": f.f3_sker_long,
                "f4_raw_rate": f.f4_raw_rate,
                "f4_eb_rate": f.f4_eb_rate,
                "f4_decayed_eb_rate": f.f4_decayed_eb_rate,
                "f4_n_hist": f.f4_n_hist,
                "f4_n_wins": f.f4_n_wins,
                "f5_regime": f.f5_regime,
                "f5_pen_atr": f.f5_pen_atr,
                "f5_reclaim_atr": f.f5_reclaim_atr,
                "f5_recovery_strength": f.f5_recovery_strength,
                "f6_mkt_z": f.f6_mkt_z,
                "f6_sec_z": f.f6_sec_z,
                "f6_best_z": f.f6_best_z,
                "f6_sec_etf": f.f6_sec_etf,
                # Forecasts (Logistic & EB)
                "cold_start": fc.cold_start,
                "p_fail_log": fc.p_fail,
                "p_win_log": fc.p_win,
                "p_loss_log": fc.p_loss,
                "p_to_log": fc.p_to,
                "p_tail_log": fc.p_tail,
                "es_tail_log": fc.es_tail,
                "p_fail_eb": eb.p_fail,
                "p_win_eb": eb.p_win,
                "p_tail_eb": eb.p_tail,
                # Outcomes
                "y_fail": int(ev.y_fail),
                "triple_outcome": ev.triple_outcome,
                "y_win": int(ev.triple_outcome == "HIT_TARGET"),
                "y_stop": int(ev.triple_outcome == "HIT_STOP"),
                "y_timeout": int(ev.triple_outcome == "TIMEOUT"),
                "realized_gross_ret": float(ev.realized_gross_ret),
                "realized_net_ret": float(ev.realized_net_ret),
                "mae_ret": float(ev.mae_ret),
                "y_tail_exit": int(ev.y_tail_exit),
                "y_tail_mae": int(ev.y_tail_mae),
                "ref_hit_5d_5pct": int(ev.ref_hit_5d_5pct),
                "ref_hit_10d_5pct": int(ev.ref_hit_10d_5pct),
                "bounce_amp_box": float(ev.bounce_amp_box),
                "time_to_mid": int(ev.time_to_mid),
            }
        )
    return pd.DataFrame(rows)


def analyze_single_factors(df_events: pd.DataFrame) -> Dict[str, object]:
    """Univariate factor diagnostics inside the SAME loose touch event pool (Dev+Val and Holdout)."""
    out: Dict[str, object] = {}
    dv = df_events[(df_events["date"] >= "2016-01-01") & (df_events["date"] <= "2022-12-31")].copy()
    ho = df_events[(df_events["date"] >= "2023-01-01") & (df_events["date"] <= "2025-12-31")].copy()

    def _bucket_stats(sub: pd.DataFrame, col: str, cond_mask: pd.Series, label_good: str, label_bad: str) -> Dict[str, object]:
        valid = sub[sub[col].notna()].copy()
        if len(valid) < 20:
            return {"n_valid": int(len(valid)), "note": "INSUFFICIENT_SAMPLES"}
        m = cond_mask.loc[valid.index]
        g = valid[m]
        b = valid[~m]
        if len(g) < 5 or len(b) < 5:
            return {"n_valid": int(len(valid)), "n_good": int(len(g)), "n_bad": int(len(b))}
        return {
            "n_valid": int(len(valid)),
            "n_good": int(len(g)),
            "n_bad": int(len(b)),
            "label_good": label_good,
            "label_bad": label_bad,
            "fail_rate_good": float(g["y_fail"].mean()),
            "fail_rate_bad": float(b["y_fail"].mean()),
            "fail_rate_spread_pp": float((b["y_fail"].mean() - g["y_fail"].mean()) * 100.0),
            "win_rate_good": float(g["y_win"].mean()),
            "win_rate_bad": float(b["y_win"].mean()),
            "net_ret_good": float(g["realized_net_ret"].mean()),
            "net_ret_bad": float(b["realized_net_ret"].mean()),
            "net_ret_spread_bps": float((g["realized_net_ret"].mean() - b["realized_net_ret"].mean()) * 10000.0),
            "tail_rate_good": float(g["y_tail_exit"].mean()),
            "tail_rate_bad": float(b["y_tail_exit"].mean()),
        }

    # F1-F6 splits on Dev+Val and Holdout
    specs = {
        "F1_box_drift": ("f1_lower_drift", lambda d: (d["f1_lower_drift"] >= -0.15) & (d["f1_mid_drift"] >= -0.15), "Non-drifting", "Drifting (<-0.15)"),
        "F2_bounce_decay": ("f2_amp_slope", lambda d: d["f2_amp_slope"] >= -0.08, "Stable/Rising Bounce", "Decaying (<-0.08)"),
        "F3_signed_ker": ("f3_sker_long", lambda d: ~((d["f3_sker_long"] < -0.30) & (d["f3_sker_short"] < -0.35)), "Range/Pullback", "Multi-scale Down"),
        "F4_support_eff": ("f4_eb_rate", lambda d: (d["f4_eb_rate"] >= 0.40) & (d["f4_n_hist"] <= 6), "Healthy EB (n<=6)", "Weak/Exhausted"),
        "F5_false_break": ("f5_regime", lambda d: d["f5_regime"] != "PIERCE_UNRECOVERED", "NoPierce/Reclaimed", "Unrecovered Pierce"),
        "F6_residual": ("f6_best_z", lambda d: d["f6_best_z"] >= -1.75, "Non-Shock (z>=-1.75)", "Severe Idio Shock"),
    }
    for name, (col, fn, lg, lb) in specs.items():
        out[name] = {
            "dev_val": _bucket_stats(dv, col, fn(dv), lg, lb),
            "holdout": _bucket_stats(ho, col, fn(ho), lg, lb),
        }

    # Explicit F1 regime breakdown
    out["F1_regimes_full"] = (
        df_events.groupby("f1_regime")
        .agg(n=("y_fail", "size"), fail_rate=("y_fail", "mean"), win_rate=("y_win", "mean"), net_ret=("realized_net_ret", "mean"))
        .reset_index()
        .to_dict(orient="records")
    )

    # Explicit F2 x High-Win-Rate Interaction Test (Section 4 key question!)
    high_wr = df_events[(df_events["f4_n_hist"] >= 2) & (df_events["f4_raw_rate"] >= 0.70) & df_events["f2_amp_slope"].notna()].copy()
    if len(high_wr) >= 10:
        dec_grp = high_wr[high_wr["f2_amp_slope"] < -0.08]
        stab_grp = high_wr[high_wr["f2_amp_slope"] >= -0.02]
        # Market-vol-adjusted version controlling for market volatility compression
        dec_mkt = high_wr[high_wr["f2_mkt_adj_slope"] < -0.08]
        stab_mkt = high_wr[high_wr["f2_mkt_adj_slope"] >= -0.02]
        # Controlled linear probability check (OLS of y_fail on f2_amp_slope + rel_width + atr_pct + f4_n_hist)
        reg_df = high_wr[["y_fail", "f2_amp_slope", "rel_width", "atr_pct", "f4_n_hist"]].dropna()
        beta_f2_ctrl = float("nan")
        if len(reg_df) >= 15:
            X = np.column_stack([
                np.ones(len(reg_df)),
                reg_df["f2_amp_slope"].to_numpy(),
                reg_df["rel_width"].to_numpy(),
                reg_df["atr_pct"].to_numpy(),
                reg_df["f4_n_hist"].to_numpy(),
            ])
            coef, _, _, _ = np.linalg.lstsq(X, reg_df["y_fail"].to_numpy(dtype=float), rcond=None)
            beta_f2_ctrl = float(coef[1])
        out["F2_high_winrate_interaction"] = {
            "n_high_wr_total": int(len(high_wr)),
            "n_decaying": int(len(dec_grp)),
            "n_stable": int(len(stab_grp)),
            "fail_rate_decaying": float(dec_grp["y_fail"].mean()) if len(dec_grp) else float("nan"),
            "fail_rate_stable": float(stab_grp["y_fail"].mean()) if len(stab_grp) else float("nan"),
            "net_ret_decaying": float(dec_grp["realized_net_ret"].mean()) if len(dec_grp) else float("nan"),
            "net_ret_stable": float(stab_grp["realized_net_ret"].mean()) if len(stab_grp) else float("nan"),
            "mkt_adj_fail_rate_decaying": float(dec_mkt["y_fail"].mean()) if len(dec_mkt) else float("nan"),
            "mkt_adj_fail_rate_stable": float(stab_mkt["y_fail"].mean()) if len(stab_mkt) else float("nan"),
            "controlled_ols_beta_f2_on_yfail": beta_f2_ctrl,
        }
    else:
        out["F2_high_winrate_interaction"] = {"n_high_wr_total": int(len(high_wr)), "note": "LOW_SAMPLE"}

    # Explicit F3 short-only vs multi-scale false-positive test
    f3_valid = df_events[df_events["f3_sker_short"].notna() & df_events["f3_sker_long"].notna()]
    short_only_flag = f3_valid["f3_sker_short"] < -0.35
    multi_flag = (f3_valid["f3_sker_short"] < -0.35) & (f3_valid["f3_sker_long"] < -0.30)
    out["F3_short_vs_multiscale"] = {
        "short_only_flagged_n": int(short_only_flag.sum()),
        "short_only_fail_rate": float(f3_valid.loc[short_only_flag, "y_fail"].mean()) if short_only_flag.sum() else float("nan"),
        "short_only_missed_winners": int(f3_valid.loc[short_only_flag, "y_win"].sum()),
        "multiscale_flagged_n": int(multi_flag.sum()),
        "multiscale_fail_rate": float(f3_valid.loc[multi_flag, "y_fail"].mean()) if multi_flag.sum() else float("nan"),
        "multiscale_missed_winners": int(f3_valid.loc[multi_flag, "y_win"].sum()),
        "unflagged_fail_rate": float(f3_valid.loc[~multi_flag, "y_fail"].mean()) if (~multi_flag).sum() else float("nan"),
    }

    # Explicit F4 Non-monotonic touch-count comparison (incl. 2/2 vs large n)
    def _f4_bucket(row) -> str:
        n = int(row["f4_n_hist"])
        w = int(row["f4_n_wins"])
        if n == 0:
            return "n=0 (first)"
        if n == 1:
            return "n=1"
        if n == 2 and w == 2:
            return "n=2 (2/2 wins)"
        if n == 2:
            return "n=2 (<2 wins)"
        if n in (3, 4):
            return "n=3-4"
        return "n>=5"

    df_f4 = df_events.copy()
    df_f4["f4_count_group"] = df_f4.apply(_f4_bucket, axis=1)
    out["F4_nonmonotonic_counts"] = (
        df_f4.groupby("f4_count_group")
        .agg(n=("y_fail", "size"), fail_rate=("y_fail", "mean"), win_rate=("y_win", "mean"), net_ret=("realized_net_ret", "mean"))
        .reset_index()
        .to_dict(orient="records")
    )

    # Explicit F5 regime comparison (reclaim vs unrecovered vs no pierce)
    out["F5_regimes_full"] = (
        df_events.groupby("f5_regime")
        .agg(
            n=("y_fail", "size"),
            fail_rate=("y_fail", "mean"),
            win_rate=("y_win", "mean"),
            gross_ret=("realized_gross_ret", "mean"),
            net_ret=("realized_net_ret", "mean"),
            ref_10d_5pct=("ref_hit_10d_5pct", "mean"),
        )
        .reset_index()
        .to_dict(orient="records")
    )

    # Explicit F6 two-sided quintile test (Market-only vs Market+PIT Sector proxy)
    for col_name, key_out in (("f6_mkt_z", "F6_market_only_quintiles"), ("f6_sec_z", "F6_sector_proxy_quintiles")):
        sub = df_events[df_events[col_name].notna()].copy()
        if len(sub) >= 25:
            sub["q"] = pd.qcut(sub[col_name], q=5, labels=["Q1_most_neg", "Q2", "Q3", "Q4", "Q5_most_pos"], duplicates="drop")
            out[key_out] = (
                sub.groupby("q", observed=False)
                .agg(
                    n=("y_fail", "size"),
                    mean_z=(col_name, "mean"),
                    fail_rate=("y_fail", "mean"),
                    win_rate=("y_win", "mean"),
                    net_ret=("realized_net_ret", "mean"),
                )
                .reset_index()
                .to_dict(orient="records")
            )
    return out


def generate_replay_case_transcripts() -> Dict[str, List[Dict[str, object]]]:
    """Produce step-by-step chronological replay logs for all 5 required synthetic cases."""
    cases = get_all_five_replay_cases()
    _, bench = build_benchmark_series(180)
    transcripts: Dict[str, List[Dict[str, object]]] = {}

    for name, bars in cases.items():
        eng = StrategyEngine(StrategyConfig(experiment_mode="C_WARN"))
        steps: List[Dict[str, object]] = []
        last_state = "UNKNOWN"
        for i, b in enumerate(bars):
            day_bars = {"SPY": bench["SPY"][i], name: b}
            for etf in bench:
                if etf != "SPY":
                    day_bars[etf] = bench[etf][i]
            snap = PortfolioSnapshot(b.date, 100_000.0, 100_000.0, 0.0, {}, set())
            prev_n_ev = len(eng.event_records)
            orders = eng.process_day(b.date, day_bars, snap, allow_trading=True)
            tr = eng.trackers[name]
            cur_box = tr.active_box or (tr.box_history[-1] if tr.box_history else None)
            cur_state = cur_box.state if cur_box is not None else "UNKNOWN"
            new_ev = eng.event_records[-1] if len(eng.event_records) > prev_n_ev else None

            if cur_state != last_state or new_ev is not None or orders:
                action = "BUY" if any(o.side == "BUY" for o in orders) else ("SKIP/VETO" if new_ev else "STATE_CHANGE")
                reason = (
                    orders[0].reason
                    if orders
                    else (new_ev.gate_reason if new_ev is not None else f"{last_state} -> {cur_state}")
                )
                steps.append(
                    {
                        "bar_idx": i,
                        "date": b.date,
                        "close": round(b.close, 2),
                        "low": round(b.low, 2),
                        "box_id": cur_box.box_id if cur_box else "NONE",
                        "L_ref": round(cur_box.l_ref, 2) if cur_box else None,
                        "M_ref": round(cur_box.m_ref, 2) if cur_box else None,
                        "L_break": round(cur_box.l_break, 2) if cur_box else None,
                        "state": cur_state,
                        "touch_id": new_ev.touch_event.touch_event_id if new_ev else None,
                        "f1_lower_drift": round(new_ev.factors.f1_lower_drift, 3) if (new_ev and not new_ev.factors.f1_missing) else None,
                        "f2_amp_slope": round(new_ev.factors.f2_amp_slope, 3) if (new_ev and not new_ev.factors.f2_missing) else None,
                        "f3_sker_long": round(new_ev.factors.f3_sker_long, 3) if (new_ev and not new_ev.factors.f3_missing) else None,
                        "f5_regime": new_ev.factors.f5_regime if new_ev else None,
                        "warnings": new_ev.warning.warning_flags if new_ev else [],
                        "action": action,
                        "reason": reason,
                    }
                )
                last_state = cur_state
        transcripts[name] = steps
    return transcripts


from concurrent.futures import ProcessPoolExecutor

_WORKER_DATES: List[str] = []
_WORKER_BARS: Dict[str, Dict[str, object]] = {}


def _init_worker() -> None:
    global _WORKER_DATES, _WORKER_BARS
    _WORKER_DATES, _WORKER_BARS, _ = load_research_panel()


def _run_job(job: Tuple[str, Dict[str, object], bool]) -> Tuple[str, Dict[str, object]]:
    key, cfg_kwargs, keep_full = job
    cfg = StrategyConfig(**cfg_kwargs)
    res = run_portfolio_backtest(_WORKER_DATES, _WORKER_BARS, cfg, "2016-01-01", "2025-12-31")
    split_sum = {sp: summarize_portfolio(res, s_start, s_end) for sp, (s_start, s_end) in SPLITS.items()}
    out: Dict[str, object] = {
        "splits": split_sum,
        "full": split_sum["full"],
        "funnel": dict(res.engine.funnel_counts),
        "daily_curve": [(p.date, p.equity, p.spy_close) for p in res.daily_curve],
        "trades_summary": [
            {
                "entry_fill_date": t.entry_fill_date,
                "net_ret": t.net_ret,
                "net_pnl": t.net_pnl,
            }
            for t in res.trades
        ],
    }
    if keep_full:
        out["full_res"] = res
    return key, out


def main() -> None:
    os.makedirs(REPORTS_DIR, exist_ok=True)
    dates, bars_by_date, meta = load_research_panel()
    git_sha = _git_sha()
    print(f"[run_research] Panel ready ({meta['loaded_equities']} equities, {meta['trading_days']} days), git={git_sha}")

    # 1. Run primary experiment ladder A..E in parallel across 4 cores
    modes_primary = [
        "A", "B1", "B2", "B3", "B4", "B5", "B6", "B6_ALT",
        "C_NO_WARN", "C_WARN",
        "C_LOO_F1", "C_LOO_F2", "C_LOO_F3", "C_LOO_F4", "C_LOO_F5", "C_LOO_F6",
        "D", "E",
    ]
    primary_jobs = [
        (m, {"experiment_mode": m, "cost_scenario": "standard_10bps", "initial_cash": 100_000.0}, m in ("A", "C_WARN", "D", "E"))
        for m in modes_primary
    ]
    job_outputs: Dict[str, Dict[str, object]] = {}
    with ProcessPoolExecutor(max_workers=4, initializer=_init_worker) as pool:
        for key, out in pool.map(_run_job, primary_jobs):
            job_outputs[key] = out
            full_s = out["full"]
            print(
                f"  [{key:10s}] trades={full_s['n_trades']:4d} net={full_s['net_return']*100:+6.2f}% "
                f"CAGR={full_s['cagr']*100:+5.2f}% Sharpe={full_s['sharpe']:+5.2f} "
                f"MaxDD={full_s['max_dd']*100:+6.2f}% Exp={full_s['avg_exposure']*100:4.1f}% "
                f"EV={full_s['expectancy_net']*100:+5.2f}%"
            )

    summaries: Dict[str, Dict[str, Dict[str, object]]] = {m: job_outputs[m]["splits"] for m in modes_primary}
    res_A: BacktestResult = job_outputs["A"]["full_res"]
    res_C_WARN: BacktestResult = job_outputs["C_WARN"]["full_res"]
    res_D: BacktestResult = job_outputs["D"]["full_res"]
    res_E: BacktestResult = job_outputs["E"]["full_res"]

    # 2. Exposure-matched fixed-sizing control E_MATCHED (matched to E's full avg exposure vs D's)
    exp_d = max(float(summaries["D"]["full"]["avg_exposure"]), 1e-4)
    exp_e = float(summaries["E"]["full"]["avg_exposure"])
    scale_matched = float(np.clip(exp_e / exp_d, 0.10, 1.50))
    cfg_em = StrategyConfig(
        experiment_mode="E_MATCHED",
        cost_scenario="standard_10bps",
        initial_cash=100_000.0,
        exposure_scale=scale_matched,
    )
    res_em = run_portfolio_backtest(dates, bars_by_date, cfg_em, "2016-01-01", "2025-12-31")
    summaries["E_MATCHED"] = {
        sp: summarize_portfolio(res_em, s_start, s_end) for sp, (s_start, s_end) in SPLITS.items()
    }
    job_outputs["E_MATCHED"] = {
        "splits": summaries["E_MATCHED"],
        "full": summaries["E_MATCHED"]["full"],
        "daily_curve": [(p.date, p.equity, p.spy_close) for p in res_em.daily_curve],
    }
    em_f = summaries["E_MATCHED"]["full"]
    print(
        f"  [{'E_MATCHED':10s}] trades={em_f['n_trades']:4d} net={em_f['net_return']*100:+6.2f}% "
        f"CAGR={em_f['cagr']*100:+5.2f}% Sharpe={em_f['sharpe']:+5.2f} "
        f"MaxDD={em_f['max_dd']*100:+6.2f}% Exp={em_f['avg_exposure']*100:4.1f}% (scale={scale_matched:.2f})"
    )

    # 3. SPY Buy-and-Hold & Cash external benchmarks
    spy_bench = {sp: summarize_spy_benchmark(res_A.daily_curve, s_start, s_end) for sp, (s_start, s_end) in SPLITS.items()}

    # 4. Event-level Layer-1 & Layer-2 analysis on the unified loose touch pool from E
    df_events = extract_event_dataframe(res_E.engine.event_records)
    print(f"[run_research] Mature touch events in loose pool (2016-2025): {len(df_events)}")
    n_eff_full = compute_effective_event_count(df_events["date"].tolist(), df_events["box_id"].tolist())
    n_eff_ho = compute_effective_event_count(
        df_events[df_events["date"] >= "2023-01-01"]["date"].tolist(),
        df_events[df_events["date"] >= "2023-01-01"]["box_id"].tolist(),
    )
    survival_lead = evaluate_box_survival_and_lead_time(res_E.engine)
    factor_diag = analyze_single_factors(df_events)

    # Opportunity cost vs saved loss of early warning (event-level on loose pool)
    warn_mask = df_events["early_warning_active"] == True
    warn_events = df_events[warn_mask]
    unwarn_events = df_events[~warn_mask]
    warning_event_tradeoff = {
        "n_warned_touches": int(len(warn_events)),
        "n_unwarned_touches": int(len(unwarn_events)),
        "warned_fail_rate": float(warn_events["y_fail"].mean()) if len(warn_events) else float("nan"),
        "unwarned_fail_rate": float(unwarn_events["y_fail"].mean()) if len(unwarn_events) else float("nan"),
        "warned_win_rate": float(warn_events["y_win"].mean()) if len(warn_events) else float("nan"),
        "missed_winner_count": int(warn_events["y_win"].sum()),
        "avoided_failure_count": int(warn_events["y_fail"].sum()),
        "warned_avg_net_ret": float(warn_events["realized_net_ret"].mean()) if len(warn_events) else float("nan"),
        "unwarned_avg_net_ret": float(unwarn_events["realized_net_ret"].mean()) if len(unwarn_events) else float("nan"),
        "missed_winner_avg_ret": float(warn_events[warn_events["y_win"] == 1]["realized_net_ret"].mean()) if (warn_events["y_win"] == 1).any() else 0.0,
        "avoided_loss_avg_ret": float(warn_events[warn_events["y_fail"] == 1]["realized_net_ret"].mean()) if (warn_events["y_fail"] == 1).any() else 0.0,
    }

    # Probability calibration evaluation (non-cold-start OOS predictions only!)
    cal_eval: Dict[str, Dict[str, object]] = {}
    for sp, (s_start, s_end) in SPLITS.items():
        sub = df_events[(df_events["date"] >= s_start) & (df_events["date"] <= s_end) & (~df_events["cold_start"])]
        cal_eval[sp] = {
            "n_scored": int(len(sub)),
            "logistic_fail": evaluate_probability_calibration(sub["y_fail"], sub["p_fail_log"]),
            "eb_fail": evaluate_probability_calibration(sub["y_fail"], sub["p_fail_eb"]),
            "logistic_win": evaluate_probability_calibration(sub["y_win"], sub["p_win_log"]),
            "eb_win": evaluate_probability_calibration(sub["y_win"], sub["p_win_eb"]),
            "logistic_tail": evaluate_probability_calibration(sub["y_tail_exit"], sub["p_tail_log"]),
            "eb_tail": evaluate_probability_calibration(sub["y_tail_exit"], sub["p_tail_eb"]),
            "ref_5d_5pct_hit": float(sub["ref_hit_5d_5pct"].mean()) if len(sub) else float("nan"),
            "ref_10d_5pct_hit": float(sub["ref_hit_10d_5pct"].mean()) if len(sub) else float("nan"),
            "realized_net_ret_mean": float(sub["realized_net_ret"].mean()) if len(sub) else float("nan"),
            "tail_es_empirical": float(sub[sub["y_tail_exit"] == 1]["realized_net_ret"].mean()) if (sub["y_tail_exit"] == 1).any() else float("nan"),
            "mae_tail_rate": float(sub["y_tail_mae"].mean()) if len(sub) else float("nan"),
        }

    # 5. Paired event-level D vs E comparison (same event pool, isolating pure sizing weight tilt without cash lockup!)
    paired_de_rows = []
    for rec in res_E.engine.event_records:
        ev = rec.touch_event
        if not ev.matured or ev.realized_net_ret is None:
            continue
        if rec.gate_passed and rec.prob_filter_passed and rec.sizing_trace is not None:
            w_fixed = 0.10
            w_dyn = (rec.sizing_trace.final_shares * rec.sizing_trace.entry_price_est) / 100_000.0
            paired_de_rows.append(
                {
                    "date": ev.date,
                    "symbol": ev.symbol,
                    "net_ret": float(ev.realized_net_ret),
                    "d_contrib": w_fixed * float(ev.realized_net_ret),
                    "e_contrib": w_dyn * float(ev.realized_net_ret),
                    "w_dyn": w_dyn,
                    "p_win": rec.forecast.p_win,
                    "p_fail": rec.forecast.p_fail,
                    "binding": rec.sizing_trace.binding_constraint,
                    "changed": rec.sizing_trace.changed_by_probability,
                }
            )
    df_paired = pd.DataFrame(paired_de_rows)
    paired_de_summary = {}
    if len(df_paired) >= 5:
        d_eff = float(df_paired["d_contrib"].sum() / max(len(df_paired) * 0.10, 1e-9))
        e_eff = float(df_paired["e_contrib"].sum() / max(df_paired["w_dyn"].sum(), 1e-9))
        boot_paired = block_bootstrap_diff_ci(
            df_paired["date"].tolist(),
            df_paired["d_contrib"].tolist(),
            df_paired["e_contrib"].tolist(),
            block_size=20,
            n_boot=1000,
        )
        paired_de_summary = {
            "n_paired_events": int(len(df_paired)),
            "d_return_per_unit_capital": d_eff,
            "e_return_per_unit_capital": e_eff,
            "efficiency_lift_bps": float((e_eff - d_eff) * 10000.0),
            "avg_dynamic_weight": float(df_paired["w_dyn"].mean()),
            "pct_changed_by_prob": float(df_paired["changed"].mean()),
            "binding_breakdown": df_paired["binding"].value_counts().to_dict(),
            "paired_contrib_boot": boot_paired,
        }

    # 6. Pairwise daily-return block bootstrap CIs + Benjamini-Hochberg FDR
    def _daily_ret_series(mode_key: str, s_start: str = "2016-01-01", s_end: str = "2025-12-31") -> pd.Series:
        pts = [p for p in job_outputs[mode_key]["daily_curve"] if s_start <= p[0] <= s_end]
        idx = [p[0] for p in pts]
        eq = np.array([p[1] for p in pts], dtype=float)
        r = np.zeros(len(eq), dtype=float)
        r[1:] = np.diff(eq) / np.maximum(eq[:-1], 1e-9)
        return pd.Series(r, index=idx)

    contrasts = [
        ("B1_vs_A", "A", "B1"),
        ("B2_vs_A", "A", "B2"),
        ("B3_vs_A", "A", "B3"),
        ("B4_vs_A", "A", "B4"),
        ("B5_vs_A", "A", "B5"),
        ("B6_vs_A", "A", "B6"),
        ("C_WARN_vs_C_NO_WARN", "C_NO_WARN", "C_WARN"),
        ("D_vs_C_WARN", "C_WARN", "D"),
        ("E_vs_D", "D", "E"),
        ("E_vs_E_MATCHED", "E_MATCHED", "E"),
    ]
    bootstrap_contrasts: Dict[str, Dict[str, object]] = {}
    p_vals_full = []
    for label, m_base, m_test in contrasts:
        sa = _daily_ret_series(m_base)
        sb = _daily_ret_series(m_test)
        common = sa.index.intersection(sb.index)
        ci_full = block_bootstrap_diff_ci(common.tolist(), sa.loc[common].tolist(), sb.loc[common].tolist())
        ci_full["ann_diff_pct"] = float(ci_full["diff_mean"] * 252.0 * 100.0)
        ci_full["ann_ci_low_pct"] = float(ci_full["ci_low"] * 252.0 * 100.0)
        ci_full["ann_ci_high_pct"] = float(ci_full["ci_high"] * 252.0 * 100.0)
        bootstrap_contrasts[label] = ci_full
        p_vals_full.append(ci_full["p_value"])
    q_vals = benjamini_hochberg_fdr(p_vals_full)
    for (label, _, _), qv in zip(contrasts, q_vals):
        bootstrap_contrasts[label]["fdr_q_value"] = qv

    # 7. Run Cost Stress, Small $300 Synthetic, Method 2, Hierarchical EB, Tiebreak, & Threshold Perturbations in parallel!
    print("[run_research] Running cost stress, $300 small account, Method 2, and perturbation checks in parallel...")
    sec_jobs: List[Tuple[str, Dict[str, object], bool]] = []
    for scen in ("zero_cost", "standard_5bps", "standard_20bps"):
        for m in ("A", "C_WARN", "D", "E"):
            sec_jobs.append((f"stress::{m}__{scen}", {"experiment_mode": m, "cost_scenario": scen, "initial_cash": 100_000.0}, False))
    for m in ("A", "C_WARN", "D", "E"):
        sec_jobs.append(
            (
                f"small300::{m}",
                {
                    "experiment_mode": m,
                    "cost_scenario": "small_300_synthetic",
                    "initial_cash": 300.0,
                    "max_single_weight": 0.95,
                    "fixed_position_pct": 0.50,
                    "max_gross_exposure": 0.95,
                },
                False,
            )
        )
    for m in ("A", "C_WARN", "D", "E"):
        sec_jobs.append((f"rob::method2_{m}", {"experiment_mode": m, "box_method": "quantile_channel", "cost_scenario": "standard_10bps"}, False))
    for m in ("D", "E"):
        sec_jobs.append((f"rob::eb_model_{m}", {"experiment_mode": m, "prob_model": "hierarchical_eb", "cost_scenario": "standard_10bps"}, False))
    for tb in ("optimistic", "open_proximity"):
        sec_jobs.append((f"rob::tiebreak_{tb}_E", {"experiment_mode": "E", "same_bar_tiebreak": tb, "cost_scenario": "standard_10bps"}, False))
    for tag, mult in (("tighter_minus15pct", 0.85), ("looser_plus15pct", 1.15)):
        sec_jobs.append(
            (
                f"rob::threshold_{tag}_E",
                {
                    "experiment_mode": "E",
                    "cost_scenario": "standard_10bps",
                    "f1_drift_warn": -0.15 * mult,
                    "f3_long_warn": -0.30 * mult,
                    "f3_short_warn": -0.35 * mult,
                    "f6_neg_shock_z": -1.75 * mult,
                },
                False,
            )
        )

    stress_results: Dict[str, Dict[str, object]] = {
        f"{m}__standard_10bps": summaries[m]["full"] for m in ("A", "C_WARN", "D", "E")
    }
    small_300: Dict[str, Dict[str, object]] = {}
    robustness: Dict[str, Dict[str, object]] = {
        "tiebreak_conservative_E": summaries["E"]["full"],
    }

    with ProcessPoolExecutor(max_workers=4, initializer=_init_worker) as pool:
        for key, out in pool.map(_run_job, sec_jobs):
            prefix, subkey = key.split("::", 1)
            if prefix == "stress":
                stress_results[subkey] = out["full"]
            elif prefix == "small300":
                s300 = dict(out["full"])
                fc300 = out["funnel"]
                elig = max(fc300["prob_filter_passed"], 1)
                s300["funnel"] = fc300
                s300["unexecutable_pct_of_eligible"] = float(fc300["rejected_fee_or_size_zero"] / elig)
                small_300[subkey] = s300
            elif prefix == "rob":
                robustness[subkey] = out["full"]

    # 8. Yearly breakdown & Bull/Bear regime breakdown (SPY > / <= 200d SMA) for A, C_WARN, D, E, E_MATCHED
    spy_df = pd.DataFrame(
        [{"date": d, "spy": bars_by_date[d]["SPY"].close} for d in dates if "SPY" in bars_by_date[d]]
    )
    spy_df["sma200"] = spy_df["spy"].rolling(200).mean()
    spy_regime_map = {
        row["date"]: ("BULL" if pd.notna(row["sma200"]) and row["spy"] >= row["sma200"] else "BEAR")
        for _, row in spy_df.iterrows()
    }

    res_map = {"A": res_A, "C_WARN": res_C_WARN, "D": res_D, "E": res_E, "E_MATCHED": res_em}
    yearly_table: Dict[str, List[Dict[str, object]]] = {}
    regime_table: Dict[str, Dict[str, Dict[str, object]]] = {}
    for m, robj in res_map.items():
        yearly_table[m] = []
        for yr in range(2016, 2026):
            ys = summarize_portfolio(robj, f"{yr}-01-01", f"{yr}-12-31")
            ys["year"] = yr
            yearly_table[m].append(ys)

        pts = robj.daily_curve
        eq = np.array([p.equity for p in pts], dtype=float)
        r_daily = np.zeros(len(pts))
        r_daily[1:] = np.diff(eq) / np.maximum(eq[:-1], 1e-9)
        regime_table[m] = {}
        for reg in ("BULL", "BEAR"):
            mask = np.array([spy_regime_map.get(p.date, "BULL") == reg for p in pts])
            r_sub = r_daily[mask]
            tr_sub = [t for t in robj.trades if spy_regime_map.get(t.entry_fill_date, "BULL") == reg]
            ann_r = float(np.mean(r_sub) * 252.0) if len(r_sub) else 0.0
            ann_v = float(np.std(r_sub, ddof=1) * np.sqrt(252.0)) if len(r_sub) > 1 else 0.0
            regime_table[m][reg] = {
                "n_days": int(np.sum(mask)),
                "n_trades": len(tr_sub),
                "ann_return": ann_r,
                "sharpe": float(ann_r / ann_v) if ann_v > 1e-12 else 0.0,
                "trade_net_expectancy": float(np.mean([t.net_ret for t in tr_sub])) if tr_sub else 0.0,
                "trade_win_rate": float(np.mean([1.0 if t.net_ret > 0 else 0.0 for t in tr_sub])) if tr_sub else 0.0,
            }

    # 9. Extract concrete real empirical failure cases from E (and C_WARN if E has few trades)
    worst_trades_e = sorted(res_E.trades, key=lambda t: t.net_ret)[:8]
    worst_trades_c = sorted(res_C_WARN.trades, key=lambda t: t.net_ret)[:8]
    failure_cases_e = [asdict(t) for t in worst_trades_e]
    failure_cases_c = [asdict(t) for t in worst_trades_c]

    # 10. Error taxonomy counts across loose pool
    error_taxonomy = df_events["error_category"].value_counts().to_dict()
    same_bar_conflict_rate = float(df_events["same_bar_conflict"].mean()) if len(df_events) else 0.0

    # 11. Generate 5 deterministic replay transcripts
    replay_transcripts = generate_replay_case_transcripts()

    payload = {
        "protocol_version": "v1.0.2-dev-bugfix",
        "git_sha": git_sha,
        "dataset_meta": meta,
        "splits": SPLITS,
        "identification_layer": {
            "mature_touch_events_full": int(len(df_events)),
            "effective_events_full": n_eff_full,
            "effective_events_holdout": n_eff_ho,
            "same_bar_conflict_rate": same_bar_conflict_rate,
            "error_taxonomy": error_taxonomy,
            "survival_and_lead_time": survival_lead,
            "funnel_A": res_A.engine.funnel_counts,
            "funnel_C_WARN": res_C_WARN.engine.funnel_counts,
            "funnel_D": res_D.engine.funnel_counts,
            "funnel_E": res_E.engine.funnel_counts,
        },
        "prediction_layer": {
            "single_factor_diagnostics": factor_diag,
            "warning_event_tradeoff": warning_event_tradeoff,
            "calibration": cal_eval,
        },
        "portfolio_layer": {
            "summaries_by_split": summaries,
            "spy_benchmark": spy_bench,
            "e_matched_exposure_scale": scale_matched,
            "paired_d_vs_e": paired_de_summary,
            "bootstrap_contrasts_full": bootstrap_contrasts,
            "cost_stress": stress_results,
            "small_300_synthetic": small_300,
            "robustness": robustness,
            "yearly": yearly_table,
            "regime_bull_bear": regime_table,
            "empirical_failure_cases_E": failure_cases_e,
            "empirical_failure_cases_C_WARN": failure_cases_c,
        },
        "replay_cases": replay_transcripts,
    }

    out_json = os.path.join(REPORTS_DIR, "aggregate_results.json")
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, default=str)
    print(f"[run_research] Saved aggregate results to {out_json}")


def run_stage_primary() -> str:
    """Run primary ladder A..E, E_MATCHED, Layer 1/2 diagnostics, bootstrap CIs, yearly/regime, and save checkpoint."""
    import pickle

    os.makedirs(REPORTS_DIR, exist_ok=True)
    dates, bars_by_date, meta = load_research_panel()
    git_sha = _git_sha()
    print(f"[run_research:primary] Panel ready ({meta['loaded_equities']} equities, {meta['trading_days']} days), git={git_sha}")

    modes_primary = [
        "A", "B1", "B2", "B3", "B4", "B5", "B6", "B6_ALT",
        "C_NO_WARN", "C_WARN",
        "C_LOO_F1", "C_LOO_F2", "C_LOO_F3", "C_LOO_F4", "C_LOO_F5", "C_LOO_F6",
        "D", "E",
    ]
    primary_jobs = [
        (m, {"experiment_mode": m, "cost_scenario": "standard_10bps", "initial_cash": 100_000.0}, m in ("A", "C_WARN", "D", "E"))
        for m in modes_primary
    ]
    job_outputs: Dict[str, Dict[str, object]] = {}
    with ProcessPoolExecutor(max_workers=4, initializer=_init_worker) as pool:
        for key, out in pool.map(_run_job, primary_jobs):
            job_outputs[key] = out
            full_s = out["full"]
            print(
                f"  [{key:10s}] trades={full_s['n_trades']:4d} net={full_s['net_return']*100:+6.2f}% "
                f"CAGR={full_s['cagr']*100:+5.2f}% Sharpe={full_s['sharpe']:+5.2f} "
                f"MaxDD={full_s['max_dd']*100:+6.2f}% Exp={full_s['avg_exposure']*100:4.1f}% "
                f"EV={full_s['expectancy_net']*100:+5.2f}%"
            )

    summaries: Dict[str, Dict[str, Dict[str, object]]] = {m: job_outputs[m]["splits"] for m in modes_primary}
    res_A: BacktestResult = job_outputs["A"]["full_res"]
    res_C_WARN: BacktestResult = job_outputs["C_WARN"]["full_res"]
    res_D: BacktestResult = job_outputs["D"]["full_res"]
    res_E: BacktestResult = job_outputs["E"]["full_res"]

    exp_d = max(float(summaries["D"]["full"]["avg_exposure"]), 1e-4)
    exp_e = float(summaries["E"]["full"]["avg_exposure"])
    scale_matched = float(np.clip(exp_e / exp_d, 0.10, 1.50))
    cfg_em = StrategyConfig(
        experiment_mode="E_MATCHED",
        cost_scenario="standard_10bps",
        initial_cash=100_000.0,
        exposure_scale=scale_matched,
    )
    res_em = run_portfolio_backtest(dates, bars_by_date, cfg_em, "2016-01-01", "2025-12-31")
    summaries["E_MATCHED"] = {
        sp: summarize_portfolio(res_em, s_start, s_end) for sp, (s_start, s_end) in SPLITS.items()
    }
    job_outputs["E_MATCHED"] = {
        "splits": summaries["E_MATCHED"],
        "full": summaries["E_MATCHED"]["full"],
        "daily_curve": [(p.date, p.equity, p.spy_close) for p in res_em.daily_curve],
    }
    em_f = summaries["E_MATCHED"]["full"]
    print(
        f"  [{'E_MATCHED':10s}] trades={em_f['n_trades']:4d} net={em_f['net_return']*100:+6.2f}% "
        f"CAGR={em_f['cagr']*100:+5.2f}% Sharpe={em_f['sharpe']:+5.2f} "
        f"MaxDD={em_f['max_dd']*100:+6.2f}% Exp={em_f['avg_exposure']*100:4.1f}% (scale={scale_matched:.2f})"
    )

    spy_bench = {sp: summarize_spy_benchmark(res_A.daily_curve, s_start, s_end) for sp, (s_start, s_end) in SPLITS.items()}
    df_events = extract_event_dataframe(res_E.engine.event_records)
    print(f"[run_research:primary] Mature touch events in loose pool (2016-2025): {len(df_events)}")
    n_eff_full = compute_effective_event_count(df_events["date"].tolist(), df_events["box_id"].tolist())
    n_eff_ho = compute_effective_event_count(
        df_events[df_events["date"] >= "2023-01-01"]["date"].tolist(),
        df_events[df_events["date"] >= "2023-01-01"]["box_id"].tolist(),
    )
    survival_lead = evaluate_box_survival_and_lead_time(res_E.engine)
    factor_diag = analyze_single_factors(df_events)

    warn_mask = df_events["early_warning_active"] == True
    warn_events = df_events[warn_mask]
    unwarn_events = df_events[~warn_mask]
    warning_event_tradeoff = {
        "n_warned_touches": int(len(warn_events)),
        "n_unwarned_touches": int(len(unwarn_events)),
        "warned_fail_rate": float(warn_events["y_fail"].mean()) if len(warn_events) else float("nan"),
        "unwarned_fail_rate": float(unwarn_events["y_fail"].mean()) if len(unwarn_events) else float("nan"),
        "warned_win_rate": float(warn_events["y_win"].mean()) if len(warn_events) else float("nan"),
        "missed_winner_count": int(warn_events["y_win"].sum()),
        "avoided_failure_count": int(warn_events["y_fail"].sum()),
        "warned_avg_net_ret": float(warn_events["realized_net_ret"].mean()) if len(warn_events) else float("nan"),
        "unwarned_avg_net_ret": float(unwarn_events["realized_net_ret"].mean()) if len(unwarn_events) else float("nan"),
        "missed_winner_avg_ret": float(warn_events[warn_events["y_win"] == 1]["realized_net_ret"].mean()) if (warn_events["y_win"] == 1).any() else 0.0,
        "avoided_loss_avg_ret": float(warn_events[warn_events["y_fail"] == 1]["realized_net_ret"].mean()) if (warn_events["y_fail"] == 1).any() else 0.0,
    }

    cal_eval: Dict[str, Dict[str, object]] = {}
    for sp, (s_start, s_end) in SPLITS.items():
        sub = df_events[(df_events["date"] >= s_start) & (df_events["date"] <= s_end) & (~df_events["cold_start"])]
        cal_eval[sp] = {
            "n_scored": int(len(sub)),
            "logistic_fail": evaluate_probability_calibration(sub["y_fail"], sub["p_fail_log"]),
            "eb_fail": evaluate_probability_calibration(sub["y_fail"], sub["p_fail_eb"]),
            "logistic_win": evaluate_probability_calibration(sub["y_win"], sub["p_win_log"]),
            "eb_win": evaluate_probability_calibration(sub["y_win"], sub["p_win_eb"]),
            "logistic_tail": evaluate_probability_calibration(sub["y_tail_exit"], sub["p_tail_log"]),
            "eb_tail": evaluate_probability_calibration(sub["y_tail_exit"], sub["p_tail_eb"]),
            "ref_5d_5pct_hit": float(sub["ref_hit_5d_5pct"].mean()) if len(sub) else float("nan"),
            "ref_10d_5pct_hit": float(sub["ref_hit_10d_5pct"].mean()) if len(sub) else float("nan"),
            "realized_net_ret_mean": float(sub["realized_net_ret"].mean()) if len(sub) else float("nan"),
            "tail_es_empirical": float(sub[sub["y_tail_exit"] == 1]["realized_net_ret"].mean()) if (sub["y_tail_exit"] == 1).any() else float("nan"),
            "mae_tail_rate": float(sub["y_tail_mae"].mean()) if len(sub) else float("nan"),
        }

    paired_de_rows = []
    for rec in res_E.engine.event_records:
        ev = rec.touch_event
        if not ev.matured or ev.realized_net_ret is None:
            continue
        if rec.gate_passed and rec.prob_filter_passed and rec.sizing_trace is not None:
            w_fixed = 0.10
            w_dyn = (rec.sizing_trace.final_shares * rec.sizing_trace.entry_price_est) / 100_000.0
            paired_de_rows.append(
                {
                    "date": ev.date,
                    "symbol": ev.symbol,
                    "net_ret": float(ev.realized_net_ret),
                    "d_contrib": w_fixed * float(ev.realized_net_ret),
                    "e_contrib": w_dyn * float(ev.realized_net_ret),
                    "w_dyn": w_dyn,
                    "p_win": rec.forecast.p_win,
                    "p_fail": rec.forecast.p_fail,
                    "binding": rec.sizing_trace.binding_constraint,
                    "changed": rec.sizing_trace.changed_by_probability,
                }
            )
    df_paired = pd.DataFrame(paired_de_rows)
    paired_de_summary = {}
    if len(df_paired) >= 5:
        d_eff = float(df_paired["d_contrib"].sum() / max(len(df_paired) * 0.10, 1e-9))
        e_eff = float(df_paired["e_contrib"].sum() / max(df_paired["w_dyn"].sum(), 1e-9))
        boot_paired = block_bootstrap_diff_ci(
            df_paired["date"].tolist(),
            df_paired["d_contrib"].tolist(),
            df_paired["e_contrib"].tolist(),
            block_size=20,
            n_boot=1000,
        )
        paired_de_summary = {
            "n_paired_events": int(len(df_paired)),
            "d_return_per_unit_capital": d_eff,
            "e_return_per_unit_capital": e_eff,
            "efficiency_lift_bps": float((e_eff - d_eff) * 10000.0),
            "avg_dynamic_weight": float(df_paired["w_dyn"].mean()),
            "pct_changed_by_prob": float(df_paired["changed"].mean()),
            "binding_breakdown": df_paired["binding"].value_counts().to_dict(),
            "paired_contrib_boot": boot_paired,
        }

    def _daily_ret_series(mode_key: str, s_start: str = "2016-01-01", s_end: str = "2025-12-31") -> pd.Series:
        pts = [p for p in job_outputs[mode_key]["daily_curve"] if s_start <= p[0] <= s_end]
        idx = [p[0] for p in pts]
        eq = np.array([p[1] for p in pts], dtype=float)
        r = np.zeros(len(eq), dtype=float)
        r[1:] = np.diff(eq) / np.maximum(eq[:-1], 1e-9)
        return pd.Series(r, index=idx)

    contrasts = [
        ("B1_vs_A", "A", "B1"),
        ("B2_vs_A", "A", "B2"),
        ("B3_vs_A", "A", "B3"),
        ("B4_vs_A", "A", "B4"),
        ("B5_vs_A", "A", "B5"),
        ("B6_vs_A", "A", "B6"),
        ("C_WARN_vs_C_NO_WARN", "C_NO_WARN", "C_WARN"),
        ("D_vs_C_WARN", "C_WARN", "D"),
        ("E_vs_D", "D", "E"),
        ("E_vs_E_MATCHED", "E_MATCHED", "E"),
    ]
    bootstrap_contrasts: Dict[str, Dict[str, object]] = {}
    p_vals_full = []
    for label, m_base, m_test in contrasts:
        sa = _daily_ret_series(m_base)
        sb = _daily_ret_series(m_test)
        common = sa.index.intersection(sb.index)
        ci_full = block_bootstrap_diff_ci(common.tolist(), sa.loc[common].tolist(), sb.loc[common].tolist())
        ci_full["ann_diff_pct"] = float(ci_full["diff_mean"] * 252.0 * 100.0)
        ci_full["ann_ci_low_pct"] = float(ci_full["ci_low"] * 252.0 * 100.0)
        ci_full["ann_ci_high_pct"] = float(ci_full["ci_high"] * 252.0 * 100.0)
        bootstrap_contrasts[label] = ci_full
        p_vals_full.append(ci_full["p_value"])
    q_vals = benjamini_hochberg_fdr(p_vals_full)
    for (label, _, _), qv in zip(contrasts, q_vals):
        bootstrap_contrasts[label]["fdr_q_value"] = qv

    spy_df = pd.DataFrame(
        [{"date": d, "spy": bars_by_date[d]["SPY"].close} for d in dates if "SPY" in bars_by_date[d]]
    )
    spy_df["sma200"] = spy_df["spy"].rolling(200).mean()
    spy_regime_map = {
        row["date"]: ("BULL" if pd.notna(row["sma200"]) and row["spy"] >= row["sma200"] else "BEAR")
        for _, row in spy_df.iterrows()
    }

    res_map = {"A": res_A, "C_WARN": res_C_WARN, "D": res_D, "E": res_E, "E_MATCHED": res_em}
    yearly_table: Dict[str, List[Dict[str, object]]] = {}
    regime_table: Dict[str, Dict[str, Dict[str, object]]] = {}
    for m, robj in res_map.items():
        yearly_table[m] = []
        for yr in range(2016, 2026):
            ys = summarize_portfolio(robj, f"{yr}-01-01", f"{yr}-12-31")
            ys["year"] = yr
            yearly_table[m].append(ys)
        pts = robj.daily_curve
        eq = np.array([p.equity for p in pts], dtype=float)
        r_daily = np.zeros(len(pts))
        r_daily[1:] = np.diff(eq) / np.maximum(eq[:-1], 1e-9)
        regime_table[m] = {}
        for reg in ("BULL", "BEAR"):
            mask = np.array([spy_regime_map.get(p.date, "BULL") == reg for p in pts])
            r_sub = r_daily[mask]
            tr_sub = [t for t in robj.trades if spy_regime_map.get(t.entry_fill_date, "BULL") == reg]
            ann_r = float(np.mean(r_sub) * 252.0) if len(r_sub) else 0.0
            ann_v = float(np.std(r_sub, ddof=1) * np.sqrt(252.0)) if len(r_sub) > 1 else 0.0
            regime_table[m][reg] = {
                "n_days": int(np.sum(mask)),
                "n_trades": len(tr_sub),
                "ann_return": ann_r,
                "sharpe": float(ann_r / ann_v) if ann_v > 1e-12 else 0.0,
                "trade_net_expectancy": float(np.mean([t.net_ret for t in tr_sub])) if tr_sub else 0.0,
                "trade_win_rate": float(np.mean([1.0 if t.net_ret > 0 else 0.0 for t in tr_sub])) if tr_sub else 0.0,
            }

    payload_primary = {
        "protocol_version": "v1.0.3-spec-bugfix",
        "git_sha": git_sha,
        "dataset_meta": meta,
        "splits": SPLITS,
        "identification_layer": {
            "mature_touch_events_full": int(len(df_events)),
            "effective_events_full": n_eff_full,
            "effective_events_holdout": n_eff_ho,
            "same_bar_conflict_rate": float(df_events["same_bar_conflict"].mean()) if len(df_events) else 0.0,
            "error_taxonomy": df_events["error_category"].value_counts().to_dict(),
            "survival_and_lead_time": survival_lead,
            "funnel_A": res_A.engine.funnel_counts,
            "funnel_C_WARN": res_C_WARN.engine.funnel_counts,
            "funnel_D": res_D.engine.funnel_counts,
            "funnel_E": res_E.engine.funnel_counts,
        },
        "prediction_layer": {
            "single_factor_diagnostics": factor_diag,
            "warning_event_tradeoff": warning_event_tradeoff,
            "calibration": cal_eval,
        },
        "portfolio_layer": {
            "summaries_by_split": summaries,
            "spy_benchmark": spy_bench,
            "e_matched_exposure_scale": scale_matched,
            "paired_d_vs_e": paired_de_summary,
            "bootstrap_contrasts_full": bootstrap_contrasts,
            "yearly": yearly_table,
            "regime_bull_bear": regime_table,
            "empirical_failure_cases_E": [asdict(t) for t in sorted(res_E.trades, key=lambda t: t.net_ret)[:8]],
            "empirical_failure_cases_C_WARN": [asdict(t) for t in sorted(res_C_WARN.trades, key=lambda t: t.net_ret)[:8]],
        },
        "replay_cases": generate_replay_case_transcripts(),
    }

    ckpt = os.path.join(ROOT_DIR, "data_cache", "primary_checkpoint.pkl")
    with open(ckpt, "wb") as f:
        pickle.dump(payload_primary, f)
    print(f"[run_research:primary] Checkpoint saved to {ckpt}")
    return ckpt


def run_stage_stress() -> None:
    """Run cost stress (0/5/10/20 bps) and synthetic $300 small-account stress (16 jobs)."""
    import pickle

    ckpt = os.path.join(ROOT_DIR, "data_cache", "primary_checkpoint.pkl")
    with open(ckpt, "rb") as f:
        payload = pickle.load(f)
    summaries = payload["portfolio_layer"]["summaries_by_split"]

    print("[run_research:stress] Running cost stress and $300 small-account stress (16 jobs)...")
    jobs: List[Tuple[str, Dict[str, object], bool]] = []
    for scen in ("zero_cost", "standard_5bps", "standard_20bps"):
        for m in ("A", "C_WARN", "D", "E"):
            jobs.append((f"stress::{m}__{scen}", {"experiment_mode": m, "cost_scenario": scen, "initial_cash": 100_000.0}, False))
    for m in ("A", "C_WARN", "D", "E"):
        jobs.append(
            (
                f"small300::{m}",
                {
                    "experiment_mode": m,
                    "cost_scenario": "small_300_synthetic",
                    "initial_cash": 300.0,
                    "max_single_weight": 0.95,
                    "fixed_position_pct": 0.50,
                    "max_gross_exposure": 0.95,
                },
                False,
            )
        )

    stress_results: Dict[str, Dict[str, object]] = {
        f"{m}__standard_10bps": summaries[m]["full"] for m in ("A", "C_WARN", "D", "E")
    }
    small_300: Dict[str, Dict[str, object]] = {}

    with ProcessPoolExecutor(max_workers=4, initializer=_init_worker) as pool:
        for key, out in pool.map(_run_job, jobs):
            prefix, subkey = key.split("::", 1)
            fs = out["full"]
            print(f"  [{key:32s}] trades={fs['n_trades']:4d} net={fs['net_return']*100:+6.2f}% Sharpe={fs['sharpe']:+5.2f} MaxDD={fs['max_dd']*100:+6.2f}%")
            if prefix == "stress":
                stress_results[subkey] = fs
            elif prefix == "small300":
                s300 = dict(fs)
                fc300 = out["funnel"]
                elig = max(fc300["prob_filter_passed"], 1)
                s300["funnel"] = fc300
                s300["unexecutable_pct_of_eligible"] = float(fc300["rejected_fee_or_size_zero"] / elig)
                small_300[subkey] = s300

    payload["portfolio_layer"]["cost_stress"] = stress_results
    payload["portfolio_layer"]["small_300_synthetic"] = small_300
    with open(ckpt, "wb") as f:
        pickle.dump(payload, f)
    print(f"[run_research:stress] Updated checkpoint {ckpt}")


def run_stage_robustness() -> None:
    """Run Method 2, Hierarchical EB, same-bar tiebreak, and +-15% threshold perturbations (10 jobs) and write final JSON."""
    import pickle

    ckpt = os.path.join(ROOT_DIR, "data_cache", "primary_checkpoint.pkl")
    with open(ckpt, "rb") as f:
        payload = pickle.load(f)
    summaries = payload["portfolio_layer"]["summaries_by_split"]

    print("[run_research:robustness] Running Method 2, EB model, tiebreak, and +-15% perturbations (10 jobs)...")
    jobs: List[Tuple[str, Dict[str, object], bool]] = []
    for m in ("A", "C_WARN", "D", "E"):
        jobs.append((f"rob::method2_{m}", {"experiment_mode": m, "box_method": "quantile_channel", "cost_scenario": "standard_10bps"}, False))
    for m in ("D", "E"):
        jobs.append((f"rob::eb_model_{m}", {"experiment_mode": m, "prob_model": "hierarchical_eb", "cost_scenario": "standard_10bps"}, False))
    for tb in ("optimistic", "open_proximity"):
        jobs.append((f"rob::tiebreak_{tb}_E", {"experiment_mode": "E", "same_bar_tiebreak": tb, "cost_scenario": "standard_10bps"}, False))
    for tag, mult in (("tighter_minus15pct", 0.85), ("looser_plus15pct", 1.15)):
        jobs.append(
            (
                f"rob::threshold_{tag}_E",
                {
                    "experiment_mode": "E",
                    "cost_scenario": "standard_10bps",
                    "f1_drift_warn": -0.15 * mult,
                    "f3_long_warn": -0.30 * mult,
                    "f3_short_warn": -0.35 * mult,
                    "f6_neg_shock_z": -1.75 * mult,
                },
                False,
            )
        )

    robustness: Dict[str, Dict[str, object]] = {
        "tiebreak_conservative_E": summaries["E"]["full"],
    }
    with ProcessPoolExecutor(max_workers=4, initializer=_init_worker) as pool:
        for key, out in pool.map(_run_job, jobs):
            _, subkey = key.split("::", 1)
            fs = out["full"]
            print(f"  [{key:32s}] trades={fs['n_trades']:4d} net={fs['net_return']*100:+6.2f}% Sharpe={fs['sharpe']:+5.2f} MaxDD={fs['max_dd']*100:+6.2f}%")
            robustness[subkey] = fs

    payload["portfolio_layer"]["robustness"] = robustness
    out_json = os.path.join(REPORTS_DIR, "aggregate_results.json")
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, default=str)
    print(f"[run_research:robustness] Saved complete aggregate results to {out_json}")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--stage", choices=("primary", "stress", "robustness", "all"), default="all")
    args = parser.parse_args()
    if args.stage in ("primary", "all"):
        run_stage_primary()
    if args.stage in ("stress", "all"):
        run_stage_stress()
    if args.stage in ("robustness", "all"):
        run_stage_robustness()
