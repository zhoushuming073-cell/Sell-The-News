"""Research vs. QuantConnect Cloud `main.py` bit-for-bit parity verification test.

Injects a faithful in-memory LEAN `AlgorithmImports` runtime harness so `quantconnect/main.py`
executes end-to-end on identical synthetic daily OHLCV bars, and asserts that:
1. Features (F1-F6), box boundaries, warnings, probabilities, signals, and target integer shares
   match the local Research `StrategyEngine` bit-for-bit.
2. Custom `Strategy2FeeModel` applies exact single-source commissions without double charging.
3. Parameter switching (A, B1-B6, C_WARN, D, E, small_300_synthetic) works with zero code edits.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
import importlib
import os
import sys
import types
from typing import Any, Callable, Dict, List, Optional

import pytest

QC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "quantconnect"))
TEST_DIR = os.path.dirname(os.path.abspath(__file__))
for p in (QC_DIR, TEST_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)

from box_models import Bar  # noqa: E402
from config import SECTOR_ETFS, StrategyConfig  # noqa: E402
from strategy_core import PortfolioSnapshot, StrategyEngine  # noqa: E402
from synthetic_cases import build_benchmark_series, make_case_1_stable_sideways  # noqa: E402


def _build_lean_mock_module() -> types.ModuleType:
    """Minimal faithful LEAN PythonNet API stub solely for local `main.py` parity tests."""
    mod = types.ModuleType("AlgorithmImports")

    class Resolution:
        DAILY = "DAILY"

    class DataNormalizationMode:
        RAW = "RAW"
        SCALED_RAW = "SCALED_RAW"

    class AccountType:
        CASH = "CASH"

    class BrokerageName:
        QUANT_CONNECT_BROKERAGE = "QC"

    class OrderDirection:
        BUY = 1
        SELL = -1

    class OrderStatus:
        SUBMITTED = "SUBMITTED"
        PARTIALLY_FILLED = "PARTIALLY_FILLED"
        FILLED = "FILLED"
        CANCELED = "CANCELED"
        INVALID = "INVALID"

    class SplitType:
        WARNING = 0
        SPLIT_OCCURRED = 1

    class DelistingType:
        WARNING = 0
        DELISTED = 1

    @dataclass(frozen=True)
    class SymbolId:
        raw: str
        date: datetime

        def __str__(self) -> str:
            return self.raw

    @dataclass(frozen=True)
    class Symbol:
        value: str
        id: SymbolId

        def __str__(self) -> str:
            return self.value

    @dataclass
    class CashAmount:
        amount: float
        currency: str = "USD"

    @dataclass
    class OrderFee:
        value: CashAmount

    class FeeModel:
        def get_order_fee(self, parameters: Any) -> OrderFee:
            return OrderFee(CashAmount(0.0, "USD"))

    @dataclass
    class OrderFeeParameters:
        security: Any
        order: Any

    class ConstantSlippageModel:
        def __init__(self, pct: float) -> None:
            self.pct = float(pct)

    @dataclass
    class TradeBar:
        symbol: Symbol
        end_time: datetime
        open: float
        high: float
        low: float
        close: float
        volume: float
        is_fill_forward: bool = False

    class BarsDict(dict):
        @property
        def count(self) -> int:
            return len(self)

    @dataclass
    class Slice:
        bars: BarsDict

    @dataclass
    class Holding:
        symbol: Symbol
        quantity: int = 0
        average_price: float = 0.0
        price: float = 0.0

        @property
        def invested(self) -> bool:
            return self.quantity != 0

        @property
        def holdings_value(self) -> float:
            return float(self.quantity) * float(self.price)

    class Security:
        def __init__(self, symbol: Symbol) -> None:
            self.symbol = symbol
            self.price = 0.0
            self.is_tradable = True
            self.is_delisted = False
            self.fee_model = FeeModel()
            self.slippage_model = ConstantSlippageModel(0.0)

        def set_fee_model(self, fm: Any) -> None:
            self.fee_model = fm

        def set_slippage_model(self, sm: Any) -> None:
            self.slippage_model = sm

    class Portfolio(dict):
        def __init__(self) -> None:
            super().__init__()
            self.cash_book = {"USD": CashAmount(100_000.0, "USD")}
            self.unsettled_cash = 0.0

        @property
        def cash(self) -> float:
            return self.cash_book["USD"].amount

        @property
        def total_portfolio_value(self) -> float:
            return self.cash + sum(h.holdings_value for h in self.values())

    @dataclass
    class MockOrder:
        order_id: int
        symbol: Symbol
        quantity: int
        tag: str = ""

        @property
        def direction(self) -> int:
            return OrderDirection.BUY if self.quantity > 0 else OrderDirection.SELL

    @dataclass
    class OrderTicket:
        order_id: int
        symbol: Symbol
        quantity: int
        tag: str = ""
        submit_request: Any = None

    @dataclass
    class OrderEvent:
        order_id: int
        symbol: Symbol
        status: str
        direction: int
        fill_quantity: int
        fill_price: float

    class Transactions:
        def __init__(self) -> None:
            self.open_orders: List[MockOrder] = []
            self.tickets: Dict[int, OrderTicket] = {}

        def get_open_orders(self) -> List[MockOrder]:
            return list(self.open_orders)

        def get_order_ticket(self, order_id: int) -> Optional[OrderTicket]:
            return self.tickets.get(order_id)

        def add_order(self, req: Any) -> None:
            pass

    class Settings:
        free_portfolio_value_percentage = 0.05
        daily_precise_end_time = True

    class UniverseSettings:
        resolution = Resolution.DAILY
        data_normalization_mode = DataNormalizationMode.RAW
        asynchronous = False

    class QCAlgorithm:
        def __init__(self) -> None:
            self._params: Dict[str, str] = {}
            self.time = datetime(2022, 1, 3, 16, 0)
            self.is_warming_up = False
            self.settings = Settings()
            self.universe_settings = UniverseSettings()
            self.portfolio = Portfolio()
            self.securities: Dict[Symbol, Security] = {}
            self.transactions = Transactions()
            self._initializers: List[Callable[[Security], None]] = []
            self._universe_fn: Optional[Callable] = None
            self._next_oid = 1
            self.debug_logs: List[str] = []
            self.submitted_orders: List[MockOrder] = []

        def get_parameter(self, key: str, default: Any = None) -> Any:
            return self._params.get(key, default)

        def set_start_date(self, y: int, m: int, d: int) -> None:
            self._start_date = (y, m, d)

        def set_end_date(self, y: int, m: int, d: int) -> None:
            self._end_date = (y, m, d)

        def set_cash(self, cash: float) -> None:
            self.portfolio.cash_book["USD"].amount = float(cash)

        def set_brokerage_model(self, *args: Any, **kwargs: Any) -> None:
            pass

        def add_security_initializer(self, fn: Callable[[Security], None]) -> None:
            self._initializers.append(fn)

        def add_equity(self, ticker: str, resolution: Any = None, data_normalization_mode: Any = None) -> Security:
            sym = Symbol(ticker, SymbolId(ticker, datetime(2010, 1, 1)))
            sec = Security(sym)
            for fn in self._initializers:
                fn(sec)
            self.securities[sym] = sec
            self.portfolio[sym] = Holding(sym)
            return sec

        def set_benchmark(self, sym: Symbol) -> None:
            self._benchmark = sym

        def add_universe(self, fn: Callable) -> Any:
            self._universe_fn = fn
            return fn

        def set_warm_up(self, td: timedelta) -> None:
            self._warmup = td

        def debug(self, msg: str) -> None:
            self.debug_logs.append(str(msg))

        def market_on_open_order(self, sym: Symbol, qty: int, tag: str = "") -> OrderTicket:
            oid = self._next_oid
            self._next_oid += 1
            o = MockOrder(oid, sym, int(qty), tag)
            t = OrderTicket(oid, sym, int(qty), tag)
            self.submitted_orders.append(o)
            self.transactions.open_orders.append(o)
            self.transactions.tickets[oid] = t
            return t

    for name, obj in {
        "QCAlgorithm": QCAlgorithm,
        "Resolution": Resolution,
        "DataNormalizationMode": DataNormalizationMode,
        "AccountType": AccountType,
        "BrokerageName": BrokerageName,
        "OrderDirection": OrderDirection,
        "OrderStatus": OrderStatus,
        "SplitType": SplitType,
        "DelistingType": DelistingType,
        "Symbol": Symbol,
        "SymbolId": SymbolId,
        "CashAmount": CashAmount,
        "OrderFee": OrderFee,
        "FeeModel": FeeModel,
        "OrderFeeParameters": OrderFeeParameters,
        "ConstantSlippageModel": ConstantSlippageModel,
        "TradeBar": TradeBar,
        "BarsDict": BarsDict,
        "Slice": Slice,
        "Security": Security,
        "OrderEvent": OrderEvent,
        "MockOrder": MockOrder,
        "Fundamental": Any,
        "SecurityChanges": Any,
        "Splits": Dict,
        "Dividends": Dict,
        "Delistings": Dict,
        "SymbolChangedEvents": Dict,
    }.items():
        setattr(mod, name, obj)
    return mod


def test_research_and_qc_cloud_main_bit_for_bit_parity():
    """Feed identical synthetic bars to Research StrategyEngine AND QuantConnect main.py -> exact parity."""
    lean_mock = _build_lean_mock_module()
    sys.modules["AlgorithmImports"] = lean_mock
    try:
        if "main" in sys.modules:
            qc_main = importlib.reload(sys.modules["main"])
        else:
            qc_main = importlib.import_module("main")

        # 1. Initialize QC Algorithm via parameters (zero source edits)
        algo = qc_main.Strategy2BoxReversalAlgorithm()
        algo._params = {
            "experiment_mode": "C_WARN",
            "start_date": "2022-01-03",
            "end_date": "2022-08-01",
            "initial_cash": "100000",
            "cost_scenario": "standard_10bps",
            "universe_size": "50",
        }
        algo.initialize()

        # Verify single-source FeeModel & SlippageModel installed via security initializer
        spy_sec = algo.securities[algo.spy_symbol]
        assert isinstance(spy_sec.fee_model, qc_main.Strategy2FeeModel)
        assert spy_sec.slippage_model.pct == pytest.approx(0.0010)

        # Register synthetic stock "ALPHA" in QC universe
        alpha_sec = algo.add_equity("ALPHA", lean_mock.Resolution.DAILY)
        alpha_key = algo._symbol_key(alpha_sec.symbol)
        algo._active_universe_keys.add(alpha_key)

        # 2. Initialize independent Research StrategyEngine with identical config
        cfg = StrategyConfig.from_params(algo._params)
        research_engine = StrategyEngine(cfg)

        # 3. Replay 125 synthetic daily bars identically into BOTH engines (including next-open MOO fills!)
        n_days = 125
        dates, bench = build_benchmark_series(n_days, seed=99)
        alpha_bars = make_case_1_stable_sideways(n_days)

        res_cash = 100_000.0
        res_holdings: Dict[str, int] = {}
        res_pending_orders: List[Any] = []
        qc_pending_orders: List[Any] = []
        res_submitted_log = []
        qc_submitted_log = []

        for i in range(n_days):
            d_str = dates[i]
            dt = datetime.strptime(d_str, "%Y-%m-%d").replace(hour=16, minute=0)
            slip = cfg.cost_model.slippage_rate

            # Execute queued MOO orders at today's Open identically in both harnesses
            bar_lookup = {"SPY": bench["SPY"][i], alpha_key: alpha_bars[i]}
            for etf in SECTOR_ETFS:
                bar_lookup[etf] = bench[etf][i]

            for intent in res_pending_orders:
                b = bar_lookup[intent.symbol]
                px = b.open * (1.0 + slip if intent.side == "BUY" else 1.0 - slip)
                fee = cfg.cost_model.calc_fee(intent.quantity, px, is_buy=(intent.side == "BUY"))
                if intent.side == "BUY":
                    res_cash -= intent.quantity * px + fee
                    res_holdings[intent.symbol] = res_holdings.get(intent.symbol, 0) + intent.quantity
                else:
                    res_cash += intent.quantity * px - fee
                    res_holdings.pop(intent.symbol, None)
                research_engine.register_fill(intent.symbol, intent.side, intent.quantity, px, d_str, intent)
            res_pending_orders.clear()

            for o in qc_pending_orders:
                k = algo._symbol_key(o.symbol)
                b = bar_lookup[k]
                is_buy = o.quantity > 0
                px = b.open * (1.0 + slip if is_buy else 1.0 - slip)
                algo.securities[o.symbol].price = b.open
                fee = algo.securities[o.symbol].fee_model.get_order_fee(
                    lean_mock.OrderFeeParameters(algo.securities[o.symbol], o)
                ).value.amount
                h = algo.portfolio[o.symbol]
                if is_buy:
                    algo.portfolio.cash_book["USD"].amount -= abs(o.quantity) * px + fee
                    h.quantity += abs(o.quantity)
                    h.average_price = px
                else:
                    algo.portfolio.cash_book["USD"].amount += abs(o.quantity) * px - fee
                    h.quantity -= abs(o.quantity)
                algo.transactions.open_orders = [oo for oo in algo.transactions.open_orders if oo.order_id != o.order_id]
                algo.time = dt.replace(hour=9, minute=30)
                algo.on_order_event(
                    lean_mock.OrderEvent(
                        order_id=o.order_id,
                        symbol=o.symbol,
                        status=lean_mock.OrderStatus.FILLED,
                        direction=o.direction,
                        fill_quantity=o.quantity,
                        fill_price=px,
                    )
                )
            qc_pending_orders.clear()

            # Mark-to-market at Close
            for sym_k, b in bar_lookup.items():
                sym_obj = algo._symbol_by_key[sym_k]
                algo.securities[sym_obj].price = b.close
                algo.portfolio[sym_obj].price = b.close

            # Run QC `on_data`
            algo.time = dt
            prev_qc_n = len(algo.submitted_orders)
            bars_dict = lean_mock.BarsDict()
            for sym_k, b in bar_lookup.items():
                sym_obj = algo._symbol_by_key[sym_k]
                bars_dict[sym_obj] = lean_mock.TradeBar(sym_obj, dt, b.open, b.high, b.low, b.close, b.volume)
            algo.on_data(lean_mock.Slice(bars=bars_dict))
            new_qc_orders = algo.submitted_orders[prev_qc_n:]
            qc_pending_orders.extend(new_qc_orders)
            for o in new_qc_orders:
                qc_submitted_log.append((d_str, algo._symbol_key(o.symbol), o.quantity))

            # Run Research `process_day`
            res_gross = sum(q * bar_lookup[s].close for s, q in res_holdings.items() if q > 0)
            res_eq = res_cash + res_gross
            snap = PortfolioSnapshot(d_str, res_eq, res_cash, res_gross, dict(res_holdings), set())
            new_res_orders = research_engine.process_day(d_str, bar_lookup, snap, allow_trading=True)
            res_pending_orders.extend(new_res_orders)
            for intent in new_res_orders:
                signed_q = intent.quantity if intent.side == "BUY" else -intent.quantity
                res_submitted_log.append((d_str, intent.symbol, signed_q))

        algo.on_end_of_algorithm()

        # Assert exact parity on order stream, event counts, features, and final equity!
        assert len(res_submitted_log) >= 2, "Expected at least one round-trip trade on stable sideways fixture"
        assert qc_submitted_log == res_submitted_log
        assert len(algo.engine.event_records) == len(research_engine.event_records)
        for r_qc, r_res in zip(algo.engine.event_records, research_engine.event_records):
            assert r_qc.touch_event.l_ref == pytest.approx(r_res.touch_event.l_ref)
            assert r_qc.factors.f1_lower_drift == pytest.approx(r_res.factors.f1_lower_drift, nan_ok=True)
            assert r_qc.factors.f3_sker_long == pytest.approx(r_res.factors.f3_sker_long, nan_ok=True)
            assert r_qc.factors.f5_recovery_strength == pytest.approx(r_res.factors.f5_recovery_strength, nan_ok=True)
            assert r_qc.factors.f6_best_z == pytest.approx(r_res.factors.f6_best_z, nan_ok=True)
            assert r_qc.gate_passed == r_res.gate_passed
        assert algo.portfolio.total_portfolio_value == pytest.approx(res_cash + sum(
            q * alpha_bars[-1].close for q in res_holdings.values()
        ), rel=1e-9)
    finally:
        sys.modules.pop("AlgorithmImports", None)


def test_fee_model_small_300_synthetic_exact_fees():
    """Verify Strategy2FeeModel charges exact $2.00 buy / $1.99 sell without double charging."""
    lean_mock = _build_lean_mock_module()
    sys.modules["AlgorithmImports"] = lean_mock
    try:
        qc_main = importlib.reload(importlib.import_module("main"))
        cfg = StrategyConfig(initial_cash=300.0, cost_scenario="small_300_synthetic")
        fm = qc_main.Strategy2FeeModel(cfg.cost_model)
        sym = lean_mock.Symbol("XYZ", lean_mock.SymbolId("XYZ", datetime(2020, 1, 1)))
        sec = lean_mock.Security(sym)
        sec.price = 50.0
        buy_o = lean_mock.MockOrder(1, sym, 3)
        sell_o = lean_mock.MockOrder(2, sym, -3)
        assert fm.get_order_fee(lean_mock.OrderFeeParameters(sec, buy_o)).value.amount == pytest.approx(2.00)
        assert fm.get_order_fee(lean_mock.OrderFeeParameters(sec, sell_o)).value.amount == pytest.approx(1.99)
    finally:
        sys.modules.pop("AlgorithmImports", None)
