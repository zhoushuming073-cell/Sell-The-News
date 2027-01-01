import sys, unittest, sqlite3, tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "lab"))
import store, research


class Research(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        store.init(self.db)
        self.s = next(
            s for s in store.listing(self.db, "strategy") if s["name"] == "双均线交叉"
        )
        self.base = dict(
            id=self.s["id"],
            name="验证",
            version=1,
            config={"params": self.s["check"]["params"]},
        )

    def tearDown(self):
        self.db.close()

    def test_walk(self):
        rows = research.plan(
            self.base,
            dict(
                kind="Walk-forward",
                train=24,
                validation=6,
                test=6,
                axes={"fast": [5, 10, 15]},
            ),
        )
        self.assertEqual(len(rows), 18)
        self.assertEqual(
            [r["config"]["start"] for r in rows if r["study"]["stage"] == "样本外"],
            ["2024-07-01", "2025-01-01", "2025-07-01"],
        )
        jobs = store.handle(self.db, "submit", {"items": rows})

        def resolve(i):
            return store.handle(self.db, "resolve", jobs[i])["params"]["fast"]

        def finish(i, total):
            store.handle(
                self.db,
                "finish",
                dict(
                    id=jobs[i]["id"],
                    status="完成",
                    result=dict(
                        metrics=dict(total=total), version="TEST", fingerprint=None
                    ),
                ),
            )

        finish(0, 0.2)
        finish(1, 0.03)
        with self.assertRaises(ValueError):
            resolve(3)
        finish(2, 0.4)
        self.assertEqual(resolve(3), 15)
        resolved = store.get(self.db, "run", jobs[3]["id"])
        self.assertEqual(resolved["study"]["selectedFrom"], 3)
        self.assertEqual(resolved["study"]["selectionMetric"], "total")
        self.assertEqual(resolve(4), 5)
        finish(3, -0.1)
        finish(4, 0.01)
        self.assertEqual(resolve(5), 5)
        # No other fold or future test may affect fold 1.
        finish(10, 3)
        self.assertEqual(resolve(5), 5)
        r = store.get(self.db, "run", jobs[4]["id"])
        r["fingerprint"] = "changed"
        store.put(self.db, "run", r)
        with self.assertRaises(ValueError):
            resolve(5)
        r.update(fingerprint=None, status="取消")
        store.put(self.db, "run", r)
        with self.assertRaises(ValueError):
            resolve(5)

    def test_search(self):
        spec = dict(kind="网格搜索", axes={"fast": [3, 5], "slow": [7, 9]})
        self.assertEqual(len(research.plan(self.base, spec)), 4)
        spec.update(kind="随机搜索", seed=15, count=3)
        a, b = (
            [x["config"]["params"] for x in research.plan(self.base, spec)]
            for _ in range(2)
        )
        self.assertEqual(a, b)
        self.assertEqual(len(set(map(str, a))), 3)
        with self.assertRaises(ValueError):
            research.plan(self.base, dict(kind="随机搜索", count=3, axes={"fast": [3, 5]}))
        self.assertEqual(
            len(
                research.plan(
                    self.base, dict(kind="成本压力", fees=[0, 1], slips=[0, 1, 2])
                )
            ),
            6,
        )
        self.base["config"].update(stopLoss=0.1, takeProfit=0.2)
        self.assertEqual(len(research.plan(self.base, dict(kind="路径敏感性"))), 2)
        self.base["config"]["params"]["trend"] = True
        self.assertEqual(
            [
                x["config"]["params"]["trend"]
                for x in research.plan(self.base, dict(kind="因子消融", factor="trend"))
            ],
            [True, False],
        )

    def test_import_and_version(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            (path / "main.py").write_text(
                "from util import f\ndef on_close(ctx): f(ctx)"
            )
            (path / "util.py").write_text("def f(ctx): pass")
            doc = store.handle(self.db, "import", dict(path=tmp))
            self.assertEqual(len(doc["project"]), 2)
            self.assertFalse(doc["check"]["issues"])
            first = store.save_strategy(self.db, doc)
            job = store.prepare(self.db, dict(id=first["id"], version=1, config={}))
            store.save_strategy(self.db, dict(**{**first, "name": "重命名"}))
            store.handle(self.db, "delete", dict(kind="strategy", id=first["id"]))
            self.assertEqual(store.get(self.db, "snapshot", job["id"]), doc["project"])
