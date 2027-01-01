# Strategy 2 Research Protocol — US Equity Box Reversal & Structural Failure Early Warning

- **Protocol Version**: `v1.0.0-prereg`
- **Status**: Pre-registered and committed **prior to** downloading the empirical equity panel or viewing any backtest/validation results.
- **Scope**: Research and historical backtesting only (US equities, long-only, cash permitted indefinitely).
- **Author Role**: Lead Quantitative Researcher & QuantConnect LEAN Engineer (clean-room design; zero reuse of prior strategies, scoring weights, symbol lists, parameters, or historical results).

---

## 1. Core Research Question

> Two US stocks are both near the bottom of their respective historical trading ranges ("boxes") today, and both have bounced from support multiple times in the past. Using **only information strictly available at today's market close**, can we predict in advance which stock still has mean-reversion repair capacity and which stock is transitioning from range-bound oscillation into a one-sided downtrend? And after realistic transaction costs, slippage, integer-share constraints, and cash limits, does that probabilistic distinction improve capital allocation?

---

## 2. Data Coverage, Point-in-Time Discipline & Survivorship Disclosure

### 2.1 QuantConnect Cloud Target Universe (Production Backtest Specification)
- **Dataset**: QuantConnect US Equities (`Resolution.DAILY`, `DataNormalizationMode.RAW` for subscriptions; `DataNormalizationMode.SCALED_RAW` for corporate-action indicator rehydration) + Morningstar US Fundamental Universe (includes delisted equities, excludes ETFs, ADRs, and OTC).
- **Daily Point-in-Time Filter** (no future lookahead):
  - `has_fundamental_data == True`
  - `price > 5.0` (raw price on date $t$)
  - `dollar_volume > 10_000_000` (USD)
  - Listing age $\ge 90$ calendar days via `symbol.id.date` (from US Equity Security Master, NOT backfilled `IPODate`)
  - Top `universe_size = 150` by daily `dollar_volume` (parameterizable; keeps node RAM $\approx 0.75\text{--}1.0\text{ GB}$ within Cloud node limits).
- **Backfill Contamination Ban** (verified against QuantConnect v2 Fundamental Universes documentation):
  - **FORBIDDEN** to filter or group using `SecurityReference.ShareClassStatus`, `IPODate`, `DelistingDate`, `DelistingReason`, `CompanyReference.CompanyStatus`, or `AssetClassification.MorningstarSectorCode` / `MorningstarIndustryCode`, because QuantConnect's Morningstar reference and classification fields store *current* values on historical dates.
  - Delistings and ticker changes are handled strictly point-in-time via `Delisting` (`DelistingType.WARNING` -> MOO liquidation) and `SymbolChangedEvent`.
  - Sector exposure in F6 uses **strictly point-in-time tradeable SPDR Sector ETFs** (`XLB, XLE, XLF, XLI, XLK, XLP, XLU, XLV, XLY` — all live since Dec 1998) selected purely by pre-shock rolling residual correlation, with a market-only (`SPY`) fallback whenever sector ETF data is absent.

### 2.2 Local VM Research Panel (Empirical Validation Dataset)
- **Source**: Public Yahoo Finance daily OHLCV (raw `Open, High, Low, Close, Volume` + `Adj Close` / splits / dividends), downloaded at runtime into a gitignored local cache (never committed to the public repository).
- **Span**: `2015-01-01` to `2025-12-31` (`2015` used strictly as warmup buffer so all rolling windows and factors are warm on `2016-01-01`).
- **Universe Composition**: Pre-registered fixed panel of 120 liquid US equities spanning all major sectors, market caps, and beta profiles — deliberately including **both** resilient compounders/cyclicals **and** major structural decliners / range-breakdown names (e.g., `INTC`, `WBA`, `BA`, `PYPL`, `ZM`, `PTON`, `TDOC`, `PARA`, `VFC`, `M`, `KSS`, `AAL`, `CCL`, `NCLH`, `SNAP`, `BABA`, `DOCU`, `MRNA`, `NVAX`, `PLUG`, `ENPH`, `FSLR`, `RIVN`, `LCID`, `U`, `ROKU`, `SQ`/`XYZ`, `ETSY`, `CHWY`, `BYND`) alongside `SPY` and the 9 SPDR sector ETFs.
- **Explicit Limitation**: Because Yahoo Finance lacks delisted tickers and historical index membership snapshots, the local empirical panel still contains **residual survivorship bias** relative to QuantConnect Cloud's Morningstar/Security Master universe. Therefore, all local empirical results are explicitly labeled as *local research-panel backtests* and must be confirmed on QuantConnect Cloud before any live/paper promotion.

