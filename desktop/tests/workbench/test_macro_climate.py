"""Macro states in the workstation are local captures, never hindsight ALFRED reports."""

import datetime as dt
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research" / "integrated"))
sys.path.insert(1, str(Path(__file__).resolve().parents[2] / "research"))
from common import Store
import desktop_inputs
import regime
import agent_factors
import chat_planner

T = dt.datetime.fromisoformat("2026-12-30T20:30:00+00:00")
AT = T.isoformat()
TS = int(T.timestamp())
HEAD = dict(
    version=1,
    at=TS,
    live=True,
    asof="2026-12-30",
    period="2026-11-01",
    probability=0.04,
    inputs=["PAYEMS", "INDPRO", "W875RX1", "CE16OV"],
    label="扩张占优",
    confirmed=True,
    stale=False,
    warnings=["观察"],
    markets=[dict(code="DXY", name="美元指数", date="2026-12-30", value=104, unit="点")],
    future={"probability": 0.95},
    axes=[dict(key="prices", name="通胀", label="核心 PCE 放缓")],
)


class Climate(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.e = SimpleNamespace(ROOT=Path(folder.name))
        self.store = Store(str(self.e.ROOT / "Integrated"))
        self.addCleanup(self.store.db.close)
        self.db = sqlite3.connect(self.e.ROOT / "research.sqlite")
        self.addCleanup(self.db.close)
        self.db.execute("create table cache(id text primary key,ts integer,body text)")
        self.write(HEAD)

    def write(self, head):
        with self.db:
            self.db.execute(
                "insert or replace into cache values(?,?,?)",
                ("macro:state:v1:" + str(head["at"]), head["at"], json.dumps(head)),
            )

    def test_available_at_gate_and_daily_staleness(self):
        pre = (T - dt.timedelta(seconds=1)).isoformat()
        desktop_inputs.sync_climate(self.store, self.db, pre)
        self.assertIsNone(regime.climate(self.store, pre))
        self.assertIsNone(regime.shared_climate(self.store, pre, self.e))
        direct = regime.shared_climate(self.store, AT, self.e)
        self.assertEqual(direct["available"], AT)
        self.assertIn("DXY 估算", regime.market_note(direct))
        desktop_inputs.sync_climate(self.store, self.db, AT)
        self.assertIsNone(regime.climate(self.store, pre))
        self.assertEqual(regime.climate(self.store, AT), direct)
        expired = regime.climate(self.store, (T + dt.timedelta(hours=37)).isoformat())
        self.assertTrue(expired["stale"])
        self.assertIsNone(regime.climate_factor(expired)["score"])

    def test_spot_quotes_expire_independently_of_the_macro_report(self):
        spot = dict(
            code="XAU",
            name="黄金现货",
            value=2000,
            unit="美元/盎司",
            date="2026-12-30",
            observed=TS,
        )
        data = dict(HEAD, markets=[spot, *HEAD["markets"]])
        self.assertIn("黄金现货", regime.market_note(regime.climate_at(data, AT, AT)))
        one_hour_later = (T + dt.timedelta(seconds=3601)).isoformat()
        view = regime.climate_at(data, AT, one_hour_later)
        self.assertFalse(view["stale"])
        self.assertNotIn("黄金现货", regime.market_note(view))
        self.assertIn("DXY", regime.market_note(view))
        self.assertEqual(data["markets"][0], spot)

    def test_risk_mapping_uses_only_confirmed_activity(self):
        view = dict(HEAD, available=AT)
        f = regime.climate_factor(view)
        self.assertEqual(f["score"], -0.04)
        self.assertEqual(f["confidence"], 0.8)
        for bad in [dict(confirmed=False), dict(stale=True), dict(probability=None)]:
            self.assertIsNone(regime.climate_factor(dict(view, **bad))["score"])
        self.assertEqual(f, regime.climate_factor(dict(view, future={"probability": 0.0})))

    def test_agent_and_memory_keep_market_score_separate(self):
        desktop_inputs.sync_climate(self.store, self.db, AT)
        panel = regime.inputs(self.store, "SPY", AT, {})
        self.assertIsNone(panel["factor"]["score"])
        self.assertEqual(panel["environment"]["通胀"], "核心 PCE 放缓")
        actual = agent_factors.environment(self.store, AT, {}, remember=True)
        self.assertEqual(actual["score"], -0.04)
        state = regime.remembered_states(self.store, AT)[0]
        self.assertEqual(state["value"]["climate"]["probability"], 0.04)
        self.assertIsNone(state["value"]["marketFactor"]["score"])
        self.assertEqual(state["available_at"], AT)
        self.assertFalse(
            regime.remembered_states(self.store, (T - dt.timedelta(seconds=1)).isoformat())
        )

    def test_replay_cannot_be_injected_as_a_live_state(self):
        with self.db:
            self.db.execute("delete from cache")
        self.write(dict(HEAD, live=False))
        desktop_inputs.sync_climate(self.store, self.db, AT)
        self.assertIsNone(regime.shared_climate(self.store, AT, self.e))
        self.write(dict(HEAD, asof="2027-01-01"))
        desktop_inputs.sync_climate(self.store, self.db, AT)
        self.assertIsNone(regime.climate(self.store, AT))

    def test_natural_language_navigation_uses_persistent_page_identifier(self):
        for query in ("打开宏观环境", "进入宏观周期"):
            self.assertEqual(
                chat_planner._command(query), [{"tool": "打开", "args": {"page": "宏观周期"}}]
            )


if __name__ == "__main__":
    unittest.main()
