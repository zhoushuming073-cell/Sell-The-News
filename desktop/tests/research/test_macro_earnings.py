"""Local-only coverage of the earnings/valuation adapter and as-of boundaries."""

import datetime as dt
import io
import json
import sqlite3
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research"))
import macro_archive
import macro_earnings as me
import macro_earnings_public as public

T = int(dt.datetime(2026, 11, 6, 12, tzinfo=me.ET).timestamp())
HEADER = "date,source,ntm_eps,forward_pe,up,down,flat\n"
FIRST = "2026-11-04,Vendor A,235.2,25,300,100,100"
SECOND = "2026-11-04,Vendor B,240.12,24,100,300,100"


class Desktop:
    class Problem(Exception):
        pass

    def __init__(self, root):
        self.ROOT = Path(root)
        self.watch = ["AAA", "BBB", "CCC"]
        self.updates = []

    def watchlist(self):
        return self.watch

    def store(self, key, body):
        self.updates.append((key, body))


def row(date="2026-09-30", eps=1.5, income=19, sales=150, operating=30):
    year = int(date[:4])
    return {
        "date": date,
        "filed": f"{year}-10-30",
        "fiscal": f"FY{year} Q3",
        "id": date,
        "form": "10-Q",
        "values": {"稀释每股收益": eps, "营业收入": sales, "净利润": income, "营业利润": operating},
    }


def report(sym="AAA", prior_eps=1.0, *, missing=False):
    current = row(eps=1.5)
    previous = row("2025-09-30", prior_eps, 10, 100, 13)
    event = {
        "date": "2026-10-29",
        "period": current["date"],
        "fiscal": current["fiscal"],
        "epsActual": 0.59,
        "epsEstimate": 0.5,
        "revenueActual": 150,
        "revenueEstimate": 160,
    }
    return {"symbol": sym, "quarters": [current] if missing else [current, previous], "events": [event]}


class EarningsTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.engine = Desktop(directory.name)
        self.now = T
        fake_clock = patch.object(me.time, "time", side_effect=lambda: self.now)
        fake_clock.start()
        self.addCleanup(fake_clock.stop)
        self.main = self.engine.ROOT / "research.sqlite"
        self.local = self.engine.ROOT / me.FILENAME
        self.integrated = self.engine.ROOT / "Integrated" / "research.sqlite"
        self.integrated.parent.mkdir()
        self.cache = sqlite3.connect(self.main)
        self.addCleanup(self.cache.close)
        self.cache.execute("CREATE TABLE cache(id TEXT PRIMARY KEY,ts INTEGER,body TEXT)")
        self.db = sqlite3.connect(self.integrated)
        self.addCleanup(self.db.close)
        self.db.execute("""CREATE TABLE records(id INTEGER PRIMARY KEY,kind TEXT,symbol TEXT,period TEXT,
                            available TEXT,published TEXT,source TEXT,ref TEXT,payload TEXT)""")

    def set_report(self, data, seen=T - 8000):
        with self.cache:
            self.cache.execute(
                "REPLACE INTO cache VALUES(?,?,?)",
                ("earnings:v1:" + data["symbol"], seen, json.dumps(data)),
            )

    def record(self, kind, symbol, payload, ts, *, period="2026-09-30", ref="consensus", published=None):
        stamp = dt.datetime.fromtimestamp(ts, dt.UTC).isoformat(timespec="seconds")
        with self.db:
            self.db.execute(
                "INSERT INTO records VALUES(NULL,?,?,?,?,?,?,?,?)",
                (kind, symbol, period, stamp, published, "source", ref, json.dumps(payload)),
            )

    def estimate(self, sym, change, ts=T - 3600, count=4):
        self.record(
            "estimates",
            sym,
            [
                {"horizon": "fiscal year", "period": "2027-12-31", "eps": 8, "change30": 12},
                {"horizon": "fiscal quarter", "period": "2026-12-31", "eps": 2, "change30": 1.2},
                {
                    "horizon": "fiscal year",
                    "period": "2026-12-31",
                    "eps": 6,
                    "change30": change,
                    "epsCount": count,
                },
            ],
            ts,
        )

    def view(self, asof=""):
        return me.study({"section": "macroEarnings", "asof": asof}, self.engine)

    def preview(self, data):
        return me.study({"action": "preview", "csv": HEADER + data}, self.engine)

    def save(self, data, token=None, authorized=True):
        token = token or self.preview(data)["token"]
        return me.study(
            {"action": "save", "csv": HEADER + data, "token": token, "authorized": authorized},
            self.engine,
        )["saved"]

    def test_local_sample_and_distinct_eps_basis(self):
        self.set_report(report())
        self.set_report(report("BBB", prior_eps=-1))
        self.set_report(report("CCC", missing=True))
        d = self.view()
        self.assertEqual(d["head"]["count"], 3)
        self.assertEqual(d["head"]["epsGrowth"], 50.0)
        self.assertEqual(d["head"]["growthN"], 1)
        self.assertEqual(d["head"]["incomeN"], 2)
        self.assertEqual(d["head"]["incomeGrowth"], 90)
        self.assertEqual(d["head"]["opMargin"], 20)
        a, b, c = d["local"]["rows"]
        self.assertEqual(a["revenueGrowth"], 50)
        self.assertEqual(a["marginChange"], 7)
        self.assertEqual(a["epsSurprise"], 18)
        self.assertEqual(a["revenueSurprise"], -6.25)
        self.assertEqual(b["epsNote"], "扭亏")
        self.assertIsNone(c["epsGrowth"])
        self.assertIsNone(d["head"]["forwardPE"])
        self.assertIsNone(d["head"]["ntmEPS"])
        self.assertFalse(self.local.exists())

    def test_future_unmatched_stale_and_misaligned_reports(self):
        a = report()
        a["quarters"][0]["filed"] = "2026-11-20"
        self.set_report(a)
        self.set_report(report("BBB"), T + 60)
        c = report("CCC")
        c["quarters"][1]["fiscal"] = "FY2025 Q1"
        c["events"][0]["date"] = "2026-11-09"
        self.set_report(c)
        d = self.view()
        self.assertEqual(d["local"]["covered"], 1)
        self.assertIsNone(d["local"]["rows"][2]["epsSurprise"])
        self.assertEqual(d["head"]["growthN"], 0)
        self.assertEqual(d["local"]["rows"][0]["status"], "季度已过期")

    def test_severe_basis_difference_and_zero_estimate_are_not_returns(self):
        d = report()
        d["events"][0].update(epsActual=0.1, epsEstimate=0)
        self.set_report(d)
        a = self.view()["local"]["rows"][0]
        self.assertEqual(a["epsNote"], "每股口径待核")
        self.assertIsNone(a["epsGrowth"])
        self.assertIsNone(a["epsSurprise"])
        self.assertAlmostEqual(me._surprise(-0.8, -1), 20)

    def test_sec_only_and_corrections_never_use_annual_as_quarter(self):
        sec = {
            "form": "10-Q",
            "filed": "2026-11-02",
            "metrics": {"income": 30, "revenue": 100, "ebit": 15},
        }
        self.record("sec", "AAA", sec, T - 400)
        self.record("sec", "AAA", dict(sec, metrics={"income": 31, "revenue": 100}), T - 100)
        self.record("sec", "BBB", dict(sec, form="10-K"), T - 100)
        self.record("sec", "CCC", sec, T - 500, published="2027-01-01T00:00:00+00:00")
        a, b, c = self.view()["local"]["rows"]
        self.assertEqual(a["netMargin"], 31)
        self.assertIsNone(a["opMargin"])
        self.assertEqual(b["status"], "仅有年报")
        self.assertEqual(c["status"], "无季度数据")

    def test_no_valid_numbers_means_no_quarter_coverage(self):
        self.record(
            "sec", "BBB", {"form": "10-Q", "filed": "2026-10-12", "metrics": {"ebit": None}}, T - 1
        )
        self.assertEqual(self.view()["local"]["covered"], 0)
        self.assertEqual(self.view()["local"]["rows"][1]["status"], "缺少财务科目")
        self.assertIsNone(me._pct(2.0, 1e-320))

    def test_breadth_counts_unchanged_once_and_rejects_expired_values(self):
        self.engine.watch.append("AAA")
        self.estimate("AAA", 0.02)
        self.estimate("BBB", 0)
        self.estimate("CCC", -0.01)
        d = self.view()
        self.assertEqual(d["head"]["revisionBreadth"], 0)
        self.assertEqual(d["head"]["revisionN"], 3)
        self.assertEqual(d["local"]["revision"]["flat"], 1)
        self.estimate("AAA", 0.3, T + 10)
        self.estimate("CCC", -0.9, T - 5, count=0)
        self.assertEqual(self.view()["head"]["revisionBreadth"], 50)
        self.now += 86400 * 9
        self.assertIsNone(self.view()["head"]["revisionBreadth"])

    def test_historical_membership_uses_real_snapshots_only(self):
        self.set_report(report())
        self.assertFalse(self.local.exists())
        self.assertEqual(me.earnings_head(self.engine, "2026-11-05")["count"], 0)
        self.assertFalse(self.local.exists())
        self.assertTrue(me.capture(self.engine))
        self.assertFalse(me.capture(self.engine))
        self.now += 86400
        self.engine.watch = ["BBB"]
        me.capture(self.engine)
        self.assertEqual(self.view()["local"]["count"], 1)
        past = self.view("2026-11-06")
        self.assertFalse(past["live"])
        self.assertEqual(past["local"]["count"], 3)
        self.assertEqual(past["head"]["epsGrowth"], 50)
        self.now += 86400 * 15
        self.assertEqual(self.view("2026-11-18")["local"]["count"], 0)

    def test_preview_save_corrections_and_no_backdating(self):
        preview = self.preview(FIRST)
        self.assertEqual(preview["rows"][0]["revision"]["breadth"], 40)
        self.assertFalse(self.local.exists())
        with self.assertRaises(Desktop.Problem):
            self.save(FIRST, authorized=False)
        self.assertEqual(self.save(FIRST), 1)
        self.assertEqual(self.save(FIRST), 0)
        self.assertEqual(len(self.engine.updates), 1)
        d = self.view()
        self.assertEqual(d["head"]["revisionScope"], me.INDEX_SCOPE)
        self.assertEqual(d["index"]["valuation"]["earningsYield"], 4)
        self.assertIsNone(d["index"]["valuation"]["premium"])
        self.assertIsNone(self.view("2026-11-05")["head"]["forwardPE"])
        self.now += 86400
        self.assertEqual(self.preview(SECOND)["counts"]["changed"], 1)
        self.save(SECOND)
        self.assertEqual(self.view("2026-11-06")["head"]["revisionBreadth"], 40)
        self.assertEqual(self.view()["head"]["revisionBreadth"], -40)
        self.assertTrue(self.view()["index"]["history"][1]["superseded"])
        self.assertEqual(self.save(FIRST), 1)
        self.assertEqual(self.view()["head"]["forwardPE"], 25)

    def test_preview_race_rollback_and_wrong_cut(self):
        first_preview = self.preview(FIRST)
        self.save(SECOND)
        with self.assertRaises(Desktop.Problem):
            self.save(FIRST, token=first_preview["token"])
        self.assertEqual(self.view()["head"]["forwardPE"], 24)
        for action in ("save", "preview", "invalid"):
            with self.assertRaises(Desktop.Problem):
                me.study({"asof": "2026-11-05", "action": action, "csv": HEADER + FIRST}, self.engine)
        with self.assertRaises(Desktop.Problem):
            self.view("2026-11-07")

    def test_import_validation_no_partial_batch(self):
        for invalid in (
            "2027-12-01,F,1,2,3,4,5",
            "2026-10-15,F,NaN,21,,,",
            "2026-10-15,F,240,-2,,,",
            "2026-10-15,F,,2,100,400,1",
            "2026-10-15,F,,2,100,,0",
            "2026-10-15,X,,,,,",
            "2026-10-15,=test,10,23,,,",
            FIRST,
        ):
            with self.subTest(invalid=invalid), self.assertRaises(Desktop.Problem):
                self.save(FIRST + "\n" + invalid)
        self.assertFalse(self.local.exists())

    def test_exact_same_day_dfii10_and_index_expiration(self):
        self.save(FIRST)
        base = {"code": "DFII10", "since": "2026-10-01", "through": "2026-11-06", "at": T - 1}
        rows = [
            ["2026-11-03", "2026-11-03", "9999-12-31", 3.1],
            ["2026-11-04", "2026-11-05", "2026-11-06", 2.3],
            ["2026-11-04", "2026-11-07", "9999-12-31", 4.4],
        ]
        macro_archive.save(self.engine, "DFII10", dict(base, rows=rows))
        self.assertEqual(self.view()["index"]["valuation"]["premium"], 1.7)
        macro_archive.save(self.engine, "DFII10", dict(base, rows=rows[:1]))
        self.assertIsNone(self.view()["index"]["valuation"]["premium"])
        self.now += 86400 * 34
        self.assertIsNone(self.view()["head"]["revisionBreadth"])
        self.assertTrue(self.view()["index"]["valuation"]["stale"])
        self.assertIsNone(self.view()["head"]["forwardPE"])

    def test_index_decomposition_uses_same_source_and_aligned_horizon(self):
        self.save("2026-10-05,Vendor B,150,15,,,")
        self.save(FIRST)
        self.assertIsNone(self.view()["index"]["valuation"]["decomposition"])
        self.save("2026-10-03,Vendor A,196,20,,,")
        data = self.view()["index"]["valuation"]["decomposition"]
        self.assertEqual(data["base"], "2026-10-03")
        self.assertEqual(data["epsChange"], 20)
        self.assertEqual(data["peChange"], 25)
        self.assertEqual(data["impliedChange"], 50)

    def test_empty_watch_and_missing_sources(self):
        self.engine.watch = []
        self.assertFalse(self.view()["local"]["count"])
        self.save("2026-11-04,S,252.01,,,,")
        self.assertEqual(self.view()["head"]["ntmEPS"], 252.01)
        self.assertIsNone(self.view()["head"]["revisionBreadth"])

    def test_public_headline_rejects_adjacent_variants_and_future_date(self):
        raw = """<html><title>Damodaran Online</title>
        <p><strong>Implied ERP on November 1, 2026 </strong>= 4.25<span>% (Trailing 12 month, with adjusted payout);
        3.00% (Trailing 12 month cash yield)</span></p></html>"""
        item = public.parse_home(raw, "2026-11-06")
        self.assertEqual(item["value"], 4.25)
        self.assertEqual(item["date"], "2026-11-01")
        for invalid in (
            raw.replace("adjusted payout", "other payout"),
            raw.replace("November", "NovemberFake"),
            raw.replace("2026", "2027"),
            raw + raw,
            raw.replace("Damodaran", "Somebody"),
            raw.replace("4.25", "N/A"),
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                public.parse_home(invalid, "2026-11-06")

    def test_public_archive_readonly_gates_revisions_and_lag(self):
        first = {"date": "2026-11-01", "value": 4.25, "url": public.HOME, "source": public.SOURCE}
        with patch.object(public, "_download", return_value=first) as fetch:
            a = public.refresh_public(self.engine)
            self.assertEqual(a["firstAt"], T)
            self.assertFalse(a["stale"])
            self.assertEqual(self.view()["index"]["implied"]["value"], 4.25)
            self.assertIsNone(self.view()["index"]["valuation"])
            self.assertIsNone(self.view()["head"]["ntmEPS"])
            self.assertIsNone(self.view("2026-11-05")["index"]["implied"])
            self.now += 86399
            self.assertEqual(public.refresh_public(self.engine)["at"], T)
            fetch.assert_called_once()
            self.now += 2
            fetch.return_value = {**first, "rank": 46.5}
            updated = public.refresh_public(self.engine)
            self.assertEqual(updated["at"], self.now)
            self.assertEqual(updated["firstAt"], T)
            self.assertIsNone(self.view("2026-11-06")["index"]["implied"].get("rank"))
            self.now += 86400
            fetch.return_value = {**first, "value": 4.26}
            self.assertEqual(public.refresh_public(self.engine)["firstAt"], self.now)
            self.assertEqual(self.view("2026-11-06")["index"]["implied"]["value"], 4.25)
            self.now += 86400 * 48
            self.assertTrue(self.view()["index"]["implied"]["stale"])

    def test_public_retry_preserves_last_good_and_forbids_rollback(self):
        first = {"date": "2026-11-01", "value": 4.25, "url": public.HOME, "source": public.SOURCE}
        with patch.object(
            public, "_download", side_effect=[first, ValueError(), {**first, "date": "2026-10-01"}]
        ) as fetch:
            public.refresh_public(self.engine)
            self.now += 86410
            self.assertTrue(public.refresh_public(self.engine)["failed"])
            self.now += 7000
            self.assertEqual(public.refresh_public(self.engine)["at"], T)
            self.assertEqual(fetch.call_count, 2)
            self.now += 300
            self.assertEqual(public.refresh_public(self.engine)["date"], "2026-11-01")
            self.assertEqual(fetch.call_count, 3)

    def test_public_source_robots_denial_and_missing_workbook(self):
        deny = b"User-agent: *\nDisallow: /"
        allow = b"User-agent: *\nDisallow:\n"
        headline = b"""<html><title>Damodaran</title><p>Implied ERP on November 1, 2026 = 4.20% (Trailing 12 month, with adjusted payout)</p></html>"""
        with patch.object(public, "_fetch", side_effect=[deny]) as fetch, self.assertRaises(ValueError):
            public._download("2026-11-06")
        fetch.assert_called_once()
        with patch.object(public, "_fetch", side_effect=[allow, headline, b"not a workbook"]):
            value = public._download("2026-11-06")
        self.assertEqual(value["value"], 4.2)
        self.assertNotIn("rank", value)

    def test_public_context_uses_matching_dated_model_only(self):
        def workbook(column="ERP (T12 m with sustainable payout)", epoch1904=True):
            stream = io.BytesIO()
            epoch = dt.date(1904, 1, 1) if epoch1904 else dt.date(1899, 12, 30)
            rows = [
                '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c><c r="I1" t="s"><v>2</v></c></row>'
            ]
            for i in range(61):
                year, month = divmod(2021 * 12 + 10 + i, 12)
                serial = (dt.date(year, month + 1, 1) - epoch).days
                n = i + 2
                if i == 34:
                    rows.append(
                        f'<row r="{n}"><c r="A{n}" t="s"><v>3</v></c><c r="I{n}" t="s"><v>4</v></c></row>'
                    )
                else:
                    value = 0.04 if i < 60 else 0.042
                    rows.append(
                        f'<row r="{n}"><c r="A{n}"><v>{serial}</v></c><c r="I{n}"><v>{value}</v></c></row>'
                    )
            with zipfile.ZipFile(stream, "w") as z:
                z.writestr(
                    "xl/workbook.xml",
                    f'<workbook xmlns:r="ref"><workbookPr date1904="{int(epoch1904)}"/><sheet name="Historical ERP" r:id="sheet"/></workbook>',
                )
                z.writestr(
                    "xl/_rels/workbook.xml.rels",
                    '<rels><ref Id="sheet" Target="worksheets/sheet1.xml"/></rels>',
                )
                z.writestr(
                    "xl/sharedStrings.xml",
                    f"<ss><i>Start of month</i><i>S&amp;P 500</i><i>{column}</i><i>1-Sep-24</i><i>4.00%</i></ss>",
                )
                z.writestr("xl/worksheets/sheet1.xml", "<sheet>" + "".join(rows) + "</sheet>")
            return stream.getvalue()

        item = {"value": 4.2, "date": "2026-11-01"}
        for epoch in (True, False):
            context = public.parse_context(workbook(epoch1904=epoch), item)
            self.assertEqual(context["previous"], 4)
            self.assertEqual(context["changeBP"], 20)
            self.assertEqual(context["rank"], 100)
        with self.assertRaises(ValueError):
            public.parse_context(workbook("ERP (T12m)"), item)
        with self.assertRaises(ValueError):
            public.parse_context(workbook(), {**item, "value": 5.0})


if __name__ == "__main__":
    unittest.main()