### 2.3 Chronological Splits (Pre-Registered Before First Run)
| Split | Date Range | Role |
|---|---|---|
| Warmup | `2015-01-01` – `2015-12-31` | Indicator, box, and initial walk-forward history accumulation (no scored trades) |
| Development (Dev) | `2016-01-01` – `2020-12-31` | Verify data/order pipeline, inspect factor behavior, select candidate model architecture |
| Forward Validation (Val) | `2021-01-01` – `2022-12-31` | Out-of-sample check across 2021 rotation & 2022 bear market; freeze model choices |
| Final Holdout (Holdout) | `2023-01-01` – `2025-12-31` | Locked one-shot evaluation after freezing model choice; no parameter tuning after inspecting |

*Disclosure*: Because all periods through 2025 occurred before today's calendar date, even Holdout is strictly labeled as **historical out-of-sample testing**, never live prospective validation.

---

## 3. Exact Timestamps & Execution Convention

Every generated signal logs four explicit timestamps:
1. **`feature_cutoff_time`**: Day $t$ market close (`16:00 ET`), using strictly OHLCV bars $\le t$.
2. **`decision_time`**: Day $t$ post-close (`16:00 ET`), immediately after daily bar $t$ completes.
3. **`order_submit_time`**: Day $t$ post-close (`16:00 ET`), submitting a `MarketOnOpenOrder` (MOO) for Day $t+1$.
4. **`fill_time`**: Day $t+1$ opening auction (`09:30 ET`), executing at `Open[t+1]` adjusted for adverse slippage (`+slip` on buys, `-slip` on sells).

**Strict Anti-Leakage Rules**:
- Never fill at Day $t$'s close after inspecting Day $t$'s close.
- Never fill at Day $t$'s open after inspecting Day $t$'s open or close.
- Never assume stop-loss orders fill cleanly at the stop trigger price; overnight gaps below the invalidation line are absorbed at actual next-day open.
- Holding period is measured strictly in **trading days**.
- On daily bars, if an intraday target touch (`High >= M_ref`) and intraday breakdown (`Low <= L_break`) occur on the same bar $\tau$, the default rule applies **conservative ordering (stop/invalidation first)**; sensitivity under optimistic and open-proximity ordering is reported separately.

---

## 4. Box Identification Methods

### 4.1 Candidate Methods Considered
1. **Method 1 (Primary — `PivotQuantileBox`, CSQ-Box)**: Causal confirmed swing highs/lows ($k=2$ right-bar confirmation lag; earliest available date = pivot date $+ 2$) combined with winsorized bar-quantile clipping over lookback $W = 60$ trading days ending at $t - 1$.
   - *Why chosen as Primary*: Transparent, $O(W)$ per bar, zero lookahead, robust to single-day outlier wicks, directly models the trader's concept of repeated support/resistance visits, and easy to falsify.
2. **Method 2 (Robustness — `QuantileChannelBox`)**: Non-pivot rolling order-statistic channel using $Q_{0.10}(\text{Low})$ and $Q_{0.90}(\text{High})$ over $[t-W, t-1]$ with OLS trend-slope bound and alternating band visits.
   - *Role*: Used in robustness checks to verify that factor separation and breakdown warnings are not artifacts of pivot confirmation.
3. **Method 3 (Literature Reference Only — KDE / Volume-Profile Clustering)**: Kernel density peaks on price-volume histograms.
   - *Why NOT Primary*: Sensitive to bandwidth hyperparameter, higher CPU cost inside daily QuantConnect universes, and harder to freeze cleanly without arbitrary peak-matching heuristics.

