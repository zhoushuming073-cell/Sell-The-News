"""Causal box identification, boundary freezing, touch deduplication, and survival tracking.

Implements:
- Method 1 (Primary): PivotQuantileBoxDetector (causal k=2 confirmed swings + quantile bounds)
- Method 2 (Robustness): QuantileChannelBoxDetector (non-pivot order-statistic channel)
- SymbolBoxTracker: freezes (L_ref, U_ref, M_ref, atr_ref) BEFORE touch entry,
  maintains live shadow bounds separately, deduplicates consecutive bottom-hugging days,
  tracks confirmed breakdowns without backdating, handles splits cleanly, and records
  right-censored box lifetimes.
"""

from __future__ import annotations

from typing import List, Optional, Sequence, Tuple
import math

import numpy as np

try:
    from box_models import Bar, BoxState, FrozenBox, ShadowBounds, TouchEvent
    from config import StrategyConfig
except ImportError:  # pragma: no cover
    from .box_models import Bar, BoxState, FrozenBox, ShadowBounds, TouchEvent
    from .config import StrategyConfig


def _fast_quantile(vals: Sequence[float], q: float) -> float:
    """Exact linear-interpolated quantile matching np.quantile(..., method='linear'), ~50x faster on small lists."""
    s = sorted(vals)
    n = len(s)
    if n == 0:
        return float("nan")
    if n == 1:
        return float(s[0])
    pos = q * (n - 1)
    lo = int(pos)
    hi = min(lo + 1, n - 1)
    frac = pos - lo
    return float(s[lo] + frac * (s[hi] - s[lo]))


def _fast_median(vals: Sequence[float]) -> float:
    return _fast_quantile(vals, 0.5)


def compute_atr(bars: Sequence[Bar], window: int = 14) -> float:
    """Simple mean True Range over the most recent `window` bars strictly available."""
    n = len(bars)
    if n < 2:
        if n == 1:
            return max(0.0, bars[0].high - bars[0].low)
        return float("nan")
    start = max(1, n - window)
    tr_sum = 0.0
    cnt = 0
    for i in range(start, n):
        hi = bars[i].high
        lo = bars[i].low
        prev_c = bars[i - 1].close
        tr = max(hi - lo, abs(hi - prev_c), abs(lo - prev_c))
        if math.isfinite(tr) and tr >= 0.0:
            tr_sum += tr
            cnt += 1
    if cnt == 0:
        return float("nan")
    return tr_sum / cnt


def find_confirmed_pivots(
    bars: Sequence[Bar],
    lag: int = 2,
) -> Tuple[List[Tuple[int, float]], List[Tuple[int, float]]]:
    """Return strictly causal confirmed swing lows and swing highs within `bars`.

    A pivot at local index `i` requires `lag` bars to its left and `lag` bars to
    its right inside `bars`, so its earliest confirmation bar is `i + lag <= len(bars) - 1`.
    """
    n = len(bars)
    lows: List[Tuple[int, float]] = []
    highs: List[Tuple[int, float]] = []
    if n < 2 * lag + 1:
        return lows, highs
    lo_arr = [b.low for b in bars]
    hi_arr = [b.high for b in bars]
    if lag == 2:
        for i in range(2, n - 2):
            c_lo = lo_arr[i]
            l0, l1, l3, l4 = lo_arr[i - 2], lo_arr[i - 1], lo_arr[i + 1], lo_arr[i + 2]
            if c_lo <= l0 and c_lo <= l1 and c_lo <= l3 and c_lo <= l4:
                if c_lo < l0 or c_lo < l1 or c_lo < l3 or c_lo < l4:
                    lows.append((i, c_lo))
            c_hi = hi_arr[i]
            h0, h1, h3, h4 = hi_arr[i - 2], hi_arr[i - 1], hi_arr[i + 1], hi_arr[i + 2]
            if c_hi >= h0 and c_hi >= h1 and c_hi >= h3 and c_hi >= h4:
                if c_hi > h0 or c_hi > h1 or c_hi > h3 or c_hi > h4:
                    highs.append((i, c_hi))
        return lows, highs
    for i in range(lag, n - lag):
        seg_lo = lo_arr[i - lag : i + lag + 1]
        cur_lo = lo_arr[i]
        if cur_lo <= min(seg_lo) and cur_lo < max(seg_lo):
            lows.append((i, cur_lo))
        seg_hi = hi_arr[i - lag : i + lag + 1]
        cur_hi = hi_arr[i]
        if cur_hi >= max(seg_hi) and cur_hi > min(seg_hi):
            highs.append((i, cur_hi))
    return lows, highs


