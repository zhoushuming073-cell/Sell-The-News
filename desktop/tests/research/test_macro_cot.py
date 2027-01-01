"""Offline contracts of the CFTC adapter. No credentials or live network required."""

import datetime as dt
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research"))
import macro_assets as assets
import macro_cot as cot

END = "2027-01-01"
REPORT = "2026-12-28"
CONTRACT = {
    "088691": ("CMX ", "GOLD"),
    "043602": ("CBT ", "UST 10Y NOTE"),
    "098662": ("ICUS", "USD INDEX"),
}


def record(code="088691", day=REPORT, long=25, short=40, oi=100, **overrides):
    market, name = CONTRACT[code]
    return {
        "report_date_as_yyyy_mm_dd": day + "T00:00:00.000",
        "futonly_or_combined": "FutOnly",
        "cftc_contract_market_code": code,
        "cftc_market_code": market,
        "contract_market_name": name,
        "open_interest_all": str(oi),
        "noncomm_positions_long_all": str(long),
        "noncomm_positions_short_all": str(short),
        **overrides,
    }


def stub(rows, status=200, mime="application/json;charset=utf-8", length=None):
    session = MagicMock()
    response = session.get.return_value.__enter__.return_value
    response.status_code = status
    response.headers = {"Content-Type": mime}
    if length is not None:
        response.headers["Content-Length"] = length
    data = rows if isinstance(rows, bytes) else json.dumps(rows).encode()
    response.iter_content.return_value = [data[:24], data[24:]]
    return session


