"""Offline migration and recovery checks. Never reaches personal app data."""

import json
import shutil
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from contextlib import closing
from hashlib import sha256
from pathlib import Path

import duckdb

from channels import reviews
from channels.migrate import migrate


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


class MigrationTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / "test 资料"
        self.root = self.home / "new"
        self.data = self.home / "host"
        self.old = self.home / "V7HumanLab"
        self.newer = self.home / "V7HumanLab19"
        self.samples = self.home / "results/scoring19/inputs"
        for folder in (self.old, self.newer, self.data, self.samples):
            folder.mkdir(parents=True)

    def run_import(self, audit=None):
        return migrate(self.root, self.data, legacy_home=self.home, audit=audit)

    def test_reference_examples_are_read_only(self):
        notes = self.home / "synthetic.json"
        write_json(notes, {"format": "stn-review-notes-1", "source": "Synthetic fixture", "rows": [
            {"symbol": "DEMO", "day": f"2025-03-0{day}", "direction": "up", "entry": score}
            for day, score in enumerate([35, 45, 55, 75], 3)
        ]})
        original = migrate(self.root, self.data, legacy_home=self.home, notes=notes)
        again = migrate(self.root, self.data, legacy_home=self.home, notes=notes)
        self.assertEqual(original["added"], 4)
        self.assertEqual(again["duplicates"], 4)
        with closing(reviews.open_db(self.root)) as db:
            items = [
                json.loads(row[0])
                for row in db.execute(
                    "select data from legacy where source='图例复核' order by day"
                )
            ]
            self.assertEqual([i["entry"] for i in items], [35, 45, 55, 75])
            self.assertTrue(all("shape" not in i for i in items))
            self.assertFalse(reviews.facts(db))
            self.assertEqual(reviews.head(db, "DEMO", "2025-03-03")["aided"], 1)

    @staticmethod
    def cards(folder, decision="cut"):
        with closing(sqlite3.connect(folder / "flashcard_reviews.sqlite")) as db:
            db.execute("create table flashcard_reviews(card_id text,decision text)")
            db.execute(
                "insert into flashcard_reviews values('AAPL-2026-11-04',?)", (decision,)
            )
            db.commit()

    def test_wal_snapshot_restore_dedup_and_max_visibility(self):
        self.cards(self.old)
        self.cards(self.newer)
        path = self.old / "flashcard_reviews_directional_v1v2.sqlite"
        with closing(sqlite3.connect(path)) as active:
            active.executescript("""
            pragma journal_mode=WAL;
            pragma wal_autocheckpoint=0;
            create table flashcard_reviews(card_id text,decision text,max_seen integer, observed text);
            insert into flashcard_reviews values ('dir12-BRK.B-2026-11-10','keep',2,'2026-11-12');
            create table replay_review_events(card_id text,max_seen integer);
            insert into replay_review_events values ('dir12-BRK.B-2026-11-10',6);
            """)
            active.execute(
                "insert into flashcard_reviews values('dir12-NVDA-2026-11-10','skip',0,'2026-11-10')"
            )
            before = {f.name: f.read_bytes() for f in self.old.iterdir() if f.is_file()}
            first = self.run_import()
            again = self.run_import()
            self.assertEqual(first["added"], 2)
            self.assertEqual(first["duplicates"], 1)
            self.assertEqual(again["added"], 0)
            self.assertEqual(first["manifest"], again["manifest"])
            self.assertEqual(first["seen"], 1)
            self.assertEqual(
                before,
                {f.name: f.read_bytes() for f in self.old.iterdir() if f.is_file()},
            )
            saved = json.loads(Path(first["manifest"]).read_text())["archives"][
                "V7HumanLab/" + path.name
            ]
            self.assertIn(path.name + "-wal", saved["files"])
            backup = (self.root / saved["path"]).parent
            restore = self.home / "restore"
            shutil.copytree(backup, restore)
            for name, hash_ in saved["files"].items():
                copy = restore / name
                self.assertEqual(sha256(copy.read_bytes()).hexdigest(), hash_)
                copy.chmod(0o600)
            with closing(sqlite3.connect(restore / path.name)) as db:
                self.assertEqual(
                    db.execute("select count(*) from flashcard_reviews").fetchone()[0],
                    1,
                )
        with closing(reviews.open_db(self.root)) as db:
            self.assertEqual(reviews.head(db, "BRK.B", "2026-11-10")["seen"], 6)
            self.assertEqual(reviews.head(db, "BRK.B", "2026-11-12")["seen"], 0)
            self.assertEqual(len(reviews.facts(db)), 0)
            self.assertEqual(
                db.execute("select count(*) from legacy_refs").fetchone()[0], 3
            )
            self.assertEqual(db.execute("select count(*) from events").fetchone()[0], 1)
            reviews.record_view(db, "BRK.B", "2026-11-10", seen=9)
            self.run_import()
            self.assertEqual(reviews.head(db, "BRK.B", "2026-11-10")["seen"], 9)

    def test_conflict_and_incremental_import(self):
        self.cards(self.old)
        first = self.run_import()
        self.cards(self.newer, "keep")
        with closing(sqlite3.connect(self.old / "flashcard_reviews.sqlite")) as db:
            db.execute("insert into flashcard_reviews values('C-2026-11-07','skip')")
            db.commit()
        second = self.run_import()
        self.assertEqual(second["added"], 1)
        self.assertEqual(second["conflicts"], 1)
        self.assertNotEqual(first["manifest"], second["manifest"])
        self.assertEqual(self.run_import()["added"], 0)
        with closing(reviews.open_db(self.root)) as db:
            self.assertEqual(
                db.execute("select count(*) from legacy_conflicts").fetchone()[0], 1
            )
            raw = db.execute("select data from legacy where symbol='AAPL'").fetchone()[
                0
            ]
            self.assertEqual(json.loads(raw)["decision"], "cut")
            self.assertEqual(
                db.execute("select count(*) from revisions").fetchone()[0], 0
            )

    def test_chart_default_strength_and_visibility(self):
        path = self.data / "chart_annotations.duckdb"
        with duckdb.connect(str(path)) as db:
            db.execute(
                "create table chart_annotations(symbol text,period text,cutoff text,payload text,saved_at timestamp)"
            )
            for cutoff in ("latest", "2026-11-04", "2026-11-06"):
                payload = {
                    "lines": [{"role": "auto_lower"}],
                    "channel": {"end": "2026-12-31"},
                    "buy_marks": [{"point": {"time": "2026-11-04"}, "strength": 70}],
                }
                db.execute(
                    "insert into chart_annotations values('NVDA','day',?,?,now())",
                    [cutoff, json.dumps(payload)],
                )
        before = path.read_bytes()
        result = self.run_import()
        self.assertEqual(result["added"], 3)
        self.assertEqual(path.read_bytes(), before)
        info = result["stats"]["Sell the News/chart_annotations.duckdb"]
        self.assertEqual(info["windows"], {"same": 1, "later": 1, "latest": 1})
        self.assertEqual(info["unique_marks"], 1)
        self.assertEqual(self.run_import()["added"], 0)
        with closing(reviews.open_db(self.root)) as db:
            for row in db.execute("select data from legacy"):
                value = json.loads(row[0])
                self.assertEqual(value["payload"]["buy_marks"][0]["strength"], 70)
                self.assertIsNone(value["points"][0]["score"])
            self.assertEqual(len(reviews.facts(db)), 0)

    def test_different_albums_share_numbers_and_incomplete_review(self):
        audit = self.samples / "V7-箱体审核-fixture.json"
        initial = {"shape": 64, "entry": 83}
        rows = []
        for i, review in enumerate((None, initial, {"shape": 30, "entry": 83})):
            rows.append(
                {
                    "id": "V0" + str(69 + i),
                    "symbol": "BA",
                    "date": f"2026-12-1{i}",
                    "initial": initial,
                    "review": review,
                    "status": "已确认" if review else "待审核",
                }
            )
        write_json(
            audit, {"format": "v7-box-user-review-1", "batch": "sample", "rows": rows}
        )
        pilot = {
            "batch": "sample",
            "cards": [{**r, **initial, "dates": [r["date"]]} for r in rows],
        }
        write_json(self.samples / "评分明细.json", pilot)
        write_json(
            self.samples / "模拟日线.json",
            {"synthetic": True, "drawings": [{"id": "00"}]},
        )
        checks = (
            self.samples.parent.parent / "scoring19_assessment/当期741张逐图复核.csv"
        )
        checks.parent.mkdir()
        checks.write_text(
            "盲图号,代码,截止日,用户指出偏窄\n001,DEMO,2025-03-03,True\n002,TEST,2025-03-04,True\n"
        )
        with self.assertRaisesRegex(ValueError, "原图"):
            self.run_import(audit)
        guard = patch("channels.migrate.BLIND_EXPORT_SHA256", sha256(checks.read_bytes()).hexdigest())
        guard.start()
        self.addCleanup(guard.stop)
        result = self.run_import(audit)
        self.assertEqual(result["counts"], {"箱体审核": 3, "用户补充": 2})
        info = result["stats"]["审核/" + audit.name]
        self.assertEqual(
            (info["confirmed"], info["edited"], info["accepted_initial"]), (2, 1, 1)
        )
        self.assertEqual(self.run_import(audit)["added"], 0)
        pilot["cards"][0]["symbol"] = "DEMO"
        write_json(self.samples / "评分明细.json", pilot)
        with self.assertRaisesRegex(ValueError, "原图"):
            self.run_import(audit)
        with closing(reviews.open_db(self.root)) as db:
            self.assertEqual(
                {
                    r[0]
                    for r in db.execute(
                        "select symbol from legacy where source='用户补充'"
                    )
                },
                {"DEMO", "TEST"},
            )
            self.assertEqual(db.execute("select count(*) from legacy").fetchone()[0], 5)
            self.assertEqual(len(reviews.facts(db)), 0)

    def test_archive_mismatch_stops_import(self):
        self.cards(self.old)
        result = self.run_import()
        f = (
            self.root
            / result["archives"]["V7HumanLab/flashcard_reviews.sqlite"]["path"]
        )
        f.chmod(0o600)
        f.write_bytes(b"broken")
        with self.assertRaisesRegex(ValueError, "归档完整性校验失败"):
            self.run_import()
        with closing(reviews.open_db(self.root)) as db:
            self.assertEqual(db.execute("select count(*) from legacy").fetchone()[0], 1)


if __name__ == "__main__":
    unittest.main()
