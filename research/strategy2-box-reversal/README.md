# Strategy 2 — US Equity Box Reversal & Structural Failure Early Warning

> **Scope**: Independent quantitative research & historical backtesting only (US equities, long-only, cash allowed indefinitely). Do **not** deploy to live trading or connect a brokerage account without independent out-of-sample QuantConnect Cloud validation.

## 1. Research Question

> Two US stocks are both trading near the bottom of their respective historical trading ranges ("boxes") today, and both have rebounded from support multiple times before. Using **only information available at today's market close**, can we predict in advance which stock still retains repair capacity versus which stock is transitioning from range-bound oscillation into a one-sided downtrend — and does that probabilistic distinction improve capital allocation net of transaction costs?

## 2. Repository Layout

```text
research/strategy2-box-reversal/
├── README.md                    # English overview, Cloud guide & parameters
├── README.zh-CN.md              # Chinese overview, Cloud guide & parameters
├── protocol.md                  # Pre-registered research protocol & version log (v1.0.0 -> v1.0.3)
├── factors.md                   # Exact formulas, hypotheses, missingness & Phase 2 plan for F1–F6
├── experiments.md               # Full A–E, LOO ablation, Dev/Val/Holdout & bootstrap log
├── quantconnect/                # Self-contained QuantConnect Cloud Python project (all files < 30 KB)
│   ├── main.py                  # QCAlgorithm entrypoint (parameterized, PIT universe, corporate actions)
│   ├── config.py                # StrategyConfig & single-source CostModelConfig
│   ├── box_models.py            # Bar, FrozenBox, ShadowBounds, BoxState, TouchEvent dataclasses
│   ├── box_engine.py            # Primary (PivotQuantile) & Robustness (QuantileChannel) causal detectors
│   ├── factors.py               # Causal F1–F6 implementations (zero lookahead, PIT SPDR sector proxy)
│   ├── state_machine.py         # Lifecycle states (FORMING/STABLE/DECAYING/INVALIDATED) & A–E gates
│   ├── probability_model.py     # Walk-forward Hierarchical EB & pure-NumPy L2 Logistic + OOF Platt
│   ├── position_sizer.py        # Counterfactual-monotonic Dollar-EV sizer & fixed-size controls
│   └── strategy_core.py         # Platform-agnostic daily engine shared verbatim with local research
├── src/                         # Local empirical runner, Yahoo Finance cache loader & report builder
├── tests/                       # 23 unit, counterfactual, 5-case replay, and Research↔QC parity tests
└── reports/                     # Publishable aggregate results, full research report & replay transcripts
    ├── aggregate_results.json
    ├── research_report.md
    └── replay_cases.md
```

## 3. Quickstart: QuantConnect Cloud Import & Backtest

