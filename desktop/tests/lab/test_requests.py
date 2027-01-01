import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "lab"))
from requests_lab import submit
from settings import Bar, validate


class _Model:
    reserved = 0


class _Security:
    fill_model = _Model()


class _Algorithm:
    securities = {}

    def market_on_close_order(self, symbol, quantity, tag=""):
        return type("Ticket", (), {"order_id": len(tag)})()

    def stop_market_order(self, symbol, quantity, stop, tag=""):
        return type("Ticket", (), {"order_id": len(tag)})()


class _Session:
    cfg = dict(
        maxDays=0,
        fractional=False,
        execution="close",
        maxWeight=1,
        maxGross=0.5,
        maxNames=10,
        stopLoss=0,
        takeProfit=0,
    )

    def __init__(self):
        self.a = _Algorithm()
        self.positions = {"A": {"qty": 500, "price": 100, "basis": 100}}
        self.lots = {}
        self.receivable = 0
        self.date = "2024-01-02"
        self.tags = {}
        self.orders = []
        self.levels = {}
        self.logs = []
        self.symbols = {"A": "A"}
        self.expired_calls = []

    def nav(self):
        return 100_000

    def log(self, message):
        self.logs.append(message)

    def expire(self, symbols=()):
        self.expired = set(symbols)
        self.expired_calls.append(self.expired)

    def subscribe(self, symbol, bar):
        self.a.securities[symbol] = _Security()
        return symbol


class Requests(unittest.TestCase):
    def test_transferred_lot_can_only_reduce_in_original_key(self):
        from types import SimpleNamespace

        session = _Session()
        session.feed = SimpleNamespace(
            links={"A": ("B", session.date, "82003F309", "event")}
        )
        bars = {s: Bar(100, 100, 100, 100, 1) for s in ("A", "B")}
        submit(
            session,
            [
                {"symbol": "A", "qty": 1, "kind": "market"},
                {"symbol": "B", "qty": 1, "kind": "market"},
                {"symbol": "A", "qty": -500, "kind": "market"},
            ],
            bars,
        )
        self.assertEqual(
            [o["status"] for o in session.orders], ["拒绝", "拒绝", "已提交"]
        )
        self.assertEqual(session.orders[-1]["qty"], -500)

    def test_close_rebalance_releases_gross_exposure(self):
        session = _Session()
        bars = {symbol: Bar(100, 100, 100, 100, 1) for symbol in ("A", "B")}
        submit(
            session,
            [
                {"symbol": "A", "weight": 0, "kind": "market"},
                {"symbol": "B", "weight": 0.5, "kind": "market"},
            ],
            bars,
        )
        self.assertEqual(len([o for o in session.orders if o["status"] == "已提交"]), 2)
        self.assertEqual(session.expired, {"A", "B"})

    def test_protective_guard_is_replaced_once_per_session(self):
        session = _Session()
        session.cfg["stopLoss"] = 0.1
        bars = {"A": Bar(100, 100, 100, 100, 1)}
        submit(session, [], bars)
        self.assertEqual(session.expired_calls[-1], {"A"})
        self.assertEqual(
            len([t for t in session.tags if t.startswith("lab-guard:")]), 1
        )

    def test_fee_cap_is_percentage_and_bounded(self):
        self.assertEqual(validate({"feeCap": 0.5})["feeCap"], 0.5)
        with self.assertRaisesRegex(ValueError, "请检查资金"):
            validate({"feeCap": 100.01})

    def test_rejects_path_like_symbol_before_file_lookup(self):
        session = _Session()
        bars = {"../tmp": Bar(100, 100, 100, 100, 1)}
        with self.assertRaisesRegex(ValueError, "委托缺少有效股票代码"):
            submit(session, [{"symbol": "../tmp", "qty": 1}], bars)


if __name__ == "__main__":
    unittest.main()
