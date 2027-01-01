# Factor Specifications (F1–F6) & Phase 2 Research Plan

- **Protocol Version**: `v1.0.0-prereg`
- **Testing Discipline**: All six factors are first tested **independently (one at a time)** inside the **same loose touch event pool** (preserving breakdown and failure samples) before any combination. Factors are **never** collapsed into an arbitrary weighted 0–100 score.

---

## Summary Table

| ID | Factor Name | Window | Earliest Available Time | Missing Handling | Unit Test Module |
|---|---|---|---|---|---|
| **F1** | Box Boundary Drift | `[t-60, t-31]` vs `[t-30, t-1]` | Day $t$ close (`t-1` history) | `NaN` + `f1_missing=True` if sub-window $<20$ bars or $B_1 \le 0$ | `tests/test_factors.py` |
| **F2** | Bounce Amplitude Decay | Prior mature touches ($t_j + 10 \le t$) | Day $t$ close (only mature $t_j+10 \le t$) | `NaN` + `f2_missing=True` if $<2$ mature touches (`low_sample` if $=2$) | `tests/test_factors.py` |
| **F3** | Signed Kaufman Efficiency Ratio | Short $n_s=10$, Long $n_l=40$ | Day $t$ close | `NaN` + `f3_zero_denom=True` if $\sum|\Delta C| \le 10^{-12}$ | `tests/test_factors.py` |
| **F4** | Historical Support Effectiveness | Prior mature touches ($t_j + 10 \le t$), half-life $60\text{d}$ | Day $t$ close (only mature $t_j+10 \le t$) | Raw = `NaN` if $n=0$; EB shrunk to expanding peer prior $\mu_0(t)$ | `tests/test_factors.py` |
| **F5** | False Breakdown Recovery Strength | Day $t$ OHLC vs pre-frozen $L_{\text{ref}}, \text{ATR}_{\text{ref}}$ | Day $t$ close (Day $t+1$ close for next-day confirm -> $t+2$ open) | Explicit regime tag (`NO_PIERCE`, `PIERCE_RECOVERED`, `PIERCE_UNRECOVERED`) | `tests/test_factors.py` |
| **F6** | Market & Sector-Adjusted Residual | Est `[t-80, t-21]`, Pullback `[t-4, t]` (5d) | Day $t$ close | Market-only always computed; sector proxy = `NaN` if ETF history missing | `tests/test_factors.py` |

---

## Detailed Factor Definitions

### F1 — Box Boundary Drift (`f1_box_drift`)
- **Formula**: Split the 60 trading days prior to day $t$ into early half $W_1 = [t-60, t-31]$ and recent half $W_2 = [t-30, t-1]$. Compute robust boundaries $L_k = Q_{0.10}(\text{Low}_{W_k})$, $U_k = Q_{0.90}(\text{High}_{W_k})$, $M_k = (L_k + U_k)/2$, $B_k = U_k - L_k$ for $k \in \{1, 2\}$. Normalize by early width $B_1$:
  $$\text{f1\_lower\_drift} = \frac{L_2 - L_1}{B_1}, \quad \text{f1\_upper\_drift} = \frac{U_2 - U_1}{B_1}, \quad \text{f1\_mid\_drift} = \frac{M_2 - M_1}{B_1}, \quad \text{f1\_width\_change} = \frac{B_2 - B_1}{B_1}$$
- **Regime Classification**:
  - `PARALLEL_DOWN`: `f1_mid_drift < -0.15` and `f1_lower_drift < -0.15` and `f1_upper_drift < -0.15`
  - `UPPER_SAG`: `f1_upper_drift < -0.15` and `f1_lower_drift >= -0.10` (descending triangle)
  - `LOWER_SLIP`: `f1_lower_drift < -0.15` and `f1_upper_drift >= -0.10` (widening floor erosion)
  - `INWARD_COIL`: `abs(f1_mid_drift) <= 0.10` and `f1_width_change < -0.20` (symmetric compression with constant midpoint)
  - `STABLE_OR_UP`: otherwise
- **Directional Hypothesis**: More negative `f1_lower_drift` and `f1_mid_drift` predict higher subsequent breakdown rate $P_{\text{fail}}$ and lower net bounce expectancy.
- **Required Data**: Daily `High`, `Low` for stock $i$ over $[t-60, t-1]$ (split-adjusted point-in-time via `SCALED_RAW`).
- **Counterexample / Failure Mode**: A stock that shifts downward once after an ex-dividend/one-off reset and then forms a *genuinely solid* new horizontal shelf in $W_2$ can show negative `f1_mid_drift` even though the new shelf holds; conversely, a sharp sudden cliff breakdown after 59 flat days will show `f1_lower_drift ≈ 0` right before collapsing.