Every `.py` file inside [`quantconnect/`](quantconnect/) is **under 30 KB** (well within QuantConnect Free Tier's 25-file / 32 KB per-file quota) and depends only on LEAN `AlgorithmImports`, Python stdlib, and `numpy` (pre-installed in QuantConnect Cloud).

### Step-by-Step Cloud Setup
1. Create a new **Python** project in QuantConnect Cloud Algorithm Lab (e.g., `SellTheNews_Strategy2`).
2. Replace the default `main.py` with [`quantconnect/main.py`](quantconnect/main.py).
3. Add the remaining 8 `.py` files from [`quantconnect/`](quantconnect/) to the **project root** (same flat directory as `main.py`):
   `config.py`, `box_models.py`, `box_engine.py`, `factors.py`, `state_machine.py`, `probability_model.py`, `position_sizer.py`, `strategy_core.py`.
4. Configure **Project Parameters** (zero source-code edits required):

| Parameter | Default | Accepted Values / Purpose |
|---|---|---|
| `experiment_mode` | `E` | `A`, `B1`–`B6`, `B6_ALT`, `C_NO_WARN`, `C_WARN`, `C_LOO_F1`–`F6`, `D`, `E`, `E_MATCHED` |
| `single_factor` | `none` | `F1`–`F6` (optional alias when `experiment_mode = B`) |
| `start_date` | `2016-01-01` | Backtest start `YYYY-MM-DD` (algorithm automatically warms up 200 calendar days prior) |
| `end_date` | `2025-12-31` | Backtest end `YYYY-MM-DD` |
| `initial_cash` | `100000` | `100000` (primary) or `300` (synthetic small-account stress test) |
| `cost_scenario` | `standard_10bps` | `standard_10bps`, `standard_5bps`, `standard_20bps`, `small_300_synthetic`, `zero_cost` |
| `slippage_bps` | *(empty)* | Optional numeric override in basis points per side (e.g., `5`, `10`, `20`) |
| `universe_size` | `150` | Daily top-N liquid US equities (`price > $5`, `dollar_volume > $10M`, listing age `>= 90d`) |
| `box_method` | `pivot_quantile` | `pivot_quantile` (Method 1 Primary) or `quantile_channel` (Method 2 Robustness) |
| `prob_model` | `calibrated_logistic` | `calibrated_logistic` or `hierarchical_eb` |
| `exposure_scale` | `1.0` | Fixed-size multiplier for `E_MATCHED` exposure-matched control |

5. **Recommended Validation Sequence on QuantConnect Cloud**:
   - **Smoke Test first**: `start_date=2023-01-01`, `end_date=2023-06-30`, `universe_size=60`, `experiment_mode=C_WARN` (verify universe selection, warmup, signals, MOO fills, fees, and exits; check `[SUMMARY]` log).
   - **Formal Point-in-Time Comparison**: Run `A`, `C_NO_WARN`, `C_WARN`, `C_LOO_F4`, `D`, `E`, and `E_MATCHED` across `2016-01-01`–`2025-12-31` (`standard_10bps`), plus `small_300_synthetic` (`initial_cash=300`) stress test.

## 4. Quickstart: Local Verification & Reproduction

```bash
# Run all 23 unit, counterfactual, 5-case replay, and Research↔QuantConnect parity tests
pytest -v research/strategy2-box-reversal/tests/

# Reproduce the 2016–2025 local research-panel experiments (caches Yahoo Finance data into gitignored data_cache/)
python3 research/strategy2-box-reversal/src/run_research.py --stage primary
python3 research/strategy2-box-reversal/src/run_research.py --stage stress
python3 research/strategy2-box-reversal/src/run_research.py --stage robustness

# Regenerate Markdown reports from reports/aggregate_results.json
python3 research/strategy2-box-reversal/src/generate_reports.py
```

## 5. Verification Status & Key Limitations

| Verification Layer | Status | Details |
|---|---|---|
| Python Syntax (`py_compile`) | **PASSED** | All 9 `quantconnect/*.py` files (`< 30 KB` each) & `src/*.py` compile cleanly |
| Unit, Replay & QC Parity Suite (`pytest`) | **PASSED (23/23)** | Includes future-perturbation invariance, counterfactual sizing, 2-for-1 splits, `$300` fee veto, and bit-for-bit Research ↔ `main.py` parity |
| Local Historical Backtest (`123` equities, `2016–2025`) | **PASSED** | Complete 3-layer results in [`reports/research_report.md`](reports/research_report.md) and [`experiments.md`](experiments.md) |
| Local LEAN CLI | **NOT_RUN** | LEAN CLI / Docker engine not installed in VM |
| QuantConnect Cloud Compile & Backtest | **NOT_RUN** | No QuantConnect Cloud credentials in VM; ready for user Cloud upload & run |

**Key Limitations**:
- Local empirical runs use Yahoo Finance split-adjusted daily OHLCV (which excludes delisted equities), retaining residual survivorship bias relative to QuantConnect Cloud's Morningstar/US Equity Security Master universe.
- QuantConnect's Morningstar `AssetClassification` and `SecurityReference.DelistingDate` fields hold current values on past dates; `quantconnect/main.py` strictly avoids them, using `symbol.id.date` for listing age, `Delisting` / `SymbolChangedEvent` handlers, and strictly point-in-time SPDR Sector ETFs (`XLB..XLY`) for F6.
- Phase 1 runs 100% standalone without news feeds or paid datasets; Phase 2 extensions are documented in [`factors.md`](factors.md).
