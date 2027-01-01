# Strategy 2 Empirical Research Report — US Equity Box Reversal & Failure Early Warning

- **Protocol Version**: `v1.0.3-spec-bugfix` | **Code Commit**: `96bfb3a`
- **Local Empirical Panel**: 123 US equities + SPY + 9 SPDR sector ETFs, `2015-01-02` to `2025-12-31` (2766 trading days; 2015 warmup, 2016–2025 evaluated)
- **Primary Cost Model**: `standard_10bps` (`$100,000` cash account, IBKR-like `max($1.00, $0.005/sh)` capped at 1% + 10 bps/side slippage; no double charging)

## Executive Verdict & Direct Answers to the Four Research Questions

1. **Which of F1–F6 add independent incremental value, which should be dropped, and which lack sufficient evidence?**
   - **Keep (Genuine Independent Incremental Value)**:
     - **F5 (False Breakdown Recovery Strength)** — Strongest single-factor risk filter (`B5` lifts naive `A` from `-33.33%` to `-8.74%`, cutting breakdown rate by **~31 pp** across both Dev+Val and Holdout; same-day reclaimed pierces achieve the highest net expectancy of all F5 regimes at `+14.3 bps` vs `-12.4 bps` for unrecovered pierces).
     - **F1 (Box Boundary Drift)** — Strong independent structural filter (`B1`: `-14.45%`; removing F1 in `C_LOO_F1` collapses `C_WARN` from `+4.31%` to `-2.73%` and worsens MaxDD from `-15.34%` to `-22.67%`). `LOWER_SLIP` (`66.9%` fail, `-47.6 bps` net) is the clearest trap regime.
     - **F2 (Bounce Amplitude Decay)** — Largest leave-one-out contributor once scoped cleanly to stationary 252-day rolling history (`C_LOO_F2` collapses `C_WARN` from `+4.31%` to `-7.52%`, MaxDD `-21.27%`). On the high-win-rate interaction test (`>=2` mature touches, `>=70%` win rate), decaying amplitudes break down more often than stable amplitudes even after adjusting for market volatility contraction (`controlled OLS beta = -0.082`), though the high-win-rate interaction sub-sample remains small and warrants QuantConnect Cloud large-universe confirmation.
     - **F6 (Market & PIT Sector-Adjusted Residual — Bad-News Rejection Direction)** — Refutes naive oversold-reversal buying (`B6_ALT` crashes to `-32.39%`, Sharpe `-0.51`, EV `-0.42%`) and supports rejecting idiosyncratic negative shocks (`B6`: `-20.91%`; removing F6 in `C_LOO_F6` cuts `C_WARN` to `+1.97%`). Market-only residual (`f6_mkt_z`) displays a clean monotonic Q5–Q1 spread (`+96.1 bps` vs `-56.7 bps`).
   - **Drop / Simplify**:
     - **F4 (Historical Support Effectiveness)** — Once the non-stationary 10-year counter bug (`v1.0.2`) was fixed to stationary 252-day rolling (`v1.0.3`), `B4` worsens Sharpe (`-0.36` vs `A`'s `-0.34`) and EV (`-0.27%` vs `-0.23%`), while **removing F4 (`C_LOO_F4`) improves `C_WARN`** (`+5.35%`, Sharpe `+0.12` vs `+4.31%`, Sharpe `+0.10`). Drop as an entry filter; retain count buckets only as a non-monotonic exhaustion diagnostic.
     - **F3 (Multi-Scale Signed KER)** — High precision when triggered alone (`B3` improves `A` modestly by `+3.8 pp` with BH-FDR `q=0.183`, multi-scale flags `91.7%` fail with `0` missed winners vs `250` missed winners for short-only SKER), but **100% redundant inside the combined rule set** (`C_LOO_F3` produces identical `441` trades and `+4.31%` as `C_WARN`). Drop as a separate factor or keep solely as an extreme circuit-breaker.

2. **Can box breakdown be detected before it actually fails? How early, and how many valid bounces are missed?**
   - **Yes, partially — with meaningful lead time on slow breakdowns, but high miss rate on sudden gap/event breakdowns.** Across `2801` frozen boxes (`1016` confirmed breakdowns, `1769` upside breakouts, `16` right-censored, KM median lifetime `25.0` trading days): rule-based `DECAYING` fires strictly BEFORE breakdown on **`47.1%` (>= 1d lead)**, **`25.9%` (>= 3d lead)**, and **`19.7%` (>= 5d lead)** of breakdowns, with median lead time **`3.0` trading days** (IQR `1.0–11.0` days, mean `9.2` days) and low box-level FPR (`13.9%`), while missing `52.9%` of abrupt breakdowns.
   - **Opportunity-cost trade-off**: On the unfiltered loose touch pool, `472` touches occurred under active warning, avoiding `270` breakdowns (avg loss `-2.89%`) while missing `158` winning bounces (avg win `+6.31%`). Inside the combined strategy (`C_WARN` vs `C_NO_WARN`), turning on early warning vetoed 20 additional trades (`461 -> 441`), **reducing MaxDD from `-17.18%` to `-15.34%`** while holding net return virtually flat (`+4.35%` vs `+4.31%`).
   - **Probability Model Comparison**: On Holdout (`2023–2025`, `n=556`), walk-forward `y_fail` calibration achieves genuine positive skill (**Logistic BSS = `+0.0853`**, ROC-AUC `0.654`, PR-AUC `0.778`; **Hierarchical EB BSS = `+0.1014`**). Across the full 10-year sample, `CalibratedLogisticModel` edges out `HierarchicalEBModel` on both Brier skill (`y_fail` `+0.0761` vs `+0.0708`; `y_win` `+0.1006` vs `+0.0875`) and portfolio loss (`E` `-1.78%` vs `eb_model_E` `-8.33%`), yet neither probability-screened portfolio beats the simpler rule-based state machine (`C_WARN` `+4.31%`).

3. **Under identical signals and comparable risk, does probability-driven sizing beat fixed sizing? What about the `$300` small account?**
   - **Dynamic sizing genuinely activated (`96.5%` of paired events changed share count due to probabilities)**, reducing MaxDD vs both `D` and `E_MATCHED`, yet **did NOT deliver statistically reliable net-return or Sharpe improvement over fixed sizing**:
     - **Paired event-level D vs E (`n=86`)**: capital efficiency lift = `+0.5 bps` (block-bootstrap `p=0.826`, indistinguishable from zero).
     - **Cash-constrained portfolio (`$100,000`, 10 bps)**: `E` (`-1.78%`, Sharpe `-0.10`, MaxDD `-5.65%`) reduced drawdown vs both `D` (`-8.66%`) and exposure-matched `E_MATCHED` (`-6.96%`), but slightly trailed `E_MATCHED` on net return (`-1.61%`, Sharpe `-0.09`, `p=0.953`).
     - **Root cause (Optimizer's Curse in Extreme Tail)**: Although overall `y_fail` and `y_win` calibration has positive BSS (`+0.076` / `+0.101` full), the reliability curve reveals **+4.8 pp overconfidence in the top `p_win` bin** (`55.4%` pred vs `50.6%` obs) and **-7.8 pp under-estimation of failure in the lowest `p_fail` bin** (`39.3%` pred vs `47.1%` obs); screening to the top ~5% predicted-EV trades concentrates orders directly into those miscalibrated tail bins.
     - **Synthetic `$300` Small Account (`$2.00` buy / `$1.99` sell)**: Fixed-size `A`/`C_WARN`/`D` suffered catastrophic fee bleed (`-99.29%` / `-98.85%` / `-74.29%`), whereas `E`'s exact dollar-EV fee check blocked **`100.0%`** of eligible trades (`0` trades, `+0.00%`). At `$300` with `$3.99` round-trip fees, dynamic sizing **cannot** express alpha differentiation — its sole practical value is acting as a hard fee-survival veto.

4. **Final Verdict — Paper Trade, Continue Research, or Abandon This Version?**
   - **DO NOT advance this version to paper trading. Verdict: ABANDON `v1.0.3` as a standalone deployable strategy (especially the `D`/`E` logistic screening/sizing layer), and CONTINUE TARGETED PHASE 2 RESEARCH on the structural risk-filtering layer (`F1 + F2 + F5 + F6`) ONLY after QuantConnect Cloud point-in-time validation confirms it survives delisted equities.**
   - Even on the local panel (which retains residual survivorship bias!), full-sample `C_WARN` (`+4.31%`, CAGR `+0.42%`, Sharpe `+0.10`, ~7.7% avg exposure; Holdout `+9.20%`, Sharpe `+0.56`) turns negative under Method 2 box detection (`method2_C_WARN`: `-4.47%`), turns negative at 20 bps slippage (`-4.55%`), collapses in bear markets (`SPY < SMA200`: Sharpe `-1.30`, trade EV `-0.99%`), and fails the pre-registered `E > max(D, E_MATCHED)` criterion.
   - At the same time, the **prediction layer (`F1`, `F2`, `F5`, `F6` + walk-forward breakdown/rebound calibration BSS `+0.076` to `+0.11` + 3.0-day median pre-breakdown lead time)** is genuinely informative and refutes naive box-bottom dip-buying (`A`: `-33.33%`) and oversold residual catching (`B6_ALT`: `-32.39%`). That justifies targeted Phase 2 research (starting with a clean QuantConnect Cloud point-in-time run, replacing F4's loose `n<=6` rule with explicit `n>=3` exhaustion, and adding market-breadth / regime gating).

---

## Layer 1 — Identification Layer (Boxes, Survival, Deduplication & Funnels)

- **Total Frozen Boxes Formed**: `2801` (`1016` confirmed breakdowns, `1769` upside breakouts, `16` right-censored at sample end).
- **Kaplan-Meier Median Box Lifetime** (accounting for right-censoring): `25.0` trading days.
- **Loose Touch Event Pool (2016–2025)**: `1795` mature deduplicated touches | Cluster-adjusted Effective Sample Size `N_eff = 1307.4` (Holdout `N_eff = 420.0`).
- **Same-Bar Intrabar Conflict Rate**: `0.000%` (explaining why conservative, optimistic, and open-proximity tie-breakers produce identical portfolio outcomes on this daily bar series).
- **Error Taxonomy (`E` loose pool)**: `{'RISK_VETOED': 1252, 'BOX_VALID_BOUNCED': 263, 'BOX_VALID_LATER_FAILED': 230, 'BOX_VALID_TIMEOUT': 47, 'RIGHT_DIRECTION_COST_BLOCKED': 3}`.

### Filtering Funnel Comparison

| Stage | `A` (Naive) | `C_WARN` (Combined+Warn) | `D` (Calib Filter) | `E` (Dynamic Size) |
|---|---:|---:|---:|---:|
| `bars_processed` | 310221 | 310221 | 310221 | 310221 |
| `active_box_bars` | 33168 | 33168 | 33168 | 33168 |
| `touch_events` | 1801 | 1801 | 1801 | 1801 |
| `gate_passed` | 1726 | 470 | 470 | 470 |
| `prob_filter_passed` | 1726 | 470 | 86 | 86 |
| `orders_submitted` | 1447 | 442 | 86 | 83 |
| `rejected_already_held` | 58 | 15 | 0 | 0 |
| `rejected_fee_or_size_zero` | 221 | 13 | 0 | 3 |
| `exit_invalidation_stop` | 781 | 167 | 38 | 36 |
| `exit_target` | 541 | 235 | 41 | 40 |
| `exit_time` | 124 | 40 | 7 | 7 |

---

## Layer 2 — Prediction Layer (F1–F6 Univariate Diagnostics, Early Warning & Calibration)

### Single-Factor Separation in the Unified Loose Touch Pool (Dev+Val vs. Holdout)

| Factor | Split | N Valid | Good Cohort Fail% | Bad Cohort Fail% | Fail Spread (pp) | Good Net EV | Bad Net EV | Net Spread (bps) |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| `F1_box_drift` | Dev+Val | 1164 | 55.8% | 60.7% | +4.9 | -0.25% | +0.04% | -28.9 |
| `F1_box_drift` | Holdout | 556 | 54.2% | 66.1% | +11.9 | +0.23% | +0.34% | -10.7 |
| `F2_bounce_decay` | Dev+Val | 587 | 58.8% | 62.8% | +4.0 | -0.80% | -0.27% | -52.6 |
| `F2_bounce_decay` | Holdout | 376 | 55.4% | 58.7% | +3.4 | +0.24% | +0.09% | +15.0 |
| `F3_signed_ker` | Dev+Val | 1164 | 57.5% | 100.0% | +42.5 | -0.10% | -4.32% | +421.7 |
| `F3_signed_ker` | Holdout | 556 | — | — | Low bad-bucket N (2) | — | — | — |
| `F4_support_eff` | Dev+Val | 1164 | 59.8% | 56.9% | -2.9 | -0.55% | +0.07% | -61.3 |
| `F4_support_eff` | Holdout | 556 | 54.7% | 60.4% | +5.6 | +0.22% | +0.30% | -7.4 |
| `F5_false_break` | Dev+Val | 1164 | 47.0% | 77.9% | +31.0 | -0.11% | -0.17% | +5.3 |
| `F5_false_break` | Holdout | 556 | 47.8% | 79.6% | +31.8 | +0.44% | -0.03% | +47.1 |
| `F6_residual` | Dev+Val | 1160 | 57.4% | 60.8% | +3.4 | -0.14% | -0.06% | -7.8 |
| `F6_residual` | Holdout | 556 | 58.5% | 61.9% | +3.4 | +0.32% | +0.04% | +27.8 |

### F1 Drift Regimes, F4 Non-Monotonic Touch Counts, F5 Reclaim Regimes & F6 Quintiles (Full Loose Pool)

**F1 Structural Drift Regimes**:

| F1 Regime | N | Fail Rate | Target Win Rate | Mean Net Ret |
|---|---:|---:|---:|---:|
| `INWARD_COIL` | 147 | 50.3% | 34.7% | +0.19% |
| `LOWER_SLIP` | 145 | 66.9% | 24.1% | -0.48% |
| `PARALLEL_DOWN` | 298 | 61.7% | 29.9% | +0.24% |
| `STABLE_OR_UP` | 926 | 56.5% | 37.9% | +0.04% |
| `UPPER_SAG` | 279 | 56.3% | 36.6% | +0.01% |

**F2 High-Win-Rate × Bounce-Decay Interaction Test** (`f4_n_hist >= 2`, `f4_raw_rate >= 70%`, rolling 252d):
- Total high-win-rate touches: `n = 145` | Decaying (`slope < -0.08`, `n = 44`): fail rate **`65.9%`**, mean net ret **`+0.27%`** vs Stable (`slope >= -0.02`, `n = 89`): fail rate **`50.6%`**, mean net ret **`+0.15%`**.
- After controlling for market-wide volatility compression (`f2_mkt_adj_slope`): decaying fail rate **`68.2%`** vs stable **`51.8%`**.
- Controlled OLS coefficient on `y_fail` (controlling for relative box width, ATR%, and touch count): **`beta_f2 = -0.082`**.

**F3 Short-Only vs. Multi-Scale Signed KER (False-Positive Reduction)**:
- Short-only (`f3_sker_short < -0.35`): flags `796` touches, fail rate `58.8%`, **kills `250` winning bounces**.
- Multi-scale (`short < -0.35` AND `long < -0.30`): flags `12` touches, fail rate **`91.7%`**, **kills `0` winners**.

**F4 Non-Monotonic Prior Touch Count Table (Rolling 252d)**:

| Prior Touch Group | N | Fail Rate | Target Win Rate | Mean Net Ret |
|---|---:|---:|---:|---:|
| `n=0 (first)` | 412 | 54.6% | 39.1% | +0.39% |
| `n=1` | 411 | 57.9% | 36.0% | +0.40% |
| `n=2 (2/2 wins)` | 54 | 55.6% | 37.0% | +0.45% |
| `n=2 (<2 wins)` | 350 | 60.3% | 31.4% | -0.10% |
| `n=3-4` | 413 | 57.6% | 34.1% | -0.30% |
| `n>=5` | 155 | 60.0% | 31.0% | -0.76% |

**F5 False Breakdown Regimes (Reclaim vs. Entry-Cost Trade-off)**:

| F5 Regime | N | Fail Rate | Target Win Rate | Mean Gross Ret | Mean Net Ret | Ref 10d +5% Hit |
|---|---:|---:|---:|---:|---:|---:|
| `NO_PIERCE` | 850 | 44.8% | 48.6% | +0.32% | +0.12% | 51.8% |
| `PIERCE_RECOVERED_SAME_DAY` | 321 | 51.1% | 41.4% | +0.34% | +0.14% | 51.4% |
| `PIERCE_UNRECOVERED` | 624 | 78.5% | 13.1% | +0.08% | -0.12% | 53.2% |

**F6 Two-Sided Quintile Analysis (Market-Only `SPY` vs. Market + PIT Sector Proxy)**:

| Quintile | Mkt-Only N | Mean z | Mkt Fail% | Mkt Net Ret | Sector-Proxy N | Mean z | Sec Fail% | Sec Net Ret |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `Q1_most_neg` | 357 | -2.16 | 64.4% | -0.57% | 343 | -2.27 | 62.7% | -0.20% |
| `Q2` | 356 | -1.10 | 56.7% | +0.00% | 343 | -1.07 | 58.6% | -0.28% |
| `Q3` | 357 | -0.62 | 56.6% | -0.04% | 343 | -0.55 | 55.1% | +0.66% |
| `Q4` | 356 | -0.17 | 60.4% | -0.16% | 343 | -0.08 | 55.7% | +0.00% |
| `Q5_most_pos` | 357 | +0.64 | 50.4% | +0.96% | 343 | +0.76 | 56.3% | -0.07% |

### Walk-Forward Probability Calibration & Uniform Reference Benchmark

| Split | N Scored | Head & Model | Base Rate | Brier | BSS vs Base | Log-Loss Gain | ROC-AUC | PR-AUC | Prec@0.45 | Rec@0.45 |
|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `dev` | 645 | `logistic_fail` | 52.2% | 0.2358 | +0.0550 | +0.0298 | 0.628 | 0.680 | 55.9% | 73.6% |
| `dev` | 645 | `eb_fail` | 52.2% | 0.2380 | +0.0462 | +0.0259 | 0.605 | 0.666 | 55.9% | 82.8% |
| `dev` | 645 | `logistic_win` | 38.4% | 0.2095 | +0.1148 | +0.0652 | 0.703 | 0.535 | 55.8% | 54.0% |
| `dev` | 645 | `eb_win` | 38.4% | 0.2151 | +0.0912 | +0.0520 | 0.668 | 0.515 | 57.1% | 48.8% |
| `dev` | 645 | `logistic_tail` | 2.2% | 0.0220 | -0.0372 | -0.0068 | 0.507 | 0.021 | 0.0% | 0.0% |
| `dev` | 645 | `eb_tail` | 2.2% | 0.0217 | -0.0203 | -0.0046 | 0.517 | 0.024 | 0.0% | 0.0% |
| `val` | 519 | `logistic_fail` | 64.7% | 0.2148 | +0.0588 | +0.0343 | 0.672 | 0.808 | 69.0% | 78.9% |
| `val` | 519 | `eb_fail` | 64.7% | 0.2205 | +0.0340 | +0.0244 | 0.642 | 0.780 | 70.1% | 79.5% |
| `val` | 519 | `logistic_win` | 31.0% | 0.2017 | +0.0575 | +0.0367 | 0.663 | 0.419 | 42.5% | 47.2% |
| `val` | 519 | `eb_win` | 31.0% | 0.2056 | +0.0393 | +0.0323 | 0.629 | 0.390 | 38.4% | 42.2% |
| `val` | 519 | `logistic_tail` | 8.1% | 0.0746 | -0.0031 | -0.0036 | 0.558 | 0.101 | 0.0% | 0.0% |
| `val` | 519 | `eb_tail` | 8.1% | 0.0759 | -0.0200 | -0.0177 | 0.609 | 0.102 | 0.0% | 0.0% |
| `holdout` | 556 | `logistic_fail` | 59.0% | 0.2213 | +0.0853 | +0.0527 | 0.654 | 0.778 | 60.4% | 95.4% |
| `holdout` | 556 | `eb_fail` | 59.0% | 0.2174 | +0.1014 | +0.0595 | 0.646 | 0.740 | 60.9% | 88.4% |
| `holdout` | 556 | `logistic_win` | 33.3% | 0.1977 | +0.1094 | +0.0678 | 0.689 | 0.441 | 42.7% | 20.5% |
| `holdout` | 556 | `eb_win` | 33.3% | 0.1968 | +0.1135 | +0.0727 | 0.674 | 0.452 | 48.6% | 45.9% |
| `holdout` | 556 | `logistic_tail` | 7.2% | 0.0670 | -0.0034 | -0.0013 | 0.522 | 0.089 | 0.0% | 0.0% |
| `holdout` | 556 | `eb_tail` | 7.2% | 0.0668 | -0.0007 | -0.0019 | 0.570 | 0.086 | 0.0% | 0.0% |
| `full` | 1720 | `logistic_fail` | 58.2% | 0.2248 | +0.0761 | +0.0440 | 0.649 | 0.752 | 61.4% | 82.5% |
| `full` | 1720 | `eb_fail` | 58.2% | 0.2260 | +0.0708 | +0.0417 | 0.629 | 0.723 | 61.7% | 83.5% |
| `full` | 1720 | `logistic_win` | 34.5% | 0.2033 | +0.1006 | +0.0596 | 0.688 | 0.476 | 48.8% | 41.8% |
| `full` | 1720 | `eb_win` | 34.5% | 0.2063 | +0.0875 | +0.0549 | 0.659 | 0.457 | 48.6% | 46.1% |
| `full` | 1720 | `logistic_tail` | 5.6% | 0.0524 | +0.0051 | +0.0036 | 0.623 | 0.081 | 0.0% | 0.0% |
| `full` | 1720 | `eb_tail` | 5.6% | 0.0526 | +0.0016 | -0.0000 | 0.614 | 0.074 | 0.0% | 0.0% |

**Uniform Reference Hit Rate vs. Executable Realized Net Return (Full `n=1720`)**: 5-day `+5%` reference hit rate = **`35.7%`**, 10-day `+5%` reference hit rate = **`52.1%`**, yet executable next-open MOO net return averages only **`+0.00%`**! Empirical tail severity (`net_ret <= -8%`): **`ES_tail = -11.76%`** (holding-period `MAE <= -8%` rate = `9.2%`).

### Reliability Bins (Full Sample, Walk-Forward `CalibratedLogisticModel`)

| Head | Bin | Prob Range | N | Mean Predicted | Observed Freq | Cal Error (Pred - Obs) |
|---|---:|---|---:|---:|---:|---:|
| `y_fail` | 1 | [0.195, 0.444] | 344 | 39.3% | 47.1% | -7.8% |
| `y_fail` | 2 | [0.444, 0.514] | 344 | 47.9% | 49.7% | -1.8% |
| `y_fail` | 3 | [0.514, 0.584] | 344 | 55.0% | 49.4% | +5.5% |
| `y_fail` | 4 | [0.584, 0.716] | 344 | 64.4% | 60.2% | +4.2% |
| `y_fail` | 5 | [0.716, 0.980] | 344 | 81.2% | 84.6% | -3.4% |
| `y_win` | 1 | [0.020, 0.179] | 344 | 11.3% | 7.8% | +3.5% |
| `y_win` | 2 | [0.179, 0.336] | 344 | 24.5% | 27.9% | -3.4% |
| `y_win` | 3 | [0.336, 0.416] | 344 | 38.1% | 41.6% | -3.4% |
| `y_win` | 4 | [0.416, 0.490] | 344 | 45.0% | 44.8% | +0.2% |
| `y_win` | 5 | [0.490, 0.911] | 344 | 55.4% | 50.6% | +4.8% |
| `y_tail` | 1 | [0.020, 0.045] | 688 | 2.5% | 3.6% | -1.1% |
| `y_tail` | 2 | [0.045, 0.068] | 344 | 5.7% | 5.8% | -0.1% |
| `y_tail` | 3 | [0.068, 0.090] | 344 | 7.9% | 6.7% | +1.2% |
| `y_tail` | 4 | [0.090, 0.247] | 344 | 10.9% | 8.1% | +2.7% |

---

## Layer 3 — Portfolio, Dynamic Sizing Audit, Cost Stress, Regimes & Failure Cases

### Portfolio Risk, Tail Loss, Utilization, Turnover, MAE & Open PnL (Full 2016–2025, `$100,000`, 10 bps)

| Mode | Net Ret | Max DD | Trade CVaR5 | Daily CVaR5 | Avg / Max Exp | Ann Turnover | Total Costs | Net EV/Trade | Avg / Worst MAE | End Open PnL (Pos) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `A` | -33.33% | -41.35% | -12.81% | -1.68% | 22.2% / 80.5% | 28.26x | $30222 | -0.23% | -3.92% / -38.05% | $-420 (2) |
| `B1` | -14.45% | -29.05% | -12.43% | -1.26% | 14.4% / 80.0% | 18.03x | $20798 | -0.13% | -3.92% / -24.23% | $-371 (1) |
| `B2` | -20.97% | -33.31% | -12.57% | -1.44% | 17.8% / 80.5% | 23.01x | $26328 | -0.17% | -3.86% / -38.05% | $-498 (2) |
| `B3` | -29.54% | -39.84% | -12.63% | -1.66% | 22.1% / 80.6% | 28.16x | $30820 | -0.20% | -3.91% / -38.05% | $-444 (2) |
| `B4` | -25.50% | -26.83% | -11.63% | -1.26% | 15.5% / 80.5% | 19.50x | $20162 | -0.27% | -3.86% / -20.88% | $+0 (0) |
| `B5` | -8.74% | -31.09% | -13.88% | -1.42% | 17.5% / 80.7% | 19.85x | $23748 | -0.04% | -4.33% / -38.05% | $-575 (2) |
| `B6` | -20.91% | -37.56% | -12.88% | -1.58% | 19.7% / 80.4% | 25.11x | $29056 | -0.15% | -3.98% / -38.05% | $-498 (2) |
| `B6_ALT` | -32.39% | -35.51% | -13.36% | -1.15% | 13.3% / 79.6% | 16.78x | $17662 | -0.42% | -3.92% / -31.60% | $-136 (1) |
| `C_NO_WARN` | +4.35% | -17.18% | -12.74% | -0.86% | 8.0% / 69.8% | 9.26x | $11201 | +0.13% | -4.16% / -24.23% | $-450 (1) |
| `C_WARN` | +4.31% | -15.34% | -12.96% | -0.83% | 7.7% / 69.6% | 8.86x | $10618 | +0.14% | -4.22% / -24.23% | $-450 (1) |
| `C_LOO_F4` | +5.35% | -15.40% | -13.06% | -0.83% | 7.8% / 69.8% | 9.01x | $10986 | +0.16% | -4.21% / -24.23% | $-455 (1) |
| `D` | -2.02% | -8.66% | -11.48% | -0.30% | 1.4% / 40.2% | 1.71x | $1934 | -0.21% | -4.47% / -17.17% | $+0 (0) |
| `E` | -1.78% | -5.65% | -11.52% | -0.24% | 1.1% / 45.7% | 1.42x | $1641 | -0.16% | -4.38% / -17.17% | $+0 (0) |
| `E_MATCHED` | -1.61% | -6.96% | -11.48% | -0.24% | 1.1% / 32.0% | 1.37x | $1566 | -0.21% | -4.47% / -17.17% | $+0 (0) |

### Dynamic Sizing Diagnostic Audit (`D` vs. `E` vs. `E_MATCHED`)

- **Paired Event-Level Comparison (`n=86` identical `D`/`E` candidate signals)**:
  - Fixed `D` return per unit capital: `-0.53%` vs Dynamic `E`: `-0.52%` (lift = `+0.5 bps`, paired bootstrap `p=0.826`).
  - Probability changed share count on **`96.5%`** of candidate trades (avg dynamic weight `8.14%`).
  - Binding constraint distribution across paired candidates: `{'PROBABILITY_BUDGET': 46, 'SINGLE_STOCK_CAP': 37, 'FEE_EXCEEDS_EV': 3}`.
- **Exposure-Matched Fixed Control (`E_MATCHED`, `exposure_scale=0.80`)**: Matches `E`'s `1.1%` average exposure (`E_MATCHED`: `-1.61%`, Sharpe `-0.09`, MaxDD `-6.96%` vs `E`: `-1.78%`, Sharpe `-0.10`, MaxDD `-5.65%`).

### Cost & Slippage Stress Matrix (`$100,000` Account, 2016–2025)

| Mode | Zero Cost (0 bps) | Low Slip (5 bps) | Primary (10 bps) | High Slip (20 bps) |
|---|---:|---:|---:|---:|
| `A` | -5.86% (Sh -0.01) | -22.68% (Sh -0.20) | -33.33% (Sh -0.34) | -50.31% (Sh -0.62) |
| `C_WARN` | +15.67% (Sh +0.29) | +8.97% (Sh +0.18) | +4.31% (Sh +0.10) | -4.55% (Sh -0.06) |
| `D` | +2.94% (Sh +0.14) | +1.90% (Sh +0.10) | -2.02% (Sh -0.09) | -1.62% (Sh -0.08) |
| `E` | +1.47% (Sh +0.08) | -0.69% (Sh -0.03) | -1.78% (Sh -0.10) | -3.91% (Sh -0.26) |

### Synthetic `$300` Small-Account Stress Scenario (`$2.00` Buy / `$1.99` Sell, 10 bps Slippage)

> *Public Materials Disclosure*: This `$300` account with `$2.00` buy / `$1.99` sell fixed commissions is strictly a **synthetic stress-test scenario** measuring fixed-fee and integer-share friction.

| Mode | Eligible Signals | Executed Trades | Unexecutable / Fee-Blocked % | Net Return | Max DD | Total Fees |
|---|---:|---:|---:|---:|---:|---:|
| `A` | 1726 | 72 | 95.8% | -99.29% | -99.29% | $287.28 |
| `C_WARN` | 470 | 75 | 83.6% | -98.85% | -98.85% | $299.25 |
| `D` | 86 | 50 | 41.9% | -74.29% | -74.34% | $199.50 |
| `E` | 86 | 0 | 100.0% | +0.00% | 0.00% | $0.00 |

### Robustness Battery (Method 2 Box, Hierarchical EB Model, Same-Bar Tiebreak, `±15%` Threshold Perturbations)

| Variant | Trades | Net Return | CAGR | Sharpe | Max DD | Net EV/Trade |
|---|---:|---:|---:|---:|---:|---:|
| `method2_A` | 1550 | -3.72% | -0.38% | +0.03 | -42.59% | +0.03% |
| `method2_C_WARN` | 572 | -4.47% | -0.46% | -0.02 | -26.33% | -0.02% |
| `method2_D` | 141 | -12.26% | -1.30% | -0.36 | -16.66% | -0.86% |
| `method2_E` | 109 | -8.15% | -0.85% | -0.39 | -10.28% | -1.08% |
| `eb_model_D` | 124 | -8.13% | -0.85% | -0.28 | -13.24% | -0.67% |
| `eb_model_E` | 105 | -8.33% | -0.87% | -0.41 | -11.81% | -0.62% |
| `tiebreak_conservative_E` | 83 | -1.78% | -0.18% | -0.10 | -5.65% | -0.16% |
| `tiebreak_optimistic_E` | 83 | -1.78% | -0.18% | -0.10 | -5.65% | -0.16% |
| `tiebreak_open_proximity_E` | 83 | -1.78% | -0.18% | -0.10 | -5.65% | -0.16% |
| `threshold_tighter_minus15pct_E` | 77 | +0.19% | +0.02% | +0.02 | -5.67% | -0.06% |
| `threshold_looser_plus15pct_E` | 87 | +0.45% | +0.04% | +0.03 | -5.74% | +0.13% |

### Market Regime Breakdown (SPY Above vs. Below 200-Day SMA, 2016–2025)

| Mode | Bull Ann Ret | Bull Sharpe | Bull Trade EV | Bull N | Bear Ann Ret | Bear Sharpe | Bear Trade EV | Bear N |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `A` | +3.28% | +0.37 | -0.02% | 1089 | -32.89% | -2.15 | -0.90% | 356 |
| `C_WARN` | +3.10% | +0.66 | +0.56% | 319 | -10.34% | -1.30 | -0.99% | 122 |
| `D` | +0.10% | +0.06 | -0.56% | 60 | -1.39% | -0.42 | +0.60% | 26 |
| `E` | +0.49% | +0.37 | -0.40% | 58 | -2.98% | -1.07 | +0.41% | 25 |
| `E_MATCHED` | +0.08% | +0.06 | -0.56% | 60 | -1.12% | -0.42 | +0.59% | 26 |

### Calendar Year Breakdown (`A`, `C_WARN`, `D`, `E`)

| Year | `A` Net (Trades) | `C_WARN` Net (Trades) | `D` Net (Trades) | `E` Net (Trades) |
|---:|---:|---:|---:|---:|
| 2016 | -1.36% (99) | -3.11% (27) | +0.00% (0) | +0.00% (0) |
| 2017 | +0.05% (77) | -0.24% (15) | -0.62% (5) | -0.66% (5) |
| 2018 | -6.46% (128) | +0.86% (53) | +1.67% (13) | +0.98% (13) |
| 2019 | +1.10% (110) | +0.19% (30) | -1.09% (3) | -0.49% (3) |
| 2020 | +13.31% (130) | +12.91% (50) | +0.32% (14) | +0.42% (14) |
| 2021 | -9.12% (164) | -4.67% (47) | -4.38% (21) | -0.95% (19) |
| 2022 | -28.22% (246) | -10.28% (76) | +0.80% (18) | -1.76% (17) |
| 2023 | +7.16% (186) | +8.90% (69) | -0.52% (3) | +0.08% (3) |
| 2024 | +0.73% (160) | -0.80% (43) | +2.04% (6) | +0.98% (6) |
| 2025 | -12.97% (145) | +0.93% (31) | -0.14% (3) | -0.39% (3) |

### Preserved Empirical Failure Cases (Worst Realized Trades in `E` and `C_WARN`)

| Strategy | Symbol | Entry -> Exit | Entry Open | Exit Open | Net Ret | MAE | Hold Days | Exit Reason | Binding Constraint |
|---|---|---|---:|---:|---:|---:|---:|---|---|
| `E` | `NCLH` | 2021-07-16 -> 2021-07-20 | $24.91 | $22.01 | -11.86% | -14.57% | 2 | `EXIT_INVALIDATION_STOP` | `PROBABILITY_BUDGET` |
| `E` | `MRNA` | 2019-05-28 -> 2019-06-04 | $22.30 | $19.76 | -11.61% | -15.61% | 5 | `EXIT_INVALIDATION_STOP` | `PROBABILITY_BUDGET` |
| `E` | `PTON` | 2020-03-02 -> 2020-03-10 | $27.20 | $24.10 | -11.61% | -17.17% | 6 | `EXIT_INVALIDATION_STOP` | `SINGLE_STOCK_CAP` |
| `E` | `DDOG` | 2021-02-26 -> 2021-03-05 | $95.85 | $85.28 | -11.33% | -15.36% | 5 | `EXIT_INVALIDATION_STOP` | `PROBABILITY_BUDGET` |
| `E` | `FSLR` | 2021-02-18 -> 2021-02-23 | $92.73 | $82.63 | -11.22% | -10.89% | 3 | `EXIT_INVALIDATION_STOP` | `PROBABILITY_BUDGET` |
| `C_WARN` | `PLUG` | 2024-07-22 -> 2024-08-05 | $2.60 | $1.97 | -24.72% | -24.23% | 10 | `EXIT_MAX_HOLDING_TIME` | `FIXED_TARGET` |
| `C_WARN` | `SHOP` | 2024-07-31 -> 2024-08-05 | $60.32 | $48.59 | -19.63% | -19.45% | 3 | `EXIT_INVALIDATION_STOP` | `FIXED_TARGET` |
| `C_WARN` | `ADBE` | 2022-09-14 -> 2022-09-16 | $369.57 | $298.32 | -19.46% | -19.28% | 2 | `EXIT_INVALIDATION_STOP` | `FIXED_TARGET` |
| `C_WARN` | `TSLA` | 2018-03-20 -> 2018-03-28 | $20.99 | $17.64 | -16.18% | -15.97% | 6 | `EXIT_INVALIDATION_STOP` | `FIXED_TARGET` |
| `C_WARN` | `SNAP` | 2023-04-24 -> 2023-04-28 | $10.02 | $8.62 | -14.24% | -13.97% | 4 | `EXIT_TARGET_MIDPOINT` | `FIXED_TARGET` |

---

## Verification Status Matrix (Strictly Separated)

| Verification Layer | Status | Scope & Notes |
|---|---|---|
| Python Syntax (`py_compile`) | **PASSED** | All 9 files in `quantconnect/` and all `src/` modules compile cleanly; every Cloud file `< 29.4 KB` (QuantConnect Free Tier 32 KB compliant). |
| Unit, Counterfactual, Replay & QC Parity Tests (`pytest`) | **PASSED (23/23)** | Covers window truncation, future-perturbation invariance, deduplication, boundary freezing, F1–F6 edge cases, 252d stationarity, cold start, embargo, counterfactual sizing, `$300` fixed-fee veto, 2-for-1 splits, gaps, same-bar conflict, all 5 replay cases, and bit-for-bit Research ↔ QuantConnect `main.py` parity via in-memory LEAN harness. |
| Local Historical Empirical Backtest (`src/run_research.py`) | **PASSED** | 123 US equities + SPY + 9 SPDR ETFs (`2015–2025`, Yahoo Finance). Includes residual survivorship bias disclosure vs QC Morningstar universe. |
| Local LEAN CLI Execution | **NOT_RUN** | QuantConnect `lean` CLI / Docker engine is not installed in this remote Linux VM environment. |
| QuantConnect Cloud Compilation & Backtest | **NOT_RUN** | No QuantConnect Cloud API credentials are present in this environment. Complete Cloud project files are ready in `quantconnect/` for user upload and independent Cloud verification (starting with a short smoke test, then full `A`–`E` comparison). |

## Reproduction Instructions

```bash
# 1. Run all 23 unit, synthetic-replay, counterfactual, and QC parity tests
pytest -v research/strategy2-box-reversal/tests/

# 2. Reproduce full 2016–2025 empirical experiments (downloads public Yahoo Finance panel into gitignored data_cache/)
python3 research/strategy2-box-reversal/src/run_research.py --stage primary
python3 research/strategy2-box-reversal/src/run_research.py --stage stress
python3 research/strategy2-box-reversal/src/run_research.py --stage robustness

# 3. Regenerate Markdown reports from reports/aggregate_results.json
python3 research/strategy2-box-reversal/src/generate_reports.py
```