### F2 — Bounce Amplitude Decay (`f2_bounce_decay`)
- **Formula**: Collect all prior independent touch events $j = 1, \dots, m$ on the same symbol (and box) whose $H=10$ trading-day evaluation period is **fully mature** on or before day $t$ ($t_j + 10 \le t$), including failed and weak bounces. For each event $j$:
  - Box-normalized bounce amplitude: $a_j = \frac{\max_{\tau \in [1, 10]} \text{High}_{t_j+\tau} - \text{Close}_{t_j}}{B_{\text{ref}, j}}$
  - Volatility-normalized bounce amplitude: $a_j^{\text{atr}} = \frac{\max_{\tau \in [1, 10]} \text{High}_{t_j+\tau} - \text{Close}_{t_j}}{\text{ATR}_{\text{ref}, j}}$
  - Market-vol-adjusted amplitude: $a_j^{\text{mkt\_adj}} = a_j / \text{clip}(\text{RV}_{20}^{\text{SPY}}(t_j) / \text{RV}_{60}^{\text{SPY}}(t_j), 0.5, 2.0)$ (controls for market-wide volatility contraction!)
  - Time to midpoint $\tau^{\text{mid}}_j$: first $\tau \in [1, 10]$ where $\text{High}_{t_j+\tau} \ge M_{\text{ref}, j}$, else censored at $11$.
  - Robust slope via **Theil-Sen estimator**:
    $$\text{f2\_amp\_slope} = \text{median}_{1 \le a < b \le m} \frac{a_b - a_a}{b - a}, \quad \text{f2\_ttm\_slope} = \text{median}_{1 \le a < b \le m} \frac{\tau^{\text{mid}}_b - \tau^{\text{mid}}_a}{b - a}$$
    (and `f2_mkt_adj_slope` on $a_j^{\text{mkt\_adj}}$).
- **Directional Hypothesis**: Conditional on equal historical win rate, negative `f2_amp_slope` (shrinking rebounds) and positive `f2_ttm_slope` (slower repair) warn of buyer exhaustion and higher breakdown probability on the next touch.
- **Key Interaction Hypothesis (Explicitly Tested)**: Among high-win-rate boxes (prior win rate $\ge 75\%$ or $\ge 3$ prior wins), compare the decaying-amplitude group (`f2_amp_slope < -0.08`) against the stable-amplitude group (`f2_amp_slope >= -0.02`), controlling for box width $w$, SPY regime, prior touch count $m$, and stock ATR%.
- **Missing Handling**: $m < 2 \implies$ `NaN` with `f2_missing = True`; $m = 2 \implies$ exact difference $a_2 - a_1$ flagged `f2_low_sample = True`; $m \ge 3 \implies$ full Theil-Sen slope.
- **Counterexample / Failure Mode**: Calm volatility contraction (e.g., summer low-VIX regime where SPY realized vol halves) mechanically shrinks raw rebound amplitudes without signaling structural breakdown — hence the explicit `f2_mkt_adj_slope` control.

### F3 — Signed Kaufman Efficiency Ratio (`f3_signed_ker`)
- **Formula**: For window $n \in \{10, 40\}$ ending on day $t$:
  $$\text{SKER}_n(t) = \frac{C_t - C_{t-n}}{\sum_{i=t-n+1}^{t} |C_i - C_{i-1}|} \in [-1, +1]$$
  Compute `f3_sker_short` ($n=10$) and `f3_sker_long` ($n=40$).
- **Directional Hypothesis**: Short-window negative SKER alone often occurs during healthy pullbacks from $U$ to $L$ inside an intact range. Only when **both** short and long windows turn persistently negative (`f3_sker_long < -0.30` and `f3_sker_short < -0.35`) does it signal structural directional trend shift rather than routine oscillation — reducing false-positive vetoes of healthy dips.
- **Zero-Denominator Handling**: If $\sum |C_i - C_{i-1}| \le 10^{-12}$ (e.g., halted/flat/synthetic constant price), return `NaN` and set `f3_zero_denom = True`.
- **Counterexample / Failure Mode**: A sharp gap-down after an earnings shock followed by choppy high-range selling can have huge path length $\sum |\Delta C|$ and therefore moderate `SKER` (e.g. `-0.25`) despite severe structural breakdown; conversely, a very orderly slow stair-step bounce back to $L$ after a single smooth down-leg can temporarily show high-magnitude negative `f3_sker_short`.

