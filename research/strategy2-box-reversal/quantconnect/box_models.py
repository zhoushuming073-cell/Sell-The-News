"""Data models for causal box tracking, frozen references, and touch event outcomes."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional
import math


class BoxState:
    UNKNOWN = "UNKNOWN"
    FORMING = "FORMING"
    STABLE = "STABLE"
    DECAYING = "DECAYING"
    INVALIDATED = "INVALIDATED"


@dataclass(frozen=True)
class Bar:
    """Single daily OHLCV bar (point-in-time)."""

    date: str  # YYYY-MM-DD
    open: float
    high: float
    low: float
    close: float
    volume: float
    bar_index: int = 0


@dataclass
class ShadowBounds:
    """Rolling (non-frozen) boundaries updated daily purely for drift diagnostics."""

    date: str
    l_roll: float
    u_roll: float
    m_roll: float
    b_roll: float
    atr_roll: float


@dataclass
class FrozenBox:
    """Box structure frozen strictly BEFORE touch entry; never rewritten by later drift."""

    box_id: str
    symbol: str
    method: str
    created_date: str
    created_bar_idx: int
    l_ref: float
    u_ref: float
    m_ref: float
    b_ref: float
    atr_ref: float
    delta_ref: float
    l_break: float
    u_break: float
    rel_width: float
    lower_visits_init: int
    upper_visits_init: int
    alternations_init: int
    containment_init: float
    state: str = BoxState.FORMING
    touch_count: int = 0
    invalidated_date: Optional[str] = None
    invalidated_bar_idx: Optional[int] = None
    upside_break_date: Optional[str] = None
    first_warning_date: Optional[str] = None
    first_warning_bar_idx: Optional[int] = None
    last_observed_date: str = ""
    last_observed_bar_idx: int = 0
    censored: bool = True
    consec_below_soft_break: int = 0
    consec_above_upside_break: int = 0
    split_multiplier_cum: float = 1.0

    def apply_split(self, split_factor: float) -> None:
        """Rescale all frozen price references for a LEAN split (2-for-1 => split_factor=0.5)."""
        if split_factor <= 0.0 or not math.isfinite(split_factor):
            return
        self.l_ref *= split_factor
        self.u_ref *= split_factor
        self.m_ref *= split_factor
        self.b_ref *= split_factor
        self.atr_ref *= split_factor
        self.delta_ref *= split_factor
        self.l_break *= split_factor
        self.u_break *= split_factor
        self.split_multiplier_cum *= split_factor


@dataclass
class TouchEvent:
    """Single deduplicated support-touch event anchored to a pre-frozen box."""

    touch_event_id: str
    box_id: str
    symbol: str
    date: str
    bar_idx: int
    l_ref: float
    u_ref: float
    m_ref: float
    b_ref: float
    atr_ref: float
    delta_ref: float
    l_break: float
    touch_open: float
    touch_high: float
    touch_low: float
    touch_close: float
    touch_volume: float
    box_state_before_touch: str
    box_age_bars: int
    touch_seq_in_box: int
    confirmed_broken_at_touch: bool
    shadow_l_roll: float
    shadow_u_roll: float
    shadow_m_roll: float
    matured: bool = False
    mature_date: Optional[str] = None
    mature_bar_idx: Optional[int] = None
    entry_price_open: Optional[float] = None
    max_high_h: Optional[float] = None
    min_low_h: Optional[float] = None
    bounce_amp_box: Optional[float] = None
    bounce_amp_atr: Optional[float] = None
    time_to_mid: Optional[int] = None
    y_fail: Optional[int] = None
    y_fail_bar_offset: Optional[int] = None
    triple_outcome: Optional[str] = None  # HIT_TARGET | HIT_STOP | TIMEOUT
    realized_gross_ret: Optional[float] = None
    realized_net_ret: Optional[float] = None
    mae_ret: Optional[float] = None
    y_tail_exit: Optional[int] = None
    y_tail_mae: Optional[int] = None
    ref_hit_5d_5pct: Optional[int] = None
    ref_hit_10d_5pct: Optional[int] = None
    same_bar_conflict: bool = False
    error_category: str = "PENDING"
    split_multiplier_cum: float = 1.0

    def apply_split(self, split_factor: float) -> None:
        if split_factor <= 0.0 or not math.isfinite(split_factor):
            return
        self.l_ref *= split_factor
        self.u_ref *= split_factor
        self.m_ref *= split_factor
        self.b_ref *= split_factor
        self.atr_ref *= split_factor
        self.delta_ref *= split_factor
        self.l_break *= split_factor
        self.touch_open *= split_factor
        self.touch_high *= split_factor
        self.touch_low *= split_factor
        self.touch_close *= split_factor
        self.shadow_l_roll *= split_factor
        self.shadow_u_roll *= split_factor
        self.shadow_m_roll *= split_factor
        if self.entry_price_open is not None:
            self.entry_price_open *= split_factor
        if self.max_high_h is not None:
            self.max_high_h *= split_factor
        if self.min_low_h is not None:
            self.min_low_h *= split_factor
        self.split_multiplier_cum *= split_factor