### 4.2 Exact Rules for Primary Method (`PivotQuantileBox`)
Evaluated on bars $[t-W, t-1]$ ($W = 60$ trading days strictly before touch day $t$):
- **Confirmed Pivot Low at bar $i$**: $\text{Low}_i \le \text{Low}_j\;\forall j \in [i-2, i+2]$, strictly $<$ at least one neighbor, and $i + 2 \le t - 1$.
- **Confirmed Pivot High at bar $i$**: $\text{High}_i \ge \text{High}_j\;\forall j \in [i-2, i+2]$, strictly $>$ at least one neighbor, and $i + 2 \le t - 1$.
- **Volatility Scale**: $\text{ATR}_{14}$ = 14-day mean True Range up to $t-1$.
- **Boundary Estimates** (requires $\ge 2$ confirmed pivot lows and $\ge 2$ confirmed pivot highs):
  - $L = \text{clip}(\text{median}(\text{pivot\_lows}),\; Q_{0.05}(\text{Low}),\; Q_{0.35}(\text{Close}))$
  - $U = \text{clip}(\text{median}(\text{pivot\_highs}),\; Q_{0.65}(\text{Close}),\; Q_{0.95}(\text{High}))$
  - $M = (L + U)/2$, $B = U - L$, $w = B / M$
  - Band half-thickness: $\delta = \min(0.25 B,\; \max(0.12 B,\; 0.50 \cdot \text{ATR}_{14}))$
- **Structural Validity Criteria** (to instantiate a new `box_id`):
  1. Relative width $w \in [0.08, 0.45]$ (covers round-trip friction while excluding crash/bubble regimes).
  2. Width-to-volatility $B \ge 2.5 \cdot \text{ATR}_{14}$ (non-trivial multi-day structure).
  3. Independent visits: $\ge 2$ lower-band visits ($\text{Low} \le L + \delta$, separated by excursion above $L + 0.35 B$) AND $\ge 2$ upper-band visits ($\text{High} \ge U - \delta$, separated by excursion below $U - 0.35 B$), with $\ge 2$ alternating low↔high transitions.
  4. Range containment: $\ge 75\%$ of closes in $[t-W, t-1]$ lie within $[L - 0.15 B, U + 0.15 B]$ (tolerates extreme wicks).
  5. Loose initial drift guard at creation: $|\text{mid\_drift}| \le 0.45$ (excludes vertical crashes at birth while intentionally retaining slow downtrends/decaying boxes in the loose touch event pool).

### 4.3 Boundary Freezing, Shadow Tracking & Event Deduplication
- **Freezing**: Every valid box receives a unique `box_id` and freezes `(L_ref, U_ref, M_ref, B_ref, atr_ref, delta_ref, created_date)` BEFORE the touch occurs.
- **Shadow Boundaries**: Rolling `(L_roll, U_roll, M_roll, B_roll)` are updated daily alongside frozen references solely to measure drift (F1) and structural decay — NEVER to rewrite frozen `L_ref` or erase a past breakdown!
- **Corporate Action Scaling**: Under `RAW` prices, when a split occurs with LEAN `split_factor` ($0.5$ for 2-for-1 split), frozen price levels (`L_ref, U_ref, M_ref, B_ref, atr_ref, delta_ref, L_break`) are multiplied by `split_factor`, preserving exact economic ratios while rolling bar buffers rehydrate via `SCALED_RAW`.
- **Loose Touch Event Trigger**: On day $t$ with an active non-invalidated box, $\text{Low}_t \le L_{\text{ref}} + \delta_{\text{ref}}$ AND $\text{Close}_t \le L_{\text{ref}} + 1.50 \cdot \delta_{\text{ref}}$. Each independent touch receives a unique `touch_event_id`.
- **Consecutive-Day Deduplication & Re-arm Rule**: Once a touch episode opens, consecutive or nearby days hugging the bottom do **not** emit duplicate events. A new independent touch event on the same `box_id` can only trigger after (a) at least 1 daily close above $L_{\text{ref}} + 0.35 B_{\text{ref}}$, AND (b) $\ge 3$ trading days elapsed since the prior touch open with $\ge 2$ bars closing above $L_{\text{ref}} + \delta_{\text{ref}}$.
- **Event Retention & Error Taxonomy**: All events are logged, including rejected, unexecutable, and broken events, tagged as: `NOT_A_BOX`, `BOX_VALID_BOUNCED`, `BOX_VALID_LATER_FAILED`, `BOX_VALID_TIMEOUT`, `RISK_VETOED`, `RIGHT_DIRECTION_COST_BLOCKED`.

---

## 5. Lifecycle State Machine, Outcomes & Probability Targets

