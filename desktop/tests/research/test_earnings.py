"""Offline checks for period isolation, unit consistency, events and trade dates."""

import sys
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research"))
import earnings as er


class BalanceTests(unittest.TestCase):
    def setUp(self):
        self.docs = []
        self.facts = []
        for quarter, end in enumerate(
            ["2024-03-31", "2024-06-30", "2024-09-30", "2024-12-31"], 1
        ):
            form = "10-K" if quarter == 4 else "10-Q"
            self.docs.append(
                dict(
                    id=str(quarter),
                    date=end,
                    period=end,
                    form=form,
                    url="https://www.sec.gov/",
                )
            )
            self.fact(quarter, "Revenues", 100 * quarter)
            self.fact(quarter, "Assets", 42 * quarter, None)

    def fact(self, q, tag, n, start="2024-01-01", **options):
        doc = self.docs[q - 1]
        data = dict(
            concept="us-gaap:" + tag,
            form_type=doc["form"],
            numeric_value=n,
            unit="USD",
            period_end=date.fromisoformat(doc["period"]),
            period_start=date.fromisoformat(start) if start else None,
            accession=doc["id"],
            filing_date=date.fromisoformat(doc["date"]),
            fiscal_year=2024,
            fiscal_period=f"Q{q}" if q != 4 else "FY",
        )
        self.facts.append(SimpleNamespace(**(data | options)))

    def test_q4_and_ytd(self):
        self.fact(3, "NetCashProvidedByUsedInOperatingActivities", 40)
        self.fact(4, "NetCashProvidedByUsedInOperatingActivities", 70)
        self.fact(3, "PaymentsToAcquireProductiveAssets", 6)
        self.fact(4, "PaymentsToAcquireProductiveAssets", 10)
        self.fact(3, "EarningsPerShareDiluted", 3, unit="USD per share")
        self.fact(4, "EarningsPerShareDiluted", 4.5, unit="USD/shares")
        annual, quarters = er._tables(self.facts, self.docs)
        self.assertEqual(annual[0]["values"]["营业收入"], 400)
        self.assertEqual(annual[0]["values"]["稀释每股收益"], 4.5)
        self.assertEqual(quarters[0]["fiscal"], "FY2024 Q4")
        q = quarters[0]["values"]
        self.assertEqual(q["营业收入"], 100)
        self.assertEqual(q["资产"], 168)
        self.assertEqual(q["经营现金流"], 30)
        self.assertEqual(q["自由现金流"], 26)
        self.assertIsNone(q["稀释每股收益"])
        self.assertIn("经营现金流", quarters[0]["derived"])
        self.assertNotIn("资产", quarters[0]["derived"])

    def test_single_quarter_exhibit_requires_annual_crosscheck(self):
        annual = dict(date="2024-12-31", values={"稀释每股收益": 4.10})
        rows = [
            "Three Months Ended Twelve Months Ended",
            "December 31, 2024 December 30, 2023 December 31, 2024 December 30, 2023",
            "Revenue",
            "Income",
            "Basic $ 1.00 $ 2.50 $ 4.20 $ 3.20",
            "Diluted $ 0.95 $ 2.35 $ 4.10 $ 3.05",
        ]
        table = (
            "<table>"
            + "".join("<tr><td>" + x + "</td></tr>" for x in rows)
            + "</table>"
        )
        self.assertEqual(er._exhibit_eps(table, annual), 0.95)
        self.assertIsNone(er._exhibit_eps(table.replace("4.10", "4.11"), annual))
        self.assertIsNone(
            er._exhibit_eps(table.replace("December", "September"), annual)
        )

    def test_priority_and_revised_period(self):
        self.fact(2, "Revenues", 78, "2024-04-01")
        self.fact(
            2,
            "Revenues",
            85,
            "2024-04-01",
            accession="3",
            filing_date=date(2024, 10, 1),
            fiscal_period="Q3",
        )
        self.fact(2, "Revenues", 999, "2024-04-01", unit="EUR")
        self.fact(2, "Revenues", 9, "2024-04-01", dimensions={"segment": "West"})
        self.fact(2, "CostOfRevenue", 34, "2024-04-01")
        self.fact(2, "NetIncomeLoss", 0, "2024-04-01")
        q = er._tables(self.facts, self.docs)[1][2]
        self.assertEqual(q["fiscal"], "FY2024 Q2")
        self.assertEqual(q["values"]["营业收入"], 85)
        self.assertEqual(q["values"]["净利率 %"], 0)
        self.assertEqual(q["values"]["毛利率 %"], 60)

    def test_incompatible_periods(self):
        self.fact(1, "PaymentsToAcquireProductiveAssets", 11)
        self.fact(2, "PaymentsToAcquirePropertyPlantAndEquipment", 15)
        self.fact(1, "NetIncomeLoss", 1, "2024-01-02")
        self.fact(2, "NetIncomeLoss", 5)
        q = er._tables(self.facts, self.docs)[1][2]["values"]
        self.assertIsNone(q["净利润"])
        self.assertIsNone(q["购建固定资产支出"])


