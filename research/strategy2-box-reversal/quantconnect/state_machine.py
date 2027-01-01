"""Box lifecycle state machine, early-warning flags, hard risk veto, and experiment filters (A–E)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional
import math

try:
    from box_engine import Bar, BoxState, FrozenBox
    from config import StrategyConfig
    from factors import FactorSnapshot
except ImportError:  # pragma: no cover
    from .box_engine import Bar, BoxState, FrozenBox
    from .config import StrategyConfig
    from .factors import FactorSnapshot


@dataclass
class WarningAssessment:
    """Daily pre-breakdown warning state for an active box."""

    prev_state: str
    new_state: str
    warning_flags: List[str] = field(default_factory=list)
    warning_count: int = 0
    early_warning_active: bool = False
    hard_veto: bool = False
    veto_reasons: List[str] = field(default_factory=list)


def compute_warning_flags(
    bar: Bar,
    box: FrozenBox,
    factors: FactorSnapshot,
    cfg: StrategyConfig,
) -> List[str]:
    """Identify causal pre-breakdown deterioration signals strictly before confirmation."""
    flags: List[str] = []

    # 1. F1 Boundary drift
    if not factors.f1_missing:
        if factors.f1_lower_drift < cfg.f1_drift_warn or (
            factors.f1_mid_drift < cfg.f1_drift_warn and factors.f1_upper_drift < cfg.f1_drift_warn
        ):
            flags.append("F1_BOUNDARY_DRIFT")

    # 2. F2 Bounce amplitude decay / slower recovery
    if not factors.f2_missing and factors.f2_mature_count >= 2:
        if (math.isfinite(factors.f2_amp_slope) and factors.f2_amp_slope < cfg.f2_amp_slope_warn) or (
            math.isfinite(factors.f2_ttm_slope) and factors.f2_ttm_slope > cfg.f2_ttm_slope_warn
        ):
            flags.append("F2_BOUNCE_DECAY")

    # 3. F3 Multi-scale negative efficiency (persistent downtrend)
    if not factors.f3_missing:
        if (
            factors.f3_sker_long < cfg.f3_long_warn
            and factors.f3_sker_short < cfg.f3_short_warn
        ):
            flags.append("F3_MULTISCALE_DOWNTREND")

    # 4. F5 Unrecovered pierce below frozen L_ref (still above L_break -> early warning!)
    if not factors.f5_missing and factors.f5_regime == "PIERCE_UNRECOVERED":
        flags.append("F5_UNRECOVERED_PIERCE")

    # 5. F6 Negative idiosyncratic shock paired with short downward efficiency
    if not factors.f6_missing and not factors.f3_missing:
        if (
            math.isfinite(factors.f6_best_z)
            and factors.f6_best_z < cfg.f6_neg_shock_z
            and factors.f3_sker_short < -0.40
        ):
            flags.append("F6_IDIOSYNCRATIC_SHOCK")

    return flags


def update_box_lifecycle_state(
    bar: Bar,
    box: FrozenBox,
    factors: FactorSnapshot,
    cfg: StrategyConfig,
    breakdown_confirmed: bool,
    prob_fail: Optional[float] = None,
    use_prob_warning: bool = False,
) -> WarningAssessment:
    """Update box state machine (FORMING / STABLE / DECAYING / INVALIDATED) with explicit transitions."""
    prev_state = box.state
    flags = compute_warning_flags(bar, box, factors, cfg)
    veto_reasons: List[str] = []

    if breakdown_confirmed or prev_state == BoxState.INVALIDATED:
        box.state = BoxState.INVALIDATED
        veto_reasons.append("CONFIRMED_BREAKDOWN")
        return WarningAssessment(
            prev_state=prev_state,
            new_state=BoxState.INVALIDATED,
            warning_flags=flags,
            warning_count=len(flags),
            early_warning_active=False,  # Today is confirmation, NOT pre-breakdown early warning!
            hard_veto=True,
            veto_reasons=veto_reasons,
        )

    # Check data sanity / one-sided trend hard override
    if bar.volume <= 0.0 or bar.close <= 0.0:
        veto_reasons.append("DATA_DISTORTED")
    if not factors.f3_missing and factors.f3_sker_long < -0.55 and factors.f3_sker_short < -0.60:
        veto_reasons.append("CONFIRMED_ONE_SIDED_DOWNTREND")

    rule_warn = len(flags) >= cfg.warning_min_flags
    prob_warn = (
        use_prob_warning
        and prob_fail is not None
        and math.isfinite(prob_fail)
        and prob_fail >= cfg.prob_fail_warn_threshold
    )

    if rule_warn or prob_warn:
        new_state = BoxState.DECAYING
        if box.first_warning_date is None:
            box.first_warning_date = bar.date
            box.first_warning_bar_idx = bar.bar_index
        if prob_warn and "PROB_FAIL_HIGH" not in flags:
            flags.append("PROB_FAIL_HIGH")
    elif prev_state == BoxState.DECAYING:
        # Strict recovery rule from DECAYING -> STABLE: close back above midpoint + repaired drift/KER
        f1_ok = factors.f1_missing or (factors.f1_lower_drift >= -0.10)
        f3_ok = factors.f3_missing or (factors.f3_sker_long >= -0.20)
        if bar.close >= box.m_ref and f1_ok and f3_ok and len(flags) == 0:
            new_state = BoxState.STABLE
        else:
            new_state = BoxState.DECAYING
    else:
        box_age = max(0, bar.bar_index - box.created_bar_idx)
        if factors.f4_n_hist >= 2 or box_age >= 10:
            new_state = BoxState.STABLE
        else:
            new_state = BoxState.FORMING

    box.state = new_state
    early_warning_active = new_state == BoxState.DECAYING
    if early_warning_active:
        veto_reasons.append("EARLY_WARNING_DECAYING")

    return WarningAssessment(
        prev_state=prev_state,
        new_state=new_state,
        warning_flags=flags,
        warning_count=len(flags),
        early_warning_active=early_warning_active,
        hard_veto=len(veto_reasons) > 0,
        veto_reasons=veto_reasons,
    )


def evaluate_experiment_entry_gate(
    experiment_mode: str,
    factors: FactorSnapshot,
    warning: WarningAssessment,
    confirmed_broken_at_touch: bool,
    cfg: StrategyConfig,
) -> tuple[bool, str]:
    """Evaluate pre-registered rule gate for experiments A, B1-B6, C_NO_WARN, C_WARN, C_LOO_*, D/E.

    Note:
    - A, B1-B6, C_NO_WARN are research-control ablations (early-warning veto off).
    - C_WARN, D, E, E_MATCHED enforce hard risk vetoes (confirmed breakdown, DECAYING, data error).
    """
    mode = experiment_mode.upper()

    # Universal data integrity check
    if "DATA_DISTORTED" in warning.veto_reasons:
        return False, "DATA_DISTORTED"

    if mode == "A":
        return True, "PASS_NAIVE_A"

    # Single-factor incremental gates (B1–B6)
    if mode == "B1":
        if not factors.f1_missing and (
            factors.f1_lower_drift < cfg.f1_drift_warn or factors.f1_mid_drift < cfg.f1_drift_warn
        ):
            return False, "REJECT_F1_DRIFT"
        return True, "PASS_B1"

    if mode == "B2":
        if not factors.f2_missing and factors.f2_mature_count >= 2:
            if math.isfinite(factors.f2_amp_slope) and factors.f2_amp_slope < cfg.f2_amp_slope_warn:
                return False, "REJECT_F2_DECAY"
        return True, "PASS_B2"

    if mode == "B3":
        if not factors.f3_missing:
            if factors.f3_sker_long < cfg.f3_long_warn and factors.f3_sker_short < cfg.f3_short_warn:
                return False, "REJECT_F3_DOWNTREND"
        return True, "PASS_B3"

    if mode == "B4":
        if not factors.f4_missing:
            if factors.f4_n_hist > cfg.f4_max_touches_exhaustion:
                return False, "REJECT_F4_EXHAUSTION"
            if factors.f4_eb_rate < (factors.f4_peer_base_rate - 0.05):
                return False, "REJECT_F4_LOW_EB"
        return True, "PASS_B4"

    if mode == "B5":
        if not factors.f5_missing and factors.f5_regime == "PIERCE_UNRECOVERED":
            return False, "REJECT_F5_UNRECOVERED"
        return True, "PASS_B5"

    if mode == "B6":
        # Default hypothesis: severe idiosyncratic negative residual signals company-specific bad news
        if not factors.f6_missing and math.isfinite(factors.f6_best_z):
            if factors.f6_best_z < cfg.f6_neg_shock_z:
                return False, "REJECT_F6_NEG_SHOCK"
        return True, "PASS_B6"

    if mode == "B6_ALT":
        # Competing hypothesis: require negative abnormal oversold pullback (mean-reversion)
        if not factors.f6_missing and math.isfinite(factors.f6_best_z):
            if factors.f6_best_z > -0.50:
                return False, "REJECT_F6_ALT_NOT_OVERSOLD"
        return True, "PASS_B6_ALT"

    # Combined candidate factor suite for C / D / E (plus leave-one-out ablations)
    use_f1 = mode != "C_LOO_F1"
    use_f2 = mode != "C_LOO_F2"
    use_f3 = mode != "C_LOO_F3"
    use_f4 = mode != "C_LOO_F4"
    use_f5 = mode != "C_LOO_F5"
    use_f6 = mode != "C_LOO_F6"
    use_warning = mode not in ("C_NO_WARN",)

    # Hard risk veto for formal strategies (C_WARN, D, E, E_MATCHED, and LOO with warning)
    if use_warning:
        if confirmed_broken_at_touch or warning.new_state == BoxState.INVALIDATED:
            return False, "VETO_CONFIRMED_BREAKDOWN"
        if "CONFIRMED_ONE_SIDED_DOWNTREND" in warning.veto_reasons:
            return False, "VETO_ONE_SIDED_DOWNTREND"
        if warning.early_warning_active:
            return False, "VETO_EARLY_WARNING_DECAYING"

    if use_f1 and not factors.f1_missing:
        if factors.f1_lower_drift < cfg.f1_drift_warn or factors.f1_mid_drift < cfg.f1_drift_warn:
            return False, "REJECT_F1_DRIFT"
    if use_f2 and not factors.f2_missing and factors.f2_mature_count >= 2:
        if math.isfinite(factors.f2_amp_slope) and factors.f2_amp_slope < cfg.f2_amp_slope_warn:
            return False, "REJECT_F2_DECAY"
    if use_f3 and not factors.f3_missing:
        if factors.f3_sker_long < cfg.f3_long_warn and factors.f3_sker_short < cfg.f3_short_warn:
            return False, "REJECT_F3_DOWNTREND"
    if use_f4 and not factors.f4_missing:
        if factors.f4_n_hist > cfg.f4_max_touches_exhaustion:
            return False, "REJECT_F4_EXHAUSTION"
    if use_f5 and not factors.f5_missing:
        if factors.f5_regime == "PIERCE_UNRECOVERED":
            return False, "REJECT_F5_UNRECOVERED"
    if use_f6 and not factors.f6_missing and math.isfinite(factors.f6_best_z):
        if factors.f6_best_z < cfg.f6_neg_shock_z:
            return False, "REJECT_F6_NEG_SHOCK"

    return True, f"PASS_{mode}"