### F4 — Historical Support Effectiveness (`f4_support_efficacy`)
- **Formula**: Over all prior mature independent touch events on the same box (and separately same-symbol rolling 252d history) with $t_j + 10 \le t$:
  - Raw counts: mature successes $s$, mature failures $f$, count $n = s + f$, days since last touch $\Delta t_{\text{last}}$.
  - Raw frequency: $\hat{p}_{\text{raw}} = s / n$ (`NaN` if $n = 0$).
  - Empirical-Bayes shrunk rate toward expanding/rolling cross-sectional peer base rate $\mu_0(t)$ (strictly computed from past mature events across all stocks $\le t$; prior weight $m_0 = 6$):
    $$\hat{p}_{\text{eb}} = \frac{s + m_0 \cdot \mu_0(t)}{n + m_0}$$
  - Time-decayed Empirical-Bayes rate (half-life $\lambda = 60$ trading days, $w_j = 2^{-(t - t_j)/60}$):
    $$\hat{p}_{\text{dec}} = \frac{\sum_j w_j y_j + m_0 \cdot \mu_0(t)}{\sum_j w_j + m_0}$$
- **Non-Monotonic Hypothesis**: Do **not** assume monotonicity! Explicitly compare $n = 0$, $n = 1$, $n = 2$ (specifically 2/2 = 100% raw wins), $n = 3\text{--}4$, and $n \ge 5$ to distinguish **support validation** (early tests confirm real demand) from **support exhaustion** (repeated tests absorb resting bids and precede breakdown).
- **Counterexample / Failure Mode**: Small-sample illusion (2/2 = 100% raw win rate shrinks sharply under Empirical Bayes toward $\mu_0(t)$) and stale support (a 9-month-old bounce carries little weight if fundamentals changed, tested via time decay).

### F5 — False Breakdown Recovery Strength (`f5_false_break_recovery`)
- **Formula**: Relative to **pre-frozen** $L_{\text{ref}}$ and $\text{ATR}_{\text{ref}}$ (and $B_{\text{ref}}$) on touch day $t$:
  - Regime tag:
    - `NO_PIERCE`: $\text{Low}_t \ge L_{\text{ref}}$
    - `PIERCE_RECOVERED_SAME_DAY`: $\text{Low}_t < L_{\text{ref}}$ and $\text{Close}_t \ge L_{\text{ref}}$
    - `PIERCE_UNRECOVERED`: $\text{Low}_t < L_{\text{ref}}$ and $\text{Close}_t < L_{\text{ref}}$
  - Penetration depth: $\text{f5\_pen\_atr} = \max(0, L_{\text{ref}} - \text{Low}_t) / \text{ATR}_{\text{ref}}$ (and box-width normalized $\text{f5\_pen\_box} = \max(0, L_{\text{ref}} - \text{Low}_t) / B_{\text{ref}}$).
  - Reclaim margin: $\text{f5\_reclaim\_atr} = (\text{Close}_t - L_{\text{ref}}) / \text{ATR}_{\text{ref}}$.
  - Recovery strength:
    $$\text{f5\_recovery\_strength} = \begin{cases} (\text{Close}_t - \text{Low}_t) / \text{ATR}_{\text{ref}}, & \text{if } \text{PIERCE\_RECOVERED\_SAME\_DAY} \\ 0.0, & \text{if } \text{NO\_PIERCE} \\ - (L_{\text{ref}} - \text{Close}_t) / \text{ATR}_{\text{ref}}, & \text{if } \text{PIERCE\_UNRECOVERED} \end{cases}$$
  - Next-day recovery diagnostic (`PIERCE_RECOVERED_NEXT_DAY`): tracked strictly at Day $t+1$ close and ONLY executable at Day $t+2$ open!
- **Dual Hypothesis**:
  1. Does `PIERCE_RECOVERED_SAME_DAY` reduce subsequent breakdown rate vs `PIERCE_UNRECOVERED` and `NO_PIERCE`?
  2. Does waiting for reclaim raise the executable entry price (`Open[t+1]` or `Open[t+2]`) enough to erode net-of-cost bounce return?
- **Counterexample / Failure Mode**: Dead-cat intraday short-covering rally closes marginally above $L_{\text{ref}}$ on a volatile news day, producing a high `f5_recovery_strength` right before an overnight gap-down continuation.

