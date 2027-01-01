"""Offline tests for the nominal ten-year auction adapter. Never open a live session."""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research"))
import macro_auction as auction


def latest(**overrides):
    return {
        "security_type": "Note",
        "security_term": "9-Year 11-Month",
        "original_security_term": "10-Year",
        "inflation_protected": "No",
        "floating_rate": "No",
        "comp_auction_close_date": "2026-12-08",
        "record_date": "2026-12-15",
        "issue_date": "2026-12-15",
        "maturity_date": "2036-11-15",
        "offering_amt": "39000000000",
        "total_par_inside_awarded": "39000052500",
        "high_yield": "4.977",
        "bid_to_cover_ratio": "2.64",
        "reopening": "Yes",
        "cusip": "91282CRX1",
        "indirct_ppt_inside_amt": "Yes",
        "indir_bid_comp_par_awarded": "28470252400",
        "subtot_comp_inside_awrd": "38785052400",
        "pdf_filenm_comp_results": "R_20261208_2.pdf",
        **overrides,
    }


def previous(**overrides):
    return {
        **latest(),
        "security_term": "10-Year",
        "comp_auction_close_date": "2026-11-10",
        "bid_to_cover_ratio": "2.46",
        "high_yield": "5.02",
        "reopening": "No",
        "offering_amt": "42000000000",
        "pdf_filenm_comp_results": "R_20261110_1.pdf",
        **overrides,
    }


class Session:
    def __init__(self, *rows):
        self.payload = json.dumps({"data": rows, "meta": {"total-count": len(rows)}}).encode()
        self.status_code = 200
        self.headers = {"Content-Type": "application/json; charset=utf-8"}
        self.closed = False
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.closed = True

    def iter_content(self, chunk_size):
        for pos in range(0, len(self.payload), chunk_size):
            yield self.payload[pos : pos + chunk_size]


class TestAuction(unittest.TestCase):
    def test_official_endpoint_and_amount_basis(self):
        session = Session(previous(), latest(), latest())
        actual = auction.fetch(session, "2027-01-01")
        self.assertEqual(
            actual,
            {
                "date": "2026-12-08",
                "maturity": "2036-11-15",
                "amount": 39_000_000_000,
                "bidCover": 2.64,
                "previousBidCover": 2.46,
                "highYield": 4.977,
                "indirect": 73.4052,
                "reopening": True,
                "url": "https://www.treasurydirect.gov/instit/annceresult/press/preanre/2026/R_20261208_2.pdf",
            },
        )
        [(url, kwargs)] = session.calls
        self.assertTrue(url.startswith("https://api.fiscaldata.treasury.gov/"))
        self.assertFalse(kwargs["allow_redirects"])
        self.assertTrue(kwargs["stream"])
        self.assertEqual(kwargs["timeout"], (4, 10))
        query = kwargs["params"]["filter"]
        self.assertIn("comp_auction_close_date:gte:2026-09-03", query)
        self.assertIn("comp_auction_close_date:lte:2027-01-01", query)
        self.assertIn("original_security_term:eq:10-Year", query)
        self.assertTrue(session.closed)

    def test_tips_floating_other_term_and_future_are_excluded(self):
        session = Session(
            latest(),
            latest(comp_auction_close_date="2026-11-19", inflation_protected="Yes"),
            latest(comp_auction_close_date="2026-11-20", floating_rate="Yes"),
            latest(comp_auction_close_date="2026-11-21", original_security_term="7-Year"),
            latest(comp_auction_close_date="2026-11-22", security_type="Bond"),
            previous(),
        )
        result = auction.fetch(session, "2026-12-07")
        self.assertEqual(result["date"], "2026-11-10")
        self.assertFalse(result["reopening"])
        self.assertIsNone(result["previousBidCover"])
        self.assertEqual(auction.fetch(session, "2026-12-08")["date"], "2026-12-08")

    def test_previous_not_silently_replaced_by_an_older_auction(self):
        older = previous(comp_auction_close_date="2026-10-07", bid_to_cover_ratio="2.77")
        for others in [[older], [older, previous(bid_to_cover_ratio="null")]]:
            self.assertIsNone(
                auction.fetch(Session(latest(), *others), "2026-12-08")["previousBidCover"]
            )

    def test_indirect_requires_matching_basis(self):
        for row in [
            latest(indirct_ppt_inside_amt="No"),
            latest(subtot_comp_inside_awrd="0"),
            latest(indir_bid_comp_par_awarded="null"),
            latest(indir_bid_comp_par_awarded="38800000000"),
            latest(indir_bid_comp_par_awarded="-1"),
        ]:
            self.assertIsNone(auction.fetch(Session(row), "2027-01-01")["indirect"])
        self.assertEqual(
            auction.fetch(Session(latest(indir_bid_comp_par_awarded="0")), "2027-01-01")["indirect"], 0
        )

    def test_only_matching_result_pdf_or_official_fallback(self):
        for name in ["R_20261209_2.pdf", "https://example.org", "../../R_20261208_2.pdf", None]:
            got = auction.fetch(Session(latest(pdf_filenm_comp_results=name)), "2027-01-01")
            self.assertEqual(got["url"], auction.DATASET)

    def test_invalid_latest_auction_not_silently_replaced(self):
        for change in [
            {"inflation_protected": None},
            {"floating_rate": "null"},
            {"comp_auction_close_date": "2026-13-08"},
            {"maturity_date": "2026-12-08"},
            {"maturity_date": "2032-12-08"},
            {"reopening": "unknown"},
            {"offering_amt": "0"},
            {"offering_amt": "45.4"},
            {"high_yield": "NaN"},
            {"high_yield": "4.9%"},
            {"bid_to_cover_ratio": "null"},
            {"bid_to_cover_ratio": False},
        ]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                auction.fetch(Session(previous(), latest(**change)), "2027-01-01")
        with self.assertRaises(ValueError):
            auction.fetch(Session(latest(), latest(high_yield="3.7")), "2027-01-01")
        with self.assertRaises(ValueError):
            auction.fetch(Session(latest(inflation_protected="Yes")), "2027-01-01")

    def test_protocol_size_schema_pagination(self):
        for change in [
            {"status_code": 302},
            {"status_code": 429},
            {"headers": {"Content-Type": "text/html"}},
            {
                "headers": {
                    "Content-Type": "application/json",
                    "Content-Length": str(auction.MAX_BYTES + 1),
                }
            },
            {"payload": b" " * (auction.MAX_BYTES + 1)},
            {"payload": b"\xfe"},
            {"payload": b"{"},
            {"payload": b"[]"},
            {"payload": b'{"data":[],"meta":{"total-count":1}}'},
            {"payload": b'{"data":[null],"meta":{"total-count":1}}'},
        ]:
            session = Session(latest())
            vars(session).update(change)
            with self.assertRaises((ValueError, TypeError)):
                auction.fetch(session, "2027-01-01")
            self.assertTrue(session.closed)

    def test_do_not_clip_low_coverage_or_zero_yield(self):
        result = auction.fetch(Session(latest(bid_to_cover_ratio="0.98", high_yield="0")), "2027-01-01")
        self.assertEqual(result["bidCover"], 0.98)
        self.assertEqual(result["highYield"], 0)

    def test_invalid_query_never_connects(self):
        session = Session()
        for end in ["20270101", "2027-02-29", "2027-01-01,foo", None]:
            with self.assertRaises(ValueError):
                auction.fetch(session, end)
        self.assertFalse(session.calls)


if __name__ == "__main__":
    unittest.main()
