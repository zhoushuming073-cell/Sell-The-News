"""Offline model checks. Provider fixtures exercise parsing only."""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research" / "integrated"))

import valuation as v
from common import Store, digest, encode, stamp

TIME = stamp("2025-03-05T16:00")
BEFORE = stamp("2025-03-04T16:00")
BASE = {
    "method": "FCFF",
    "flow": 100,
    "shares": 10,
    "netDebt": 200,
    "years": 5,
    "discount": 10,
    "terminal": 0,
    "bear": -5,
    "growth": 0,
    "bull": 8,
}
TARGET = {
    "source": "Fixture report",
    "published": "2025-03-02T10:00",
    "mean": 120,
    "count": 6,
}


class ValuationModel(unittest.TestCase):
    def test_constant_perpetuity(self):
        for years in (1, 5, 20):
            result = v.calculate(dict(BASE, years=years, eps=5, pe=17), 80)
            bear, base, bull = result["cases"]
            self.assertAlmostEqual(base["total"], 1000)
            self.assertAlmostEqual(base["equity"], 800)
            self.assertAlmostEqual(base["value"], 80)
            self.assertAlmostEqual(base["terminalPV"], 1000 / 1.1**years)
            self.assertEqual(len(base["pv"]), years)
            self.assertLess(bear["value"], base["value"])
            self.assertLess(base["value"], bull["value"])
            self.assertLess(base["higher"], base["value"])
            self.assertGreater(base["lower"], base["value"])
            self.assertAlmostEqual(result["implied"], 0)
            self.assertEqual(result["multiple"], 85)

    def test_bridges(self):
        data = dict(
            BASE,
            bridge=True,
            operating=120,
            capex=30,
            interest=20,
            tax=25,
            netBorrowing=-5,
        )
        firm = v.assumptions(data)
        equity = v.assumptions(dict(data, method="FCFE"))
        self.assertEqual(firm["flow"], 105)
        self.assertEqual(equity["flow"], 85)
        self.assertNotIn("netDebt", equity)
        self.assertAlmostEqual(v.model(equity)["cases"][1]["value"], 85)
        self.assertAlmostEqual(v.model(firm)["cases"][1]["value"], 85)

    def test_reverse_roundtrip_and_bounds(self):
        data = v.assumptions(dict(BASE, netDebt=-500, terminal=3, discount=4))
        for g in (-35, 7.5, 61):
            self.assertAlmostEqual(v.reverse(data, v.dcf(data, g, 4)["value"]), g)
        self.assertIsNone(v.reverse(data, 45))
        self.assertIsNone(v.model(data)["implied"])
        self.assertIsNone(v.model(data)["cases"][1]["lower"])

    def test_invalid_inputs(self):
        for changes in (
            {"flow": 0},
            {"shares": -1},
            {"pe": 14},
            {"price": float("nan")},
            {"years": 1.5},
            {"discount": 3, "terminal": 3},
            {"bear": 5},
            {"netDebt": None},
            {"method": "unknown"},
            {"bull": 201},
            {"bridge": True, "capex": 1, "operating": 10},
            {"terminal": True},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                v.calculate(dict(BASE, **changes))


class ValuationStore(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = Store(folder.name)
        self.addCleanup(self.store.db.close)
        clock = patch.object(v, "now", return_value=TIME)
        self.clock = clock.start()
        self.addCleanup(clock.stop)

    def api(self, action="read", at=TIME, **params):
        return v.run(
            self.store,
            dict(
                op="valuation",
                symbol="AA",
                action=action,
                at=at if at != TIME else "",
                **params,
            ),
            at,
        )

    def test_read_only_and_quote_precedence(self):
        quote = {"price": 80, "available": TIME, "source": "fixture"}
        self.assertIsNone(self.api()["model"])
        preview = self.api("calculate", inputs=dict(BASE, price=95), quote=quote)
        self.assertAlmostEqual(preview["model"]["implied"], 0)
        self.assertIsNone(preview["factor"]["score"])
        historical = self.api("calculate", at=BEFORE, inputs=BASE, quote=quote)
        self.assertIsNone(historical["quote"])
        self.assertIsNone(historical["model"]["implied"])
        self.assertEqual(
            self.store.db.execute("SELECT COUNT(*) FROM records").fetchone()[0], 0
        )
        for action in ("save", "manual", "sync"):
            with (
                patch.object(v, "fetch") as fetch,
                self.assertRaisesRegex(ValueError, "历史"),
            ):
                self.api(action, at=BEFORE)
            fetch.assert_not_called()

    def test_factor_time_isolation_and_source_order(self):
        self.api("save", inputs=BASE)
        self.api("manual", consensus=TARGET)
        self.api(
            "manual", consensus=dict(TARGET, mean=50, published="2025-03-01T10:00")
        )
        self.assertEqual(self.api()["target"]["data"]["mean"], 120)
        self.assertIsNone(self.api(at=BEFORE)["target"])
        self.assertIsNone(self.api(at=BEFORE)["inputs"])
        self.assertIsNone(v.factor(self.store, "AA", BEFORE, 100)["score"])
        self.assertIsNone(v.factor(self.store, "BB", TIME, 100)["score"])
        self.assertIsNone(v.factor(self.store, "AA", TIME, None)["score"])
        factor = v.factor(self.store, "AA", TIME, 100)
        self.assertEqual(factor["available"], TIME)
        self.assertAlmostEqual(factor["score"], -0.08)
        self.assertAlmostEqual(factor["confidence"], 1)
        self.assertAlmostEqual(
            v.factor(self.store, "AA", stamp("2025-06-20"), 100)["confidence"], 0.6
        )
        self.assertIsNone(v.factor(self.store, "AA", stamp("2026-03-07"), 100)["score"])
        later = self.clock.return_value = stamp("2025-03-06")
        self.api("save", inputs=dict(BASE, flow=200))
        self.assertAlmostEqual(v.factor(self.store, "AA", TIME, 100)["score"], -0.08)
        self.assertAlmostEqual(v.factor(self.store, "AA", later, 100)["score"], 0.76)

    def test_quote_delays_factor_availability(self):
        self.api("save", inputs=BASE)
        next_day = stamp("2025-03-06T16:00")
        quote = {"price": 80, "available": next_day, "source": "fixture"}
        result = self.api(at=next_day, quote=quote)
        self.assertAlmostEqual(result["factor"]["score"], 0)
        self.assertEqual(result["factor"]["available"], next_day)
        self.assertEqual(result["savedAt"], TIME)

    def test_manual_validation(self):
        for changes in (
            {"source": ""},
            {"published": "2026-01-01"},
            {"count": 1.5},
            {"low": 121},
            {"mean": 0},
            {"source": "https://example.test/?token=secret"},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.api("manual", consensus=dict(TARGET, **changes))
        self.assertIsNone(self.api()["target"])

    def test_provider_and_no_persisted_key(self):
        key = "fixture-secret-token"
        data = {
            "lastUpdated": "2025-03-01 10:00:00",
            "symbol": "AA",
            "targetMean": 24,
            "targetLow": 20,
            "targetHigh": 28,
            "targetMedian": 23,
            "numberAnalysts": 12,
            "extra": key,
        }
        with patch.object(v.http, "build_opener") as factory:
            send = factory.return_value.open
            body = send.return_value.__enter__.return_value.read
            body.return_value = encode(data).encode()
            result = self.api("sync", key=key)
            request = send.call_args.args[0]
            self.assertEqual(request.full_url, v.TARGET_URL + "AA")
            self.assertEqual(request.get_header("X-finnhub-token"), key)
            self.assertFalse(result["target"]["data"]["manual"])
            self.assertEqual(result["target"]["data"]["count"], 12)
            self.assertNotIn(key, encode(result))
            self.assertNotIn(key, "".join(self.store.db.iterdump()))
            body.return_value = encode(dict(data, symbol="BB")).encode()
            with self.assertRaises(ValueError):
                self.api("sync", key=key)
            send.side_effect = HTTPError("https://example.test", 403, key, None, None)
            with self.assertRaisesRegex(ValueError, "订阅权限") as err:
                self.api("sync", key=key)
            self.assertNotIn(key, str(err.exception))

    def test_annual_same_filing_duration_and_unit(self):
        end = "2024-12-31"
        x = {"accn": "A", "end": end, "start": "2024-01-01", "val": 3_000_000}
        facts = {
            "PaymentsToAcquirePropertyPlantAndEquipment": {
                "units": {
                    "USD": [
                        x,
                        dict(x, accn="B", val=5),
                        dict(x, start="2024-10-01", val=8),
                    ]
                }
            },
            "WeightedAverageNumberOfDilutedSharesOutstanding": {
                "units": {"shares": [dict(x, val=4_000_000)], "USD": [x]}
            },
            "InterestExpenseNonOperating": {"units": {"USD": [x, dict(x, val=1)]}},
        }
        raw = encode({"facts": {"us-gaap": facts}})
        with self.store.db:
            self.store.db.execute("INSERT INTO raw VALUES (?,?)", (digest(raw), raw))
            self.store.put(
                "sec",
                "AA",
                "A",
                end,
                BEFORE,
                TIME,
                "fixture",
                "filing",
                {
                    "form": "10-K",
                    "metrics": {"operating": 20_000_000},
                    "factsHash": digest(raw),
                },
            )
        self.assertIsNone(self.api(at=BEFORE)["annual"])
        self.assertEqual(
            self.api()["annual"]["values"], {"operating": 20, "capex": 3, "shares": 4}
        )


if __name__ == "__main__":
    unittest.main()
