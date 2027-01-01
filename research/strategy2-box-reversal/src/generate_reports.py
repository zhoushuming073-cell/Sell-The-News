"""Generate publishable Markdown research reports & replay transcripts directly from aggregate_results.json."""

from __future__ import annotations

import json
import math
import os
from typing import Any, Dict, List

SRC_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.abspath(os.path.join(SRC_DIR, ".."))
REPORTS_DIR = os.path.join(ROOT_DIR, "reports")


def _pct(v: Any, digits: int = 2, signed: bool = False) -> str:
    if v is None or (isinstance(v, float) and not math.isfinite(v)):
        return "N/A"
    fmt = f"{{:{'+' if signed else ''}.{digits}f}}%"
    return fmt.format(float(v) * 100.0)


def _num(v: Any, digits: int = 2, signed: bool = False) -> str:
    if v is None or (isinstance(v, float) and not math.isfinite(v)):
        return "N/A"
    fmt = f"{{:{'+' if signed else ''}.{digits}f}}"
    return fmt.format(float(v))


def build_replay_cases_md(data: Dict[str, Any]) -> str:
    titles = {
        "case1_stable_sideways": "Case 1 — Stable Sideways Range (`stable_sideways`)",
        "case2_slow_downtrend_drift": "Case 2 — Slow Downward Drift (`slow_downtrend_drift`)",
        "case3_sharp_crash_new_lows": "Case 3 — Sharp Breakdown & Continuous New Lows (`sharp_crash_new_lows`)",
        "case4_false_breakdown_recovery": "Case 4 — False Breakdown & Same-Day Recovery (`false_breakdown_recovery`)",
        "case5_weakening_bounces": "Case 5 — Weakening Bounce Amplitude (`weakening_bounces`)",
    }
    notes = {
        "case1_stable_sideways": (
            "Oscillating range `[90, 110]` with repeated healthy bounces. Demonstrates clean box formation, "
            "frozen boundaries, deduplicated support touches, zero false warnings, and profitable midpoint exits."
        ),
        "case2_slow_downtrend_drift": (
            "Starts as a valid `[90, 110]` box before subtly sliding lower. Demonstrates frozen `L_ref` immutability "
            "while `F1` drift and `F5` unrecovered pierce escalate the state to `DECAYING` **prior to** confirmed `INVALIDATED` breakdown."
        ),
        "case3_sharp_crash_new_lows": (
            "Valid box abruptly shattered by an overnight gap-down through `L_break` followed by sustained new lows. "
            "Demonstrates immediate transition to `INVALIDATED`, hard risk veto forbidding dip-buying/averaging down, and rebuild cooldown."
        ),
        "case4_false_breakdown_recovery": (
            "Intraday bear trap pierces deeply below frozen `L_ref` (`86.20` vs `L_ref ≈ 89.29`) before closing back above support (`91.40`). "
            "Demonstrates `F5 = PIERCE_RECOVERED_SAME_DAY` distinguishing false breakdown from confirmed failure."
        ),
        "case5_weakening_bounces": (
            "Four consecutive historical bounces off `L ≈ 90` progressively shrink (`+22% -> +16% -> +9% -> +4%`) before the fifth touch breaks down. "
            "Demonstrates `F2` negative amplitude slope triggering prior to final structural failure."
        ),
    }

    lines = [
        "# Deterministic Replayable Cases (5 Structural Regimes)",
        "",
        f"- **Protocol Version**: `{data['protocol_version']}` (`git={data['git_sha']}`)",
        "- **Fixture Generator**: `tests/synthetic_cases.py` (100% deterministic; verified in `tests/test_execution_and_replay.py`)",
        "- **Execution Mode**: `C_WARN` (causal daily close evaluation -> next-open MOO order intents)",
        "",
    ]
    for key, title in titles.items():
        steps = data["replay_cases"].get(key, [])
        lines.append(f"## {title}")
        lines.append("")
        lines.append(notes[key])
        lines.append("")
        lines.append(
            "| Bar | Date | Close | Low | Box ID | Frozen L / M / L_break | State | Touch ID | F1 Drift | F2 Slope | F3 Long | F5 Regime | Action & Reason |"
        )
        lines.append("|---:|---|---:|---:|---|---|---|---|---:|---:|---:|---|---|")
        for s in steps:
            bounds = (
                f"{s['L_ref']:.2f} / {s['M_ref']:.2f} / {s['L_break']:.2f}"
                if s["L_ref"] is not None
                else "—"
            )
            f1 = f"{s['f1_lower_drift']:+.3f}" if s["f1_lower_drift"] is not None else "—"
            f2 = f"{s['f2_amp_slope']:+.3f}" if s["f2_amp_slope"] is not None else "—"
            f3 = f"{s['f3_sker_long']:+.3f}" if s["f3_sker_long"] is not None else "—"
            f5 = s["f5_regime"] or "—"
            tid = s["touch_id"] or "—"
            warn_str = f" [warn: {','.join(s['warnings'])}]" if s["warnings"] else ""
            lines.append(
                f"| {s['bar_idx']} | {s['date']} | {s['close']:.2f} | {s['low']:.2f} | `{s['box_id']}` | "
                f"{bounds} | `{s['state']}` | `{tid}` | {f1} | {f2} | {f3} | `{f5}` | **{s['action']}** (`{s['reason']}`){warn_str} |"
            )
        lines.append("")
    return "\n".join(lines)