### 5.1 Box States (`UNKNOWN`, `FORMING`, `STABLE`, `DECAYING`, `INVALIDATED`)
- **`UNKNOWN`**: Warmup incomplete or no active box.
- **`FORMING`**: Newly instantiated box with $< 2$ mature post-creation touches (or age $< 10$ trading days) and $< 2$ decay warning flags.
- **`STABLE`**: Active box with $\ge 2$ mature prior touches (or age $\ge 10$ trading days) and $< 2$ decay warning flags.
- **`DECAYING` (Early Warning State — strictly pre-breakdown)**: Box not yet confirmed broken, but $\ge 2$ causal deterioration signals trigger simultaneously:
  1. `f1_lower_drift < -0.15` or (`f1_mid_drift < -0.15` and `f1_upper_drift < -0.15`)
  2. `f2_amp_slope < -0.08` (with $\ge 2$ mature prior bounces) or `f2_ttm_slope > 1.5`
  3. `f3_sker_long < -0.30` and `f3_sker_short < -0.35`
  4. `Close_t < L_ref` (unrecovered pierce, still $\ge L_{\text{break}}$)
  5. `f6_mkt_z < -1.75` and `f3_sker_short < -0.40`
  - *Recovery to `STABLE`*: Daily close $\ge M_{\text{ref}}$ with `f1_lower_drift >= -0.10` and `f3_sker_long >= -0.20`.
- **`INVALIDATED`**: Confirmed breakdown relative to frozen $L_{\text{ref}}$:
  $$L_{\text{break}} = L_{\text{ref}} - \max(0.20 \cdot B_{\text{ref}},\; 0.75 \cdot \text{ATR}_{\text{ref}})$$
  Triggered on the first day $\tau$ where either $\text{Close}_\tau < L_{\text{break}}$ OR two consecutive closes $< L_{\text{ref}} - 0.10 B_{\text{ref}}$.
  - *Rebuild*: Blocked from new entries until $\ge 20$ trading days post-invalidation AND a new structural box satisfies all Section 4.2 criteria with a fresh `box_id`.
- **Upside Completion**: 2 consecutive closes $> U_{\text{ref}} + \max(0.25 B_{\text{ref}}, 1.0 \cdot \text{ATR}_{\text{ref}})$ closes the old `box_id` as `UPSIDE_BREAKOUT` cleanly.

### 5.2 Horizon ($H = 10$ Trading Days) & Three Verifiable Probability Heads
1. **$P_{\text{fail}}(H)$**: Probability of confirmed breakdown relative to frozen $L_{\text{ref}}$ within $[t+1, t+10]$.
2. **Mutually Exclusive Triple-Barrier Bounce Probabilities $(p_{\text{win}}, p_{\text{loss}}, p_{\text{to}})$** (summing to 1, measured from executable entry `Open[t+1]`):
   - `HIT_TARGET` ($p_{\text{win}}$): reaches $M_{\text{ref}}$ before invalidation within $H=10$ trading days (same-bar conflict resolved conservatively as stop-first).
   - `HIT_STOP` ($p_{\text{loss}}$): confirmed invalidation / breakdown before target within $H=10$ trading days.
   - `TIMEOUT` ($p_{\text{to}}$): neither triggered within $H=10$ trading days; exits MOO at Day $t+11$ open (conditional return $g_{\text{to}}$ estimated separately).
   - *Uniform Reference Benchmark*: Also report 5-day and 10-day $+5\%$ hit rates separately from actual executable net returns.
3. **$P_{\text{tail}}(H)$ & Tail Severity ($\text{ES}_{\text{tail}}$)**:
   - Probability that realized exit net return (including overnight gaps & slippage) $\le -8.0\%$ (also report holding-period MAE $\le -8.0\%$), paired with conditional expected loss magnitude $\text{ES}_{\text{tail}} = \mathbb{E}[r \mid r \le -8.0\%]$.

*Non-Independence Rule*: Never add $P_{\text{fail}} + p_{\text{win}} + P_{\text{tail}}$ or multiply correlated probabilities as independent. Each head outputs `(prob, uncertainty_se, n_eff)`.

---

## 6. Walk-Forward Calibration & Position Sizing Specification

- **Strict Embargoed Walk-Forward Training**: At decision date $t$, probability models fit ONLY on mature historical touch events whose $H=10$ evaluation window ended on or before $t$ ($t_j + H \le t$). Zero full-period fitting.
- **Two Interpretable Models Compared Out-of-Sample**:
  1. `HierarchicalEBModel`: Hierarchical Empirical-Bayes shrinkage frequency stratified by box state & warning flags toward expanding peer base rates.
  2. `CalibratedLogisticModel`: L2-regularized logistic/multinomial regression on standardized F1–F6 features (with explicit missingness indicators) + out-of-fold Platt/temperature calibration trained solely on expanding OOF predictions.
  - Adopt `CalibratedLogisticModel` over `HierarchicalEBModel` ONLY if out-of-sample Brier Score / Log-Loss improves on Val!
