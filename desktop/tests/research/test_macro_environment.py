"""Offline specification for market data, activity evidence and the replay boundary."""

import contextlib
import datetime as dt
import json
import math
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research"))
import economy
import engine
import macro_archive as archive
import macro_assets as assets
import macro_environment as env
import macro_signals as signals
import releases


class ProviderTests(unittest.TestCase):
    def test_xau_requires_time_usd_and_positive_finite_price(self):
        raw = dict(currency="USD", symbol="XAU", updatedAt="2026-08-10T00:04:00Z", price=3000)
        now = dt.datetime.fromisoformat(raw["updatedAt"]).timestamp()
        quote = assets.gold(json.dumps(raw), now)
        self.assertEqual(quote["date"], "2026-08-09")
        self.assertEqual(quote["value"], 3000)
        for changes in (
            dict(currency="CAD"),
            dict(price=float("nan")),
            dict(price=-10),
            dict(symbol="XAG"),
            dict(updatedAt="2026-08-10"),
            dict(updatedAt="2026-08-11T00:04:00Z"),
        ):
            with self.assertRaises(ValueError):
                assets.gold(json.dumps(dict(raw, **changes)), now)
        with self.assertRaises(ValueError):
            assets.gold(json.dumps(raw), now + 86401)

    def test_ecb_cross_rates_have_correct_orientation_and_no_future_fixing(self):
        def row(date, gbp):
            currencies = dict(USD=1.2, JPY=150, CAD=1.6, SEK=11, CHF=1.03)
            if gbp:
                currencies["GBP"] = gbp
            return (
                '<Cube time="'
                + date
                + '">'
                + "".join(
                    f'<Cube currency="{code}" rate="{rate}"/>' for code, rate in currencies.items()
                )
                + "</Cube>"
            )

        xml = (
            "<Data>"
            + row("2026-12-29", 0.8)
            + row("2026-12-30", None)
            + row("2026-12-31", 0.7)
            + "</Data>"
        ).encode()
        expected = (
            50.14348112
            * 1.2**-0.576
            * 125**0.136
            * 1.5**-0.119
            * (1.6 / 1.2) ** 0.091
            * (11 / 1.2) ** 0.042
            * (1.03 / 1.2) ** 0.036
        )
        obs = assets.ecb_rows(xml, "2026-12-30")
        self.assertEqual(len(obs["rows"]), 1)
        self.assertAlmostEqual(obs["rows"][0][1], expected, places=5)
        self.assertIsNone(assets.dxy({}))
        with self.assertRaises(ValueError):
            assets.ecb_rows(b"<!DOCTYPE Data><Data/>", "2026-12-31")

    def test_h10_basket_requires_all_six_on_same_day(self):
        data = {k: {"2026-12-28": (1, "2026-12-30")} for k in assets.DOLLAR}
        data["DEXUSEU"]["2026-12-30"] = (0.8, "2026-12-31")
        dollar = signals.board(env.Evidence(data, "2026-12-31"), {})[2]
        self.assertEqual(dollar["date"], "2026-12-28")
        self.assertEqual(dollar["value"], round(50.14348112, 5))
        self.assertIn("H.10", dollar["source"])

    def test_tenors_are_sorted_matched_and_converted_from_basis_points(self):
        dates = ("2027-06-16", "2027-03-17", "2026-12-16")
        columns = [d + "_" + side for d in dates for side in ("high", "low", "mid")]
        raw = (
            "var RateMovesHeadings = " + json.dumps(columns) + ";\n"
            'var RateMovesMidpoint1 = [["2026-12-30",423],["2027-01-01",500]];\n'
            'var RateMovesMidpoint2 = [["2026-12-29",421],["2026-12-30",425]];\n'
        )
        path = assets.rate_path(raw.encode(), "2026-12-31")
        self.assertEqual(path["date"], "2026-12-30")
        self.assertEqual(path["rows"], [["2027-03-17", 4.25], ["2027-06-16", 4.23]])
        with self.assertRaises(ValueError):
            assets.rate_path(
                raw.replace('2026-12-30",425', '2026-12-29",425').encode(), "2026-12-31"
            )

    def test_ism_orders_does_not_parse_customer_inventories_or_other_pmi(self):
        raw = b"""<table><tr><td>Manufacturing PMI</td><td>51.8</td><td>50.8</td></tr>
        <tr><td>New Orders</td><td>54.9</td><td>51.4</td></tr>
        <tr><td>Inventories</td><td>48.4</td><td>49.1</td></tr>
        <tr><td>Customers' Inventories</td><td>42.0</td><td>38.2</td></tr></table>"""
        r = assets.orders(raw, 51.8, "2026-12-01", "https://example.com/")
        self.assertEqual([r["value"], r["inventory"], r["prior"]], [54.9, 48.4, 51.4])
        with self.assertRaises(ValueError):
            assets.orders(raw, 49.7, "2026-12-01", "")

    def test_captures_cannot_travel_back_to_the_observation_date(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(engine, "ROOT", Path(folder)):
            clock = int(dt.datetime.fromisoformat("2026-12-30T20:00:00Z").timestamp())
            with patch.object(assets.time, "time", return_value=clock):
                assets.publish(
                    engine, "gold", dict(date="2026-12-29", value=1234, observed=clock - 3600)
                )
                self.assertEqual(assets.snapshot(engine, "2026-12-29", False), {})
                self.assertEqual(assets.snapshot(engine, "2026-12-30", True)["gold"]["value"], 1234)
                with self.assertRaises(ValueError):
                    assets.publish(
                        engine, "gold", dict(date="2026-12-27", value=1000, observed=clock)
                    )
            with patch.object(assets.time, "time", return_value=clock + 86400):
                self.assertNotIn("gold", assets.snapshot(engine, "2026-12-31", True))
                assets.publish(
                    engine, "gold", dict(date="2026-12-31", value=1240, observed=clock + 86400)
                )
                self.assertEqual(
                    assets.snapshot(engine, "2026-12-31", True)["gold"]["previous"], 1234
                )
                self.assertEqual(
                    assets.snapshot(engine, "2026-12-30", False)["gold"]["value"], 1234
                )

    def test_public_reports_use_original_receipt_time_and_independent_expiry(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(engine, "ROOT", Path(folder)):
            clock = int(dt.datetime.fromisoformat("2026-12-23T20:00:00Z").timestamp())
            auction = dict(date="2026-12-10", highYield=4.65)
            positions = dict(
                date="2026-12-21",
                items={
                    "XAU": dict(date="2026-12-21", net=10),
                    "DXY": dict(date="2026-12-21", net=-24),
                },
            )
            with patch.object(assets.time, "time", return_value=clock):
                assets.publish(engine, "cot", positions)
                assets.publish(engine, "auction", auction)
                self.assertEqual(assets.snapshot(engine, "2026-12-22", False), {})
                info = assets.snapshot(engine, "2026-12-23", False)
                self.assertEqual(info["auction"]["at"], clock)
                prices = signals.with_reports([dict(key=k) for k in assets.CONTRACTS], info)
                self.assertEqual(prices[0]["cot"]["net"], 10)
                self.assertIsNone(prices[0]["auction"])
                self.assertIsNone(prices[1]["cot"])
                self.assertEqual(prices[1]["auction"]["highYield"], 4.65)
                self.assertEqual(prices[2]["cot"]["net"], -24)
            with patch.object(assets.time, "time", return_value=clock + 86400 * 3):
                assets.publish(engine, "auction", auction)
                assets.publish(
                    engine,
                    "cot",
                    dict(
                        items={
                            "XAU": dict(date="2026-12-23", net=32),
                            "DXY": dict(date="2026-12-27", net=42),
                        }
                    ),
                )
                info = assets.snapshot(engine, "2026-12-26", False)
                self.assertEqual(info["auction"]["at"], clock)
                self.assertEqual(info["cot"]["DXY"]["net"], -24)
                self.assertEqual(info["cot"]["XAU"]["net"], 32)
                self.assertEqual(
                    assets.snapshot(engine, "2026-12-25", False)["cot"]["XAU"]["net"], 10
                )
            with patch.object(assets.time, "time", return_value=clock + 86400 * 60):
                info = assets.snapshot(engine, "2027-01-15", False)
                self.assertNotIn("cot", info)
                self.assertIn("auction", info)
                self.assertFalse(assets.snapshot(engine, "2027-02-17", False))
                stripped = signals.with_reports(prices, {})
                self.assertIsNone(stripped[1]["auction"])
                self.assertIsNone(stripped[0]["cot"])

    def test_corrupted_supplement_does_not_break_other_sources_or_future_updates(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(engine, "ROOT", Path(folder)):
            clock = int(dt.datetime.fromisoformat("2026-12-23T20:00:00Z").timestamp())
            with patch.object(assets.time, "time", return_value=clock):
                with contextlib.closing(engine.db()) as db, db:
                    db.execute(
                        "insert into cache values(?,?,?)",
                        (assets.PREFIX + "auction:2026-12-22", clock - 86400, "bad"),
                    )
                assets.publish(engine, "gold", dict(date="2026-12-23", value=3000, observed=clock))
                self.assertEqual(set(assets.snapshot(engine, "2026-12-23", True)), {"gold"})
                assets.publish(engine, "auction", dict(date="2026-12-10", highYield=4.15))
                self.assertEqual(
                    assets.snapshot(engine, "2026-12-23", True)["auction"]["highYield"], 4.15
                )

    def test_spot_intraday_and_daily_sequences_obey_local_replay_time(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(engine, "ROOT", Path(folder)):
            clock = int(dt.datetime.fromisoformat("2026-11-01T18:00:00Z").timestamp())

            def save(stamp, price):
                with patch.object(assets.time, "time", return_value=stamp):
                    day = str(dt.datetime.fromtimestamp(stamp, assets.ET).date())
                    assets.publish(engine, "gold", dict(date=day, value=price, observed=stamp))

            save(clock, 2000)
            save(clock + 300, 2011)
            save(clock + 300, 2009)
            for i in range(1, 23):
                save(clock + 86400 * i, 2000 + 10 * i)
            with patch.object(assets.time, "time", return_value=clock + 86400 * 22):
                day = "2026-11-01"
                first = signals.gold_row(assets.snapshot(engine, day, False)["gold"], day)
                self.assertEqual(first["samples"], [[clock, 2000], [clock + 300, 2009]])
                self.assertEqual(first["rows"], [(day, 2009)])
                self.assertIsNone(first["change"])
                day = "2026-11-23"
                now = signals.gold_row(assets.snapshot(engine, day, True)["gold"], day)
                self.assertEqual(len(now["rows"]), 23)
                self.assertEqual(len(now["samples"]), 1)
                self.assertAlmostEqual(now["month"], 100 * (2220 / 2020 - 1), places=4)


class EnvironmentTests(unittest.TestCase):
    def test_missing_and_asynchronous_readings_keep_their_column_positions(self):
        a, b = "2026-11-01", "2026-12-01"
        young = "2026-12-29"
        e = env.Evidence(
            {
                "CIVPART": {a: (62.5, b)},
                "VIXCLS": {young: (13, young), "2026-12-30": (24, "2026-12-30")},
                "VXVCLS": {young: (16, young)},
            },
            "2026-12-31",
        )

        def group(label):
            term = signals.matched(e, "VIXCLS", "VXVCLS", "test")
            return next(
                item
                for item in signals.priorities(e, {}, {}, signals.control(e), term)
                if item["label"].startswith(label)
            )

        self.assertEqual(group("失业率")["text"], "— / 62.50%")
        self.assertEqual(group("失业率")["date"], "— / 2026-11-01")
        self.assertTrue(group("失业率")["partial"])
        self.assertEqual(group("VIX")["text"], "13.00点 / 16.00点")
        self.assertEqual(group("VIX")["date"], young)
        self.assertIn("-3.00", group("VIX")["why"])
        e.data["UNRATE"] = {b: (4.2, young)}
        self.assertEqual(group("失业率")["date"], "2026-12-01 / 2026-11-01")
        del e.data["VIXCLS"][young]
        self.assertTrue(group("VIX")["partial"])
        self.assertEqual(group("VIX")["text"], "24.00点 / —")

    def test_rolling_window_does_not_drop_old_vintages_or_extend_unknown_values(self):
        end = "2026-12-31"
        first, since = archive.window("DGS10", end)
        previous = economy.day(first, -1)
        old = dict(
            code="DGS10",
            since=economy.day(since, -7),
            through="2026-12-30",
            rows=[[previous, previous, "9999-12-31", 4.2], [first, first, "9999-12-31", 5.0]],
        )
        new = dict(code="DGS10", since=since, through=end, rows=[[first, first, "9999-12-31", 5.1]])
        merged = archive.retain(old, new)
        self.assertEqual(archive.visible(merged, previous)[previous][0], 4.2)
        self.assertEqual(archive.visible(merged, end), {first: (5.1, first)})
        self.assertEqual(archive.retain(merged, new), merged)

    def test_failed_or_truncated_download_does_not_replace_previous_file(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(engine, "ROOT", Path(folder)):
            prior = dict(
                code="GS10",
                since="2005-01-01",
                through="2020-01-01",
                at=1,
                rows=[["2019-01-01", "2019-02-01", "9999-12-31", 2.0]],
            )
            archive.save(engine, "GS10", prior)
            with patch.object(releases, "fred", return_value=dict(count=3, observations=[])):
                with self.assertRaises(ValueError):
                    archive.download(None, "", "GS10", "2020-02-01")
            self.assertEqual(archive.load(engine, "GS10"), prior)
            (archive.store_dir(engine) / "GS10.json.gz").write_bytes(b"bad")
            self.assertIsNone(archive.load(engine, "GS10"))

    def test_five_series_retail_control_comparison_uses_exact_months(self):
        dates = ("2026-10-01", "2026-11-01")
        data = {
            c: dict(zip(dates, [(a, "2026-11-15"), (b, "2026-12-15")]))
            for c, a, b in [
                ("RSAFS", 1000, 1100),
                ("RSMVPD", 150, 160),
                ("RSGASS", 50, 55),
                ("RSBMGESD", 100, 105),
                ("RSFSDP", 100, 120),
            ]
        }
        e = env.Evidence(data, "2026-12-21")
        self.assertAlmostEqual(signals.control(e)["value"], 10.0)
        data["RSGASS"].pop(dates[0])
        self.assertIsNone(signals.control(e)["value"])

    def test_breadth_uses_common_dates_and_does_not_reuse_stale_sales(self):
        panel = {
            c: {
                "2026-05-01": (101, "2026-06-10"),
                "2026-08-01": (103, "2026-09-10"),
                "2026-11-01": (104, "2026-12-10"),
            }
            for c in env.model.BREADTH
        }
        del panel["CMRMTSPL"]["2026-11-01"]
        panel["CMRMTSPL"]["2026-10-01"] = (77, "2026-12-01")
        breadth = env.Evidence(panel, "2026-12-31").breadth("2026-11-01")
        self.assertEqual((breadth["covered"], breadth["up"], breadth["speed"]), (5, 5, "减速"))
        sales = next(x for x in breadth["observations"] if x["code"] == "CMRMTSPL")
        self.assertEqual(sales["latest"], "2026-10-01")
        self.assertIsNone(sales["value"])
        self.assertIsNone(sales["one"])

    def test_no_zero_fill_and_mixed_inflation_directions(self):
        def profile(a, b, c):
            return {
                "2026-05-01": (a, "2026-06-01"),
                "2026-08-01": (b, "2026-09-01"),
                "2026-11-01": (c, "2026-12-01"),
            }

        data = {"PCEPILFE": profile(100, 100.5, 102), "CPILFESL": profile(100, 101.5, 102)}
        e = env.Evidence(data, "2026-12-31")
        self.assertEqual(e.inflation()["label"], "核心通胀分化")
        self.assertAlmostEqual(
            e.inflation()["facts"][0]["value"], 100 * ((102 / 100.5) ** 4 - 1), places=5
        )
        del data["PCEPILFE"]["2026-08-01"]
        self.assertIsNone(e.inflation()["facts"][0]["value"])
        self.assertEqual(e.inflation()["label"], "核心趋势待补")

    def test_volatility_and_rate_decomposition_intersect_dates(self):
        data = {}
        for code, start, step in [
            ("DGS10", 3, 0.01),
            ("DFII10", 1.2, 0.005),
            ("T10YIE", 1.8, 0.005),
        ]:
            data[code] = {
                economy.day("2026-11-30", i): (start + step * i, "2026-12-25") for i in range(21)
            }
        data["DGS10"]["2026-12-21"] = (9.0, "2026-12-25")
        data["VIXCLS"] = {"2026-12-20": (17, "2026-12-21"), "2026-12-21": (25, "2026-12-22")}
        data["VXVCLS"] = {"2026-12-20": (20, "2026-12-21")}
        e = env.Evidence(data, "2026-12-26")
        self.assertEqual([r["value"] for r in signals.rate_attribution(e)], [20.0, 10.0, 10.0])
        gap = signals.matched(e, "VIXCLS", "VXVCLS", "gap")
        self.assertEqual((gap["value"], gap["date"]), (-3, "2026-12-20"))

    def test_withdrawals_missing_weeks_and_stale_levels_do_not_vote(self):
        claims = {
            "ICSA": {
                "2026-12-26": (100, "2026-12-29"),
                "2026-12-19": (102, "2026-12-25"),
                "2026-12-05": (99, "2026-12-13"),
                "2026-11-28": (110, "2026-12-04"),
            },
            "DGS10": {"2026-11-28": (4.0, "2026-11-28")},
        }
        e = env.Evidence(claims, "2026-12-31")
        self.assertIsNone(e.rolling("ICSA", "test", 4, "人", 0.25, weekly=True)["value"])
        self.assertEqual(e.level("DGS10")["status"], "过期")
        self.assertIsNone(e.level("DGS10")["value"])
        claims["ICSA"]["2026-12-12"] = (103, "2026-12-17")
        self.assertEqual(e.rolling("ICSA", "test", 4, "人", 0.25, weekly=True)["value"], 101.0)

    def test_disagreement_and_sensitivity_withhold_regime_confirmation(self):
        estimate = {
            "probability": 0.12,
            "previous": 0.05,
            "leaveOneOut": {"PAYEMS": 0.58, "INDPRO": 0.12},
        }
        b = {"covered": 5, "up": 4, "down": 1}
        self.assertEqual(env.describe(estimate, b)[:2], ("方向敏感", False))
        estimate["leaveOneOut"]["PAYEMS"] = 0.3
        self.assertTrue(env.describe(estimate, b)[1])
        estimate["previous"] = 0.8
        self.assertEqual(env.describe(estimate, b)[:2], ("扩张待确认", False))
        estimate["previous"] = 0.1
        self.assertEqual(env.describe(estimate, dict(b, up=2, down=3))[:2], ("证据分化", False))

    def test_empty_and_sparse_inputs_are_not_fabricated(self):
        result = env.build({}, "2005-01-10", live=False)
        self.assertFalse(any(s["state"] == "符合" for s in result["scenarios"]))
        self.assertEqual(len(result["scenarios"]), 8)
        self.assertEqual(len(result["priorities"]), 20)
        self.assertTrue(all(r["text"] is None for r in result["priorities"]))
        self.assertFalse(result["head"]["confirmed"])
        self.assertIsNone(result["head"]["probability"])
        self.assertIsNone(result["curve"])
        self.assertEqual(len(result["axes"]), 16)
        self.assertTrue(all(r["covered"] == 0 for r in result["axes"]))
        json.dumps(result, allow_nan=False)

    def test_published_head_and_versioned_capture_are_consistent(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(engine, "ROOT", Path(folder)):
            report = env.build({}, "2005-01-20", live=False)
            with self.assertRaises(ValueError):
                archive.publish(engine, report)
            report = env.build({}, "2005-01-20", live=True)
            archive.publish(engine, report)
            with contextlib.closing(engine.db()) as db:
                raw = db.execute(
                    "select body from cache where id glob 'macro:state:v1:*'"
                ).fetchone()
            self.assertEqual(json.loads(raw[0]), engine.cached(archive.REPORT)[1]["head"])

    def test_all_registered_series_have_declared_sources(self):
        self.assertEqual(len(set(archive.CODES)), len(archive.CODES))
        self.assertEqual(set(archive.CODES) - set(economy.CAT), {"USREC"})
        self.assertIn("DGS10", archive.DAILY)
        self.assertIn("VXVCLS", archive.DAILY)
        self.assertNotEqual(set(assets.DOLLAR), {"DTWEXBGS"})
        self.assertEqual(len(assets.DOLLAR), 6)
        self.assertTrue(set(assets.DOLLAR).issubset(archive.DAILY))
        self.assertTrue(math.isclose(sum(abs(w) for w in assets.DOLLAR.values()), 1.0))

    def test_known_future_interest_rate_is_not_rendered(self):
        class Cache:
            @staticmethod
            def cached(k):
                if k == "fred:IORB":
                    return 1, dict(rows=[["2026-11-01", 4.0], ["2027-02-01", 5.0]])
                return 0, None

        now = dt.datetime(2027, 1, 1, tzinfo=dt.UTC).timestamp()
        with patch.object(releases.time, "time", return_value=now):
            rows = releases.board({}, Cache())["snapshots"]["IORB"]["rows"]
        self.assertEqual(rows, [["2026-11-01", 4.0]])


if __name__ == "__main__":
    unittest.main()