def count_band_visits_and_alternations(
    bars: Sequence[Bar],
    l_level: float,
    u_level: float,
    delta: float,
    rearm_frac: float = 0.35,
) -> Tuple[int, int, int]:
    """Count independent lower visits, upper visits, and low<->high alternations."""
    width = u_level - l_level
    if width <= 0.0:
        return 0, 0, 0
    lower_zone = l_level + delta
    lower_reset = l_level + rearm_frac * width
    upper_zone = u_level - delta
    upper_reset = u_level - rearm_frac * width

    in_lower = False
    in_upper = False
    low_visits = 0
    high_visits = 0
    seq: List[str] = []

    for b in bars:
        if not in_lower and b.low <= lower_zone:
            in_lower = True
            low_visits += 1
            if not seq or seq[-1] != "L":
                seq.append("L")
        elif in_lower and b.close >= lower_reset:
            in_lower = False

        if not in_upper and b.high >= upper_zone:
            in_upper = True
            high_visits += 1
            if not seq or seq[-1] != "H":
                seq.append("H")
        elif in_upper and b.close <= upper_reset:
            in_upper = False

    alternations = max(0, len(seq) - 1)
    return low_visits, high_visits, alternations


def compute_shadow_bounds(bars: Sequence[Bar], cfg: StrategyConfig) -> Optional[ShadowBounds]:
    """Compute live rolling boundaries on the latest window (never mutates frozen box)."""
    if len(bars) < cfg.box_window:
        return None
    win = bars[-cfg.box_window :]
    l_roll = _fast_quantile([b.low for b in win], 0.10)
    u_roll = _fast_quantile([b.high for b in win], 0.90)
    b_roll = u_roll - l_roll
    if b_roll <= 0.0:
        return None
    m_roll = 0.5 * (l_roll + u_roll)
    atr_roll = compute_atr(bars, cfg.atr_window)
    return ShadowBounds(
        date=bars[-1].date,
        l_roll=l_roll,
        u_roll=u_roll,
        m_roll=m_roll,
        b_roll=b_roll,
        atr_roll=atr_roll,
    )


def _quick_mid_drift(win: Sequence[Bar]) -> float:
    half = len(win) // 2
    if half < 10:
        return float("nan")
    w1 = win[:half]
    w2 = win[half:]
    l1 = _fast_quantile([b.low for b in w1], 0.10)
    u1 = _fast_quantile([b.high for b in w1], 0.90)
    l2 = _fast_quantile([b.low for b in w2], 0.10)
    u2 = _fast_quantile([b.high for b in w2], 0.90)
    b1 = u1 - l1
    if b1 <= 1e-12:
        return float("nan")
    return ((0.5 * (l2 + u2)) - (0.5 * (l1 + u1))) / b1


class BaseBoxDetector:
    method_name: str = "base"

    def detect_candidate(
        self,
        symbol: str,
        history_bars: Sequence[Bar],
        cfg: StrategyConfig,
        box_id: str,
    ) -> Tuple[Optional[FrozenBox], str]:
        raise NotImplementedError