### F6 — Market & Sector-Adjusted Residual (`f6_residual`)
- **Formula**:
  - **Pre-shock estimation window**: $[t - 80, t - 21]$ (60 trading days ending 20 trading days BEFORE day $t$, preventing the current drop from distorting beta!).
  - **Pullback window**: $[t - 4, t]$ (5 trading days; 10-day window $[t-9, t]$ also computed as diagnostic).
  - **Version A — Market-Only (`f6_mkt_car`, `f6_mkt_z`)**:
    - Fit OLS $r_{i,\tau} = \alpha_i + \beta_{i,m} r_{\text{SPY},\tau} + \varepsilon_{i,\tau}$ on $[t-80, t-21]$.
    - Cumulative abnormal return over pullback: $\text{CAR}_m = \sum_{\tau=t-4}^{t} (r_{i,\tau} - \hat{\alpha}_i - \hat{\beta}_{i,m} r_{\text{SPY},\tau})$.
    - Standardized residual: $z_m = \text{CAR}_m / (\hat{\sigma}_\varepsilon \sqrt{5})$.
  - **Version B — Market + Point-in-Time Sector ETF Proxy (`f6_sec_car`, `f6_sec_z`)**:
    - Because Morningstar `AssetClassification` in QuantConnect is backfilled (not point-in-time), select the tradeable SPDR Sector ETF $s^* \in \{\text{XLB, XLE, XLF, XLI, XLK, XLP, XLU, XLV, XLY}\}$ maximizing correlation between stock $i$'s SPY-residualized return and ETF $s$'s SPY-residualized return strictly over $[t-80, t-21]$.
    - Fit 2-factor OLS $r_{i,\tau} = \alpha_i + \beta_{i,m} r_{\text{SPY},\tau} + \beta_{i,s} r^{\perp}_{s^*,\tau} + u_{i,\tau}$ on $[t-80, t-21]$.
    - Compute 5-day $\text{CAR}_s$ and standardized residual $z_s = \text{CAR}_s / (\hat{\sigma}_u \sqrt{5})$. If sector ETF history is unavailable, `f6_sec_z = NaN` and downstream consumers fall back cleanly to `f6_mkt_z`.
- **Two-Sided Competing Hypotheses** (explicitly tested across quintiles):
  - *Reversal Hypothesis*: Deeply negative residual ($z < -1.5$) reflects temporary liquidity/overreaction overshoot and bounces harder.
  - *Idiosyncratic Information / Relative Strength Hypothesis*: Deeply negative residual reflects firm-specific negative fundamentals (earnings miss, guidance cut, downgrade) leading to breakdown, whereas resilient / mildly positive residuals hold support better.
- **Counterexample / Failure Mode**: Structural regime change in a company's business makes pre-shock $[t-80, t-21]$ beta stale; or sector-wide crash causes negative stock return with $z_s \approx 0$ even as the entire sector breaks down together.

---

## Phase 2 Candidate Factor Research Plan (Deferred — Not Substituted for Phase 1)

Phase 1 runs **100% standalone** without news feeds, paid third-party APIs, or proprietary local datasets. Only after Phase 1 verification completes (including QuantConnect Cloud validation) should Phase 2 evaluate the following extensions, each justified by distinct incremental information beyond F1–F6:

1. **Box Traversal Efficiency**: Ratio of realized bounce path efficiency (up-leg vs down-leg duration and path smoothness inside the box). *New info beyond F2/F3*: distinguishes sluggish, labored climbs against supply from crisp, low-friction rebounds even when peak amplitudes are identical.
2. **Decline Acceleration (Second Derivative of Approach)**: Rate of change of downward velocity into $L_{\text{ref}}$ (`ret_3d - ret_6d_to_3d`, normalized by ATR). *New info beyond F3*: catches sudden capitulation / cliff risk before 40-day SKER reacts.
3. **Market Breadth & Cross-Sectional Breakdown Clustering**: Fraction of universe stocks simultaneously piercing their frozen $L_{\text{ref}}$ or trading below 50d SMA. *New info beyond F6*: F6 removes market/sector index return, whereas breadth measures systemic liquidation and correlated overnight gap-down risk.
4. **Point-in-Time News & Fundamental Shocks**: Earnings dates, 8-K filings, guidance cuts, and news sentiment timestamped strictly at **first public release timestamp** (e.g., Benzinga / SEC EDGAR timestamps in QuantConnect). *Crucial safeguard*: absence of news coverage $\neq$ absence of bad news; missingness must be explicitly modeled as `NO_COVERAGE` vs `QUIET`.
5. **Volatility × Turnover Interaction**: Joint abnormality of relative dollar volume (`vol / adv20`) and intraday range expansion (`(H-L)/ATR`) at support. *New info beyond F5*: separates high-volume institutional absorption (bullish capitulation wick) from high-volume distribution breakdown or low-volume air pockets.
6. **Net-of-Cost Headroom & Payoff Asymmetry Ratio**: Exact `(M_ref - Open_est - costs) / (Open_est - L_break + costs)` evaluated pre-trade. *New info beyond F1–F6*: measures structural reward-to-risk geometry directly rather than directional probability, especially binding on tight boxes or small accounts.
