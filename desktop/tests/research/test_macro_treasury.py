"""No-network tests for Treasury daily nominal and real XML. DGS names are display aliases."""

import datetime as dt
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research"))
import macro_treasury as rates

NOM = rates.NOMINAL
REAL = rates.REAL


def entry(day, nominal="5.21", two="4.98", real=None, updated=""):
    columns = (
        f"<d:BC_2YEAR>{two}</d:BC_2YEAR><d:BC_10YEAR>{nominal}</d:BC_10YEAR>"
        if real is None
        else f"<d:TC_10YEAR>{real}</d:TC_10YEAR>"
    )
    return (
        f"<entry><updated>{updated}</updated><content><m:properties>"
        f"<d:NEW_DATE>{day}T00:00:00</d:NEW_DATE>{columns}"
        "</m:properties></content></entry>"
    )


def xml(*entries):
    return (
        '<feed xmlns="http://www.w3.org/2005/Atom" '
        'xmlns:m="http://schemas.microsoft.com/ado/2007/08/dataservices/metadata" '
        'xmlns:d="http://schemas.microsoft.com/ado/2007/08/dataservices">'
        "<updated>2027-01-01T04:59:59Z</updated>" + "".join(entries) + "</feed>"
    ).encode()


class Response:
    def __init__(self, data=b"", status=200):
        self.body = data
        self.status_code = status
        self.closed = False
        self.headers = {"Content-Type": "application/xml; charset=utf-8"}

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.closed = True

    def iter_content(self, chunk_size):
        for pos in range(0, len(self.body), chunk_size):
            yield self.body[pos : pos + chunk_size]


class Session:
    def __init__(self, nominal, real=None):
        self.sources = {
            (NOM, "2026"): nominal,
            (REAL, "2026"): real or Response(xml(entry("2026-12-31", real="3.01"))),
        }
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        params = kwargs["params"]
        return self.sources[params["data"], params["field_tdr_date_value"]]