class COTTest(unittest.TestCase):
    def test_verified_contracts_and_numeric_scale(self):
        # Current positions transcribed from dataset 6dca-aqww for 2026-12-28.
        rows = [
            record("088691", REPORT, 211767, 45708, 370175),
            record("043602", REPORT, 857581, 1662064, 6284659),
            record("098662", REPORT, 31381, 13454, 49537),
        ]
        session = stub(rows)
        report = cot.fetch(session, END)
        self.assertEqual(report["date"], REPORT)
        self.assertEqual(set(report["items"]), {"XAU", "DGS10", "DXY"})
        for symbol, net, oi in (
            ("XAU", 166059, 370175),
            ("DGS10", -804483, 6284659),
            ("DXY", 17927, 49537),
        ):
            item = report["items"][symbol]
            self.assertEqual(item["date"], REPORT)
            self.assertEqual(item["net"], net)
            self.assertEqual(item["openInterest"], oi)
            self.assertAlmostEqual(item["share"], 100 * net / oi)
            self.assertIsNone(item["weekly"])
            self.assertEqual(item["group"], "非商业交易者")
            self.assertIn("6dca-aqww", item["url"])
        session.get.assert_called_once()
        args, kwargs = session.get.call_args
        self.assertEqual(args, ("https://publicreporting.cftc.gov/resource/6dca-aqww.json",))
        self.assertFalse(kwargs["allow_redirects"])
        self.assertTrue(kwargs["stream"])
        self.assertLessEqual(sum(kwargs["timeout"]), 20)
        for value in [*CONTRACT, END]:
            self.assertIn(value, kwargs["params"]["$where"])

    def test_weekly_uses_same_weekday_even_with_intermediate_release(self):
        rows = [
            record(day="2026-12-23", long=70, change_in_noncomm_long_all="-20"),
            record(day="2026-12-21", long=90),
            record(day="2026-12-16", long=40),
        ]
        item = cot.fetch(stub(rows[::-1]), END)["items"]["XAU"]
        self.assertEqual(item["weekly"], 30)
        self.assertIsNone(cot.fetch(stub(rows[:2]), END)["items"]["XAU"]["weekly"])

    def test_delayed_release_still_has_comparator_and_expires(self):
        session = stub([record(day="2026-12-08", long=50), record(day="2026-12-01", long=9)])
        report = cot.fetch(session, "2026-12-29")
        self.assertEqual(report["items"]["XAU"]["weekly"], 41)
        self.assertIn("2026-12-01", session.get.call_args.kwargs["params"]["$where"])
        with self.assertRaises(ValueError):
            cot.fetch(session, "2026-12-30")

    def test_change_zero_retained_and_prior_not_substituted(self):
        prior = record(day="2026-12-21")
        for old, weekly in (
            ([prior], 0),
            ([prior, prior], None),
            ([dict(prior, open_interest_all="0")], None),
        ):
            self.assertEqual(
                cot.fetch(stub([record(), *old]), END)["items"]["XAU"]["weekly"], weekly
            )

    def test_no_mixed_observation_dates_or_future_observations(self):
        rows = [
            record(day="2027-01-04"),
            record("043602", day="2026-12-21"),
            record(),
            record(day="2026-12-31", cftc_contract_market_code="088695"),
        ]
        report = cot.fetch(stub(rows), END)
        self.assertEqual(report["date"], REPORT)
        self.assertEqual(set(report["items"]), {"XAU"})

    def test_invalid_contracts_do_not_mask_neighbors_or_resurrect_previous(self):
        for bad in (
            record(cftc_market_code="ICUS"),
            record(futonly_or_combined="Combined"),
            record(contract_market_name="MICRO GOLD"),
            record(long=101),
            record(oi=0),
            record(short=-5),
            record(long=12.3),
            record(long="nan"),
            record(oi=True),
            record(short=""),
            record(long="12345678901234"),
        ):
            with self.subTest(bad=bad):
                old = record(day="2026-12-21")
                report = cot.fetch(stub([record("043602"), bad, old]), END)
                self.assertEqual(set(report["items"]), {"DGS10"})
                with self.assertRaises(ValueError):
                    cot.fetch(stub([bad, old]), END)
        with self.assertRaises(ValueError):
            cot.fetch(stub([record(), record(long=4)]), END)

    def test_bad_dates_and_payloads(self):
        for body in (
            b"not-json",
            None,
            {},
            [],
            [None, "foo"],
            [record()] * cot.MAX_ROWS,
            [record(day="2026-12-01")],
            [record(day="2026-12-26")],
            [record(day="2026-12-32")],
            [record(report_date_as_yyyy_mm_dd="2026-12-29T11:00:00")],
        ):
            with self.subTest(body=str(body)[:24]), self.assertRaises(ValueError):
                cot.fetch(stub(body), END)
        for end in ("0001-01-01", "20270231", "2027-02-31", END + "' OR true", None):
            session = stub([])
            with self.assertRaises(ValueError):
                cot.fetch(session, end)
            session.get.assert_not_called()

    def test_provider_revisions_only_visible_after_actual_capture(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            engine = SimpleNamespace(
                ROOT=root, db=lambda: sqlite3.connect(root / "research.sqlite")
            )
            with engine.db() as db:
                db.execute("CREATE TABLE cache (id TEXT PRIMARY KEY, ts INTEGER, body TEXT)")
            db.close()
            first = int(dt.datetime.fromisoformat("2026-12-30T21:00:00Z").timestamp())
            with patch.object(assets.time, "time", return_value=first):
                report = assets.fetch(stub([record(), record("098662")]), "cot", engine)
                assets.publish(engine, "cot", report)
                self.assertEqual(assets.snapshot(engine, "2026-12-29", False), {})
            with patch.object(assets.time, "time", return_value=first + 86400):
                revised = assets.fetch(stub([record(long=50), record("098662")]), "cot", engine)
                assets.publish(engine, "cot", revised)
                old = assets.snapshot(engine, "2026-12-30", False)["cot"]
                new = assets.snapshot(engine, "2026-12-31", False)["cot"]
                self.assertEqual(old["XAU"]["net"], -15)
                self.assertEqual(new["XAU"]["net"], 10)
                self.assertEqual(new["XAU"]["at"], first + 86400)
                self.assertEqual(new["DXY"]["at"], first)

    def test_http_limits_apply_to_headers_and_decompressed_stream(self):
        for session in (
            stub([], status=302),
            stub([], status=429),
            stub([], status=503),
            stub([record()], mime="text/html"),
            stub([record()], length=cot.MAX_BYTES + 1),
            stub(json.dumps([record()]).encode() + b" " * cot.MAX_BYTES, length=100),
        ):
            with self.assertRaises(ValueError):
                cot.fetch(session, END)
            session.get.return_value.__exit__.assert_called_once()
        with (
            patch.object(cot.time, "monotonic", side_effect=[10, 11, 31]),
            self.assertRaises(ValueError),
        ):
            cot.fetch(stub([record()]), END)


if __name__ == "__main__":
    unittest.main()
