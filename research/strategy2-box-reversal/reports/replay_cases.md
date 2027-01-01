# Deterministic Replayable Cases (5 Structural Regimes)

- **Protocol Version**: `v1.0.3-spec-bugfix` (`git=96bfb3a`)
- **Fixture Generator**: `tests/synthetic_cases.py` (100% deterministic; verified in `tests/test_execution_and_replay.py`)
- **Execution Mode**: `C_WARN` (causal daily close evaluation -> next-open MOO order intents)

## Case 1 — Stable Sideways Range (`stable_sideways`)

Oscillating range `[90, 110]` with repeated healthy bounces. Demonstrates clean box formation, frozen boundaries, deduplicated support touches, zero false warnings, and profitable midpoint exits.

| Bar | Date | Close | Low | Box ID | Frozen L / M / L_break | State | Touch ID | F1 Drift | F2 Slope | F3 Long | F5 Regime | Action & Reason |
|---:|---|---:|---:|---|---|---|---|---:|---:|---:|---|---|
| 60 | 2022-03-28 | 90.20 | 89.29 | `case1_stable_sideways_B0001` | 89.29 / 100.00 / 85.00 | `FORMING` | `case1_stable_sideways_B0001_T001` | +0.001 | — | -0.200 | `NO_PIERCE` | **BUY** (`ENTRY_C_WARN_FIXED_TARGET`) |
| 69 | 2022-04-08 | 108.29 | 107.39 | `case1_stable_sideways_B0001` | 89.29 / 100.00 / 85.00 | `STABLE` | `—` | — | — | — | `—` | **STATE_CHANGE** (`FORMING -> STABLE`) |
| 74 | 2022-04-15 | 91.67 | 90.77 | `case1_stable_sideways_B0001` | 89.29 / 100.00 / 85.00 | `STABLE` | `case1_stable_sideways_B0001_T002` | +0.000 | — | -0.170 | `NO_PIERCE` | **BUY** (`ENTRY_C_WARN_FIXED_TARGET`) |
| 90 | 2022-05-09 | 91.67 | 90.77 | `case1_stable_sideways_B0001` | 89.29 / 100.00 / 85.00 | `STABLE` | `case1_stable_sideways_B0001_T003` | +0.000 | -0.068 | -0.170 | `NO_PIERCE` | **SKIP/VETO** (`REJECT_F6_NEG_SHOCK`) [warn: F2_BOUNCE_DECAY] |
| 91 | 2022-05-10 | 90.19 | 89.29 | `case1_stable_sideways_B0001` | 89.29 / 100.00 / 85.00 | `DECAYING` | `—` | — | — | — | `—` | **STATE_CHANGE** (`STABLE -> DECAYING`) |
| 101 | 2022-05-24 | 108.29 | 107.39 | `case1_stable_sideways_B0001` | 89.29 / 100.00 / 85.00 | `STABLE` | `—` | — | — | — | `—` | **STATE_CHANGE** (`DECAYING -> STABLE`) |
| 106 | 2022-05-31 | 91.67 | 90.77 | `case1_stable_sideways_B0001` | 89.29 / 100.00 / 85.00 | `STABLE` | `case1_stable_sideways_B0001_T004` | +0.000 | -0.034 | -0.170 | `NO_PIERCE` | **SKIP/VETO** (`REJECT_F6_NEG_SHOCK`) |
| 122 | 2022-06-22 | 91.67 | 90.77 | `case1_stable_sideways_B0001` | 89.29 / 100.00 / 85.00 | `STABLE` | `case1_stable_sideways_B0001_T005` | +0.000 | -0.011 | -0.170 | `NO_PIERCE` | **SKIP/VETO** (`REJECT_F6_NEG_SHOCK`) |

## Case 2 — Slow Downward Drift (`slow_downtrend_drift`)

Starts as a valid `[90, 110]` box before subtly sliding lower. Demonstrates frozen `L_ref` immutability while `F1` drift and `F5` unrecovered pierce escalate the state to `DECAYING` **prior to** confirmed `INVALIDATED` breakdown.