- **Cold-Start Degradation**: When mature training samples $N_{\text{mature}} < 30$, emit `cold_start = True`, high uncertainty ($\sigma_p \ge 0.15$), and heavily shrunk prior probabilities; never fabricate confident probabilities, default to full size, or silently revert to fixed sizing.
- **Exact Dollar-EV Position Sizing (Experiment E)**:
  - For candidate integer shares $q \ge 1$, evaluate net dollar expected value explicitly subtracting exact fixed + variable buy/sell fees (`buy_fee(q) + sell_fee(q)`) and two-way slippage:
    $$\mathbb{E}[\text{PnL}_\$ (q)] = q \cdot P_{\text{est}} \cdot \left( p_{\text{win}} g_{\text{win}} - p_{\text{loss}} l_{\text{loss}} + p_{\text{to}} g_{\text{to}} - 2 s_{\text{slip}} \right) - F_{\text{buy}}(q) - F_{\text{sell}}(q)$$
  - Risk budget $f_{\text{risk}}$ increases monotonically with positive uncertainty-adjusted edge, decreases monotonically with $P_{\text{fail}}$, $P_{\text{tail}} \cdot |\text{ES}_{\text{tail}}|$, and $\sigma_p$, subject to logged sequential constraints: single-stock cap ($12\%$ equity), gross exposure cap ($80\%$ equity; tightened to $40\%$ in SPY stress regimes), correlated-slot penalty, cash + $5\%$ MOO gap buffer, integer floor, and strict positive net-EV after exact dollar fees.

---

## 7. Experiment Matrix, Cost Scenarios & Statistical Rules

### 7.1 Stratified Experiment Ladder
| ID | Description | Sole Major Change vs Prior Step |
|---|---|---|
| `A` | Naive box-bottom buy, fixed size (10% equity/slot, max 8 slots) | Baseline: position near box bottom alone |
| `B1`–`B6` | `A` + single factor `F1`..`F6` (one at a time) | Independent incremental value of each factor |
| `C_no_warn` | Combined candidate factors (fixed size), warning OFF + LOO ablations | Factor combination & redundancy check |
| `C_warn` | Same candidate factors as `C_no_warn`, early warning + risk veto ON | Pre-breakdown warning value vs missed bounces |
| `D` | `C_warn` + calibrated probability trade filter, fixed size | Does probabilistic screening raise per-trade net EV? |
| `E` | Reuses `D` signals/exits/costs; probability-driven dollar-EV sizing | Does probabilistic sizing improve risk-adjusted portfolio returns? |
| `E_matched` | Reuses `D`/`E` signals/exits/costs; fixed size matched to `E` avg exposure | Separates allocation alpha from simple exposure reduction |
| `Benchmarks` | `Cash (0%)` and `SPY Buy & Hold` | External opportunity-cost baselines |

### 7.2 Cost Scenarios (Single-Source, No Double Charging)
| Scenario | Initial Cash | Commission Model | Slippage (per side) | Notes |
|---|---|---|---|---|
| `standard_10bps` (Primary) | \$100,000 | `max($1.00, $0.005 * qty)` capped at 1% notional | 10 bps (`0.0010`) | Research primary |
| `standard_5bps` | \$100,000 | Same | 5 bps (`0.0005`) | Low-slippage sensitivity |
| `standard_20bps` | \$100,000 | Same | 20 bps (`0.0020`) | High-slippage sensitivity |
| `small_300_synthetic` | \$300 | Fixed \$2.00 buy / \$1.99 sell | 10 bps (`0.0010`) | Synthetic small-account stress test |
| `zero_cost` | \$100,000 | \$0.00 | 0 bps | Gross vs net attribution |

### 7.3 Statistical Discipline & Attempt Budget
- **Time-Block Bootstrap**: 20-trading-day monthly blocks ($B = 1000$ resamples, fixed seed) to compute 95% confidence intervals on pairwise metric differences (`B_k - A`, `C_warn - C_no_warn`, `D - C_warn`, `E - D`, `E - E_matched`).
- **Effective Sample Size ($N_{\text{eff}}$)**: Explicitly computed accounting for same-day multi-stock clustering and same-box repeated touches using Kish/cluster-variance inflation factor.
- **Multiple Testing**: Track total tested hypotheses ($K = 6$ single factors + 5 main ladder contrasts) and apply Benjamini-Hochberg FDR q-values alongside raw p-values.
- **Max Attempt Budget**:
  - **1 pre-registered primary run** across Dev / Val / Holdout using locked `v1.0.0-prereg` definitions.
  - **At most 1 pre-planned diagnostic sensitivity pass** (Method 2 box check, ±15% threshold perturbation, conservative vs optimistic same-bar tie-break, cost stress).
  - **Prohibited**: Iteratively redefining "what is a box" or "what is a success" after viewing Dev/Val/Holdout returns to rescue performance.