class EventTests(unittest.TestCase):
    q = dict(fiscal="FY2024 Q1", date="2024-03-31", filed="2024-05-05")
    release = dict(period="2024-04-30", hour="amc", url="https://www.sec.gov/")

    def test_exact_period_and_calendar_priority(self):
        eps = {
            "FY2024 Q1": dict(actual=0, estimate=-0.1),
            "FY2024 Q2": dict(actual=2, estimate=1),
        }
        cal = {
            "FY2024 Q1": dict(
                date="2024-04-29", hour="bmo", revenueActual=125, revenueEstimate=130
            )
        }
        event = er._events([self.q], [self.release], eps, cal)[0]
        self.assertEqual(event["date"], "2024-04-29")
        self.assertEqual(event["epsActual"], 0)
        self.assertEqual(event["epsEstimate"], -0.1)
        self.assertEqual(event["revenueActual"], 125)
        self.assertEqual(event["source"], "Finnhub")

    def test_sec_proxy_guard(self):
        event = er._events([self.q], [self.release], {}, {})[0]
        self.assertIn("代理", event["source"])
        self.assertNotEqual(event["date"], self.q["filed"])
        for docs in [
            [],
            [self.release, self.release],
            [dict(self.release, period="2023-01-01")],
        ]:
            self.assertIsNone(er._events([self.q], docs, {}, {})[0]["date"])
        f = SimpleNamespace(
            form="8-K",
            items="2.02,9.01",
            report_date="2024-04-30",
            filing_date="2024-05-01",
            homepage_url="",
            accession_no="1",
            reported_acceptance_datetime=datetime(
                2024, 5, 1, 18, 0, tzinfo=timezone.utc
            ),
        )
        self.assertIsNone(er._doc(f)["hour"])

    def test_volume_release_not_used_when_results_are_near_filing(self):
        reports = [
            dict(self.release, period="2024-04-02"),
            dict(self.release, period="2024-05-03"),
        ]
        ev = er._events([self.q], reports, {}, {})[0]
        self.assertEqual(ev["date"], "2024-05-03")

    def test_reaction_session_and_price_gap(self):
        sessions = [f"2024-05-{d:02d}" for d in [2, 3, 6, 7, 8, 9, 10, 13]]
        prices = dict(zip(sessions, [80, 100, 110, 115, 112, 108, 120, 111]))
        a = dict(date=sessions[1], hour="amc")
        b = dict(date=sessions[1], hour="bmo")
        c = dict(date=sessions[1], hour=None)
        er._reaction([a, b, c], sessions, prices)
        self.assertEqual(a["day1"], 10)
        self.assertEqual(a["day5"], 20)
        self.assertEqual(a["end1"], "2024-05-06")
        self.assertEqual(b["day1"], 25)
        self.assertNotIn("baseDate", c)
        prices.pop(sessions[2])
        missing = dict(date=sessions[1], hour="amc")
        er._reaction([missing], sessions, prices)
        self.assertNotIn("day1", missing)

    def test_legacy_offline_snapshot(self):
        with (
            patch("engine.fetch", side_effect=TimeoutError()),
            patch(
                "engine.cached",
                return_value=(
                    10,
                    dict(
                        rows=[dict(date="2024-12-31", values={"营业收入": 10})],
                        docs=[],
                        symbol="XYZ",
                        name="XYZ",
                    ),
                ),
            ),
        ):
            import engine

            d = er.workspace(dict(symbol="XYZ"), engine)
        self.assertTrue(d["stale"])
        self.assertEqual(d["rows"][0]["form"], "10-K")
        self.assertFalse(d["quarters"])
        self.assertFalse(d["events"])