class PivotQuantileBoxDetector(BaseBoxDetector):
    """Method 1 (Primary): Causal confirmed pivots anchored with winsorized quantiles."""

    method_name = "pivot_quantile"

    def detect_candidate(
        self,
        symbol: str,
        history_bars: Sequence[Bar],
        cfg: StrategyConfig,
        box_id: str,
    ) -> Tuple[Optional[FrozenBox], str]:
        if len(history_bars) < cfg.box_window:
            return None, "INSUFFICIENT_HISTORY"
        win = history_bars[-cfg.box_window :]
        atr = compute_atr(history_bars, cfg.atr_window)
        if not math.isfinite(atr) or atr <= 0.0:
            return None, "INVALID_ATR"

        piv_lows, piv_highs = find_confirmed_pivots(win, lag=cfg.pivot_lag)
        if len(piv_lows) < 2 or len(piv_highs) < 2:
            return None, "NO_PIVOTS"

        lows_list = [b.low for b in win]
        highs_list = [b.high for b in win]
        closes_list = [b.close for b in win]

        raw_l = _fast_median([p[1] for p in piv_lows])
        raw_u = _fast_median([p[1] for p in piv_highs])
        q05_l = _fast_quantile(lows_list, 0.05)
        q35_c = _fast_quantile(closes_list, 0.35)
        q65_c = _fast_quantile(closes_list, 0.65)
        q95_h = _fast_quantile(highs_list, 0.95)
        l_ref = max(q05_l, min(raw_l, q35_c))
        u_ref = max(q65_c, min(raw_u, q95_h))
        b_ref = u_ref - l_ref
        if b_ref <= 0.0:
            return None, "DEGENERATE_WIDTH"
        m_ref = 0.5 * (l_ref + u_ref)
        rel_width = b_ref / max(m_ref, 1e-12)
        if rel_width < cfg.min_rel_width or rel_width > cfg.max_rel_width:
            return None, "WIDTH_OUT_OF_RANGE"
        if b_ref < cfg.min_width_atr_ratio * atr:
            return None, "WIDTH_BELOW_ATR_MIN"

        delta_ref = min(
            cfg.band_max_frac * b_ref,
            max(cfg.band_width_frac * b_ref, cfg.band_atr_mult * atr),
        )
        low_v, high_v, alts = count_band_visits_and_alternations(
            win, l_ref, u_ref, delta_ref, rearm_frac=cfg.rearm_recovery_frac
        )
        if low_v < cfg.min_lower_visits or high_v < cfg.min_upper_visits or alts < cfg.min_alternations:
            return None, "INSUFFICIENT_OSCILLATION"

        lo_c = l_ref - 0.15 * b_ref
        hi_c = u_ref + 0.15 * b_ref
        contained = sum(1 for c in closes_list if lo_c <= c <= hi_c) / float(len(closes_list))
        if contained < cfg.min_containment:
            return None, "LOW_CONTAINMENT"

        mid_drift = _quick_mid_drift(win)
        if math.isfinite(mid_drift) and abs(mid_drift) > cfg.max_init_mid_drift:
            return None, "EXCESSIVE_INIT_DRIFT"

        l_break = l_ref - max(cfg.break_width_frac * b_ref, cfg.break_atr_mult * atr)
        u_break = u_ref + max(cfg.upside_break_width_frac * b_ref, cfg.upside_break_atr_mult * atr)
        last_bar = win[-1]
        box = FrozenBox(
            box_id=box_id,
            symbol=symbol,
            method=self.method_name,
            created_date=last_bar.date,
            created_bar_idx=last_bar.bar_index,
            l_ref=l_ref,
            u_ref=u_ref,
            m_ref=m_ref,
            b_ref=b_ref,
            atr_ref=atr,
            delta_ref=delta_ref,
            l_break=l_break,
            u_break=u_break,
            rel_width=rel_width,
            lower_visits_init=low_v,
            upper_visits_init=high_v,
            alternations_init=alts,
            containment_init=float(contained),
            state=BoxState.FORMING,
            last_observed_date=last_bar.date,
            last_observed_bar_idx=last_bar.bar_index,
        )
        return box, "OK"