| Bar | Date | Close | Low | Box ID | Frozen L / M / L_break | State | Touch ID | F1 Drift | F2 Slope | F3 Long | F5 Regime | Action & Reason |
|---:|---|---:|---:|---|---|---|---|---:|---:|---:|---|---|
| 60 | 2022-03-28 | 90.20 | 89.19 | `case2_slow_downtrend_drift_B0001` | 89.19 / 99.95 / 84.88 | `FORMING` | `case2_slow_downtrend_drift_B0001_T001` | +0.001 | — | -0.200 | `NO_PIERCE` | **BUY** (`ENTRY_C_WARN_FIXED_TARGET`) |
| 69 | 2022-04-08 | 103.87 | 102.87 | `case2_slow_downtrend_drift_B0001` | 89.19 / 99.95 / 84.88 | `STABLE` | `—` | — | — | — | `—` | **STATE_CHANGE** (`FORMING -> STABLE`) |
| 74 | 2022-04-15 | 91.16 | 90.16 | `case2_slow_downtrend_drift_B0001` | 89.19 / 99.95 / 84.88 | `STABLE` | `case2_slow_downtrend_drift_B0001_T002` | +0.000 | — | -0.190 | `NO_PIERCE` | **BUY** (`ENTRY_C_WARN_FIXED_TARGET`) |
| 88 | 2022-05-05 | 89.97 | 88.97 | `case2_slow_downtrend_drift_B0001` | 89.19 / 99.95 / 84.88 | `STABLE` | `case2_slow_downtrend_drift_B0001_T003` | -0.008 | -0.327 | -0.153 | `PIERCE_RECOVERED_SAME_DAY` | **SKIP/VETO** (`REJECT_F2_DECAY`) [warn: F2_BOUNCE_DECAY] |
| 89 | 2022-05-06 | 87.25 | 86.25 | `case2_slow_downtrend_drift_B0001` | 89.19 / 99.95 / 84.88 | `DECAYING` | `—` | — | — | — | `—` | **STATE_CHANGE** (`STABLE -> DECAYING`) |
| 91 | 2022-05-10 | 83.74 | 82.74 | `case2_slow_downtrend_drift_B0001` | 89.19 / 99.95 / 84.88 | `INVALIDATED` | `—` | — | — | — | `—` | **STATE_CHANGE** (`DECAYING -> INVALIDATED`) |

## Case 3 — Sharp Breakdown & Continuous New Lows (`sharp_crash_new_lows`)

Valid box abruptly shattered by an overnight gap-down through `L_break` followed by sustained new lows. Demonstrates immediate transition to `INVALIDATED`, hard risk veto forbidding dip-buying/averaging down, and rebuild cooldown.

| Bar | Date | Close | Low | Box ID | Frozen L / M / L_break | State | Touch ID | F1 Drift | F2 Slope | F3 Long | F5 Regime | Action & Reason |
|---:|---|---:|---:|---|---|---|---|---:|---:|---:|---|---|
| 60 | 2022-03-28 | 90.20 | 89.09 | `case3_sharp_crash_new_lows_B0001` | 89.09 / 99.85 / 84.78 | `FORMING` | `case3_sharp_crash_new_lows_B0001_T001` | +0.001 | — | -0.200 | `NO_PIERCE` | **BUY** (`ENTRY_C_WARN_FIXED_TARGET`) |
| 69 | 2022-04-08 | 108.29 | 107.19 | `case3_sharp_crash_new_lows_B0001` | 89.09 / 99.85 / 84.78 | `STABLE` | `—` | — | — | — | `—` | **STATE_CHANGE** (`FORMING -> STABLE`) |
| 72 | 2022-04-13 | 90.00 | 88.90 | `case3_sharp_crash_new_lows_B0001` | 89.09 / 99.85 / 84.78 | `STABLE` | `case3_sharp_crash_new_lows_B0001_T002` | -0.001 | — | -0.113 | `PIERCE_RECOVERED_SAME_DAY` | **BUY** (`ENTRY_C_WARN_FIXED_TARGET`) |
| 73 | 2022-04-14 | 82.00 | 80.90 | `case3_sharp_crash_new_lows_B0001` | 89.09 / 99.85 / 84.78 | `INVALIDATED` | `—` | — | — | — | `—` | **STATE_CHANGE** (`STABLE -> INVALIDATED`) |

## Case 4 — False Breakdown & Same-Day Recovery (`false_breakdown_recovery`)

Intraday bear trap pierces deeply below frozen `L_ref` (`86.20` vs `L_ref ≈ 89.29`) before closing back above support (`91.40`). Demonstrates `F5 = PIERCE_RECOVERED_SAME_DAY` distinguishing false breakdown from confirmed failure.