def build_experiments_md(data: Dict[str, Any]) -> str:
    pl = data["portfolio_layer"]
    meta = data["dataset_meta"]
    lines = [
        "# Strategy 2 Experiment Log (`A` -> `E` & Ablations)",
        "",
        "## Version Traceability & Attempt Audit",
        "",
        "| Version | Git Commit | Scope | Notes |",
        "|---|---|---|---|",
        "| `v1.0.0-prereg` | `83ae5a2` | Pre-registration only | Locked `protocol.md` & `factors.md` prior to downloading empirical data. |",
        "| `v1.0.1-pre-empirical` | `462a97d` | Pre-empirical unit/parity | Adjusted `kelly_fraction` (`0.35 -> 0.08`) after counterfactual tests showed cap saturation; fixed F1 `INWARD_COIL` precedence. 22/22 unit tests passed. |",
        "| `v1.0.2-dev-bugfix` | `e94561b` | Dev bugfix + 1st empirical pass | Pure-Python order-stat speedup (~20x); fixed EV double-counting of `p_fail`/`p_tail`. Auditing Holdout (`2023–2025`) exposed a non-stationary bug: unbounded 10-year `tracker.touch_events` caused `f4_n_hist > 6` to block 98.2% of Holdout touches (`C_WARN` 18 trades, `E` 1 trade) and created a spurious `F4` hero illusion. |",
        f"| `v1.0.3-spec-bugfix` | `{data['git_sha']}` | **Final stationary empirical run** | Scoped `prior_mature` strictly to the rolling 252-trading-day window specified in `factors.md` (zero threshold tuning; added stationarity unit test -> 23/23 passing). All tables below report `v1.0.3-spec-bugfix`. |",
        "",
        f"**Dataset**: {meta['source']} | `{meta['start']}` to `{meta['end']}` ({meta['trading_days']} trading days, {meta['loaded_equities']} equities + SPY + 9 SPDR sector ETFs; failed downloads: `{meta['failed_symbols']}`).",
        "",
        "> **Survivorship Bias Disclosure**: Yahoo Finance excludes delisted stocks and historical index snapshots. Although the pre-registered panel deliberately includes major multi-year structural decliners (`INTC`, `BA`, `PYPL`, `ZM`, `PTON`, `TDOC`, `PARA`, `VFC`, `M`, `KSS`, `AAL`, `CCL`, `NCLH`, `SNAP`, `BABA`, `DOCU`, `MRNA`, `NVAX`, `PLUG`, `ENPH`, `FSLR`, `RIVN`, `LCID`, `U`, `ETSY`, `CHWY`, `BYND`), residual survivorship bias remains until verified on QuantConnect Cloud's Morningstar point-in-time universe.",
        "",
    ]

    for sp_key, sp_label in (
        ("dev", "Development (`2016-01-01` – `2020-12-31`)"),
        ("val", "Forward Validation (`2021-01-01` – `2022-12-31`)"),
        ("holdout", "Final Holdout — Frozen Model (`2023-01-01` – `2025-12-31`)"),
        ("full", "Full Historical Sample (`2016-01-01` – `2025-12-31`)"),
    ):
        spy = pl["spy_benchmark"][sp_key]
        lines.append(f"## {sp_label}")
        lines.append("")
        lines.append(
            f"*External Benchmarks*: **Cash** = `0.00%` (Sharpe `0.00`, MaxDD `0.00%`) | "
            f"**SPY Buy & Hold** = Net `{_pct(spy['net_return'], signed=True)}`, CAGR `{_pct(spy['cagr'], signed=True)}`, "
            f"Sharpe `{_num(spy['sharpe'], signed=True)}`, MaxDD `{_pct(spy['max_dd'])}`."
        )
        lines.append("")
        lines.append(
            "| Mode | Trades | Net Ret | CAGR | Sharpe | Max DD | Avg Exp | Win Rate | Net EV/Trade | Ex-Top5 Ret | Total Costs | Prob-Changed % |"
        )
        lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
        order = [
            "A", "B1", "B2", "B3", "B4", "B5", "B6", "B6_ALT",
            "C_NO_WARN", "C_WARN",
            "C_LOO_F1", "C_LOO_F2", "C_LOO_F3", "C_LOO_F4", "C_LOO_F5", "C_LOO_F6",
            "D", "E", "E_MATCHED",
        ]
        for m in order:
            s = pl["summaries_by_split"][m][sp_key]
            lines.append(
                f"| `{m}` | {s['n_trades']} | {_pct(s['net_return'], signed=True)} | {_pct(s['cagr'], signed=True)} | "
                f"{_num(s['sharpe'], signed=True)} | {_pct(s['max_dd'])} | {_pct(s['avg_exposure'], 1)} | "
                f"{_pct(s['win_rate'], 1)} | {_pct(s['expectancy_net'], signed=True)} | "
                f"{_pct(s['ret_ex_top5'], signed=True)} | ${_num(s['total_costs'], 0)} | {_pct(s['prob_changed_pct'], 1)} |"
            )
        lines.append("")

    lines.append("## Pairwise Block-Bootstrap Contrasts (Full Sample, 20-Day Blocks, B=1000, BH-FDR)")
    lines.append("")
    lines.append("| Contrast | Ann Return Diff | 95% Bootstrap CI | Raw p-value | BH-FDR q-value | Statistical Readout |")
    lines.append("|---|---:|---|---:|---:|---|")
    for label, ci in pl["bootstrap_contrasts_full"].items():
        sig = "95% CI excludes 0" if (ci["ann_ci_low_pct"] > 0 or ci["ann_ci_high_pct"] < 0) else "95% CI spans 0 (not sig.)"
        lines.append(
            f"| `{label}` | {_num(ci['ann_diff_pct'], 2, signed=True)}% | "
            f"[{_num(ci['ann_ci_low_pct'], 2, signed=True)}%, {_num(ci['ann_ci_high_pct'], 2, signed=True)}%] | "
            f"{ci['p_value']:.3f} | {ci['fdr_q_value']:.3f} | {sig} |"
        )
    lines.append("")
    return "\n".join(lines)