class QuantileChannelBoxDetector(BaseBoxDetector):
    """Method 2 (Robustness): Pure order-statistic quantile channel with OLS slope guard."""

    method_name = "quantile_channel"

    def detect_candidate(
        self,
        symbol: str,
        history_bars: Sequence[Bar],
        cfg: StrategyConfig,
        box_id: str,
    ) -> Tuple[Optional[FrozenBox], str]:
        if len(history_bars) < cfg.box_window:
            return None, "INSUFFICIENT_HISTORY"
        win = history_bars[-cfg.box_window :]
        atr = compute_atr(history_bars, cfg.atr_window)
        if not math.isfinite(atr) or atr <= 0.0:
            return None, "INVALID_ATR"

        lows_list = [b.low for b in win]
        highs_list = [b.high for b in win]
        closes_list = [b.close for b in win]
        if any(c <= 0.0 for c in closes_list):
            return None, "NON_POSITIVE_PRICE"

        l_ref = _fast_quantile(lows_list, 0.10)
        u_ref = _fast_quantile(highs_list, 0.90)
        b_ref = u_ref - l_ref
        if b_ref <= 0.0:
            return None, "DEGENERATE_WIDTH"
        m_ref = 0.5 * (l_ref + u_ref)
        rel_width = b_ref / max(m_ref, 1e-12)
        if rel_width < cfg.min_rel_width or rel_width > cfg.max_rel_width:
            return None, "WIDTH_OUT_OF_RANGE"
        if b_ref < cfg.min_width_atr_ratio * atr:
            return None, "WIDTH_BELOW_ATR_MIN"

        # OLS log-price slope bound (strictly on history <= t-1)
        n_w = len(closes_list)
        mean_x = 0.5 * (n_w - 1)
        ys = [math.log(c) for c in closes_list]
        mean_y = sum(ys) / n_w
        num = sum((i - mean_x) * (ys[i] - mean_y) for i in range(n_w))
        den = sum((i - mean_x) ** 2 for i in range(n_w))
        slope = num / max(den, 1e-12)
        norm_slope = abs(slope * n_w) / max(rel_width, 1e-12)
        if norm_slope > 0.60:
            return None, "EXCESSIVE_OLS_SLOPE"

        delta_ref = min(
            cfg.band_max_frac * b_ref,
            max(cfg.band_width_frac * b_ref, cfg.band_atr_mult * atr),
        )
        low_v, high_v, alts = count_band_visits_and_alternations(
            win, l_ref, u_ref, delta_ref, rearm_frac=cfg.rearm_recovery_frac
        )
        if low_v < cfg.min_lower_visits or high_v < cfg.min_upper_visits or alts < cfg.min_alternations:
            return None, "INSUFFICIENT_OSCILLATION"

        lo_c = l_ref - 0.15 * b_ref
        hi_c = u_ref + 0.15 * b_ref
        contained = sum(1 for c in closes_list if lo_c <= c <= hi_c) / float(n_w)
        if contained < cfg.min_containment:
            return None, "LOW_CONTAINMENT"

        l_break = l_ref - max(cfg.break_width_frac * b_ref, cfg.break_atr_mult * atr)
        u_break = u_ref + max(cfg.upside_break_width_frac * b_ref, cfg.upside_break_atr_mult * atr)
        last_bar = win[-1]
        box = FrozenBox(
            box_id=box_id,
            symbol=symbol,
            method=self.method_name,
            created_date=last_bar.date,
            created_bar_idx=last_bar.bar_index,
            l_ref=l_ref,
            u_ref=u_ref,
            m_ref=m_ref,
            b_ref=b_ref,
            atr_ref=atr,
            delta_ref=delta_ref,
            l_break=l_break,
            u_break=u_break,
            rel_width=rel_width,
            lower_visits_init=low_v,
            upper_visits_init=high_v,
            alternations_init=alts,
            containment_init=float(contained),
            state=BoxState.FORMING,
            last_observed_date=last_bar.date,
            last_observed_bar_idx=last_bar.bar_index,
        )
        return box, "OK"


def build_box_detector(method: str) -> BaseBoxDetector:
    if (method or "").strip().lower() == "quantile_channel":
        return QuantileChannelBoxDetector()
    return PivotQuantileBoxDetector()