---

## 8. Pre-Registered Failure & Decision Criteria (落败标准)

1. **Factor Rejection (`F1`–`F6`)**: Drop a factor if on Dev+Val it fails to achieve either (a) breakdown-rate separation $\ge 2.0$ pp (or PR-AUC / Brier Skill improvement with block-bootstrap 95% CI excluding 0) OR (b) positive net expectancy gain per trade after `standard_10bps` costs consistent across both Dev and Val.
2. **Early Warning Rejection**: Conclude early warning is ineffective if median pre-breakdown lead time $< 1$ trading day, OR if saved drawdown/loss from avoided failures does not offset opportunity cost of missed winners while failing to reduce portfolio max drawdown or CVaR.
3. **Dynamic Sizing Rejection**: Conclude dynamic sizing did not work if (a) $< 25\%$ of executed orders change share count because of probability inputs (i.e., overwhelmed by caps/rounding/cash/fees), OR (b) `E` fails to improve net Sharpe or Calmar over BOTH `D` and `E_matched` on Val and Holdout.
4. **Overall Verdict Rule**:
   - **Proceed to Paper Trading**: Only if Holdout net CAGR $> 0$, net Sharpe $> 0.50$, beats Cash net of costs, `C_warn > C_no_warn`, `E > max(D, E_matched)` on risk-adjusted metrics, **AND** QuantConnect Cloud point-in-time backtest independently confirms positive net edge.
   - **Continue Research (Phase 2)**: If predictive layer (factor separation, early warning lead time, or probability calibration) demonstrates genuine OOS skill, even if portfolio net return is weak/negative due to identifiable execution or universe bottlenecks.
   - **Abandon This Version**: If naive box-bottom trading has negative net expectancy after costs, F1–F6 show no reliable OOS separation, early warning fails to beat naive baselines ahead of breakdown, AND probability sizing adds no risk-adjusted lift.

---

## 9. Version & Change Log

| Version | Date | Summary & Reason |
|---|---|---|
| `v1.0.0-prereg` | 2026-12-25 | Initial pre-registered protocol locked prior to any empirical data inspection or backtest execution (`83ae5a2`). |
| `v1.0.1-pre-empirical` | 2026-12-25 | Adjusted `kelly_fraction` from `0.35` to `0.08` (eighth-Kelly) after synthetic counterfactual unit tests revealed `0.35` saturated `max_risk_budget_pct` and `max_single_weight` across moderate-to-high edge inputs; fixed `INWARD_COIL` precedence in F1 regime tagging. Recorded strictly **before** any empirical market data download or run. |
| `v1.0.2-dev-bugfix` | 2026-12-25 | Fixed Dev-only (`2015-2016`) sanity-check findings before running Val/Holdout: (a) replaced `np.quantile`/`np.median` on 60-bar windows with exact pure-Python linear order statistics (~20x faster in Research and QuantConnect Cloud); (b) fixed double-counting bug where `_check_prob_screen` and `adj_edge` subtracted linear `p_fail` and `p_tail` penalties on top of `-p_loss * l_loss` (which already prices stops and tail losses), keeping `p_fail` and `p_tail` strictly as monotonic multiplicative risk-budget scalers inside `compute_position_size`. |
| `v1.0.3-spec-bugfix` | 2026-12-25 | Fixed spec-mismatch bug caught when auditing Holdout (`2023–2025`): `StrategyEngine.process_day` passed unbounded cumulative `tracker.touch_events` (since 2015) into F2/F4 instead of the rolling 252-trading-day history specified in `factors.md`, causing `f4_n_hist > 6` to behave as a non-stationary calendar clock that rejected 98.2% of Holdout touches (`E` had 1 Holdout trade). Scoped `prior_mature` strictly to `(cur_bar_idx - ev.bar_idx) <= 252` with zero threshold changes; both the buggy `v1.0.2` observation and stationary `v1.0.3` results are documented transparently in `experiments.md`. |