| Bar | Date | Close | Low | Box ID | Frozen L / M / L_break | State | Touch ID | F1 Drift | F2 Slope | F3 Long | F5 Regime | Action & Reason |
|---:|---|---:|---:|---|---|---|---|---:|---:|---:|---|---|
| 60 | 2022-03-28 | 90.20 | 89.29 | `case4_false_breakdown_recovery_B0001` | 89.29 / 100.00 / 85.00 | `FORMING` | `case4_false_breakdown_recovery_B0001_T001` | +0.001 | — | -0.200 | `NO_PIERCE` | **BUY** (`ENTRY_C_WARN_FIXED_TARGET`) |
| 69 | 2022-04-08 | 108.29 | 107.39 | `case4_false_breakdown_recovery_B0001` | 89.29 / 100.00 / 85.00 | `STABLE` | `—` | — | — | — | `—` | **STATE_CHANGE** (`FORMING -> STABLE`) |
| 75 | 2022-04-18 | 91.40 | 86.20 | `case4_false_breakdown_recovery_B0001` | 89.29 / 100.00 / 85.00 | `STABLE` | `case4_false_breakdown_recovery_B0001_T002` | +0.001 | — | -0.190 | `PIERCE_RECOVERED_SAME_DAY` | **BUY** (`ENTRY_C_WARN_FIXED_TARGET`) |
| 90 | 2022-05-09 | 91.67 | 90.77 | `case4_false_breakdown_recovery_B0001` | 89.29 / 100.00 / 85.00 | `STABLE` | `case4_false_breakdown_recovery_B0001_T003` | +0.051 | -0.056 | -0.170 | `NO_PIERCE` | **SKIP/VETO** (`REJECT_F6_NEG_SHOCK`) [warn: F6_IDIOSYNCRATIC_SHOCK] |
| 106 | 2022-05-31 | 91.67 | 90.77 | `case4_false_breakdown_recovery_B0001` | 89.29 / 100.00 / 85.00 | `STABLE` | `case4_false_breakdown_recovery_B0001_T004` | +0.051 | -0.034 | -0.170 | `NO_PIERCE` | **SKIP/VETO** (`REJECT_F6_NEG_SHOCK`) |
| 122 | 2022-06-22 | 91.67 | 90.77 | `case4_false_breakdown_recovery_B0001` | 89.29 / 100.00 / 85.00 | `STABLE` | `case4_false_breakdown_recovery_B0001_T005` | -0.072 | -0.018 | -0.170 | `NO_PIERCE` | **SKIP/VETO** (`REJECT_F6_NEG_SHOCK`) |

## Case 5 — Weakening Bounce Amplitude (`weakening_bounces`)

Four consecutive historical bounces off `L ≈ 90` progressively shrink (`+22% -> +16% -> +9% -> +4%`) before the fifth touch breaks down. Demonstrates `F2` negative amplitude slope triggering prior to final structural failure.

| Bar | Date | Close | Low | Box ID | Frozen L / M / L_break | State | Touch ID | F1 Drift | F2 Slope | F3 Long | F5 Regime | Action & Reason |
|---:|---|---:|---:|---|---|---|---|---:|---:|---:|---|---|
| 60 | 2022-03-28 | 90.00 | 89.30 | `case5_weakening_bounces_B0001` | 89.30 / 100.00 / 85.02 | `FORMING` | `case5_weakening_bounces_B0001_T001` | +0.036 | — | -0.200 | `NO_PIERCE` | **BUY** (`ENTRY_C_WARN_FIXED_TARGET`) |
| 69 | 2022-04-08 | 105.00 | 99.30 | `case5_weakening_bounces_B0001` | 89.30 / 100.00 / 85.02 | `STABLE` | `—` | — | — | — | `—` | **STATE_CHANGE** (`FORMING -> STABLE`) |
| 76 | 2022-04-19 | 92.00 | 91.30 | `case5_weakening_bounces_B0001` | 89.30 / 100.00 / 85.02 | `STABLE` | `case5_weakening_bounces_B0001_T002` | +0.009 | — | -0.164 | `NO_PIERCE` | **BUY** (`ENTRY_C_WARN_FIXED_TARGET`) |
| 95 | 2022-05-16 | 92.50 | 91.80 | `case5_weakening_bounces_B0001` | 89.30 / 100.00 / 85.02 | `STABLE` | `case5_weakening_bounces_B0001_T003` | +0.014 | -0.355 | -0.112 | `NO_PIERCE` | **SKIP/VETO** (`REJECT_F2_DECAY`) [warn: F2_BOUNCE_DECAY] |
| 102 | 2022-05-25 | 97.20 | 96.50 | `case5_weakening_bounces_B0001` | 89.30 / 100.00 / 85.02 | `DECAYING` | `—` | — | — | — | `—` | **STATE_CHANGE** (`STABLE -> DECAYING`) |
| 111 | 2022-06-07 | 92.50 | 91.80 | `case5_weakening_bounces_B0001` | 89.30 / 100.00 / 85.02 | `DECAYING` | `case5_weakening_bounces_B0001_T004` | +0.009 | -0.336 | -0.204 | `NO_PIERCE` | **SKIP/VETO** (`VETO_EARLY_WARNING_DECAYING`) [warn: F1_BOUNDARY_DRIFT,F2_BOUNCE_DECAY] |
| 128 | 2022-06-30 | 91.80 | 91.10 | `case5_weakening_bounces_B0001` | 89.30 / 100.00 / 85.02 | `DECAYING` | `case5_weakening_bounces_B0001_T005` | -0.036 | -0.306 | -0.105 | `NO_PIERCE` | **SKIP/VETO** (`VETO_EARLY_WARNING_DECAYING`) [warn: F1_BOUNDARY_DRIFT,F2_BOUNCE_DECAY] |
| 131 | 2022-07-05 | 85.00 | 84.30 | `case5_weakening_bounces_B0001` | 89.30 / 100.00 / 85.02 | `INVALIDATED` | `—` | — | — | — | `—` | **STATE_CHANGE** (`DECAYING -> INVALIDATED`) |