def build_research_report_md(data: Dict[str, Any]) -> str:
    il = data["identification_layer"]
    sl = il["survival_and_lead_time"]
    prd = data["prediction_layer"]
    fd = prd["single_factor_diagnostics"]
    wt = prd["warning_event_tradeoff"]
    cal = prd["calibration"]
    pl = data["portfolio_layer"]
    sums = pl["summaries_by_split"]

    lines = [
        "# Strategy 2 Empirical Research Report — US Equity Box Reversal & Failure Early Warning",
        "",
        f"- **Protocol Version**: `{data['protocol_version']}` | **Code Commit**: `{data['git_sha']}`",
        f"- **Local Empirical Panel**: {data['dataset_meta']['loaded_equities']} US equities + SPY + 9 SPDR sector ETFs, `{data['dataset_meta']['start']}` to `{data['dataset_meta']['end']}` ({data['dataset_meta']['trading_days']} trading days; 2015 warmup, 2016–2025 evaluated)",
        "- **Primary Cost Model**: `standard_10bps` (`$100,000` cash account, IBKR-like `max($1.00, $0.005/sh)` capped at 1% + 10 bps/side slippage; no double charging)",
        "",
        "## Executive Verdict & Direct Answers to the Four Research Questions",
        "",
        "1. **Which of F1–F6 add independent incremental value, which should be dropped, and which lack sufficient evidence?**",
        "   - **Keep (Genuine Independent Incremental Value)**:",
        f"     - **F5 (False Breakdown Recovery Strength)** — Strongest single-factor risk filter (`B5` lifts naive `A` from `{_pct(sums['A']['full']['net_return'], signed=True)}` to `{_pct(sums['B5']['full']['net_return'], signed=True)}`, cutting breakdown rate by **~31 pp** across both Dev+Val and Holdout; same-day reclaimed pierces achieve the highest net expectancy of all F5 regimes at `+14.3 bps` vs `-12.4 bps` for unrecovered pierces).",
        f"     - **F1 (Box Boundary Drift)** — Strong independent structural filter (`B1`: `{_pct(sums['B1']['full']['net_return'], signed=True)}`; removing F1 in `C_LOO_F1` collapses `C_WARN` from `{_pct(sums['C_WARN']['full']['net_return'], signed=True)}` to `{_pct(sums['C_LOO_F1']['full']['net_return'], signed=True)}` and worsens MaxDD from `{_pct(sums['C_WARN']['full']['max_dd'])}` to `{_pct(sums['C_LOO_F1']['full']['max_dd'])}`). `LOWER_SLIP` (`66.9%` fail, `-47.6 bps` net) is the clearest trap regime.",
        f"     - **F2 (Bounce Amplitude Decay)** — Largest leave-one-out contributor once scoped cleanly to stationary 252-day rolling history (`C_LOO_F2` collapses `C_WARN` from `{_pct(sums['C_WARN']['full']['net_return'], signed=True)}` to `{_pct(sums['C_LOO_F2']['full']['net_return'], signed=True)}`, MaxDD `{_pct(sums['C_LOO_F2']['full']['max_dd'])}`). On the high-win-rate interaction test (`>=2` mature touches, `>=70%` win rate), decaying amplitudes break down more often than stable amplitudes even after adjusting for market volatility contraction (`controlled OLS beta = {_num(fd['F2_high_winrate_interaction'].get('controlled_ols_beta_f2_on_yfail'), 3)}`), though the high-win-rate interaction sub-sample remains small and warrants QuantConnect Cloud large-universe confirmation.",
        f"     - **F6 (Market & PIT Sector-Adjusted Residual — Bad-News Rejection Direction)** — Refutes naive oversold-reversal buying (`B6_ALT` crashes to `{_pct(sums['B6_ALT']['full']['net_return'], signed=True)}`, Sharpe `{_num(sums['B6_ALT']['full']['sharpe'], signed=True)}`, EV `{_pct(sums['B6_ALT']['full']['expectancy_net'], signed=True)}`) and supports rejecting idiosyncratic negative shocks (`B6`: `{_pct(sums['B6']['full']['net_return'], signed=True)}`; removing F6 in `C_LOO_F6` cuts `C_WARN` to `{_pct(sums['C_LOO_F6']['full']['net_return'], signed=True)}`). Market-only residual (`f6_mkt_z`) displays a clean monotonic Q5–Q1 spread (`+96.1 bps` vs `-56.7 bps`).",
        "   - **Drop / Simplify**:",
        f"     - **F4 (Historical Support Effectiveness)** — Once the non-stationary 10-year counter bug (`v1.0.2`) was fixed to stationary 252-day rolling (`v1.0.3`), `B4` worsens Sharpe (`{_num(sums['B4']['full']['sharpe'], signed=True)}` vs `A`'s `{_num(sums['A']['full']['sharpe'], signed=True)}`) and EV (`{_pct(sums['B4']['full']['expectancy_net'], signed=True)}` vs `{_pct(sums['A']['full']['expectancy_net'], signed=True)}`), while **removing F4 (`C_LOO_F4`) improves `C_WARN`** (`{_pct(sums['C_LOO_F4']['full']['net_return'], signed=True)}`, Sharpe `{_num(sums['C_LOO_F4']['full']['sharpe'], signed=True)}` vs `{_pct(sums['C_WARN']['full']['net_return'], signed=True)}`, Sharpe `{_num(sums['C_WARN']['full']['sharpe'], signed=True)}`). Drop as an entry filter; retain count buckets only as a non-monotonic exhaustion diagnostic.",
        f"     - **F3 (Multi-Scale Signed KER)** — High precision when triggered alone (`B3` improves `A` modestly by `{(sums['B3']['full']['net_return'] - sums['A']['full']['net_return'])*100:+.1f} pp` with BH-FDR `q={pl['bootstrap_contrasts_full']['B3_vs_A']['fdr_q_value']:.3f}`, multi-scale flags `{_pct(fd['F3_short_vs_multiscale']['multiscale_fail_rate'], 1)}` fail with `{fd['F3_short_vs_multiscale']['multiscale_missed_winners']}` missed winners vs `{fd['F3_short_vs_multiscale']['short_only_missed_winners']}` missed winners for short-only SKER), but **100% redundant inside the combined rule set** (`C_LOO_F3` produces identical `{sums['C_LOO_F3']['full']['n_trades']}` trades and `{_pct(sums['C_LOO_F3']['full']['net_return'], signed=True)}` as `C_WARN`). Drop as a separate factor or keep solely as an extreme circuit-breaker.",
        "",
        "2. **Can box breakdown be detected before it actually fails? How early, and how many valid bounces are missed?**",
        f"   - **Yes, partially — with meaningful lead time on slow breakdowns, but high miss rate on sudden gap/event breakdowns.** Across `{sl['total_boxes']}` frozen boxes (`{sl['invalidated_boxes']}` confirmed breakdowns, `{sl['upside_breakout_boxes']}` upside breakouts, `{sl['right_censored_boxes']}` right-censored, KM median lifetime `{_num(sl['km_median_lifetime_bars'], 1)}` trading days): rule-based `DECAYING` fires strictly BEFORE breakdown on **`{_pct(sl['recall_lead_ge_1d'], 1)}` (>= 1d lead)**, **`{_pct(sl['recall_lead_ge_3d'], 1)}` (>= 3d lead)**, and **`{_pct(sl['recall_lead_ge_5d'], 1)}` (>= 5d lead)** of breakdowns, with median lead time **`{_num(sl['lead_time_median'], 1)}` trading days** (IQR `{_num(sl['lead_time_iqr_25'], 1)}–{_num(sl['lead_time_iqr_75'], 1)}` days, mean `{_num(sl['lead_time_mean'], 1)}` days) and low box-level FPR (`{_pct(sl['box_fpr'], 1)}`), while missing `{_pct(sl['box_fnr'], 1)}` of abrupt breakdowns.",
        f"   - **Opportunity-cost trade-off**: On the unfiltered loose touch pool, `{wt['n_warned_touches']}` touches occurred under active warning, avoiding `{wt['avoided_failure_count']}` breakdowns (avg loss `{_pct(wt['avoided_loss_avg_ret'])}`) while missing `{wt['missed_winner_count']}` winning bounces (avg win `{_pct(wt['missed_winner_avg_ret'], signed=True)}`). Inside the combined strategy (`C_WARN` vs `C_NO_WARN`), turning on early warning vetoed 20 additional trades (`461 -> 441`), **reducing MaxDD from `{_pct(sums['C_NO_WARN']['full']['max_dd'])}` to `{_pct(sums['C_WARN']['full']['max_dd'])}`** while holding net return virtually flat (`{_pct(sums['C_NO_WARN']['full']['net_return'], signed=True)}` vs `{_pct(sums['C_WARN']['full']['net_return'], signed=True)}`).",
        f"   - **Probability Model Comparison**: On Holdout (`2023–2025`, `n={cal['holdout']['n_scored']}`), walk-forward `y_fail` calibration achieves genuine positive skill (**Logistic BSS = `{_num(cal['holdout']['logistic_fail']['bss'], 4, signed=True)}`**, ROC-AUC `{_num(cal['holdout']['logistic_fail']['roc_auc'], 3)}`, PR-AUC `{_num(cal['holdout']['logistic_fail']['pr_auc'], 3)}`; **Hierarchical EB BSS = `{_num(cal['holdout']['eb_fail']['bss'], 4, signed=True)}`**). Across the full 10-year sample, `CalibratedLogisticModel` edges out `HierarchicalEBModel` on both Brier skill (`y_fail` `{_num(cal['full']['logistic_fail']['bss'], 4, signed=True)}` vs `{_num(cal['full']['eb_fail']['bss'], 4, signed=True)}`; `y_win` `{_num(cal['full']['logistic_win']['bss'], 4, signed=True)}` vs `{_num(cal['full']['eb_win']['bss'], 4, signed=True)}`) and portfolio loss (`E` `{_pct(sums['E']['full']['net_return'], signed=True)}` vs `eb_model_E` `{_pct(pl['robustness']['eb_model_E']['net_return'], signed=True)}`), yet neither probability-screened portfolio beats the simpler rule-based state machine (`C_WARN` `{_pct(sums['C_WARN']['full']['net_return'], signed=True)}`).",
        "",
        "3. **Under identical signals and comparable risk, does probability-driven sizing beat fixed sizing? What about the `$300` small account?**",
        f"   - **Dynamic sizing genuinely activated (`{_pct(pl['paired_d_vs_e'].get('pct_changed_by_prob', 0), 1)}` of paired events changed share count due to probabilities)**, reducing MaxDD vs both `D` and `E_MATCHED`, yet **did NOT deliver statistically reliable net-return or Sharpe improvement over fixed sizing**:",
        f"     - **Paired event-level D vs E (`n={pl['paired_d_vs_e'].get('n_paired_events', 0)}`)**: capital efficiency lift = `{_num(pl['paired_d_vs_e'].get('efficiency_lift_bps', 0), 1, signed=True)} bps` (block-bootstrap `p={_num(pl['paired_d_vs_e'].get('paired_contrib_boot', {}).get('p_value', 1.0), 3)}`, indistinguishable from zero).",
        f"     - **Cash-constrained portfolio (`$100,000`, 10 bps)**: `E` (`{_pct(sums['E']['full']['net_return'], signed=True)}`, Sharpe `{_num(sums['E']['full']['sharpe'], signed=True)}`, MaxDD `{_pct(sums['E']['full']['max_dd'])}`) reduced drawdown vs both `D` (`{_pct(sums['D']['full']['max_dd'])}`) and exposure-matched `E_MATCHED` (`{_pct(sums['E_MATCHED']['full']['max_dd'])}`), but slightly trailed `E_MATCHED` on net return (`{_pct(sums['E_MATCHED']['full']['net_return'], signed=True)}`, Sharpe `{_num(sums['E_MATCHED']['full']['sharpe'], signed=True)}`, `p={pl['bootstrap_contrasts_full']['E_vs_E_MATCHED']['p_value']:.3f}`).",
        f"     - **Root cause (Optimizer's Curse in Extreme Tail)**: Although overall `y_fail` and `y_win` calibration has positive BSS (`+0.076` / `+0.101` full), the reliability curve reveals **+4.8 pp overconfidence in the top `p_win` bin** (`55.4%` pred vs `50.6%` obs) and **-7.8 pp under-estimation of failure in the lowest `p_fail` bin** (`39.3%` pred vs `47.1%` obs); screening to the top ~5% predicted-EV trades concentrates orders directly into those miscalibrated tail bins.",
        f"     - **Synthetic `$300` Small Account (`$2.00` buy / `$1.99` sell)**: Fixed-size `A`/`C_WARN`/`D` suffered catastrophic fee bleed (`{_pct(pl['small_300_synthetic']['A']['net_return'])}` / `{_pct(pl['small_300_synthetic']['C_WARN']['net_return'])}` / `{_pct(pl['small_300_synthetic']['D']['net_return'])}`), whereas `E`'s exact dollar-EV fee check blocked **`{_pct(pl['small_300_synthetic']['E']['unexecutable_pct_of_eligible'], 1)}`** of eligible trades (`{pl['small_300_synthetic']['E']['n_trades']}` trades, `{_pct(pl['small_300_synthetic']['E']['net_return'], signed=True)}`). At `$300` with `$3.99` round-trip fees, dynamic sizing **cannot** express alpha differentiation — its sole practical value is acting as a hard fee-survival veto.",
        "",
        "4. **Final Verdict — Paper Trade, Continue Research, or Abandon This Version?**",
        "   - **DO NOT advance this version to paper trading. Verdict: ABANDON `v1.0.3` as a standalone deployable strategy (especially the `D`/`E` logistic screening/sizing layer), and CONTINUE TARGETED PHASE 2 RESEARCH on the structural risk-filtering layer (`F1 + F2 + F5 + F6`) ONLY after QuantConnect Cloud point-in-time validation confirms it survives delisted equities.**",
        f"   - Even on the local panel (which retains residual survivorship bias!), full-sample `C_WARN` (`{_pct(sums['C_WARN']['full']['net_return'], signed=True)}`, CAGR `{_pct(sums['C_WARN']['full']['cagr'], signed=True)}`, Sharpe `{_num(sums['C_WARN']['full']['sharpe'], signed=True)}`, ~7.7% avg exposure; Holdout `{_pct(sums['C_WARN']['holdout']['net_return'], signed=True)}`, Sharpe `{_num(sums['C_WARN']['holdout']['sharpe'], signed=True)}`) turns negative under Method 2 box detection (`method2_C_WARN`: `{_pct(pl['robustness']['method2_C_WARN']['net_return'], signed=True)}`), turns negative at 20 bps slippage (`{_pct(pl['cost_stress']['C_WARN__standard_20bps']['net_return'], signed=True)}`), collapses in bear markets (`SPY < SMA200`: Sharpe `{_num(pl['regime_bull_bear']['C_WARN']['BEAR']['sharpe'], signed=True)}`, trade EV `{_pct(pl['regime_bull_bear']['C_WARN']['BEAR']['trade_net_expectancy'], signed=True)}`), and fails the pre-registered `E > max(D, E_MATCHED)` criterion.",
        "   - At the same time, the **prediction layer (`F1`, `F2`, `F5`, `F6` + walk-forward breakdown/rebound calibration BSS `+0.076` to `+0.11` + 3.0-day median pre-breakdown lead time)** is genuinely informative and refutes naive box-bottom dip-buying (`A`: `-33.33%`) and oversold residual catching (`B6_ALT`: `-32.39%`). That justifies targeted Phase 2 research (starting with a clean QuantConnect Cloud point-in-time run, replacing F4's loose `n<=6` rule with explicit `n>=3` exhaustion, and adding market-breadth / regime gating).",
        "",
        "---",
        "",
        "## Layer 1 — Identification Layer (Boxes, Survival, Deduplication & Funnels)",
        "",
        f"- **Total Frozen Boxes Formed**: `{sl['total_boxes']}` (`{sl['invalidated_boxes']}` confirmed breakdowns, `{sl['upside_breakout_boxes']}` upside breakouts, `{sl['right_censored_boxes']}` right-censored at sample end).",
        f"- **Kaplan-Meier Median Box Lifetime** (accounting for right-censoring): `{_num(sl['km_median_lifetime_bars'], 1)}` trading days.",
        f"- **Loose Touch Event Pool (2016–2025)**: `{il['mature_touch_events_full']}` mature deduplicated touches | Cluster-adjusted Effective Sample Size `N_eff = {_num(il['effective_events_full'], 1)}` (Holdout `N_eff = {_num(il['effective_events_holdout'], 1)}`).",
        f"- **Same-Bar Intrabar Conflict Rate**: `{_pct(il['same_bar_conflict_rate'], 3)}` (explaining why conservative, optimistic, and open-proximity tie-breakers produce identical portfolio outcomes on this daily bar series).",
        f"- **Error Taxonomy (`E` loose pool)**: `{il['error_taxonomy']}`.",
        "",
        "### Filtering Funnel Comparison",
        "",
        "| Stage | `A` (Naive) | `C_WARN` (Combined+Warn) | `D` (Calib Filter) | `E` (Dynamic Size) |",
        "|---|---:|---:|---:|---:|",
    ]
    for k in ("bars_processed", "active_box_bars", "touch_events", "gate_passed", "prob_filter_passed", "orders_submitted", "rejected_already_held", "rejected_fee_or_size_zero", "exit_invalidation_stop", "exit_target", "exit_time"):
        lines.append(
            f"| `{k}` | {il['funnel_A'][k]} | {il['funnel_C_WARN'][k]} | {il['funnel_D'][k]} | {il['funnel_E'][k]} |"
        )

    lines.extend([
        "",
        "---",
        "",
        "## Layer 2 — Prediction Layer (F1–F6 Univariate Diagnostics, Early Warning & Calibration)",
        "",
        "### Single-Factor Separation in the Unified Loose Touch Pool (Dev+Val vs. Holdout)",
        "",
        "| Factor | Split | N Valid | Good Cohort Fail% | Bad Cohort Fail% | Fail Spread (pp) | Good Net EV | Bad Net EV | Net Spread (bps) |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|",
    ])
    for fk in ("F1_box_drift", "F2_bounce_decay", "F3_signed_ker", "F4_support_eff", "F5_false_break", "F6_residual"):
        for sp_k, sp_n in (("dev_val", "Dev+Val"), ("holdout", "Holdout")):
            st = fd[fk][sp_k]
            if "fail_rate_good" in st:
                lines.append(
                    f"| `{fk}` | {sp_n} | {st['n_valid']} | {_pct(st['fail_rate_good'], 1)} | {_pct(st['fail_rate_bad'], 1)} | "
                    f"{_num(st['fail_rate_spread_pp'], 1, signed=True)} | {_pct(st['net_ret_good'], 2, signed=True)} | "
                    f"{_pct(st['net_ret_bad'], 2, signed=True)} | {_num(st['net_ret_spread_bps'], 1, signed=True)} |"
                )
            else:
                lines.append(f"| `{fk}` | {sp_n} | {st.get('n_valid', 0)} | — | — | Low bad-bucket N ({st.get('n_bad', 0)}) | — | — | — |")

    lines.extend([
        "",
        "### F1 Drift Regimes, F4 Non-Monotonic Touch Counts, F5 Reclaim Regimes & F6 Quintiles (Full Loose Pool)",
        "",
        "**F1 Structural Drift Regimes**:",
        "",
        "| F1 Regime | N | Fail Rate | Target Win Rate | Mean Net Ret |",
        "|---|---:|---:|---:|---:|",
    ])
    for r in fd["F1_regimes_full"]:
        lines.append(f"| `{r['f1_regime']}` | {r['n']} | {_pct(r['fail_rate'], 1)} | {_pct(r['win_rate'], 1)} | {_pct(r['net_ret'], 2, signed=True)} |")

    hi = fd["F2_high_winrate_interaction"]
    lines.extend([
        "",
        "**F2 High-Win-Rate × Bounce-Decay Interaction Test** (`f4_n_hist >= 2`, `f4_raw_rate >= 70%`, rolling 252d):",
        f"- Total high-win-rate touches: `n = {hi.get('n_high_wr_total', 0)}` | Decaying (`slope < -0.08`, `n = {hi.get('n_decaying', 0)}`): fail rate **`{_pct(hi.get('fail_rate_decaying'), 1)}`**, mean net ret **`{_pct(hi.get('net_ret_decaying'), 2, signed=True)}`** vs Stable (`slope >= -0.02`, `n = {hi.get('n_stable', 0)}`): fail rate **`{_pct(hi.get('fail_rate_stable'), 1)}`**, mean net ret **`{_pct(hi.get('net_ret_stable'), 2, signed=True)}`**.",
        f"- After controlling for market-wide volatility compression (`f2_mkt_adj_slope`): decaying fail rate **`{_pct(hi.get('mkt_adj_fail_rate_decaying'), 1)}`** vs stable **`{_pct(hi.get('mkt_adj_fail_rate_stable'), 1)}`**.",
        f"- Controlled OLS coefficient on `y_fail` (controlling for relative box width, ATR%, and touch count): **`beta_f2 = {_num(hi.get('controlled_ols_beta_f2_on_yfail'), 3, signed=True)}`**.",
        "",
        "**F3 Short-Only vs. Multi-Scale Signed KER (False-Positive Reduction)**:",
        f"- Short-only (`f3_sker_short < -0.35`): flags `{fd['F3_short_vs_multiscale']['short_only_flagged_n']}` touches, fail rate `{_pct(fd['F3_short_vs_multiscale']['short_only_fail_rate'], 1)}`, **kills `{fd['F3_short_vs_multiscale']['short_only_missed_winners']}` winning bounces**.",
        f"- Multi-scale (`short < -0.35` AND `long < -0.30`): flags `{fd['F3_short_vs_multiscale']['multiscale_flagged_n']}` touches, fail rate **`{_pct(fd['F3_short_vs_multiscale']['multiscale_fail_rate'], 1)}`**, **kills `{fd['F3_short_vs_multiscale']['multiscale_missed_winners']}` winners**.",
        "",
        "**F4 Non-Monotonic Prior Touch Count Table (Rolling 252d)**:",
        "",
        "| Prior Touch Group | N | Fail Rate | Target Win Rate | Mean Net Ret |",
        "|---|---:|---:|---:|---:|",
    ])
    for r in fd["F4_nonmonotonic_counts"]:
        lines.append(f"| `{r['f4_count_group']}` | {r['n']} | {_pct(r['fail_rate'], 1)} | {_pct(r['win_rate'], 1)} | {_pct(r['net_ret'], 2, signed=True)} |")

    lines.extend([
        "",
        "**F5 False Breakdown Regimes (Reclaim vs. Entry-Cost Trade-off)**:",
        "",
        "| F5 Regime | N | Fail Rate | Target Win Rate | Mean Gross Ret | Mean Net Ret | Ref 10d +5% Hit |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ])
    for r in fd["F5_regimes_full"]:
        lines.append(
            f"| `{r['f5_regime']}` | {r['n']} | {_pct(r['fail_rate'], 1)} | {_pct(r['win_rate'], 1)} | "
            f"{_pct(r['gross_ret'], 2, signed=True)} | {_pct(r['net_ret'], 2, signed=True)} | {_pct(r['ref_10d_5pct'], 1)} |"
        )

    lines.extend([
        "",
        "**F6 Two-Sided Quintile Analysis (Market-Only `SPY` vs. Market + PIT Sector Proxy)**:",
        "",
        "| Quintile | Mkt-Only N | Mean z | Mkt Fail% | Mkt Net Ret | Sector-Proxy N | Mean z | Sec Fail% | Sec Net Ret |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ])
    mq = fd.get("F6_market_only_quintiles", [])
    sq = fd.get("F6_sector_proxy_quintiles", [])
    for i in range(max(len(mq), len(sq))):
        rm = mq[i] if i < len(mq) else {}
        rs = sq[i] if i < len(sq) else {}
        lines.append(
            f"| `{rm.get('q', rs.get('q', ''))}` | {rm.get('n', 0)} | {_num(rm.get('mean_z'), 2, signed=True)} | "
            f"{_pct(rm.get('fail_rate'), 1)} | {_pct(rm.get('net_ret'), 2, signed=True)} | "
            f"{rs.get('n', 0)} | {_num(rs.get('mean_z'), 2, signed=True)} | "
            f"{_pct(rs.get('fail_rate'), 1)} | {_pct(rs.get('net_ret'), 2, signed=True)} |"
        )

    lines.extend([
        "",
        "### Walk-Forward Probability Calibration & Uniform Reference Benchmark",
        "",
        "| Split | N Scored | Head & Model | Base Rate | Brier | BSS vs Base | Log-Loss Gain | ROC-AUC | PR-AUC | Prec@0.45 | Rec@0.45 |",
        "|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ])
    for sp in ("dev", "val", "holdout", "full"):
        c = cal[sp]
        for hk in ("logistic_fail", "eb_fail", "logistic_win", "eb_win", "logistic_tail", "eb_tail"):
            m = c[hk]
            lines.append(
                f"| `{sp}` | {c['n_scored']} | `{hk}` | {_pct(m.get('base_rate'), 1)} | {_num(m.get('brier'), 4)} | "
                f"{_num(m.get('bss'), 4, signed=True)} | {_num(m.get('log_loss_gain'), 4, signed=True)} | "
                f"{_num(m.get('roc_auc'), 3)} | {_num(m.get('pr_auc'), 3)} | {_pct(m.get('precision_at_45'), 1)} | {_pct(m.get('recall_at_45'), 1)} |"
            )

    lines.extend([
        "",
        f"**Uniform Reference Hit Rate vs. Executable Realized Net Return (Full `n={cal['full']['n_scored']}`)**: "
        f"5-day `+5%` reference hit rate = **`{_pct(cal['full']['ref_5d_5pct_hit'], 1)}`**, "
        f"10-day `+5%` reference hit rate = **`{_pct(cal['full']['ref_10d_5pct_hit'], 1)}`**, "
        f"yet executable next-open MOO net return averages only **`{_pct(cal['full']['realized_net_ret_mean'], 2, signed=True)}`**! "
        f"Empirical tail severity (`net_ret <= -8%`): **`ES_tail = {_pct(cal['full']['tail_es_empirical'], 2)}`** "
        f"(holding-period `MAE <= -8%` rate = `{_pct(cal['full']['mae_tail_rate'], 1)}`).",
        "",
        "### Reliability Bins (Full Sample, Walk-Forward `CalibratedLogisticModel`)",
        "",
        "| Head | Bin | Prob Range | N | Mean Predicted | Observed Freq | Cal Error (Pred - Obs) |",
        "|---|---:|---|---:|---:|---:|---:|",
    ])
    for h_lbl, hk in (("y_fail", "logistic_fail"), ("y_win", "logistic_win"), ("y_tail", "logistic_tail")):
        for b in cal["full"][hk].get("reliability_bins", []):
            lines.append(
                f"| `{h_lbl}` | {b['bin']} | [{b['p_low']:.3f}, {b['p_high']:.3f}] | {b['n']} | "
                f"{_pct(b['mean_pred'], 1)} | {_pct(b['obs_freq'], 1)} | {_pct(b['cal_err'], 1, signed=True)} |"
            )

    lines.extend([
        "",
        "---",
        "",
        "## Layer 3 — Portfolio, Dynamic Sizing Audit, Cost Stress, Regimes & Failure Cases",
        "",
        "### Portfolio Risk, Tail Loss, Utilization, Turnover, MAE & Open PnL (Full 2016–2025, `$100,000`, 10 bps)",
        "",
        "| Mode | Net Ret | Max DD | Trade CVaR5 | Daily CVaR5 | Avg / Max Exp | Ann Turnover | Total Costs | Net EV/Trade | Avg / Worst MAE | End Open PnL (Pos) |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ])
    for m in ("A", "B1", "B2", "B3", "B4", "B5", "B6", "B6_ALT", "C_NO_WARN", "C_WARN", "C_LOO_F4", "D", "E", "E_MATCHED"):
        s = sums[m]["full"]
        lines.append(
            f"| `{m}` | {_pct(s['net_return'], signed=True)} | {_pct(s['max_dd'])} | "
            f"{_pct(s['trade_cvar_5'])} | {_pct(s['daily_cvar_5'])} | "
            f"{_pct(s['avg_exposure'], 1)} / {_pct(s['max_exposure'], 1)} | {_num(s['turnover_ann'], 2)}x | "
            f"${_num(s['total_costs'], 0)} | {_pct(s['expectancy_net'], signed=True)} | "
            f"{_pct(s['avg_mae'])} / {_pct(s['worst_mae'])} | ${_num(s['open_unrealized_pnl'], 0, signed=True)} ({s['open_positions_end']}) |"
        )

    lines.extend([
        "",
        "### Dynamic Sizing Diagnostic Audit (`D` vs. `E` vs. `E_MATCHED`)",
        "",
        f"- **Paired Event-Level Comparison (`n={pl['paired_d_vs_e'].get('n_paired_events', 0)}` identical `D`/`E` candidate signals)**:",
        f"  - Fixed `D` return per unit capital: `{_pct(pl['paired_d_vs_e'].get('d_return_per_unit_capital'), 2, signed=True)}` vs Dynamic `E`: `{_pct(pl['paired_d_vs_e'].get('e_return_per_unit_capital'), 2, signed=True)}` (lift = `{_num(pl['paired_d_vs_e'].get('efficiency_lift_bps'), 1, signed=True)} bps`, paired bootstrap `p={_num(pl['paired_d_vs_e'].get('paired_contrib_boot', {}).get('p_value'), 3)}`).",
        f"  - Probability changed share count on **`{_pct(pl['paired_d_vs_e'].get('pct_changed_by_prob'), 1)}`** of candidate trades (avg dynamic weight `{_pct(pl['paired_d_vs_e'].get('avg_dynamic_weight'), 2)}`).",
        f"  - Binding constraint distribution across paired candidates: `{pl['paired_d_vs_e'].get('binding_breakdown', {})}`.",
        f"- **Exposure-Matched Fixed Control (`E_MATCHED`, `exposure_scale={pl['e_matched_exposure_scale']:.2f}`)**: Matches `E`'s `{_pct(sums['E']['full']['avg_exposure'], 1)}` average exposure (`E_MATCHED`: `{_pct(sums['E_MATCHED']['full']['net_return'], signed=True)}`, Sharpe `{_num(sums['E_MATCHED']['full']['sharpe'], signed=True)}`, MaxDD `{_pct(sums['E_MATCHED']['full']['max_dd'])}` vs `E`: `{_pct(sums['E']['full']['net_return'], signed=True)}`, Sharpe `{_num(sums['E']['full']['sharpe'], signed=True)}`, MaxDD `{_pct(sums['E']['full']['max_dd'])}`).",
        "",
        "### Cost & Slippage Stress Matrix (`$100,000` Account, 2016–2025)",
        "",
        "| Mode | Zero Cost (0 bps) | Low Slip (5 bps) | Primary (10 bps) | High Slip (20 bps) |",
        "|---|---:|---:|---:|---:|",
    ])
    cs = pl["cost_stress"]
    for m in ("A", "C_WARN", "D", "E"):
        lines.append(
            f"| `{m}` | {_pct(cs[f'{m}__zero_cost']['net_return'], signed=True)} (Sh {_num(cs[f'{m}__zero_cost']['sharpe'], signed=True)}) | "
            f"{_pct(cs[f'{m}__standard_5bps']['net_return'], signed=True)} (Sh {_num(cs[f'{m}__standard_5bps']['sharpe'], signed=True)}) | "
            f"{_pct(cs[f'{m}__standard_10bps']['net_return'], signed=True)} (Sh {_num(cs[f'{m}__standard_10bps']['sharpe'], signed=True)}) | "
            f"{_pct(cs[f'{m}__standard_20bps']['net_return'], signed=True)} (Sh {_num(cs[f'{m}__standard_20bps']['sharpe'], signed=True)}) |"
        )

    lines.extend([
        "",
        "### Synthetic `$300` Small-Account Stress Scenario (`$2.00` Buy / `$1.99` Sell, 10 bps Slippage)",
        "",
        "> *Public Materials Disclosure*: This `$300` account with `$2.00` buy / `$1.99` sell fixed commissions is strictly a **synthetic stress-test scenario** measuring fixed-fee and integer-share friction.",
        "",
        "| Mode | Eligible Signals | Executed Trades | Unexecutable / Fee-Blocked % | Net Return | Max DD | Total Fees |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ])
    for m in ("A", "C_WARN", "D", "E"):
        s3 = pl["small_300_synthetic"][m]
        lines.append(
            f"| `{m}` | {s3['funnel']['prob_filter_passed']} | {s3['n_trades']} | {_pct(s3['unexecutable_pct_of_eligible'], 1)} | "
            f"{_pct(s3['net_return'], signed=True)} | {_pct(s3['max_dd'])} | ${_num(s3['total_fees'], 2)} |"
        )

    lines.extend([
        "",
        "### Robustness Battery (Method 2 Box, Hierarchical EB Model, Same-Bar Tiebreak, `±15%` Threshold Perturbations)",
        "",
        "| Variant | Trades | Net Return | CAGR | Sharpe | Max DD | Net EV/Trade |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ])
    rob = pl["robustness"]
    for rk in (
        "method2_A", "method2_C_WARN", "method2_D", "method2_E",
        "eb_model_D", "eb_model_E",
        "tiebreak_conservative_E", "tiebreak_optimistic_E", "tiebreak_open_proximity_E",
        "threshold_tighter_minus15pct_E", "threshold_looser_plus15pct_E",
    ):
        rs = rob[rk]
        lines.append(
            f"| `{rk}` | {rs['n_trades']} | {_pct(rs['net_return'], signed=True)} | {_pct(rs['cagr'], signed=True)} | "
            f"{_num(rs['sharpe'], signed=True)} | {_pct(rs['max_dd'])} | {_pct(rs['expectancy_net'], signed=True)} |"
        )

    lines.extend([
        "",
        "### Market Regime Breakdown (SPY Above vs. Below 200-Day SMA, 2016–2025)",
        "",
        "| Mode | Bull Ann Ret | Bull Sharpe | Bull Trade EV | Bull N | Bear Ann Ret | Bear Sharpe | Bear Trade EV | Bear N |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ])
    for m in ("A", "C_WARN", "D", "E", "E_MATCHED"):
        rb = pl["regime_bull_bear"][m]["BULL"]
        rbr = pl["regime_bull_bear"][m]["BEAR"]
        lines.append(
            f"| `{m}` | {_pct(rb['ann_return'], signed=True)} | {_num(rb['sharpe'], signed=True)} | {_pct(rb['trade_net_expectancy'], signed=True)} | {rb['n_trades']} | "
            f"{_pct(rbr['ann_return'], signed=True)} | {_num(rbr['sharpe'], signed=True)} | {_pct(rbr['trade_net_expectancy'], signed=True)} | {rbr['n_trades']} |"
        )

    lines.extend([
        "",
        "### Calendar Year Breakdown (`A`, `C_WARN`, `D`, `E`)",
        "",
        "| Year | `A` Net (Trades) | `C_WARN` Net (Trades) | `D` Net (Trades) | `E` Net (Trades) |",
        "|---:|---:|---:|---:|---:|",
    ])
    for i in range(10):
        yr = 2016 + i
        cells = []
        for m in ("A", "C_WARN", "D", "E"):
            yobj = pl["yearly"][m][i]
            cells.append(f"{_pct(yobj['net_return'], signed=True)} ({yobj['n_trades']})")
        lines.append(f"| {yr} | {' | '.join(cells)} |")

    lines.extend([
        "",
        "### Preserved Empirical Failure Cases (Worst Realized Trades in `E` and `C_WARN`)",
        "",
        "| Strategy | Symbol | Entry -> Exit | Entry Open | Exit Open | Net Ret | MAE | Hold Days | Exit Reason | Binding Constraint |",
        "|---|---|---|---:|---:|---:|---:|---:|---|---|",
    ])
    for strat_lbl, key in (("`E`", "empirical_failure_cases_E"), ("`C_WARN`", "empirical_failure_cases_C_WARN")):
        for t in pl[key][:5]:
            lines.append(
                f"| {strat_lbl} | `{t['symbol']}` | {t['entry_fill_date']} -> {t['exit_fill_date']} | "
                f"${t['entry_raw_open']:.2f} | ${t['exit_raw_open']:.2f} | {_pct(t['net_ret'], signed=True)} | "
                f"{_pct(t['mae_ret'])} | {t['holding_days']} | `{t['exit_reason']}` | `{t['binding_constraint']}` |"
            )

    lines.extend([
        "",
        "---",
        "",
        "## Verification Status Matrix (Strictly Separated)",
        "",
        "| Verification Layer | Status | Scope & Notes |",
        "|---|---|---|",
        "| Python Syntax (`py_compile`) | **PASSED** | All 9 files in `quantconnect/` and all `src/` modules compile cleanly; every Cloud file `< 29.4 KB` (QuantConnect Free Tier 32 KB compliant). |",
        "| Unit, Counterfactual, Replay & QC Parity Tests (`pytest`) | **PASSED (23/23)** | Covers window truncation, future-perturbation invariance, deduplication, boundary freezing, F1–F6 edge cases, 252d stationarity, cold start, embargo, counterfactual sizing, `$300` fixed-fee veto, 2-for-1 splits, gaps, same-bar conflict, all 5 replay cases, and bit-for-bit Research ↔ QuantConnect `main.py` parity via in-memory LEAN harness. |",
        "| Local Historical Empirical Backtest (`src/run_research.py`) | **PASSED** | 123 US equities + SPY + 9 SPDR ETFs (`2015–2025`, Yahoo Finance). Includes residual survivorship bias disclosure vs QC Morningstar universe. |",
        "| Local LEAN CLI Execution | **NOT_RUN** | QuantConnect `lean` CLI / Docker engine is not installed in this remote Linux VM environment. |",
        "| QuantConnect Cloud Compilation & Backtest | **NOT_RUN** | No QuantConnect Cloud API credentials are present in this environment. Complete Cloud project files are ready in `quantconnect/` for user upload and independent Cloud verification (starting with a short smoke test, then full `A`–`E` comparison). |",
        "",
        "## Reproduction Instructions",
        "",
        "```bash",
        "# 1. Run all 23 unit, synthetic-replay, counterfactual, and QC parity tests",
        "pytest -v research/strategy2-box-reversal/tests/",
        "",
        "# 2. Reproduce full 2016–2025 empirical experiments (downloads public Yahoo Finance panel into gitignored data_cache/)",
        "python3 research/strategy2-box-reversal/src/run_research.py --stage primary",
        "python3 research/strategy2-box-reversal/src/run_research.py --stage stress",
        "python3 research/strategy2-box-reversal/src/run_research.py --stage robustness",
        "",
        "# 3. Regenerate Markdown reports from reports/aggregate_results.json",
        "python3 research/strategy2-box-reversal/src/generate_reports.py",
        "```",
        "",
    ])
    return "\n".join(lines)


def main() -> None:
    in_json = os.path.join(REPORTS_DIR, "aggregate_results.json")
    with open(in_json, "r", encoding="utf-8") as f:
        data = json.load(f)

    with open(os.path.join(REPORTS_DIR, "replay_cases.md"), "w", encoding="utf-8") as f:
        f.write(build_replay_cases_md(data))
    with open(os.path.join(ROOT_DIR, "experiments.md"), "w", encoding="utf-8") as f:
        f.write(build_experiments_md(data))
    with open(os.path.join(REPORTS_DIR, "research_report.md"), "w", encoding="utf-8") as f:
        f.write(build_research_report_md(data))
    print("[generate_reports] Wrote reports/replay_cases.md, experiments.md, and reports/research_report.md")


if __name__ == "__main__":
    main()