class SymbolBoxTracker:
    """Stateful per-symbol causal tracker managing bars, frozen boxes, and touch events."""

    def __init__(self, symbol: str, cfg: StrategyConfig) -> None:
        self.symbol = symbol
        self.cfg = cfg
        self.detector = build_box_detector(cfg.box_method)
        self.bars: List[Bar] = []
        self.active_box: Optional[FrozenBox] = None
        self.box_history: List[FrozenBox] = []
        self.touch_events: List[TouchEvent] = []
        self._box_seq: int = 0
        self._touch_seq: int = 0
        self._bar_counter: int = 0
        self._last_invalidated_idx: int = -10_000
        # Touch deduplication state for active box
        self._touch_episode_open: bool = False
        self._touch_open_bar_idx: int = -10_000
        self._recovered_above_rearm: bool = False
        self._outside_band_bars: int = 0
        self.last_reject_reason: str = "NONE"

    def apply_split(self, split_factor: float) -> None:
        """Apply LEAN split factor to all historical bars, active box, and pending events."""
        if split_factor <= 0.0 or not math.isfinite(split_factor):
            return
        self.bars = [
            Bar(
                date=b.date,
                open=b.open * split_factor,
                high=b.high * split_factor,
                low=b.low * split_factor,
                close=b.close * split_factor,
                volume=b.volume / split_factor,
                bar_index=b.bar_index,
            )
            for b in self.bars
        ]
        if self.active_box is not None:
            self.active_box.apply_split(split_factor)
        for ev in self.touch_events:
            if not ev.matured:
                ev.apply_split(split_factor)

    def reset_bars_scaled_raw(self, scaled_bars: Sequence[Bar], split_factor: Optional[float] = None) -> None:
        """Rehydrate bars after a corporate action (split or dividend) using SCALED_RAW."""
        if split_factor is not None:
            if self.active_box is not None:
                self.active_box.apply_split(split_factor)
            for ev in self.touch_events:
                if not ev.matured:
                    ev.apply_split(split_factor)
        n_new = len(scaled_bars)
        end_idx = max(self._bar_counter - 1, n_new - 1)
        start_idx = end_idx - n_new + 1
        self.bars = [
            Bar(
                date=b.date,
                open=b.open,
                high=b.high,
                low=b.low,
                close=b.close,
                volume=b.volume,
                bar_index=start_idx + i,
            )
            for i, b in enumerate(scaled_bars)
        ]
        self._bar_counter = max(self._bar_counter, end_idx + 1)

    def _is_valid_bar(self, bar: Bar) -> bool:
        if any(not math.isfinite(v) or v <= 0.0 for v in (bar.open, bar.high, bar.low, bar.close)):
            return False
        if bar.high < bar.low or bar.volume < 0.0:
            return False
        return True

    def _check_confirmed_breakdown(self, box: FrozenBox, bar: Bar) -> bool:
        soft_break = box.l_ref - self.cfg.consec_break_width_frac * box.b_ref
        if bar.close < soft_break:
            box.consec_below_soft_break += 1
        else:
            box.consec_below_soft_break = 0
        if bar.close < box.l_break:
            return True
        if box.consec_below_soft_break >= 2:
            return True
        return False

    def _check_upside_breakout(self, box: FrozenBox, bar: Bar) -> bool:
        if bar.close > box.u_break:
            box.consec_above_upside_break += 1
        else:
            box.consec_above_upside_break = 0
        return box.consec_above_upside_break >= 2

    def _update_mature_events(self, current_bar_idx: int) -> List[TouchEvent]:
        """Populate labels strictly for touch events whose H-day horizon finished on or before today."""
        newly_matured: List[TouchEvent] = []
        h = self.cfg.horizon_days
        slip = self.cfg.cost_model.slippage_rate
        n_bars = len(self.bars)

        for ev in self.touch_events:
            if ev.matured:
                continue
            touch_pos: Optional[int] = None
            for pos in range(n_bars - 1, -1, -1):
                if self.bars[pos].date == ev.date:
                    touch_pos = pos
                    break
            if touch_pos is None or touch_pos + h + 1 >= n_bars:
                continue

            entry_bar = self.bars[touch_pos + 1]
            entry_raw = entry_bar.open
            if entry_raw <= 0.0:
                ev.matured = True
                ev.mature_date = self.bars[touch_pos + h + 1].date
                ev.mature_bar_idx = self.bars[touch_pos + h + 1].bar_index
                ev.error_category = "DATA_DISTORTED"
                newly_matured.append(ev)
                continue

            entry_exec = entry_raw * (1.0 + slip)
            ev.entry_price_open = entry_raw
            horizon_bars = self.bars[touch_pos + 1 : touch_pos + h + 1]
            ev.max_high_h = max(b.high for b in horizon_bars)
            ev.min_low_h = min(b.low for b in horizon_bars)
            ev.bounce_amp_box = (ev.max_high_h - ev.touch_close) / max(ev.b_ref, 1e-12)
            ev.bounce_amp_atr = (ev.max_high_h - ev.touch_close) / max(ev.atr_ref, 1e-12)

            # Time to midpoint (censored at H + 1)
            ttm = h + 1
            for step, hb in enumerate(horizon_bars, start=1):
                if hb.high >= ev.m_ref:
                    ttm = step
                    break
            ev.time_to_mid = ttm

            # Uniform reference +5% within 5d and 10d
            ref_5_target = entry_raw * (1.0 + self.cfg.ref_bounce_target)
            ev.ref_hit_5d_5pct = int(any(b.high >= ref_5_target for b in horizon_bars[: min(5, len(horizon_bars))]))
            ev.ref_hit_10d_5pct = int(any(b.high >= ref_5_target for b in horizon_bars))

            # Confirmed breakdown & mutually exclusive triple-barrier evaluation
            soft_break = ev.l_ref - self.cfg.consec_break_width_frac * ev.b_ref
            consec_soft = 0
            y_fail = 0
            y_fail_offset: Optional[int] = None
            triple = "TIMEOUT"
            exit_step = h
            same_bar_conflict = False

            for step, hb in enumerate(horizon_bars, start=1):
                if hb.close < soft_break:
                    consec_soft += 1
                else:
                    consec_soft = 0
                is_breakdown = (hb.close < ev.l_break) or (consec_soft >= 2)
                if is_breakdown and y_fail == 0:
                    y_fail = 1
                    y_fail_offset = step

                hit_stop = is_breakdown or (hb.low <= ev.l_break)
                hit_target = (hb.high >= ev.m_ref) and (hb.close > ev.l_ref)
                if triple == "TIMEOUT":
                    if hit_stop and hit_target:
                        same_bar_conflict = True
                        if self.cfg.same_bar_tiebreak == "optimistic":
                            triple = "HIT_TARGET"
                        elif self.cfg.same_bar_tiebreak == "open_proximity":
                            triple = (
                                "HIT_TARGET"
                                if abs(hb.open - ev.m_ref) < abs(hb.open - ev.l_break)
                                else "HIT_STOP"
                            )
                        else:
                            triple = "HIT_STOP"
                        exit_step = step
                    elif hit_stop:
                        triple = "HIT_STOP"
                        exit_step = step
                    elif hit_target:
                        triple = "HIT_TARGET"
                        exit_step = step

            # Executable MOO exit at bar following exit_step (absorbing real overnight gaps)
            exit_fill_bar = self.bars[touch_pos + exit_step + 1]
            exit_raw = exit_fill_bar.open
            exit_exec = exit_raw * (1.0 - slip)
            gross_ret = (exit_raw - entry_raw) / entry_raw
            net_ret = (exit_exec - entry_exec) / entry_exec
            held_bars = horizon_bars[:exit_step]
            mae_ret = (min(b.low for b in held_bars) - entry_raw) / entry_raw

            ev.y_fail = y_fail
            ev.y_fail_bar_offset = y_fail_offset
            ev.triple_outcome = triple
            ev.realized_gross_ret = float(gross_ret)
            ev.realized_net_ret = float(net_ret)
            ev.mae_ret = float(mae_ret)
            ev.y_tail_exit = int(net_ret <= self.cfg.tail_loss_threshold)
            ev.y_tail_mae = int(mae_ret <= self.cfg.tail_loss_threshold)
            ev.same_bar_conflict = same_bar_conflict
            ev.matured = True
            ev.mature_date = self.bars[touch_pos + h + 1].date
            ev.mature_bar_idx = self.bars[touch_pos + h + 1].bar_index
            if ev.error_category == "PENDING":
                if triple == "HIT_TARGET":
                    ev.error_category = "BOX_VALID_BOUNCED"
                elif triple == "HIT_STOP" or y_fail == 1:
                    ev.error_category = "BOX_VALID_LATER_FAILED"
                else:
                    ev.error_category = "BOX_VALID_TIMEOUT"
            newly_matured.append(ev)

        return newly_matured

    def on_bar(self, bar: Bar) -> Tuple[Optional[TouchEvent], List[TouchEvent], Optional[ShadowBounds], bool]:
        """Process one new daily bar at market close.

        Returns:
            (new_touch_event_or_None, newly_matured_events, shadow_bounds, breakdown_just_confirmed)
        """
        if not self._is_valid_bar(bar):
            self.last_reject_reason = "DATA_DISTORTED"
            return None, [], None, False

        bar_idx = self._bar_counter
        self._bar_counter += 1
        cur_bar = Bar(
            date=bar.date,
            open=bar.open,
            high=bar.high,
            low=bar.low,
            close=bar.close,
            volume=bar.volume,
            bar_index=bar_idx,
        )

        # Step 1: Strictly BEFORE seeing today's bar `cur_bar`, check whether a box
        # already exists or can be newly formed from history [<= t-1] (zero lookahead!).
        if self.active_box is None:
            if (bar_idx - self._last_invalidated_idx) >= self.cfg.rebuild_cooldown_bars:
                next_box_id = f"{self.symbol}_B{self._box_seq + 1:04d}"
                cand, reason = self.detector.detect_candidate(self.symbol, self.bars, self.cfg, next_box_id)
                self.last_reject_reason = reason
                if cand is not None:
                    self._box_seq += 1
                    self.active_box = cand
                    self.box_history.append(cand)
                    self._touch_episode_open = False
                    self._recovered_above_rearm = False
                    self._outside_band_bars = 0
            else:
                self.last_reject_reason = "REBUILD_COOLDOWN"

        # Step 2: Append today's bar and update mature outcomes of past touch events
        self.bars.append(cur_bar)
        newly_matured = self._update_mature_events(bar_idx)
        # Bound per-symbol bar buffer once older bars are no longer needed (keeps QC Cloud RAM flat)
        if len(self.bars) > 260:
            self.bars = self.bars[-220:]

        if self.active_box is None:
            return None, newly_matured, None, False

        shadow = compute_shadow_bounds(self.bars, self.cfg)

        box = self.active_box
        box.last_observed_date = cur_bar.date
        box.last_observed_bar_idx = bar_idx

        # Step 3: Evaluate touch re-arm / deduplication BEFORE checking a new touch
        if self._touch_episode_open:
            if cur_bar.close >= box.l_ref + self.cfg.rearm_recovery_frac * box.b_ref:
                self._recovered_above_rearm = True
            if cur_bar.close > box.l_ref + box.delta_ref:
                self._outside_band_bars += 1
            if (
                self._recovered_above_rearm
                and (bar_idx - self._touch_open_bar_idx) >= self.cfg.rearm_min_bars
                and self._outside_band_bars >= self.cfg.rearm_min_outside_bars
            ):
                self._touch_episode_open = False
                self._recovered_above_rearm = False
                self._outside_band_bars = 0

        # Step 4: Check upside breakout (clean box completion) or breakdown confirmation
        if self._check_upside_breakout(box, cur_bar):
            box.upside_break_date = cur_bar.date
            box.censored = False
            self.active_box = None
            self._touch_episode_open = False
            return None, newly_matured, shadow, False

        prev_state = box.state
        breakdown_confirmed = self._check_confirmed_breakdown(box, cur_bar)

        # Step 5: Check loose support touch on today's bar using pre-frozen box levels
        in_support_zone = (
            cur_bar.low <= box.l_ref + box.delta_ref
            and cur_bar.close <= box.l_ref + self.cfg.touch_close_band_mult * box.delta_ref
        )

        new_touch: Optional[TouchEvent] = None
        if in_support_zone and not self._touch_episode_open:
            self._touch_seq += 1
            box.touch_count += 1
            touch_id = f"{box.box_id}_T{box.touch_count:03d}"
            sh_l = shadow.l_roll if shadow is not None else box.l_ref
            sh_u = shadow.u_roll if shadow is not None else box.u_ref
            sh_m = shadow.m_roll if shadow is not None else box.m_ref
            new_touch = TouchEvent(
                touch_event_id=touch_id,
                box_id=box.box_id,
                symbol=self.symbol,
                date=cur_bar.date,
                bar_idx=bar_idx,
                l_ref=box.l_ref,
                u_ref=box.u_ref,
                m_ref=box.m_ref,
                b_ref=box.b_ref,
                atr_ref=box.atr_ref,
                delta_ref=box.delta_ref,
                l_break=box.l_break,
                touch_open=cur_bar.open,
                touch_high=cur_bar.high,
                touch_low=cur_bar.low,
                touch_close=cur_bar.close,
                touch_volume=cur_bar.volume,
                box_state_before_touch=prev_state,
                box_age_bars=max(0, bar_idx - box.created_bar_idx),
                touch_seq_in_box=box.touch_count,
                confirmed_broken_at_touch=breakdown_confirmed,
                shadow_l_roll=sh_l,
                shadow_u_roll=sh_u,
                shadow_m_roll=sh_m,
            )
            self.touch_events.append(new_touch)
            self._touch_episode_open = True
            self._touch_open_bar_idx = bar_idx
            self._recovered_above_rearm = False
            self._outside_band_bars = 0

        # Step 6: If confirmed breakdown happened today, transition box to INVALIDATED
        if breakdown_confirmed:
            box.state = BoxState.INVALIDATED
            box.invalidated_date = cur_bar.date
            box.invalidated_bar_idx = bar_idx
            box.censored = False
            self._last_invalidated_idx = bar_idx
            self.active_box = None
            self._touch_episode_open = False

        return new_touch, newly_matured, shadow, breakdown_confirmed
