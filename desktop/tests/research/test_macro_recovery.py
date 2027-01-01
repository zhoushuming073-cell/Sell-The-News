"""No production databases or network. Exercise retries against a temporary ledger."""

import contextlib
import datetime as dt
import json
import sys
import tempfile
import unittest
from email.utils import format_datetime
from pathlib import Path
from unittest.mock import Mock, patch

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research"))
import economy
import engine
import macro_archive as archive
import macro_environment as environment
import releases

TODAY = dt.date(2026, 12, 31)
NOW = int(dt.datetime(2026, 12, 31, 15, 0, tzinfo=dt.UTC).timestamp())
CODES = ("PAYEMS", "INDPRO", "CE16OV", "GS10", "GS3M", "DFF")


def report(at, probability=0.21):
    return dict(
        head=dict(
            at=at,
            live=True,
            partial=False,
            stale=False,
            probability=probability,
            asof=str(TODAY),
            label="测例",
        ),
        prices=[dict(code="GOLD")],
        sources=[],
        priorities=[],
        audit=dict(history=[42]),
    )


def archived(code, stamp=NOW):
    return dict(
        code=code,
        since="2005-01-01",
        through=str(TODAY),
        at=stamp,
        edition="v1",
        rows=[["2026-11-01", "2026-12-04", "9999-12-31", 42.0]],
    )


class TemporaryLedger(unittest.TestCase):
    def setUp(self):
        self.clock = NOW
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        folder = stack.enter_context(tempfile.TemporaryDirectory())
        stack.enter_context(patch.object(engine, "ROOT", Path(folder)))
        stack.enter_context(patch.object(economy, "today", return_value=TODAY))
        stack.enter_context(patch.object(archive.time, "time", side_effect=lambda: self.clock))
        stack.enter_context(patch.object(archive, "CODES", CODES))
        stack.enter_context(patch.object(archive, "context", return_value={}))
        stack.enter_context(
            patch.object(
                requests.Session, "request", side_effect=AssertionError("network prohibited")
            )
        )
        self.download = stack.enter_context(patch.object(archive, "download"))
        self.download.side_effect = self.success
        self.build = stack.enter_context(patch.object(environment, "build"))
        self.build.side_effect = lambda *args, **kw: report(self.clock)
        self.editions = {k: "v1" for k in CODES}

    def success(self, _session, _key, code, _end, _edition):
        return archived(code, self.clock)

    def refresh(self, force=False):
        return archive.refresh(engine, "no-key", self.editions, force=force)


