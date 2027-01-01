import sqlite3
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "lab"))
import store


class PaperPortfolio(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        store.init(self.db)
        self.book = store.handle(
            self.db,
            "paper",
            {"action": "create", "name": "演示组合", "capital": 10000, "limits": {"maxNameWeight": 0.8}},
        )

    def tearDown(self):
        self.db.close()

    def test_trade_and_mark_are_persisted(self):
        marked = store.handle(
            self.db,
            "paper",
            {"action": "trade", "id": self.book["id"], "symbol": "AAPL", "side": "buy", "quantity": 10, "price": 100, "fee": 1},
        )
        self.assertEqual(marked["risk"]["positions"], 1)
        self.assertAlmostEqual(marked["cash"], 8999)
        marked = store.handle(
            self.db,
            "paper",
            {"action": "snapshot", "id": self.book["id"], "prices": {"AAPL": 105}},
        )
        self.assertAlmostEqual(marked["equity"], 10049)
        self.assertEqual(marked["trades"], 1)
        self.assertTrue(marked["risk"]["ok"])

    def test_limits_reject_without_mutation(self):
        with self.assertRaisesRegex(ValueError, "风险限额"):
            store.handle(
                self.db,
                "paper",
                {"action": "trade", "id": self.book["id"], "symbol": "NVDA", "side": "buy", "quantity": 90, "price": 100},
            )
        rows = store.handle(self.db, "paper", {"action": "list"})
        self.assertEqual(rows[0]["trades"], [])
        self.assertEqual(rows[0]["cash"], 10000)

    def test_cash_and_inventory_are_checked(self):
        with self.assertRaisesRegex(ValueError, "现金不足"):
            store.handle(
                self.db,
                "paper",
                {"action": "trade", "id": self.book["id"], "symbol": "MSFT", "side": "buy", "quantity": 101, "price": 100},
            )
        with self.assertRaisesRegex(ValueError, "持仓不足"):
            store.handle(
                self.db,
                "paper",
                {"action": "trade", "id": self.book["id"], "symbol": "MSFT", "side": "sell", "quantity": 1, "price": 100},
            )


if __name__ == "__main__":
    unittest.main()