class TestTreasury(unittest.TestCase):
    def test_new_year_404_uses_prior_year_without_relabelling(self):
        nominal = Response(xml(entry("2026-12-31", updated="2026-12-31T19:37:54Z")))
        real = Response(xml(entry("2026-12-31", real="3.01", updated="2026-12-31T14:37:53-05:00")))
        session = Session(nominal, real)
        session.sources[(NOM, "2027")] = Response(status=404)
        session.sources[(REAL, "2027")] = Response(xml())
        got = rates.fetch(session, "2027-01-01")
        self.assertEqual(got["date"], "2026-12-31")
        items = got["items"]
        self.assertEqual(set(items), {"DGS2", "DGS10", "DFII10"})
        for name, value, ts in [
            ("DGS2", 4.98, 1798745874),
            ("DGS10", 5.21, 1798745874),
            ("DFII10", 3.01, 1798745873),
        ]:
            item = items[name]
            self.assertEqual(item["date"], "2026-12-31")
            self.assertEqual(item["value"], value)
            self.assertEqual(item["observed"], ts)
            self.assertEqual(item["rows"], [["2026-12-31", value]])
            self.assertTrue(item["url"].startswith("https://home.treasury.gov/"))
            self.assertIn("field_tdr_date_value=2026", item["url"])
        self.assertEqual(len(session.calls), 4)
        for url, kwargs in session.calls:
            self.assertEqual(
                url,
                "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/pages/xml",
            )
            self.assertEqual(kwargs["timeout"], (4, 10))
            self.assertFalse(kwargs["allow_redirects"])
            self.assertTrue(kwargs["stream"])
        self.assertTrue(all(response.closed for response in session.sources.values()))

    def test_first_new_curve_keeps_history_and_each_date(self):
        previous = [dt.date(2026, 12, 31) - dt.timedelta(days=i) for i in range(105)]
        session = Session(
            Response(xml(*(entry(d) for d in previous))),
            Response(xml(*(entry(d, real="3.01") for d in previous))),
        )
        session.sources[NOM, "2027"] = Response(xml(entry("2027-01-04", nominal="5.16")))
        session.sources[REAL, "2027"] = Response(status=404)
        got = rates.fetch(session, "2027-01-04")
        self.assertEqual(got["date"], "2027-01-04")
        nominal, real = got["items"]["DGS10"], got["items"]["DFII10"]
        self.assertEqual(nominal["rows"][-2:], [["2026-12-31", 5.21], ["2027-01-04", 5.16]])
        self.assertEqual(real["date"], "2026-12-31")
        self.assertIn("/pages/xml?data=daily_treasury_real_yield_curve&", real["url"])
        for item in got["items"].values():
            self.assertEqual(len(item["rows"]), 90)
            self.assertEqual(item["rows"], sorted(item["rows"]))

    def test_after_cut_revisions_and_future_entries_omitted(self):
        nominal = Response(
            xml(
                entry("2026-12-31", updated="2026-12-31T19:37:54Z"),
                entry("2026-12-30", updated="2026-12-31T05:00:00Z"),
                entry("2026-12-29", nominal="5.07", updated="2026-12-31T04:59:59Z"),
            )
        )
        real = Response(xml(entry("2026-12-30", real="2.90")))
        data = rates.fetch(Session(nominal, real), "2026-12-30")["items"]
        self.assertEqual(data["DGS10"]["rows"], [["2026-12-29", 5.07]])
        self.assertEqual(data["DFII10"]["date"], "2026-12-30")

    def test_feed_timestamp_not_substituted(self):
        for value in ["", "2026-12-31T18:00:00", "2025-01-01T00:00:00Z", "unavailable"]:
            session = Session(Response(xml(entry("2026-12-31", updated=value))))
            got = rates.fetch(session, "2026-12-31")
            self.assertIsNone(got["items"]["DGS10"]["observed"])
            self.assertIsNone(got["items"]["DFII10"]["observed"])

    def test_negative_real_and_null_nominal_are_not_zero_filled(self):
        newer = entry("2026-12-31").replace(
            "<d:BC_2YEAR>4.98</d:BC_2YEAR>", '<d:BC_2YEAR m:null="true"/>'
        )
        prior = entry("2026-12-30", two="4.83")
        session = Session(
            Response(xml(newer, prior, prior)), Response(xml(entry("2026-12-31", real="-0.69")))
        )
        items = rates.fetch(session, "2026-12-31")["items"]
        self.assertEqual(items["DFII10"]["value"], -0.69)
        self.assertEqual(items["DGS2"]["rows"], [["2026-12-30", 4.83]])
        self.assertEqual(items["DGS10"]["date"], "2026-12-31")

    def test_no_mixed_columns_invalid_values_or_unsafe_xml(self):
        for payload in [
            xml(entry("2026-12-31", real="3.01")),
            xml(entry("2026-12-31", nominal="6%")),
            xml(entry("2026-12-31", two="-1")),
            xml(entry("2026-12-31", nominal="NaN")),
            xml(entry("2026-12-32")),
            xml(entry("2025-12-31")),
            xml(entry("2026-12-31"), entry("2026-12-31", two="5.50")),
            xml(entry("2026-12-31")).replace(
                b"</d:BC_2YEAR>", b"</d:BC_2YEAR><d:BC_2YEAR>0</d:BC_2YEAR>"
            ),
            b"<html/>",
            b"<!DOCTYPE feed>" + xml(entry("2026-12-31")),
            b"<invalid",
        ]:
            with self.assertRaises(ValueError):
                rates.fetch(Session(Response(payload), Response(status=503)), "2026-12-31")

    def test_one_feed_outage_preserves_only_verified_values(self):
        nominal = Response(xml(entry("2026-12-31")))
        data = rates.fetch(Session(nominal, Response(status=503)), "2026-12-31")
        self.assertEqual(set(data["items"]), {"DGS2", "DGS10"})
        self.assertEqual(data["failed"], ["DFII10"])
        other = rates.fetch(Session(Response(b"<html/>")), "2026-12-31")
        self.assertEqual(set(other["items"]), {"DFII10"})
        self.assertEqual(set(other["failed"]), {"DGS2", "DGS10"})

    def test_provider_retry_blocks_remaining_calls_but_keeps_nominal(self):
        limited = Response(status=429)
        limited.headers["Retry-After"] = "7200"
        session = Session(limited)
        with self.assertRaises(rates.Unavailable) as caught:
            rates.fetch(session, "2026-12-31")
        self.assertEqual(caught.exception.retry_after, 7200)
        self.assertEqual(len(session.calls), 1)
        data = rates.fetch(Session(Response(xml(entry("2026-12-31"))), limited), "2026-12-31")
        self.assertEqual(data["retryAfter"], 7200)
        self.assertEqual(data["failed"], ["DFII10"])

    def test_history_failure_cannot_hide_new_curve(self):
        session = Session(Response(status=503), Response(status=503))
        session.sources[NOM, "2027"] = Response(xml(entry("2027-01-04")))
        session.sources[REAL, "2027"] = Response(xml(entry("2027-01-04", real="2.3")))
        data = rates.fetch(session, "2027-01-04")
        self.assertEqual(data["failed"], ["history"])
        self.assertEqual(data["items"]["DFII10"]["rows"], [["2027-01-04", 2.3]])
        self.assertEqual(data["items"]["DGS10"]["date"], "2027-01-04")

    def test_http_size_redirects_and_failed_year_lookup(self):
        responses = [Response(status=code) for code in [301, 404, 429, 503]]
        wrong = Response(xml(entry("2026-12-31")))
        wrong.headers["Content-Type"] = "text/html"
        big = Response()
        big.headers["Content-Length"] = str(rates.MAX_BYTES + 1)
        for res in [*responses, wrong, big, Response(b"x" * (rates.MAX_BYTES + 1))]:
            with self.assertRaises(ValueError):
                rates.fetch(Session(res, Response(status=503)), "2026-12-31")
            self.assertTrue(res.closed)
        for end in ["2027-01-01&other", None, "2026-13-03"]:
            session = Session(Response())
            with self.assertRaises(ValueError):
                rates.fetch(session, end)
            self.assertFalse(session.calls)


if __name__ == "__main__":
    unittest.main()