class RecoveryTests(TemporaryLedger):
    def test_timeout_breaker_preserves_last_report_and_marks_memory_invalid(self):
        self.clock = NOW - 3600
        original = report(self.clock)
        archive.publish(engine, original)
        self.clock = NOW
        self.download.side_effect = requests.Timeout("never-log-a-provider-url")
        self.refresh()
        self.assertEqual(self.download.call_count, 3)
        self.build.assert_not_called()
        state = archive.progress(engine)
        self.assertTrue(state["error"] and state["outage"])
        self.assertEqual(len(state["retry"]), len(CODES))
        self.assertNotIn("never-log", json.dumps(state))
        current = engine.cached(archive.REPORT)[1]
        self.assertEqual(current["audit"], original["audit"])
        self.assertTrue(current["head"]["stale"])
        self.assertEqual(current["head"]["at"], NOW - 3600)
        self.assertEqual(current["head"]["probability"], original["head"]["probability"])
        # Invalidity is a new timestamped marker. The original remains readable.
        prior = engine.cached("macro:state:v1:" + str(NOW - 3600))[1]
        newest = engine.cached("macro:state:v1:" + str(NOW))[1]
        self.assertFalse(prior["stale"])
        self.assertTrue(newest["stale"])
        self.assertEqual(newest["at"], prior["at"])
        self.assertFalse(self.refresh())
        self.assertEqual(self.download.call_count, 3)
        self.download.side_effect = self.success
        self.clock += 1
        self.assertTrue(self.refresh(force=True))
        self.assertFalse(archive.latest(engine)["stale"])
        self.assertEqual(archive.progress(engine)["retry"], [])

    def test_rate_limit_stops_immediately_and_honors_retry_after(self):
        self.download.side_effect = releases.FredUnavailable(429, 123)
        self.refresh()
        self.assertEqual(self.download.call_count, 1)
        self.assertIsNone(engine.cached(archive.REPORT)[1])
        state = archive.progress(engine)
        self.assertEqual(state["retryAt"], NOW + 123)
        self.clock += 122
        self.assertFalse(self.refresh(force=True))
        self.assertEqual(self.download.call_count, 1)
        self.clock += 1
        self.download.side_effect = self.success
        self.assertTrue(self.refresh())
        self.assertEqual(self.download.call_count, 1 + len(CODES))
        self.assertFalse(archive.progress(engine).get("error"))

    def test_repeated_server_errors_back_off_and_recover_without_full_replay(self):
        bad = releases.FredUnavailable(503)
        self.download.side_effect = [archived(CODES[0]), bad, bad, bad]
        self.refresh()
        self.assertNotIn(CODES[0], archive.progress(engine)["retry"])
        self.assertEqual(archive.progress(engine)["retryAt"], NOW + 60)
        self.download.side_effect = bad
        for seconds in (120, 240, 480, 900, 900):
            self.clock = archive.progress(engine)["retryAt"]
            self.refresh()
            self.assertEqual(archive.progress(engine)["retryAt"], self.clock + seconds)
        self.download.reset_mock()
        self.clock = archive.progress(engine)["retryAt"]
        self.download.side_effect = self.success
        self.refresh()
        self.assertEqual([c.args[2] for c in self.download.call_args_list], list(CODES[1:]))
        self.assertEqual(archive.progress(engine)["failed"], [])

    def test_parser_failure_isolated_and_interrupts_transport_streak(self):
        parse = requests.exceptions.JSONDecodeError("invalid", "not-json", 0)
        self.download.side_effect = [
            requests.ConnectionError(),
            requests.Timeout(),
            parse,
            requests.Timeout(),
            requests.ConnectionError(),
            archived(CODES[-1]),
        ]
        self.refresh()
        self.assertEqual(self.download.call_count, len(CODES))
        status = archive.progress(engine)
        self.assertFalse(status.get("outage"))
        self.assertEqual(status["failed"], list(CODES[:-1]))
        self.assertEqual(self.build.call_args.kwargs["failed"], list(CODES[:-1]))
        self.assertEqual(set(self.build.call_args.args[0]), {CODES[-1]})

    def test_failed_single_edition_retries_even_inside_the_cache_ttl(self):
        for code in CODES:
            archive.save(engine, code, archived(code, NOW - 601))

        def malformed(*args):
            if args[2] == "GS3M":
                raise ValueError("bad value")
            return self.success(*args)

        self.download.side_effect = malformed
        self.refresh(force=True)
        self.assertEqual(archive.progress(engine)["failed"], ["GS3M"])
        self.assertFalse(archive.progress(engine).get("outage"))
        self.assertEqual(self.build.call_args.kwargs["failed"], ["GS3M"])
        self.download.side_effect = self.success
        self.download.reset_mock()
        self.clock += 1
        self.refresh()
        self.assertEqual([c.args[2] for c in self.download.call_args_list], ["GS3M"])

    def test_broken_core_never_substitutes_an_empty_estimate(self):
        archive.publish(engine, report(NOW))
        self.download.side_effect = [ValueError("missing")] + [archived(c) for c in CODES[1:]]
        self.build.side_effect = lambda *a, **kw: report(self.clock, None)
        self.refresh()
        self.assertTrue(archive.latest(engine)["stale"])
        self.assertEqual(archive.latest(engine)["probability"], 0.21)
        self.assertFalse(archive.progress(engine).get("outage"))
        self.assertTrue(engine.cached("macro:state:v1:" + str(NOW))[1]["stale"])

    def test_nothing_to_publish_after_cold_start_data_errors(self):
        self.download.side_effect = ValueError("one bad payload")
        self.refresh()
        self.assertEqual(self.download.call_count, len(CODES))
        self.assertIsNone(archive.latest(engine))
        self.assertFalse(archive.progress(engine).get("outage"))
        self.assertTrue(archive.progress(engine)["error"])

    def _run_monitor(self, *, manual, status):
        class Stop(BaseException):
            pass

        starts = []

        def deliver(*args):
            starts.append(self.clock)
            if self.clock == NOW:
                if status == 429:
                    raise releases.FredUnavailable(429, 75)
                raise requests.Timeout()
            return self.success(*args)

        self.download.side_effect = deliver

        def advance(seconds):
            self.clock += seconds
            if self.clock == NOW + 5:
                if manual:
                    engine.store(archive.REQUEST, True)
                else:
                    # An unrelated FRED edition must not bypass an active pause.
                    engine.store("fred:PAYEMS", {"updated": "changed"})
            if self.build.called:
                raise Stop()
            self.assertLess(self.clock, NOW + 240, "scheduler did not recover")

        with (
            patch.object(economy, "key", return_value="fake"),
            patch.object(archive.macro_assets, "snapshot", return_value={}),
            patch.object(archive.time, "sleep", side_effect=advance),
            self.assertRaises(Stop),
        ):
            archive.monitor(engine)
        self.assertFalse(archive.progress(engine).get("outage"))
        return min(t for t in starts if t > NOW) - NOW

    def test_scheduler_automatically_probes_after_cooldown(self):
        self.assertEqual(self._run_monitor(manual=False, status=503), 60)

    def test_explicit_retry_wakes_scheduler_early(self):
        self.assertEqual(self._run_monitor(manual=True, status=503), 5)

    def test_explicit_retry_queues_until_provider_releases_limit(self):
        self.assertEqual(self._run_monitor(manual=True, status=429), 75)

    def test_staleness_on_read_does_not_reset_original_capture(self):
        original = report(NOW)
        archive.publish(engine, original)
        self.clock = NOW + 36 * 3600 + 1
        self.assertTrue(archive.latest(engine)["stale"])
        self.assertEqual(engine.cached(archive.REPORT)[1], original)


