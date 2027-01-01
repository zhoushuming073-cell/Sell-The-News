"""Exercise the actual public operation dispatcher without touching personal reviews."""

import hashlib
import json
import sqlite3
import struct
import tempfile
import unittest
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from channels import index, worker


def example(path):
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript(index.SCHEMA)
        days = [(date(2024, 1, 1) + timedelta(days=t)).isoformat() for t in range(110)]
        width = 12
        db.executemany(
            "insert into metadata values(?,?)",
            [
                (k, json.dumps(v))
                for k, v in {
                    "created": "fixture",
                    "revision": "sealed",
                    "source": "test",
                    "market": False,
                    "priceAdjustment": "all",
                }.items()
            ],
        )
        fields = [r[1] for r in db.execute("pragma table_info(signals)")]
        db.executemany(
            "insert into sessions values(?,?,0,0,?)",
            [(d, width, width) for d in days[60:]],
        )
        for i in range(40):
            name = "S" + str(i)
            db.execute("insert into names values(?,?)", (name, name))
            db.executemany(
                "insert into prices values(?,?,?,?,?,?,?)",
                [(name, d, 110.0, 120, 90.0, 105.0, 100000) for d in days],
            )
            for t, d in enumerate(days[60:]):
                data = {
                    "day": d,
                    "symbol": name,
                    "n_bars": 60,
                    "v0": "up",
                    "close": 105.0,
                    "v0_lo0": 94.0,
                    "v0_lo": 100.0,
                    "v0_hi0": 114.0,
                    "v0_hi": 120.0,
                    "v0_close_pos": 0.25,
                    "v0_score": 80.0,
                    "v18_side": "up",
                    "v18_quality": 0.8,
                    "v18_pass": 1,
                    "v18_signal": 1,
                    "v18_first": int(not t),
                    "v18_lo": 98,
                    "v18_mid": 110,
                    "v18_hi": 122,
                    "v18_slope": 0.0,
                    "v18_failed": 0.1,
                    "v18_hit": 0.8,
                    "v18_brief": 0.1,
                    "v19_shape": 78.0,
                    "v19_entry": 77.5,
                    "v19_signal": int(i < 22),
                    "v19_first": int(not t and i < 22),
                    "asset_id": name,
                    "kind": "fixed",
                    "beta": 2.35,
                    "profile": struct.pack("<26f", *[0.08 + i * 0.002] * 26),
                }
                db.execute(
                    "insert into signals values(" + ",".join("?" for _ in fields) + ")",
                    [data.get(k) for k in fields],
                )
        db.execute("update sessions set scanned=40,raw_count=40")
        return days[60:]


class LearningTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.root = self.home / "Reversal/v7"
        self.root.mkdir(parents=True)
        self.path = self.root / "signals.sqlite"
        self.days = example(self.path)
        self.prefix = {"day": self.days[6], "symbol": "S0", "pool": "fixed"}
        self.original = hashlib.sha256(self.path.read_bytes()).hexdigest()

    def tearDown(self):
        self.assertEqual(
            self.original, hashlib.sha256(self.path.read_bytes()).hexdigest()
        )

    def call(self, op, **d):
        return worker.request(self.home, {**self.prefix, **d, "version": 7, "op": op})

    def apply(self, card, doc, op="save", **overrides):
        p = {
            "symbol": card["symbol"],
            "day": card["day"],
            "stamp": card["stamp"],
            "rev": card["review"]["id"],
            "doc": doc,
            "request": str(uuid4()),
            "blind": not card["model"],
        }
        return self.call(op, **{**p, **overrides})

    def test_card_deck_does_not_disclose(self):
        a = self.call("board", filter="daily")
        self.assertEqual(len(a["rows"]), 10)
        self.assertEqual(len({r["symbol"] for r in a["rows"]}), 10)
        name = a["rows"][0]["symbol"]
        card = self.call("card", blind=True, symbol=name)
        self.assertFalse(
            card["model"] or card["personal"] or card["future"] or card["outcome"]
        )
        self.assertEqual(card["bars"][-1]["date"], self.prefix["day"])
        self.assertEqual(set(a["rows"][0]), {"symbol", "done"})
        with self.assertRaisesRegex(ValueError, "先保存"):
            self.call("reveal", symbol=name)
        saved = self.apply(card, {"tags": ["完美箱体"]})
        self.assertFalse(saved["related"] or saved["before"] or saved["personal"])
        b = self.call("board", filter="daily")
        self.assertEqual(
            [r["symbol"] for r in a["rows"]], [r["symbol"] for r in b["rows"]]
        )
        self.assertEqual(b["completed"], 1)
        self.assertEqual(self.call("center")["blind"], 1)

    def test_direct_learning_undo_and_separation(self):
        card = self.call("card")
        result = self.apply(card, {"tags": ["通道太窄"]})
        self.assertLess(result["personal"]["shape"], result["before"]["shape"])
        self.assertEqual(result["personal"]["entry"], result["before"]["entry"])
        similar = result["related"][0]
        other = self.call("card", symbol=similar["symbol"])
        self.assertAlmostEqual(other["personal"]["shape"], similar["new"])
        self.assertEqual(self.call("switch", mode="base")["mode"], "base")
        base = self.call("card")
        self.assertAlmostEqual(base["personal"]["shape"], base["model"]["shape"])
        self.call("switch", mode="live")
        undo = self.apply(self.call("card"), {}, "undo")
        self.assertFalse(undo["review"]["doc"] or undo["review"]["canUndo"])
        self.assertEqual(undo["personal"], result["before"])
        self.assertEqual(
            self.call("card", symbol=similar["symbol"])["personal"]["shape"],
            similar["old"],
        )
        self.assertEqual(self.call("center")["state"]["total"], 0)
        self.assertFalse(self.call("rounds", start=self.days[0])["rows"][-1]["done"])

    def test_missed_channel_can_be_taught_without_manufacturing_a_signal(self):
        other = self.root / "market.sqlite"
        other.write_bytes(self.path.read_bytes())
        with closing(sqlite3.connect(other)) as db, db:
            db.execute("""update signals set v0='absent',v0_lo=null,v0_hi=null,
              v18_side=null,v18_pass=0,v18_signal=0,v19_shape=null,v19_entry=null,
              v19_signal=0 where symbol in ('S0','S1')""")
        to_check = self.call("card", pool="market")
        a = self.apply(to_check, {"shape": 91, "entry": 15}, pool="market")
        self.assertEqual(a["state"]["examples"], {"无通道形态": 1, "无通道位置": 1})
        b = self.call("card", symbol="S1", pool="market")
        self.assertGreater(b["personal"]["structure"], 0)
        self.assertLess(b["personal"]["timing"], 0)
        self.assertIsNone(b["personal"]["shape"])
        self.assertFalse(b["model"]["s18"] or b["model"]["s19"])
        remote = self.call("card", symbol="S2", pool="market")
        self.assertEqual(remote["personal"]["shape"], remote["model"]["shape"])
        self.assertEqual(remote["personal"]["entry"], remote["model"]["entry"])

    def test_incomplete_no_defaults_conflict_stale_bar(self):
        c = self.call("card")
        with self.assertRaisesRegex(ValueError, "行情或模型"):
            self.apply(c, {}, stamp="stale")
        for x in [
            {"tags": ["短破收回"]},
            {"tags": ["通道太窄", "宽度合适"]},
            {"entry": -2},
            {"entry": float("nan")},
            {"shape": True},
            {"drawing": {"buys": [{"date": "2099-01-01"}]}},
        ]:
            with self.assertRaises(ValueError):
                self.apply(c, x)
        blank = self.apply(
            c, {"decision": "skip", "note": "暂不确定"}, request="unique-001"
        )
        self.assertEqual(blank["state"]["total"], 0)
        self.assertNotIn("entry", blank["review"]["doc"])
        same = self.apply(c, blank["review"]["doc"], request="unique-001")
        self.assertEqual(same["review"]["id"], blank["review"]["id"])
        with self.assertRaisesRegex(ValueError, "别处修改"):
            self.apply(c, {"shape": 0})
        new = self.apply(self.call("card"), {"entry": 0})
        self.assertEqual(new["review"]["doc"], {"entry": 0})
        self.assertEqual(new["state"]["examples"], {"下沿改分": 1})

    def test_after_view_cannot_relabel_the_signal(self):
        c = self.call("card", blind=True)
        original = self.apply(c, {"tags": ["震荡不足"]})
        follow = self.call("reveal")
        self.assertEqual(len(follow["future"]), 10)
        self.assertEqual(len(follow["trail"]), 10)
        self.assertEqual(follow["trail"][0]["date"], follow["future"][0]["date"])
        self.assertIsNone(follow["trail"][0]["outcome"]["v18"]["failed"])
        self.assertEqual(follow["trail"][-1]["outcome"], follow["outcome"])
        self.assertEqual(self.call("center")["blind"], 1)
        self.assertTrue(follow["outcome"]["v18"]["blocked"])
        later = self.apply(
            follow, {"shape": 100, "entry": 100, "tags": ["完美箱体", "持续失效"]}
        )
        self.assertEqual(later["review"]["blind_id"], original["review"]["id"])
        self.assertEqual(later["state"]["examples"], {"往返": 1, "后续": 1})
        self.assertLess(later["personal"]["risk"], 0)
        self.assertEqual(follow["personal"]["shape"], later["personal"]["shape"])
        other = self.call("card", blind=True)
        self.assertEqual(other["review"]["seen"], 10)
        self.assertFalse(other["future"])
        undo = self.apply(other, {}, "undo")
        self.assertEqual(undo["state"]["examples"], {"往返": 1})
        redo = self.apply(self.call("card"), {}, "undo")
        self.assertEqual(redo["state"]["examples"], {})
        self.assertEqual(redo["review"]["seen"], 10)

    def test_independent_tags_direction_and_geometry(self):
        self.call("tag", name="回踩过快", skill="买点", sign=-1)
        self.call("tag", name="记一笔", skill="形态", sign=0)
        x = self.apply(self.call("card"), {"tags": ["回踩过快", "记一笔"]})
        self.assertEqual(x["state"]["examples"], {"买点": 1})
        self.assertLess(x["personal"]["entry"], x["before"]["entry"])
        self.assertEqual(x["personal"]["shape"], x["before"]["shape"])
        c = self.call("card")
        line = {"start": c["bars"][-40]["date"], "end": c["day"], "a": 97, "b": 102}
        y = self.apply(
            c,
            {
                "direction": "up",
                "drawing": {"lower": line, "buys": [{"date": c["day"]}]},
            },
        )
        self.assertEqual(
            y["state"]["examples"], {"方向": 1, "判定": 1, "下轨修正": 1, "标记": 1}
        )
        self.assertGreater(y["personal"]["lower"], 0)
        self.assertGreater(y["personal"]["direction"], 0)
        self.assertNotIn("score", y["review"]["doc"]["drawing"]["buys"][0])

    def test_candidate_validation_reversible_and_notes_do_not_retrain(self):
        self.call("auto", on=False)
        for i in range(36):
            c = self.call("card", day=self.days[i], symbol="S" + str(i), blind=True)
            self.apply(c, {"tags": ["通道太窄", "买点太高"]})
        self.assertEqual(self.call("center")["state"]["pending"], 36)
        self.call("train", manual=False)
        self.assertEqual(self.call("center")["versions"], [])
        self.call("auto", on=True)
        self.call("train", manual=False)
        center = self.call("center")
        self.assertEqual(center["state"]["pending"], 0)
        self.assertEqual(center["state"]["mode"], "live")
        release = center["versions"][0]
        self.assertEqual(release["state"], "passed")
        self.assertGreaterEqual(release["report"]["宽度"]["tested"], 8)
        self.assertTrue(release["report"]["宽度"]["examples"])
        self.assertEqual(len(release["digest"]), 64)
        with closing(sqlite3.connect(self.root / "feedback.sqlite")) as db:
            body = db.execute(
                "select details from training_manifest where version=?",
                (release["id"],),
            ).fetchone()[0]
            self.assertEqual(
                hashlib.sha256(body.encode()).hexdigest(), release["digest"]
            )
            task = json.loads(body)["tasks"]["宽度"]
            self.assertTrue(set(task["fit"]).isdisjoint(task["test"]))
            self.assertEqual(len(task["test"]), release["report"]["宽度"]["tested"])
            self.assertEqual(
                db.execute(
                    "select count(*) from observations where market_revision='sealed'"
                ).fetchone()[0],
                36,
            )
        self.call("switch", mode=release["id"])
        new = self.call("card", symbol="S39")
        self.assertLess(new["personal"]["entry"], new["model"]["entry"])
        self.call("switch", mode="base")
        self.assertEqual(
            self.call("card", symbol="S39")["personal"]["entry"], new["model"]["entry"]
        )
        c = self.call("card", day=self.days[2], symbol="S2")
        self.assertEqual(
            self.apply(c, dict(c["review"]["doc"], note="补充文字"))["state"][
                "pending"
            ],
            0,
        )
        self.assertEqual(
            self.apply(
                self.call("card", day=self.days[2], symbol="S2"), {"decision": "keep"}
            )["state"]["pending"],
            1,
        )

    def test_small_candidate_not_selectable(self):
        self.apply(self.call("card"), {"tags": ["有效支撑"]})
        self.call("train")
        release = self.call("center")["versions"][0]
        self.assertEqual(release["state"], "few")
        with self.assertRaisesRegex(ValueError, "没有通过"):
            self.call("switch", mode=release["id"])
        self.assertEqual(self.call("info")["state"]["mode"], "live")

    def test_trade_result_is_never_an_independent_vote(self):
        c = self.call("card", fromReport=True)
        self.assertTrue(c["review"]["report"])
        self.assertFalse(c["future"])
        with self.assertRaisesRegex(ValueError, "完整 10 个交易日"):
            self.apply(c, {"tags": ["持续失效"]})
        self.assertEqual(self.call("reveal")["review"]["seen"], 10)
        hidden = self.call("card", blind=True)
        self.assertTrue(hidden["review"]["report"])
        self.assertIsNone(hidden["model"])
        after = self.apply(hidden, {"tags": ["通道太窄", "持续失效"]})
        self.assertEqual(after["state"]["examples"], {"后续": 1})
        self.assertEqual(self.call("center")["blind"], 0)

    def test_complete_local_backup_and_search(self):
        downloads = self.home / "Downloads"
        downloads.mkdir()
        for i in range(103):
            c = self.call("card", blind=True)
            self.apply(c, {"note": f"箱体复核 {i}"})
        self.assertEqual(len(self.call("center")["history"]), 100)
        page = self.call("records", text="箱体", offset=100)
        self.assertEqual(page["count"], 103)
        self.assertEqual([r["id"] for r in page["rows"]], [3, 2, 1])
        self.assertEqual(self.call("records", text="s0")["count"], 103)
        self.assertEqual(self.call("records", text=c["day"])["count"], 103)
        self.assertEqual(self.call("records", text="无标签")["count"], 0)
        with patch("channels.worker.Path.home", return_value=self.home):
            copy = self.call("backup")
        self.assertEqual(copy["count"], 103)
        path = downloads / copy["name"]
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            self.assertEqual(db.execute("pragma integrity_check").fetchone()[0], "ok")
            self.assertEqual(
                db.execute("select count(*) from revisions").fetchone()[0], 103
            )
            self.assertEqual(
                json.loads(
                    db.execute("select doc from revisions where id=103").fetchone()[0]
                )["note"],
                "箱体复核 102",
            )

    def test_cross_pool_prices_and_undo_preserve_original(self):
        c = self.call("card", blind=True)
        line = {"start": c["bars"][-40]["date"], "end": c["day"], "a": 91, "b": 102}
        self.apply(c, {"drawing": {"lower": line}})
        other = self.root / "market.sqlite"
        other.write_bytes(self.path.read_bytes())
        with closing(sqlite3.connect(other)) as db, db:
            db.execute(
                "update prices set low=low*2,high=high*2,open=open*2,close=close*2"
            )
        changed = self.call("card", pool="market", blind=True)
        self.assertTrue(changed["review"]["converted"])
        self.assertEqual(
            changed["review"]["doc"]["drawing"]["lower"], dict(line, a=182, b=204)
        )
        self.apply(changed, {"note": "第二次判断"}, pool="market")
        restored = self.apply(
            self.call("card", pool="market", blind=True), {}, "undo", pool="market"
        )
        self.assertEqual(restored["review"]["doc"], changed["review"]["doc"])
        self.assertEqual(
            self.call("card", blind=True)["review"]["doc"]["drawing"]["lower"], line
        )
        with closing(sqlite3.connect(other)) as db, db:
            db.execute("delete from prices where day=?", (line["start"],))
        short = self.call("card", pool="market", blind=True)
        self.assertTrue(short["review"]["readOnly"])
        with self.assertRaisesRegex(ValueError, "原股票池"):
            self.apply(short, {"note": "不要覆盖"}, pool="market")

    def test_strict_and_changes_need_previous_confirmed_day_of_same_listing(self):
        other = self.root / "market.sqlite"
        other.write_bytes(self.path.read_bytes())
        prior = self.days[5]
        with closing(sqlite3.connect(other)) as db, db:
            for symbol, side in (
                ("S0", "absent"),
                ("S1", "down"),
                ("S2", "insufficient"),
                ("S3", "down"),
            ):
                db.execute(
                    "update signals set v0=? where symbol=? and day=?",
                    (side, symbol, prior),
                )
            db.execute(
                "update signals set asset_id='previous' where symbol='S3' and day=?",
                (prior,),
            )
            db.execute(
                "update signals set v0='absent' where symbol='S4' and day=?",
                (self.days[6],),
            )
            db.execute(
                "update signals set v19_shape=90,v19_entry=case when symbol='S0' then 80 else 81 end where symbol in ('S0','S1','S23')"
            )

        def names(key):
            return [
                r["symbol"]
                for r in self.call("board", pool="market", filter=key)["rows"]
            ]

        self.assertEqual(names("strict"), ["S1"])
        self.assertEqual(names("formed"), ["S0"])
        self.assertEqual(names("changed"), ["S1"])
        self.assertEqual(names("lost"), ["S4"])
        self.assertNotIn("previous", self.call("card", pool="market", blind=True))
        self.assertEqual(
            self.call("card", pool="market")["previous"]["change"], "formed"
        )
        self.assertFalse(names("personal"))
        self.apply(
            self.call("card", pool="market"), {"tags": ["宽度合适"]}, pool="market"
        )
        self.assertIn("S0", names("personal"))
