"""QuantConnect Cloud LEAN Entrypoint — Strategy 2: US Equity Box Reversal & Failure Warning.

Upload all `.py` files in `research/strategy2-box-reversal/quantconnect/` into a single
QuantConnect Cloud Python project. All files stay well under the Free Tier 32 KB per-file quota.

Zero-code-edit Cloud Parameters (configure in QC IDE Project Parameters):
- experiment_mode : A | B1..B6 | B6_ALT | C_NO_WARN | C_WARN | C_LOO_F1..F6 | D | E | E_MATCHED
- single_factor   : none | F1..F6 (used when experiment_mode == "B")
- start_date      : YYYY-MM-DD (default 2016-01-01)
- end_date        : YYYY-MM-DD (default 2025-12-31)
- initial_cash    : float (default 100000; set 300 for small_300_synthetic stress test)
- cost_scenario   : standard_10bps | standard_5bps | standard_20bps | small_300_synthetic | zero_cost
- slippage_bps    : optional float override (e.g. 5, 10, 20)
- universe_size   : int (default 150)
- box_method      : pivot_quantile | quantile_channel
- prob_model      : calibrated_logistic | hierarchical_eb
- exposure_scale  : float (default 1.0; used by E_MATCHED)

Strictly research & historical backtesting only. Do NOT deploy to live brokerage without validation.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Dict, List, Optional, Set

from AlgorithmImports import *  # type: ignore

try:
    from box_engine import Bar
    from config import SECTOR_ETFS, CostModelConfig, StrategyConfig
    from strategy_core import OrderIntent, PortfolioSnapshot, StrategyEngine
except ImportError:  # pragma: no cover
    from .box_engine import Bar
    from .config import SECTOR_ETFS, CostModelConfig, StrategyConfig
    from .strategy_core import OrderIntent, PortfolioSnapshot, StrategyEngine


class Strategy2FeeModel(FeeModel):
    """Single-source LEAN FeeModel wrapping CostModelConfig (no double charging)."""

    def __init__(self, cost_cfg: CostModelConfig) -> None:
        super().__init__()
        self._cost_cfg = cost_cfg

    def get_order_fee(self, parameters: OrderFeeParameters) -> OrderFee:
        order = parameters.order
        qty = int(abs(order.quantity))
        price = float(parameters.security.price)
        is_buy = order.direction == OrderDirection.BUY
        fee = self._cost_cfg.calc_fee(qty, price, is_buy=is_buy)
        return OrderFee(CashAmount(fee, "USD"))


class Strategy2BoxReversalAlgorithm(QCAlgorithm):
    """QuantConnect Cloud QCAlgorithm delegating all research logic to StrategyEngine."""

    def initialize(self) -> None:
        params = {
            "experiment_mode": self.get_parameter("experiment_mode", "E"),
            "single_factor": self.get_parameter("single_factor", "none"),
            "start_date": self.get_parameter("start_date", "2016-01-01"),
            "end_date": self.get_parameter("end_date", "2025-12-31"),
            "initial_cash": self.get_parameter("initial_cash", "100000"),
            "cost_scenario": self.get_parameter("cost_scenario", "standard_10bps"),
            "slippage_bps": self.get_parameter("slippage_bps", ""),
            "universe_size": self.get_parameter("universe_size", "150"),
            "box_method": self.get_parameter("box_method", "pivot_quantile"),
            "prob_model": self.get_parameter("prob_model", "calibrated_logistic"),
            "exposure_scale": self.get_parameter("exposure_scale", "1.0"),
        }
        self.cfg = StrategyConfig.from_params(params)

        sd = datetime.strptime(self.cfg.start_date, "%Y-%m-%d")
        ed = datetime.strptime(self.cfg.end_date, "%Y-%m-%d")
        self.set_start_date(sd.year, sd.month, sd.day)
        self.set_end_date(ed.year, ed.month, ed.day)
        self.set_cash(float(self.cfg.initial_cash))

        # Cash account prevents accidental margin borrowing; custom fee + slippage set ONCE via initializer
        self.set_brokerage_model(BrokerageName.QUANT_CONNECT_BROKERAGE, AccountType.CASH)
        self.settings.free_portfolio_value_percentage = float(self.cfg.cash_buffer_pct)
        self.settings.daily_precise_end_time = True
        self.add_security_initializer(self._configure_security)

        # Core shared engine
        self.engine = StrategyEngine(self.cfg)
        self._symbol_by_key: Dict[str, Symbol] = {}
        self._key_by_symbol: Dict[Symbol, str] = {}
        self._active_universe_keys: Set[str] = set()
        self._pending_intents_by_order_id: Dict[int, OrderIntent] = {}
        self._pending_order_keys: Set[str] = set()
        self._seeded_history_keys: Set[str] = set()
        self._delisting_warning_keys: Set[str] = set()
        self._bar_counter: int = 0
        self._signal_audit_log: List[Dict[str, object]] = []
        self._custom_bench_symbols: Set[Symbol] = set()

        # Subscribe to SPY and 9 classic SPDR sector ETFs (live since Dec 1998; strictly PIT F6 proxy)
        self.spy_symbol = self.add_equity(
            "SPY",
            Resolution.DAILY,
            data_normalization_mode=DataNormalizationMode.RAW,
        ).symbol
        self.set_benchmark(self.spy_symbol)
        self._custom_bench_symbols.add(self.spy_symbol)
        self._register_symbol(self.spy_symbol, "SPY")

        for etf in SECTOR_ETFS:
            sym = self.add_equity(
                etf,
                Resolution.DAILY,
                data_normalization_mode=DataNormalizationMode.RAW,
            ).symbol
            self._custom_bench_symbols.add(sym)
            self._register_symbol(sym, etf)

        # Point-in-time dynamic US Equity Morningstar Fundamental Universe
        # (includes delisted equities; strictly excludes backfilled AssetClassification / DelistingDate)
        self.universe_settings.resolution = Resolution.DAILY
        self.universe_settings.data_normalization_mode = DataNormalizationMode.RAW
        self.universe_settings.asynchronous = False
        self._universe = self.add_universe(self._select_point_in_time_universe)

        # Warmup buffer (calendar days covering ~120 trading days for rolling boxes, F6, & mature labels)
        self.set_warm_up(timedelta(days=200))
        self.debug(
            f"[INIT] mode={self.cfg.experiment_mode} cost={self.cfg.cost_model.scenario_name} "
            f"slip_bps={self.cfg.cost_model.slippage_bps} cash={self.cfg.initial_cash} "
            f"universe_size={self.cfg.universe_size} box={self.cfg.box_method} prob={self.cfg.prob_model}"
        )

    def _configure_security(self, security: Security) -> None:
        """Install single-source fee and slippage models on every subscribed security."""
        security.set_fee_model(Strategy2FeeModel(self.cfg.cost_model))
        security.set_slippage_model(ConstantSlippageModel(self.cfg.cost_model.slippage_rate))

    def _symbol_key(self, symbol: Symbol) -> str:
        """Stable per-security identifier invariant to ticker renames (SymbolChangedEvent)."""
        if symbol in self._key_by_symbol:
            return self._key_by_symbol[symbol]
        # Benchmarks use clean ticker names; universe equities use SID string for rename invariance
        sid_str = str(symbol.id) if hasattr(symbol, "id") else str(symbol.value)
        self._register_symbol(symbol, sid_str)
        return sid_str

    def _register_symbol(self, symbol: Symbol, key: str) -> None:
        self._symbol_by_key[key] = symbol
        self._key_by_symbol[symbol] = key

    def _select_point_in_time_universe(self, fundamentals: List[Fundamental]) -> List[Symbol]:
        """Daily point-in-time liquidity universe strictly free of backfilled reference fields."""
        eligible: List[Fundamental] = []
        current_dt = self.time
        min_age = timedelta(days=self.cfg.min_listing_days)

        for f in fundamentals:
            if not f.has_fundamental_data:
                continue
            if f.price is None or float(f.price) < self.cfg.min_price:
                continue
            if f.dollar_volume is None or float(f.dollar_volume) < self.cfg.min_dollar_volume:
                continue
            # Use Security Master first-trade date `symbol.id.date`, NEVER backfilled IPODate/DelistingDate!
            try:
                first_trade_dt = f.symbol.id.date
                if (current_dt - first_trade_dt) < min_age:
                    continue
            except Exception:
                pass
            eligible.append(f)

        eligible.sort(key=lambda x: float(x.dollar_volume), reverse=True)
        selected = [f.symbol for f in eligible[: self.cfg.universe_size]]

        # Keep open positions subscribed so exit signals & corporate actions are never missed
        selected_set = set(selected)
        for key in list(self.engine.positions.keys()):
            sym = self._symbol_by_key.get(key)
            if sym is not None and sym not in selected_set:
                selected.append(sym)
                selected_set.add(sym)

        self._active_universe_keys = {self._symbol_key(s) for s in selected}
        return selected

    def _hydrate_symbol_history(self, symbol: Symbol, key: str, split_factor: Optional[float] = None) -> None:
        """Warm up or rehydrate a symbol's bar history using strictly point-in-time SCALED_RAW."""
        lookback = max(self.cfg.box_window + self.cfg.f6_est_window + self.cfg.f6_est_gap + 15, 130)
        try:
            hist = self.history[TradeBar](
                symbol,
                lookback,
                Resolution.DAILY,
                data_normalization_mode=DataNormalizationMode.SCALED_RAW,
            )
        except Exception:
            return
        bars: List[Bar] = []
        for idx, tb in enumerate(hist):
            d_str = tb.end_time.strftime("%Y-%m-%d")
            bars.append(
                Bar(
                    date=d_str,
                    open=float(tb.open),
                    high=float(tb.high),
                    low=float(tb.low),
                    close=float(tb.close),
                    volume=float(tb.volume),
                    bar_index=idx,
                )
            )
        if not bars:
            return
        if key in ("SPY",) or key in SECTOR_ETFS:
            for b in bars:
                self.engine.update_benchmark_bar(key, b.date, b.close)
        else:
            tracker = self.engine.get_or_create_tracker(key)
            tracker.reset_bars_scaled_raw(bars, split_factor=split_factor)

    def on_securities_changed(self, changes: SecurityChanges) -> None:
        for sec in changes.added_securities:
            sym = sec.symbol
            key = self._symbol_key(sym)
            if key not in self._seeded_history_keys:
                self._hydrate_symbol_history(sym, key, split_factor=None)
                self._seeded_history_keys.add(key)

    def on_splits(self, splits: Splits) -> None:
        for sym, split in splits.items():
            if split.type != SplitType.SPLIT_OCCURRED:
                continue
            key = self._symbol_key(sym)
            sf = float(split.split_factor)
            if sf <= 0.0:
                continue
            # Rescale frozen box & open position immediately, then rehydrate bars via SCALED_RAW
            self.engine.handle_split(key, sf)
            self._hydrate_symbol_history(sym, key, split_factor=None)

    def on_dividends(self, dividends: Dividends) -> None:
        for sym, _ in dividends.items():
            key = self._symbol_key(sym)
            # Rehydrate bar history via SCALED_RAW so dividend drops don't look like fake breakdowns
            self._hydrate_symbol_history(sym, key, split_factor=None)

    def on_delistings(self, delistings: Delistings) -> None:
        for sym, delisting in delistings.items():
            key = self._symbol_key(sym)
            if delisting.type == DelistingType.WARNING:
                self._delisting_warning_keys.add(key)
                qty = int(self.portfolio[sym].quantity) if sym in self.portfolio else 0
                if qty > 0:
                    ticket = self.market_on_open_order(sym, -qty, tag=f"DELIST_WARN|{key}")
                    self._pending_order_keys.add(key)
                    if ticket is not None:
                        self._pending_intents_by_order_id[ticket.order_id] = OrderIntent(
                            symbol=key,
                            side="SELL",
                            quantity=qty,
                            reason="EXIT_DELISTING_WARNING",
                            touch_event_id="DELIST",
                            box_id="DELIST",
                            feature_cutoff_time=self.time.isoformat(),
                            decision_time=self.time.isoformat(),
                            order_submit_time=self.time.isoformat(),
                        )

    def on_symbol_changed_events(self, symbol_changed_events: SymbolChangedEvents) -> None:
        # Because state is keyed by SID (`str(symbol.id)`), ticker renames stay seamlessly linked!
        for sym, ev in symbol_changed_events.items():
            key = self._symbol_key(sym)
            self._symbol_by_key[key] = sym

    def on_order_event(self, order_event: OrderEvent) -> None:
        sym = order_event.symbol
        key = self._symbol_key(sym)
        intent = self._pending_intents_by_order_id.get(order_event.order_id)

        if order_event.status == OrderStatus.CANCELED:
            # Re-submit if canceled due to symbol rename; otherwise clear pending state
            ticket = self.transactions.get_order_ticket(order_event.order_id)
            if ticket is not None and "symbol changed event" in str(ticket.tag).lower():
                self.transactions.add_order(ticket.submit_request)
                return
            self._pending_order_keys.discard(key)
            self._pending_intents_by_order_id.pop(order_event.order_id, None)
            pos = self.engine.positions.get(key)
            if pos is not None and intent is not None and intent.side == "SELL":
                pos.exit_pending = False
            return

        if order_event.status == OrderStatus.INVALID:
            self._pending_order_keys.discard(key)
            self._pending_intents_by_order_id.pop(order_event.order_id, None)
            pos = self.engine.positions.get(key)
            if pos is not None and intent is not None and intent.side == "SELL":
                pos.exit_pending = False
            return

        if order_event.status in (OrderStatus.FILLED, OrderStatus.PARTIALLY_FILLED):
            fill_qty = int(abs(order_event.fill_quantity))
            fill_price = float(order_event.fill_price)
            fill_date = self.time.strftime("%Y-%m-%d")
            side = "BUY" if order_event.direction == OrderDirection.BUY else "SELL"
            self.engine.register_fill(
                symbol=key,
                side=side,
                shares=fill_qty,
                fill_price=fill_price,
                fill_date=fill_date,
                intent=intent,
            )
            if order_event.status == OrderStatus.FILLED:
                self._pending_order_keys.discard(key)
                self._pending_intents_by_order_id.pop(order_event.order_id, None)
                if intent is not None:
                    self._signal_audit_log.append(
                        {
                            "symbol": key,
                            "side": side,
                            "qty": fill_qty,
                            "fill_price": fill_price,
                            "reason": intent.reason,
                            "feature_cutoff_time": intent.feature_cutoff_time,
                            "decision_time": intent.decision_time,
                            "order_submit_time": intent.order_submit_time,
                            "fill_time": self.time.isoformat(),
                        }
                    )

    def _build_portfolio_snapshot(self, date_str: str) -> PortfolioSnapshot:
        open_pos: Dict[str, int] = {}
        gross = 0.0
        for sym, holding in self.portfolio.items():
            if holding.invested and holding.quantity > 0:
                key = self._symbol_key(sym)
                open_pos[key] = int(holding.quantity)
                gross += float(abs(holding.holdings_value))

        # Respect settled cash on cash accounts (avoid unsettled buying power rejections)
        settled_cash = float(self.portfolio.cash_book["USD"].amount)
        unsettled = float(getattr(self.portfolio, "unsettled_cash", 0.0))
        available_cash = max(0.0, settled_cash - max(0.0, unsettled))
        if available_cash <= 0.0:
            available_cash = max(0.0, float(self.portfolio.cash))

        pending = set(self._pending_order_keys)
        for oo in self.transactions.get_open_orders():
            pending.add(self._symbol_key(oo.symbol))

        return PortfolioSnapshot(
            date=date_str,
            equity=float(self.portfolio.total_portfolio_value),
            cash=available_cash,
            gross_exposure_dollars=gross,
            open_positions=open_pos,
            pending_order_symbols=pending,
        )

    def on_data(self, slice: Slice) -> None:
        if slice.bars.count == 0:
            return
        date_str = self.time.strftime("%Y-%m-%d")
        self._bar_counter += 1
        bars_by_key: Dict[str, Bar] = {}

        for sym, tb in slice.bars.items():
            if tb is None or tb.is_fill_forward:
                continue
            key = self._symbol_key(sym)
            # Only feed active universe + open positions + benchmarks
            if (
                sym not in self._custom_bench_symbols
                and key not in self._active_universe_keys
                and key not in self.engine.positions
            ):
                continue
            bars_by_key[key] = Bar(
                date=date_str,
                open=float(tb.open),
                high=float(tb.high),
                low=float(tb.low),
                close=float(tb.close),
                volume=float(tb.volume),
                bar_index=self._bar_counter,
            )

        if not bars_by_key:
            return

        snapshot = self._build_portfolio_snapshot(date_str)
        intents = self.engine.process_day(
            date=date_str,
            bars_by_symbol=bars_by_key,
            portfolio=snapshot,
            delisting_symbols=self._delisting_warning_keys,
            allow_trading=(not self.is_warming_up),
        )
        self._delisting_warning_keys.clear()

        if self.is_warming_up:
            return

        # Submit next-open MOO orders strictly after day `t` close (zero same-day backfill)
        for intent in intents:
            sym = self._symbol_by_key.get(intent.symbol)
            if sym is None or sym not in self.securities:
                continue
            sec = self.securities[sym]
            if not sec.is_tradable or sec.is_delisted:
                continue
            if intent.symbol in self._pending_order_keys:
                continue
            signed_qty = intent.quantity if intent.side == "BUY" else -abs(intent.quantity)
            if signed_qty == 0:
                continue
            tag = f"{intent.reason}|{intent.touch_event_id}"
            ticket = self.market_on_open_order(sym, signed_qty, tag=tag)
            if ticket is not None:
                self._pending_order_keys.add(intent.symbol)
                self._pending_intents_by_order_id[ticket.order_id] = intent

    def on_end_of_algorithm(self) -> None:
        fc = self.engine.funnel_counts
        self.debug(
            f"[SUMMARY] mode={self.cfg.experiment_mode} equity={self.portfolio.total_portfolio_value:.2f} "
            f"mature_events={self.engine.prob_engine.mature_count} funnel={fc} "
            f"fills_logged={len(self._signal_audit_log)}"
        )
        if fc["orders_submitted"] == 0:
            self.debug(
                "[DIAGNOSTIC_ZERO_ORDERS] Funnel breakdown: "
                f"bars={fc['bars_processed']} active_box_bars={fc['active_box_bars']} "
                f"touches={fc['touch_events']} gate_passed={fc['gate_passed']} "
                f"prob_passed={fc['prob_filter_passed']} rejected_size_or_fee={fc['rejected_fee_or_size_zero']}"
            )
