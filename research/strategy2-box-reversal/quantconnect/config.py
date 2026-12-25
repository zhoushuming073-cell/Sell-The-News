"""Configuration, cost models, and experiment presets for Strategy 2 (Box Reversal).

Shared identically between local research validation and QuantConnect Cloud LEAN.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Optional, Tuple


VALID_EXPERIMENTS = (
    "A",
    "B1",
    "B2",
    "B3",
    "B4",
    "B5",
    "B6",
    "B6_ALT",
    "C_NO_WARN",
    "C_WARN",
    "C_LOO_F1",
    "C_LOO_F2",
    "C_LOO_F3",
    "C_LOO_F4",
    "C_LOO_F5",
    "C_LOO_F6",
    "D",
    "E",
    "E_MATCHED",
)

SECTOR_ETFS: Tuple[str, ...] = (
    "XLB",
    "XLE",
    "XLF",
    "XLI",
    "XLK",
    "XLP",
    "XLU",
    "XLV",
    "XLY",
)


@dataclass(frozen=True)
class CostModelConfig:
    """Single-source transaction fee and slippage model configuration."""

    scenario_name: str = "standard_10bps"
    fee_mode: str = "per_share_tiered"  # per_share_tiered | fixed_synthetic | zero
    per_share_fee: float = 0.005
    min_order_fee: float = 1.00
    max_order_fee_pct: float = 0.01
    fixed_buy_fee: float = 2.00
    fixed_sell_fee: float = 1.99
    slippage_bps: float = 10.0

    @property
    def slippage_rate(self) -> float:
        return max(0.0, float(self.slippage_bps)) / 10000.0

    def calc_fee(self, shares: int, price: float, is_buy: bool) -> float:
        """Exact dollar commission for a single order of `shares` at `price`."""
        qty = abs(int(shares))
        if qty <= 0 or price <= 0.0:
            return 0.0
        if self.fee_mode == "zero":
            return 0.0
        if self.fee_mode == "fixed_synthetic":
            return float(self.fixed_buy_fee if is_buy else self.fixed_sell_fee)
        notional = qty * float(price)
        raw_fee = max(self.min_order_fee, self.per_share_fee * qty)
        cap_fee = self.max_order_fee_pct * notional
        return float(min(raw_fee, cap_fee))

    def calc_buy_fee(self, shares: int, price: float) -> float:
        return self.calc_fee(shares, price, is_buy=True)

    def calc_sell_fee(self, shares: int, price: float) -> float:
        return self.calc_fee(shares, price, is_buy=False)

    @classmethod
    def from_scenario(
        cls,
        scenario: str,
        slippage_bps_override: Optional[float] = None,
    ) -> "CostModelConfig":
        key = (scenario or "standard_10bps").strip().lower()
        if key == "standard_5bps":
            cfg = cls(scenario_name="standard_5bps", fee_mode="per_share_tiered", slippage_bps=5.0)
        elif key == "standard_20bps":
            cfg = cls(scenario_name="standard_20bps", fee_mode="per_share_tiered", slippage_bps=20.0)
        elif key in ("small_300_synthetic", "small_300"):
            cfg = cls(
                scenario_name="small_300_synthetic",
                fee_mode="fixed_synthetic",
                fixed_buy_fee=2.00,
                fixed_sell_fee=1.99,
                slippage_bps=10.0,
            )
        elif key == "zero_cost":
            cfg = cls(
                scenario_name="zero_cost",
                fee_mode="zero",
                per_share_fee=0.0,
                min_order_fee=0.0,
                max_order_fee_pct=0.0,
                fixed_buy_fee=0.0,
                fixed_sell_fee=0.0,
                slippage_bps=0.0,
            )
        else:
            cfg = cls(scenario_name="standard_10bps", fee_mode="per_share_tiered", slippage_bps=10.0)

        if slippage_bps_override is not None:
            return cls(
                scenario_name=cfg.scenario_name,
                fee_mode=cfg.fee_mode,
                per_share_fee=cfg.per_share_fee,
                min_order_fee=cfg.min_order_fee,
                max_order_fee_pct=cfg.max_order_fee_pct,
                fixed_buy_fee=cfg.fixed_buy_fee,
                fixed_sell_fee=cfg.fixed_sell_fee,
                slippage_bps=float(slippage_bps_override),
            )
        return cfg


@dataclass
class StrategyConfig:
    """Pre-registered v1.0.0 strategy parameters (parameterizable from QC Cloud)."""

    # Experiment selection
    experiment_mode: str = "E"
    single_factor: str = "none"
    box_method: str = "pivot_quantile"  # pivot_quantile (Method 1) | quantile_channel (Method 2)
    prob_model: str = "calibrated_logistic"  # hierarchical_eb | calibrated_logistic
    same_bar_tiebreak: str = "conservative"  # conservative | optimistic | open_proximity

    # Dates & capital
    start_date: str = "2016-01-01"
    end_date: str = "2025-12-31"
    initial_cash: float = 100000.0
    cost_scenario: str = "standard_10bps"
    slippage_bps: Optional[float] = None

    # Universe parameters (QuantConnect Cloud point-in-time)
    universe_size: int = 150
    min_price: float = 5.0
    min_dollar_volume: float = 10_000_000.0
    min_listing_days: int = 90
    warmup_bars: int = 100

    # Box detection (Method 1 & Method 2)
    box_window: int = 60
    pivot_lag: int = 2
    atr_window: int = 14
    min_rel_width: float = 0.08
    max_rel_width: float = 0.45
    min_width_atr_ratio: float = 2.5
    min_lower_visits: int = 2
    min_upper_visits: int = 2
    min_alternations: int = 2
    min_containment: float = 0.75
    max_init_mid_drift: float = 0.45
    band_width_frac: float = 0.12
    band_atr_mult: float = 0.50
    band_max_frac: float = 0.25

    # Touch deduplication & re-arm
    touch_close_band_mult: float = 1.50
    rearm_recovery_frac: float = 0.35
    rearm_min_bars: int = 3
    rearm_min_outside_bars: int = 2

    # Breakdown, upside completion, and rebuild cooldown
    break_width_frac: float = 0.20
    break_atr_mult: float = 0.75
    consec_break_width_frac: float = 0.10
    upside_break_width_frac: float = 0.25
    upside_break_atr_mult: float = 1.0
    rebuild_cooldown_bars: int = 20

    # Horizon & tail definition
    horizon_days: int = 10
    tail_loss_threshold: float = -0.08
    ref_bounce_target: float = 0.05

    # Factor windows & pre-registered thresholds
    f1_subwindow: int = 30
    f1_min_sub_bars: int = 20
    f1_drift_warn: float = -0.15
    f2_amp_slope_warn: float = -0.08
    f2_ttm_slope_warn: float = 1.50
    f3_short_window: int = 10
    f3_long_window: int = 40
    f3_long_warn: float = -0.30
    f3_short_warn: float = -0.35
    f4_prior_weight: float = 6.0
    f4_half_life_days: float = 60.0
    f4_max_touches_exhaustion: int = 6
    f6_est_window: int = 60
    f6_est_gap: int = 20
    f6_pullback_window: int = 5
    f6_neg_shock_z: float = -1.75

    # Warning & probability screening thresholds
    warning_min_flags: int = 2
    prob_fail_warn_threshold: float = 0.45
    prob_fail_max_entry: float = 0.45
    min_mature_samples: int = 30
    min_net_ev_filter: float = 0.0

    # Portfolio & sizing constraints
    fixed_position_pct: float = 0.10
    exposure_scale: float = 1.0  # Used by E_MATCHED to match E's average exposure
    max_single_weight: float = 0.12
    max_gross_exposure: float = 0.80
    stress_gross_exposure: float = 0.40
    max_concurrent_positions: int = 8
    stress_max_positions: int = 4
    cash_buffer_pct: float = 0.05
    kelly_fraction: float = 0.08
    max_risk_budget_pct: float = 0.025
    min_risk_budget_pct: float = 0.002
    unc_penalty_lambda: float = 0.50
    fail_penalty_lambda: float = 0.25
    tail_penalty_lambda: float = 0.50
    corr_penalty_per_peer: float = 0.15
    confidence_prior_n: float = 20.0
    max_single_day_jump: float = 0.50

    cost_model: CostModelConfig = field(init=False)

    def __post_init__(self) -> None:
        mode = self.experiment_mode.strip().upper()
        sf = (self.single_factor or "none").strip().upper()
        if mode == "B" and sf in ("F1", "F2", "F3", "F4", "F5", "F6"):
            mode = f"B{sf[1]}"
        if mode not in VALID_EXPERIMENTS:
            raise ValueError(f"Unsupported experiment_mode '{self.experiment_mode}'. Valid: {VALID_EXPERIMENTS}")
        self.experiment_mode = mode
        self.cost_model = CostModelConfig.from_scenario(
            self.cost_scenario,
            slippage_bps_override=self.slippage_bps,
        )

    @classmethod
    def from_params(cls, params: Dict[str, Any]) -> "StrategyConfig":
        """Build StrategyConfig cleanly from QuantConnect string parameter map."""
        kwargs: Dict[str, Any] = {}
        str_fields = (
            "experiment_mode",
            "single_factor",
            "box_method",
            "prob_model",
            "same_bar_tiebreak",
            "start_date",
            "end_date",
            "cost_scenario",
        )
        int_fields = (
            "universe_size",
            "min_listing_days",
            "warmup_bars",
            "box_window",
            "pivot_lag",
            "atr_window",
            "horizon_days",
            "max_concurrent_positions",
            "warning_min_flags",
            "min_mature_samples",
        )
        float_fields = (
            "initial_cash",
            "slippage_bps",
            "min_price",
            "min_dollar_volume",
            "fixed_position_pct",
            "exposure_scale",
            "max_single_weight",
            "max_gross_exposure",
            "prob_fail_max_entry",
            "f1_drift_warn",
            "f2_amp_slope_warn",
            "f3_long_warn",
            "f3_short_warn",
            "f6_neg_shock_z",
        )
        for k in str_fields:
            v = params.get(k)
            if v is not None and str(v).strip() != "":
                kwargs[k] = str(v).strip()
        for k in int_fields:
            v = params.get(k)
            if v is not None and str(v).strip() != "":
                kwargs[k] = int(float(v))
        for k in float_fields:
            v = params.get(k)
            if v is not None and str(v).strip() != "":
                kwargs[k] = float(v)
        return cls(**kwargs)
