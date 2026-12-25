"""Cash-constrained daily MOO portfolio backtester wrapping quantconnect/StrategyEngine directly."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple
import math
import os
import sys

import numpy as np

QC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "quantconnect"))
if QC_DIR not in sys.path:
    sys.path.insert(0, QC_DIR)

from box_models import Bar  # noqa: E402
from config import SECTOR_ETFS, StrategyConfig  # noqa: E402
from strategy_core import OrderIntent, PortfolioSnapshot, StrategyEngine  # noqa: E402


@dataclass
class ClosedTrade:
    symbol: str
    touch_event_id: str
    box_id: str
    entry_signal_date: str
    entry_fill_date: str
    entry_raw_open: float
    entry_fill_price: float
    exit_signal_date: str
    exit_fill_date: str
    exit_raw_open: float
    exit_fill_price: float
    shares: int
    buy_fee: float
    sell_fee: float
    slippage_dollars: float
    gross_pnl: float
    net_pnl: float
    gross_ret: float
    net_ret: float
    mae_ret: float
    holding_days: int
    exit_reason: str
    entry_reason: str
    changed_by_prob: bool
    binding_constraint: str
    fixed_ref_shares: int


@dataclass
class DailyPortfolioPoint:
    date: str
    equity: float
    cash: float
    gross_exposure: float
    exposure_pct: float
    open_positions: int
    spy_close: float


@dataclass
class BacktestResult:
    cfg: StrategyConfig
    engine: StrategyEngine
    daily_curve: List[DailyPortfolioPoint]
    trades: List[ClosedTrade]
    total_fees: float
    total_slippage: float
    total_traded_notional: float
    open_unrealized_pnl: float
    open_positions_end: int
    rejected_insufficient_cash_open: int
    unfilled_halted_orders: int


def run_portfolio_backtest(
    dates: List[str],
    bars_by_date: Dict[str, Dict[str, Bar]],
    cfg: StrategyConfig,
    trade_start_date: str,
    trade_end_date: str,
) -> BacktestResult:
    """Run strictly causal daily MOO cash-account portfolio backtest reusing StrategyEngine."""
    engine = StrategyEngine(cfg)
    cash = float(cfg.initial_cash)
    holdings: Dict[str, int] = {}
    entry_meta: Dict[str, Dict[str, object]] = {}
    pending_orders: List[OrderIntent] = []

    daily_curve: List[DailyPortfolioPoint] = []
    trades: List[ClosedTrade] = []
    total_fees = 0.0
    total_slippage = 0.0
    total_traded_notional = 0.0
    rejected_cash_open = 0
    unfilled_halted = 0
    slip = cfg.cost_model.slippage_rate
    last_known_price: Dict[str, float] = {}

    for d_str in dates:
        if d_str > trade_end_date:
            break
        day_bars = bars_by_date.get(d_str, {})
        if not day_bars or "SPY" not in day_bars:
            continue

        # 1. Execute queued MOO orders from prior day's close at TODAY's Open (zero backfill!)
        if pending_orders:
            # Process SELLs before BUYs (matching brokerage opening auction cash release)
            sells = [o for o in pending_orders if o.side == "SELL"]
            buys = [o for o in pending_orders if o.side == "BUY"]
            for intent in sells + buys:
                b = day_bars.get(intent.symbol)
                if b is None or b.open <= 0.0 or b.volume <= 0.0:
                    unfilled_halted += 1
                    pos = engine.positions.get(intent.symbol)
                    if pos is not None and intent.side == "SELL":
                        pos.exit_pending = False
                    continue

                if intent.side == "SELL":
                    held_q = holdings.get(intent.symbol, 0)
                    qty = min(held_q, abs(int(intent.quantity)))
                    if qty <= 0:
                        continue
                    fill_px = b.open * (1.0 - slip)
                    fee = cfg.cost_model.calc_sell_fee(qty, fill_px)
                    slip_dlr = qty * b.open * slip
                    proceeds = qty * fill_px - fee
                    cash += proceeds
                    total_fees += fee
                    total_slippage += slip_dlr
                    total_traded_notional += qty * fill_px
                    holdings[intent.symbol] = held_q - qty
                    if holdings[intent.symbol] <= 0:
                        holdings.pop(intent.symbol, None)

                    pos_state = engine.positions.get(intent.symbol)
                    meta = entry_meta.pop(intent.symbol, None)
                    engine.register_fill(intent.symbol, "SELL", qty, fill_px, d_str, intent)
                    if meta is not None:
                        e_raw = float(meta["entry_raw_open"])
                        e_fill = float(meta["entry_fill_price"])
                        b_fee = float(meta["buy_fee"])
                        b_slip = float(meta["buy_slip"])
                        gross_pnl = qty * (b.open - e_raw)
                        net_pnl = qty * (fill_px - e_fill) - b_fee - fee
                        cost_basis = qty * e_fill + b_fee
                        mae_low = pos_state.max_adverse_low if pos_state is not None else e_raw
                        mae_ret = (min(mae_low, b.open) - e_raw) / max(e_raw, 1e-12)
                        h_days = pos_state.trading_days_held if pos_state is not None else 1
                        trades.append(
                            ClosedTrade(
                                symbol=intent.symbol,
                                touch_event_id=str(meta["touch_event_id"]),
                                box_id=str(meta["box_id"]),
                                entry_signal_date=str(meta["entry_signal_date"]),
                                entry_fill_date=str(meta["entry_fill_date"]),
                                entry_raw_open=e_raw,
                                entry_fill_price=e_fill,
                                exit_signal_date=intent.decision_time[:10],
                                exit_fill_date=d_str,
                                exit_raw_open=b.open,
                                exit_fill_price=fill_px,
                                shares=qty,
                                buy_fee=b_fee,
                                sell_fee=fee,
                                slippage_dollars=b_slip + slip_dlr,
                                gross_pnl=gross_pnl,
                                net_pnl=net_pnl,
                                gross_ret=(b.open - e_raw) / max(e_raw, 1e-12),
                                net_ret=net_pnl / max(cost_basis, 1e-12),
                                mae_ret=float(mae_ret),
                                holding_days=h_days,
                                exit_reason=intent.reason,
                                entry_reason=str(meta["entry_reason"]),
                                changed_by_prob=bool(meta["changed_by_prob"]),
                                binding_constraint=str(meta["binding_constraint"]),
                                fixed_ref_shares=int(meta["fixed_ref_shares"]),
                            )
                        )
                else:
                    # BUY order at today's Open
                    if holdings.get(intent.symbol, 0) > 0:
                        continue
                    qty = int(intent.quantity)
                    fill_px = b.open * (1.0 + slip)
                    fee = cfg.cost_model.calc_buy_fee(qty, fill_px)
                    total_cost = qty * fill_px + fee
                    if total_cost > cash + 1e-9:
                        # Shrink integer quantity if overnight gap-up slightly exceeded cash buffer, else reject
                        max_q = int(math.floor(max(0.0, cash - cfg.cost_model.calc_buy_fee(1, fill_px)) / fill_px))
                        while max_q > 0 and (max_q * fill_px + cfg.cost_model.calc_buy_fee(max_q, fill_px) > cash + 1e-9):
                            max_q -= 1
                        if max_q <= 0:
                            rejected_cash_open += 1
                            continue
                        qty = max_q
                        fee = cfg.cost_model.calc_buy_fee(qty, fill_px)
                        total_cost = qty * fill_px + fee

                    slip_dlr = qty * b.open * slip
                    cash -= total_cost
                    total_fees += fee
                    total_slippage += slip_dlr
                    total_traded_notional += qty * fill_px
                    holdings[intent.symbol] = qty
                    trace = intent.sizing_trace
                    entry_meta[intent.symbol] = {
                        "touch_event_id": intent.touch_event_id,
                        "box_id": intent.box_id,
                        "entry_signal_date": intent.decision_time[:10],
                        "entry_fill_date": d_str,
                        "entry_raw_open": b.open,
                        "entry_fill_price": fill_px,
                        "buy_fee": fee,
                        "buy_slip": slip_dlr,
                        "entry_reason": intent.reason,
                        "changed_by_prob": trace.changed_by_probability if trace is not None else False,
                        "binding_constraint": trace.binding_constraint if trace is not None else "UNKNOWN",
                        "fixed_ref_shares": trace.fixed_ref_shares if trace is not None else qty,
                    }
                    engine.register_fill(intent.symbol, "BUY", qty, fill_px, d_str, intent)

            pending_orders.clear()

        # 2. Mark-to-market at Close
        for sym, b in day_bars.items():
            last_known_price[sym] = b.close
        gross_exp = sum(q * last_known_price.get(sym, 0.0) for sym, q in holdings.items() if q > 0)
        equity = cash + gross_exp

        # 3. Filter active tradable bars on day `d_str` (price >= min_price & dollar_volume >= min_dollar_volume)
        # Keep benchmarks + already-held positions always passed in!
        filtered_bars: Dict[str, Bar] = {}
        for sym, b in day_bars.items():
            if sym == "SPY" or sym in SECTOR_ETFS or sym in holdings or sym in engine.trackers:
                filtered_bars[sym] = b
            elif b.close >= cfg.min_price and (b.close * b.volume) >= cfg.min_dollar_volume:
                filtered_bars[sym] = b

        allow_trading = d_str >= trade_start_date
        snap = PortfolioSnapshot(
            date=d_str,
            equity=equity,
            cash=cash,
            gross_exposure_dollars=gross_exp,
            open_positions=dict(holdings),
            pending_order_symbols=set(),
        )
        new_orders = engine.process_day(
            date=d_str,
            bars_by_symbol=filtered_bars,
            portfolio=snap,
            allow_trading=allow_trading,
        )
        if allow_trading:
            pending_orders.extend(new_orders)
            daily_curve.append(
                DailyPortfolioPoint(
                    date=d_str,
                    equity=equity,
                    cash=cash,
                    gross_exposure=gross_exp,
                    exposure_pct=gross_exp / max(equity, 1e-9),
                    open_positions=len(holdings),
                    spy_close=day_bars["SPY"].close,
                )
            )

    # Unrealized PnL on any remaining open positions at period end
    open_unreal = 0.0
    for sym, q in holdings.items():
        if q <= 0:
            continue
        meta = entry_meta.get(sym)
        if meta is not None:
            cur_px = last_known_price.get(sym, float(meta["entry_fill_price"]))
            open_unreal += q * (cur_px - float(meta["entry_fill_price"])) - float(meta["buy_fee"])

    return BacktestResult(
        cfg=cfg,
        engine=engine,
        daily_curve=daily_curve,
        trades=trades,
        total_fees=total_fees,
        total_slippage=total_slippage,
        total_traded_notional=total_traded_notional,
        open_unrealized_pnl=open_unreal,
        open_positions_end=len(holdings),
        rejected_insufficient_cash_open=rejected_cash_open,
        unfilled_halted_orders=unfilled_halted,
    )