class ProviderTests(unittest.TestCase):
    def test_status_and_wait_parsing_without_exposing_url(self):
        date = format_datetime(dt.datetime.fromtimestamp(NOW + 131, dt.UTC), usegmt=True)
        with patch.object(releases.time, "time", return_value=NOW):
            self.assertEqual(releases.retry_seconds(date), 131)
            self.assertEqual(releases.retry_seconds("7200"), 3600)
            self.assertEqual(releases.retry_seconds(None), 0)
            self.assertEqual(releases.retry_seconds("bad"), 0)
        for status in (429, 500, 503):
            with (
                patch.object(releases, "_fred_next", 0.0),
                patch.object(releases, "_fred_paused", 0.0),
            ):
                session = Mock()
                session.get.return_value.status_code = status
                session.get.return_value.headers = {"Retry-After": "121"}
                with self.assertRaises(releases.FredUnavailable) as caught:
                    releases.fred(session, "unit-test-secret", "series")
                self.assertEqual(caught.exception.status_code, status)
                self.assertNotIn("unit-test-secret", str(caught.exception))
                if status == 429:
                    with self.assertRaises(releases.FredUnavailable):
                        releases.fred(session, "unit-test-secret", "series")
                    session.get.assert_called_once()


class EffectiveDateTests(TemporaryLedger):
    def test_cache_hit_and_offline_fallback_hide_future_even_when_unsorted(self):
        obj = dict(
            code="IORB",
            rows=[
                ["2026-12-30", 4.0],
                ["2027-01-04", 5.0],
                ["2026-12-31", 4.2],
            ],
        )
        engine.store("fred:IORB", obj)
        expected = [obj["rows"][0], obj["rows"][2]]
        self.assertEqual(economy.load(engine, "IORB")["rows"], expected)
        with patch.object(economy, "key", side_effect=ValueError("offline")):
            fallback = economy.load(engine, "IORB", force=True)
        self.assertTrue(fallback["stale"])
        self.assertEqual(fallback["rows"], expected)
        self.assertEqual(releases.board({}, engine)["snapshots"]["IORB"]["rows"], expected)
        self.assertEqual(engine.cached("fred:IORB")[1], obj)

    def test_future_only_never_becomes_an_empty_or_future_success(self):
        engine.store("fred:IORB", dict(code="IORB", rows=[["2027-01-04", 5.0]]))
        with patch.object(economy, "key", side_effect=ValueError("offline")):
            with self.assertRaises(engine.Problem):
                economy.load(engine, "IORB")
        self.assertNotIn("IORB", releases.board({}, engine)["snapshots"])

    def test_unchanged_metadata_and_effective_rate_roll(self):
        info = dict(
            title="IORB",
            units="Percent",
            frequency="Daily",
            last_updated="2026-12-30 10:30:00-06",
        )
        prior = dict(
            code="IORB",
            rows=[["2026-12-30", 4.0], ["2027-01-04", 5]],
            updated=info["last_updated"],
            seasonal="NSA",
        )
        engine.store("fred:IORB", prior)
        with patch.object(releases, "fred", return_value=dict(seriess=[info])):
            self.assertEqual(releases.update(engine, "", "IORB")["rows"], [["2026-12-30", 4]])
        info["observation_end"] = "2027-01-04"
        payload = dict(
            count=2,
            observations=[
                dict(date="2026-12-31", value="4.1"),
                dict(date="2027-01-04", value="5"),
            ],
        )
        with patch.object(releases, "fred", side_effect=[dict(seriess=[info]), payload]):
            updated = releases.update(engine, "", "IORB")
        self.assertEqual(updated["rows"], [["2026-12-31", 4.1]])

    def test_pmi_announcement_time_is_independent_of_observation_month(self):
        obj = dict(
            code="ISM_PMI",
            reports={
                "2026-10-01": [49, NOW - 86400, "old"],
                "2026-11-01": [52, NOW + 60, "not-yet-released"],
            },
            rows=[["2026-10-01", 49], ["2026-11-01", 52]],
        )
        engine.store("fred:ISM_PMI", obj)
        known = economy.load(engine, "ISM_PMI")
        self.assertEqual(known["rows"], [["2026-10-01", 49]])
        self.assertEqual(known["url"], "old")
        self.assertNotIn("2026-11-01", known["reports"])


if __name__ == "__main__":
    unittest.main()
