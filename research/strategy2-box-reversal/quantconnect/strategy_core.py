"""Platform-agnostic daily strategy engine shared verbatim by Research and QuantConnect Cloud.

Ensures bit-for-bit parity between local synthetic/empirical experiments and QC Cloud LEAN:
- Feeds daily bars into per-symbol SymbolBoxTracker
- Computes strictly causal F1-F6 factors, lifecycle states, and walk-forward forecasts
- Logs all 4 timestamps per signal (feature_cutoff, decision, order_submit, fill)
- Enforces exit priority (DELISTING > INVALIDATION/STOP > TARGET > TIME_EXIT) and no averaging down
- Records complete funnel drop-off counters and audit logs
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple
import math

import numpy as np

try:
    from box_engine import Bar, BoxState, FrozenBox, ShadowBounds, SymbolBoxTracker, TouchEvent
    from config import SECTOR_ETFS, StrategyConfig
    from factors import FactorSnapshot, compute_all_factors
    from position_sizer import SizingInput, SizingTrace, compute_fixed_size, compute_position_size
    from probability_model import (
        MatureEventRecord,
        ProbabilityForecast,
        WalkForwardProbabilityEngine,
        extract_feature_vector,
    )
    from state_machine import (
        WarningAssessment,
        evaluate_experiment_entry_gate,
        update_box_lifecycle_state,
    )
except ImportError:  # pragma: no cover
    from .box_engine import Bar, BoxState, FrozenBox, ShadowBounds, SymbolBoxTracker, TouchEvent
    from .config import SECTOR_ETFS, StrategyConfig
    from .factors import FactorSnapshot, compute_all_factors
    from .position_sizer import SizingInput, SizingTrace, compute_fixed_size, compute_position_size
    from .probability_model import (
        MatureEventRecord,
        ProbabilityForecast,
        WalkForwardProbabilityEngine,
        extract_feature_vector,
    )
    from .state_machine import (
        WarningAssessment,
        evaluate_experiment_entry_gate,
        update_box_lifecycle_state,
    )


@dataclass
class OpenPositionState:
    """Active long position anchored to the frozen box snapshot at entry."""

    symbol: str
    touch_event_id: str
    box_id: str
    entry_signal_date: str
    entry_fill_date: str
    entry_fill_price: float
    shares: int
    l_ref: float
    m_ref: float
    b_ref: float
    l_break: float
    atr_ref: float
    sector_proxy: str
    trading_days_held: int = 0
    consec_below_soft_break: int = 0
    exit_pending: bool = False
    exit_reason: Optional[str] = None
    max_adverse_low: float = float("inf")

    def apply_split(self, split_factor: float) -> None:
        if split_factor <= 0.0 or not math.isfinite(split_factor):
            return
        self.shares = int(round(self.shares / split_factor))
        self.entry_fill_price *= split_factor
        self.l_ref *= split_factor
        self.m_ref *= split_factor
        self.b_ref *= split_factor
        self.l_break *= split_factor
        self.atr_ref *= split_factor
        if math.isfinite(self.max_adverse_low):
            self.max_adverse_low *= split_factor


@dataclass
class PortfolioSnapshot:
    """Read-only snapshot of live/simulated portfolio state at decision time."""

    date: str
    equity: float
    cash: float
    gross_exposure_dollars: float
    open_positions: Dict[str, int]
    pending_order_symbols: set[str]


@dataclass
class OrderIntent:
    """Actionable next-open MOO order emitted after market close on decision day `t`."""

    symbol: str
    side: str  # BUY | SELL
    quantity: int
    reason: str
    touch_event_id: str
    box_id: str
    feature_cutoff_time: str
    decision_time: str
    order_submit_time: str
    fill_time: Optional[str] = None
    est_price: float = 0.0
    sizing_trace: Optional[SizingTrace] = None
    l_ref: float = 0.0
    m_ref: float = 0.0
    b_ref: float = 0.0
    l_break: float = 0.0
    atr_ref: float = 0.0
    sector_proxy: str = "NONE"


@dataclass
class EventDecisionRecord:
    """Complete audit record for every touch event (accepted OR rejected)."""

    touch_event: TouchEvent
    factors: FactorSnapshot
    warning: WarningAssessment
    forecast: ProbabilityForecast
    eb_forecast: ProbabilityForecast
    gate_passed: bool
    gate_reason: str
    prob_filter_passed: bool
    prob_filter_reason: str
    sizing_trace: Optional[SizingTrace]
    executed: bool = False
    order_intent: Optional[OrderIntent] = None


class StrategyEngine:
    """Stateful daily orchestrator shared identically by local research and QuantConnect Cloud."""

    def __init__(self, cfg: StrategyConfig) -> None:
        self.cfg = cfg
        self.trackers: Dict[str, SymbolBoxTracker] = {}
        self.prob_engine = WalkForwardProbabilityEngine(cfg)
        self.positions: Dict[str, OpenPositionState] = {}
        self.spy_closes: Dict[str, float] = {}
        self.spy_dates: List[str] = []
        self.spy_close_list: List[float] = []
        self.spy_vol_ratio_by_date: Dict[str, float] = {}
        self.sector_closes: Dict[str, Dict[str, float]] = {etf: {} for etf in SECTOR_ETFS}

        # Pending feature cache keyed by touch_event_id until horizon H matures
        self._pending_features: Dict[str, Tuple[np.ndarray, str, int]] = {}
        self.event_records: List[EventDecisionRecord] = []
        self.daily_warning_log: List[Dict[str, object]] = []
        self.funnel_counts: Dict[str, int] = {
            "bars_processed": 0,
            "active_box_bars": 0,
            "touch_events": 0,
            "gate_passed": 0,
            "prob_filter_passed": 0,
            "orders_submitted": 0,
            "rejected_already_held": 0,
            "rejected_fee_or_size_zero": 0,
            "exit_delisting": 0,
            "exit_invalidation_stop": 0,
            "exit_target": 0,
            "exit_time": 0,
        }

    def get_or_create_tracker(self, symbol: str) -> SymbolBoxTracker:
        tr = self.trackers.get(symbol)
        if tr is None:
            tr = SymbolBoxTracker(symbol, self.cfg)
            self.trackers[symbol] = tr
        return tr

    def update_benchmark_bar(self, symbol: str, date: str, close: float) -> None:
        if close <= 0.0 or not math.isfinite(close):
            return
        if symbol == "SPY":
            if not self.spy_dates or self.spy_dates[-1] != date:
                self.spy_dates.append(date)
                self.spy_close_list.append(close)
            else:
                self.spy_close_list[-1] = close
            self.spy_closes[date] = close
            self._update_spy_vol_ratio(date)
        elif symbol in self.sector_closes:
            self.sector_closes[symbol][date] = close

    def _update_spy_vol_ratio(self, date: str) -> None:
        n = len(self.spy_close_list)
        if n < 61:
            self.spy_vol_ratio_by_date[date] = 1.0
            return
        arr = np.asarray(self.spy_close_list[-61:], dtype=float)
        rets = np.diff(arr) / arr[:-1]
        rv20 = float(np.std(rets[-20:], ddof=1))
        rv60 = float(np.std(rets[-60:], ddof=1))
        self.spy_vol_ratio_by_date[date] = float(rv20 / rv60) if rv60 > 1e-12 else 1.0

    def is_market_stress(self) -> bool:
        """Causal market stress flag: SPY 5d return < -5% OR (SPY < SMA50 and vol ratio > 1.35)."""
        n = len(self.spy_close_list)
        if n < 50:
            return False
        cur = self.spy_close_list[-1]
        ret_5d = (cur - self.spy_close_list[-6]) / max(self.spy_close_list[-6], 1e-12)
        sma_50 = float(np.mean(self.spy_close_list[-50:]))
        last_date = self.spy_dates[-1]
        vol_ratio = self.spy_vol_ratio_by_date.get(last_date, 1.0)
        return (ret_5d < -0.05) or (cur < sma_50 and vol_ratio > 1.35)

    def handle_split(self, symbol: str, split_factor: float) -> None:
        tr = self.trackers.get(symbol)
        if tr is not None:
            tr.apply_split(split_factor)
        pos = self.positions.get(symbol)
        if pos is not None:
            pos.apply_split(split_factor)

    def register_fill(
        self,
        symbol: str,
        side: str,
        shares: int,
        fill_price: float,
        fill_date: str,
        intent: Optional[OrderIntent] = None,
    ) -> None:
        """Synchronize internal position state upon confirmed fill."""
        if side == "BUY" and shares > 0 and intent is not None:
            intent.fill_time = f"{fill_date}T09:30:00-05:00"
            self.positions[symbol] = OpenPositionState(
                symbol=symbol,
                touch_event_id=intent.touch_event_id,
                box_id=intent.box_id,
                entry_signal_date=intent.decision_time[:10],
                entry_fill_date=fill_date,
                entry_fill_price=fill_price,
                shares=int(shares),
                l_ref=intent.l_ref,
                m_ref=intent.m_ref,
                b_ref=intent.b_ref,
                l_break=intent.l_break,
                atr_ref=intent.atr_ref,
                sector_proxy=intent.sector_proxy,
                trading_days_held=0,
                max_adverse_low=fill_price,
            )
        elif side == "SELL":
            if intent is not None:
                intent.fill_time = f"{fill_date}T09:30:00-05:00"
            pos = self.positions.get(symbol)
            if pos is not None:
                rem = pos.shares - abs(int(shares))
                if rem <= 0:
                    self.positions.pop(symbol, None)
                else:
                    pos.shares = rem

    def evaluate_exit_for_position(
        self,
        symbol: str,
        bar: Bar,
        delisting_warning: bool = False,
    ) -> Optional[OrderIntent]:
        """Evaluate strict exit priority on day `bar.date` close for an open position."""
        pos = self.positions.get(symbol)
        if pos is None or pos.shares <= 0 or pos.exit_pending:
            return None

        pos.trading_days_held += 1
        pos.max_adverse_low = min(pos.max_adverse_low, bar.low)

        soft_break = pos.l_ref - self.cfg.consec_break_width_frac * pos.b_ref
        if bar.close < soft_break:
            pos.consec_below_soft_break += 1
        else:
            pos.consec_below_soft_break = 0

        is_invalidation = (
            (bar.close < pos.l_break)
            or (pos.consec_below_soft_break >= 2)
            or (bar.low <= pos.l_break - 0.5 * pos.atr_ref)
        )
        is_target = (bar.high >= pos.m_ref) and (bar.close > pos.l_ref)
        is_time = pos.trading_days_held >= self.cfg.horizon_days

        exit_reason: Optional[str] = None
        if delisting_warning:
            exit_reason = "EXIT_DELISTING"
            self.funnel_counts["exit_delisting"] += 1
        elif is_invalidation and is_target:
            # Conservative same-bar conflict resolution by default
            if self.cfg.same_bar_tiebreak == "optimistic":
                exit_reason = "EXIT_TARGET_SAMEBAR_OPT"
                self.funnel_counts["exit_target"] += 1
            elif self.cfg.same_bar_tiebreak == "open_proximity":
                if abs(bar.open - pos.m_ref) < abs(bar.open - pos.l_break):
                    exit_reason = "EXIT_TARGET_SAMEBAR_PROX"
                    self.funnel_counts["exit_target"] += 1
                else:
                    exit_reason = "EXIT_INVALIDATION_SAMEBAR_PROX"
                    self.funnel_counts["exit_invalidation_stop"] += 1
            else:
                exit_reason = "EXIT_INVALIDATION_SAMEBAR_CONS"
                self.funnel_counts["exit_invalidation_stop"] += 1
        elif is_invalidation:
            exit_reason = "EXIT_INVALIDATION_STOP"
            self.funnel_counts["exit_invalidation_stop"] += 1
        elif is_target:
            exit_reason = "EXIT_TARGET_MIDPOINT"
            self.funnel_counts["exit_target"] += 1
        elif is_time:
            exit_reason = "EXIT_MAX_HOLDING_TIME"
            self.funnel_counts["exit_time"] += 1

        if exit_reason is None:
            return None

        pos.exit_pending = True
        pos.exit_reason = exit_reason
        ts_close = f"{bar.date}T16:00:00-05:00"
        return OrderIntent(
            symbol=symbol,
            side="SELL",
            quantity=pos.shares,
            reason=exit_reason,
            touch_event_id=pos.touch_event_id,
            box_id=pos.box_id,
            feature_cutoff_time=ts_close,
            decision_time=ts_close,
            order_submit_time=ts_close,
            est_price=bar.close,
        )

    def _check_prob_screen(
        self,
        forecast: ProbabilityForecast,
        entry_est: float,
        target_price: float,
        stop_price: float,
    ) -> Tuple[bool, str]:
        """Probability filter applied in experiments D, E, and E_MATCHED."""
        if forecast.cold_start:
            return False, "COLD_START_INSUFFICIENT_MATURE"
        if forecast.p_fail >= self.cfg.prob_fail_max_entry:
            return False, "PROB_FAIL_EXCEEDS_MAX"
        if entry_est <= 0.0:
            return False, "INVALID_PRICE"
        g_win = max(0.0, min(0.30, (target_price - entry_est) / entry_est))
        l_loss = min(0.30, max(0.02, (entry_est - stop_price) / entry_est + 0.015))
        slip_rt = 2.0 * self.cfg.cost_model.slippage_rate
        gross_edge = forecast.p_win * g_win - forecast.p_loss * l_loss + forecast.p_to * forecast.g_to_est - slip_rt
        tail_mag = abs(min(0.0, forecast.es_tail))
        adj_edge = (
            gross_edge
            - self.cfg.unc_penalty_lambda * forecast.se_win * (g_win + l_loss)
            - self.cfg.fail_penalty_lambda * forecast.p_fail * l_loss
            - self.cfg.tail_penalty_lambda * forecast.p_tail * tail_mag
        )
        if adj_edge <= self.cfg.min_net_ev_filter:
            return False, "NON_POSITIVE_CALIBRATED_EV"
        return True, "PASS_PROB_SCREEN"

    def process_day(
        self,
        date: str,
        bars_by_symbol: Dict[str, Bar],
        portfolio: PortfolioSnapshot,
        delisting_symbols: Optional[set[str]] = None,
        allow_trading: bool = True,
    ) -> List[OrderIntent]:
        """Process one complete trading day at market close and emit next-open MOO order intents."""
        delist_set = delisting_symbols or set()
        orders: List[OrderIntent] = []

        # 1. Update benchmark series strictly using today's close
        if "SPY" in bars_by_symbol:
            self.update_benchmark_bar("SPY", date, bars_by_symbol["SPY"].close)
        for etf in SECTOR_ETFS:
            if etf in bars_by_symbol:
                self.update_benchmark_bar(etf, date, bars_by_symbol[etf].close)

        # 2. First evaluate exits for existing positions (strict exit priority)
        for sym in sorted(list(self.positions.keys())):
            bar = bars_by_symbol.get(sym)
            if bar is None:
                if sym in delist_set:
                    pos = self.positions[sym]
                    if not pos.exit_pending:
                        pos.exit_pending = True
                        ts = f"{date}T16:00:00-05:00"
                        orders.append(
                            OrderIntent(
                                symbol=sym,
                                side="SELL",
                                quantity=pos.shares,
                                reason="EXIT_DELISTING_NO_BAR",
                                touch_event_id=pos.touch_event_id,
                                box_id=pos.box_id,
                                feature_cutoff_time=ts,
                                decision_time=ts,
                                order_submit_time=ts,
                                est_price=pos.entry_fill_price,
                            )
                        )
                continue
            exit_intent = self.evaluate_exit_for_position(sym, bar, delisting_warning=(sym in delist_set))
            if exit_intent is not None:
                orders.append(exit_intent)

        # 3. Update symbol box trackers & ingest newly matured labels BEFORE today's predictions
        step_outputs: List[Tuple[str, Bar, Optional[TouchEvent], Optional[ShadowBounds], bool]] = []
        for sym in sorted(bars_by_symbol.keys()):
            if sym == "SPY" or sym in self.sector_closes:
                continue
            bar = bars_by_symbol[sym]
            self.funnel_counts["bars_processed"] += 1
            tracker = self.get_or_create_tracker(sym)
            new_touch, newly_matured, shadow, brk_confirmed = tracker.on_bar(bar)

            # Ingest newly matured touch events into walk-forward probability engine
            for mev in newly_matured:
                cached = self._pending_features.pop(mev.touch_event_id, None)
                if (
                    cached is not None
                    and mev.y_fail is not None
                    and mev.triple_outcome is not None
                    and mev.realized_net_ret is not None
                    and mev.realized_gross_ret is not None
                    and mev.y_tail_exit is not None
                    and mev.mature_date is not None
                ):
                    feat_vec, b_state, w_cnt = cached
                    self.prob_engine.add_mature_record(
                        MatureEventRecord(
                            touch_event_id=mev.touch_event_id,
                            symbol=mev.symbol,
                            box_id=mev.box_id,
                            touch_date=mev.date,
                            mature_date=mev.mature_date,
                            box_state=b_state,
                            warning_count=w_cnt,
                            features=feat_vec,
                            y_fail=mev.y_fail,
                            triple_outcome=mev.triple_outcome,
                            realized_net_ret=mev.realized_net_ret,
                            realized_gross_ret=mev.realized_gross_ret,
                            y_tail_exit=mev.y_tail_exit,
                        ),
                        current_date=date,
                    )
            step_outputs.append((sym, bar, new_touch, shadow, brk_confirmed))

        # 4. Evaluate daily box warnings & touch entry candidates deterministically
        stress = self.is_market_stress()
        sim_cash = portfolio.cash
        sim_gross = portfolio.gross_exposure_dollars
        sim_open_count = len([s for s, q in portfolio.open_positions.items() if q > 0])
        active_sector_counts: Dict[str, int] = {}
        for pos in self.positions.values():
            if pos.shares > 0 and pos.sector_proxy != "NONE":
                active_sector_counts[pos.sector_proxy] = active_sector_counts.get(pos.sector_proxy, 0) + 1

        candidate_entries: List[Tuple[float, EventDecisionRecord, SymbolBoxTracker, Bar]] = []
        mode = self.cfg.experiment_mode
        use_prob_filter = mode in ("D", "E", "E_MATCHED")

        for sym, bar, new_touch, shadow, brk_confirmed in step_outputs:
            tracker = self.trackers[sym]
            box = tracker.active_box
            # If breakdown just occurred today, box was moved out of active_box; recover from box_history[-1]
            eval_box: Optional[FrozenBox] = box
            if eval_box is None and brk_confirmed and tracker.box_history:
                eval_box = tracker.box_history[-1]
            if eval_box is None:
                continue

            self.funnel_counts["active_box_bars"] += 1
            prior_mature = [
                ev
                for ev in tracker.touch_events
                if ev.matured and (new_touch is None or ev.touch_event_id != new_touch.touch_event_id)
            ]
            factors = compute_all_factors(
                symbol=sym,
                bars=tracker.bars,
                l_ref=eval_box.l_ref,
                b_ref=eval_box.b_ref,
                atr_ref=eval_box.atr_ref,
                prior_mature_events=prior_mature,
                peer_base_rate=self.prob_engine.peer_base_win_rate,
                spy_close_by_date=self.spy_closes,
                sector_closes_by_etf=self.sector_closes,
                spy_vol_ratio_by_date=self.spy_vol_ratio_by_date,
                cfg=self.cfg,
            )

            # Check single-day extreme jump data distortion guard
            if len(tracker.bars) >= 2:
                prev_c = tracker.bars[-2].close
                if prev_c > 0.0 and abs(bar.close - prev_c) / prev_c > self.cfg.max_single_day_jump:
                    factors.f5_missing = True

            # Pre-forecast rule warning assessment
            warning = update_box_lifecycle_state(
                bar=bar,
                box=eval_box,
                factors=factors,
                cfg=self.cfg,
                breakdown_confirmed=brk_confirmed,
                prob_fail=None,
                use_prob_warning=False,
            )

            # Log daily pre-breakdown warning state for early-warning lead-time analysis
            if warning.early_warning_active or brk_confirmed:
                self.daily_warning_log.append(
                    {
                        "date": date,
                        "bar_idx": bar.bar_index,
                        "symbol": sym,
                        "box_id": eval_box.box_id,
                        "state": warning.new_state,
                        "warning_count": warning.warning_count,
                        "warning_flags": ",".join(warning.warning_flags),
                        "early_warning_active": warning.early_warning_active,
                        "breakdown_confirmed": brk_confirmed,
                    }
                )

            if new_touch is None:
                continue

            self.funnel_counts["touch_events"] += 1
            forecast, eb_forecast = self.prob_engine.predict(factors, warning)

            # Cache features for walk-forward ingestion once this touch matures at t + H + 1
            feat_vec = extract_feature_vector(factors, warning.warning_count)
            self._pending_features[new_touch.touch_event_id] = (
                feat_vec,
                warning.new_state,
                warning.warning_count,
            )

            if not allow_trading or sym in delist_set:
                self.event_records.append(
                    EventDecisionRecord(
                        touch_event=new_touch,
                        factors=factors,
                        warning=warning,
                        forecast=forecast,
                        eb_forecast=eb_forecast,
                        gate_passed=False,
                        gate_reason="WARMUP_OR_DELISTING",
                        prob_filter_passed=False,
                        prob_filter_reason="NOT_EVALUATED",
                        sizing_trace=None,
                    )
                )
                continue

            gate_ok, gate_reason = evaluate_experiment_entry_gate(
                experiment_mode=mode,
                factors=factors,
                warning=warning,
                confirmed_broken_at_touch=new_touch.confirmed_broken_at_touch,
                cfg=self.cfg,
            )
            if gate_ok:
                self.funnel_counts["gate_passed"] += 1
            else:
                new_touch.error_category = "RISK_VETOED"

            if gate_ok and use_prob_filter:
                prob_ok, prob_reason = self._check_prob_screen(
                    forecast=forecast,
                    entry_est=bar.close,
                    target_price=new_touch.m_ref,
                    stop_price=new_touch.l_break,
                )
            elif gate_ok:
                prob_ok, prob_reason = True, "PROB_FILTER_OFF"
            else:
                prob_ok, prob_reason = False, "BLOCKED_BY_GATE"

            if gate_ok and prob_ok:
                self.funnel_counts["prob_filter_passed"] += 1

            rec = EventDecisionRecord(
                touch_event=new_touch,
                factors=factors,
                warning=warning,
                forecast=forecast,
                eb_forecast=eb_forecast,
                gate_passed=gate_ok,
                gate_reason=gate_reason,
                prob_filter_passed=prob_ok,
                prob_filter_reason=prob_reason,
                sizing_trace=None,
            )
            self.event_records.append(rec)

            if gate_ok and prob_ok:
                # Rank simultaneous candidates cleanly by calibrated edge (or proximity to L_ref in A/B/C)
                if use_prob_filter:
                    score = forecast.p_win - forecast.p_fail
                else:
                    score = -abs(bar.close - new_touch.l_ref) / max(new_touch.b_ref, 1e-12)
                candidate_entries.append((score, rec, tracker, bar))

        # 5. Size and emit MOO Buy orders in priority order while enforcing cash & exposure caps
        candidate_entries.sort(key=lambda item: (-item[0], item[1].touch_event.symbol))
        ts_close = f"{date}T16:00:00-05:00"

        for _, rec, _, bar in candidate_entries:
            ev = rec.touch_event
            sym = ev.symbol
            existing_qty = portfolio.open_positions.get(sym, 0)
            has_pending = sym in portfolio.pending_order_symbols
            if existing_qty > 0 or has_pending or sym in self.positions:
                self.funnel_counts["rejected_already_held"] += 1
                continue

            sec_etf = rec.factors.f6_sec_etf
            corr_cnt = active_sector_counts.get(sec_etf, 0) if sec_etf != "NONE" else 0

            s_in = SizingInput(
                symbol=sym,
                entry_price_est=bar.close,
                target_price=ev.m_ref,
                stop_price=ev.l_break,
                portfolio_equity=portfolio.equity,
                available_cash=sim_cash,
                current_gross_exposure_dollars=sim_gross,
                open_positions_count=sim_open_count,
                correlated_positions_count=corr_cnt,
                market_stress_active=stress,
                forecast=rec.forecast,
                existing_symbol_shares=existing_qty,
                has_open_order=has_pending,
            )

            if mode == "E":
                trace = compute_position_size(s_in, self.cfg)
            elif mode == "E_MATCHED":
                trace = compute_fixed_size(
                    s_in,
                    self.cfg,
                    exposure_scale=self.cfg.exposure_scale,
                    mode_label="FIXED_EXPOSURE_MATCHED",
                )
            else:
                trace = compute_fixed_size(s_in, self.cfg, exposure_scale=1.0, mode_label="FIXED_BASELINE")

            rec.sizing_trace = trace
            if trace.final_shares <= 0:
                self.funnel_counts["rejected_fee_or_size_zero"] += 1
                if trace.binding_constraint in ("FEE_EXCEEDS_EV", "UNEXECUTABLE_INTEGER_SHARE", "INTEGER_FLOOR_BELOW_ONE"):
                    ev.error_category = "RIGHT_DIRECTION_COST_BLOCKED"
                continue

            intent = OrderIntent(
                symbol=sym,
                side="BUY",
                quantity=trace.final_shares,
                reason=f"ENTRY_{mode}_{trace.binding_constraint}",
                touch_event_id=ev.touch_event_id,
                box_id=ev.box_id,
                feature_cutoff_time=ts_close,
                decision_time=ts_close,
                order_submit_time=ts_close,
                est_price=bar.close,
                sizing_trace=trace,
                l_ref=ev.l_ref,
                m_ref=ev.m_ref,
                b_ref=ev.b_ref,
                l_break=ev.l_break,
                atr_ref=ev.atr_ref,
                sector_proxy=sec_etf,
            )
            orders.append(intent)
            rec.executed = True
            rec.order_intent = intent
            self.funnel_counts["orders_submitted"] += 1

            # Reserve cash & exposure for remaining candidates on the same day
            est_notional = trace.final_shares * bar.close * (1.0 + self.cfg.cash_buffer_pct + self.cfg.cost_model.slippage_rate)
            sim_cash = max(0.0, sim_cash - est_notional - trace.est_buy_fee)
            sim_gross += trace.final_shares * bar.close
            sim_open_count += 1
            if sec_etf != "NONE":
                active_sector_counts[sec_etf] = active_sector_counts.get(sec_etf, 0) + 1

        return orders
