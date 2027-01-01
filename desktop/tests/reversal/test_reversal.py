"""Offline fixtures never enter the persistent experiment registry."""

import unittest, sys, tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "reversal"))
import pandas as pd, numpy as np
import engine as E, models as M, filters, search, sim, study
from data import read, write, symbols


def fixture(n=30):
    days = pd.bdate_range("2021-01-04", periods=n).strftime("%Y-%m-%d").tolist()
    length = {d: 210 if j == 18 else 390 for j, d in enumerate(days)}
    offset = {}
    series = []
    rng = np.random.default_rng(3)
    for d in days:
        offset[d] = len(series)
        for mm in range(0, length[d], 5):
            t = pd.Timestamp(d) + pd.Timedelta(minutes=570 + mm)
            series.append((t, d, mm, len(series)))
    v = pd.DataFrame(series, columns=["t", "d", "mm", "slot"])
    v["end"] = v.t + pd.Timedelta(minutes=5)
    v["stamp"] = v.end.dt.strftime("%Y-%m-%d %H:%M")
    v["c"] = 100 + np.cumsum(rng.normal(0, 0.04, len(v)))
    v["o"] = v.c.shift().fillna(100)
    v["h"] = np.maximum(v.o, v.c) + 0.04
    v["l"] = np.minimum(v.o, v.c) - 0.04
    v["v"] = 100
    v["w"] = v.c
    v["n"] = 2
    v["segment"] = 0
    v["factor"] = 1.0
    day = v.groupby("d").agg(
        o=("o", "first"), h=("h", "max"), l=("l", "min"), c=("c", "last")
    )
    return SimpleNamespace(days=days, length=length, offset=offset), v, day


class Rule(unittest.TestCase):
    def test_revoke_and_turn(self):
        b = E.Observer(100, 2, "s")

        def run(h, l, c, prior):
            return b.step(h, l, c, 102, prior)

        self.assertEqual(run(101, 99.8, 100, []), ["触带"])
        self.assertFalse(run(101, 99.9, 100, [101]))
        self.assertEqual(run(102, 99.9, 101.1, [101, 101]), ["止跌"])
        self.assertEqual(run(104, 100, 103, [101, 101, 102]), ["局部转涨"])
        self.assertEqual(run(104, 99.75, 100, [101] * 3), ["反转失败", "撤销止跌"])
        self.assertEqual(b.n, 0)
        run(101, 99.9, 100, [101] * 3)
        self.assertEqual(run(104, 100, 103, [101] * 3), ["止跌", "局部转涨"])
        self.assertIn("支撑失效", run(105, 97, 98, [101] * 3))
        self.assertEqual(b.lo, 99.7)

    def test_gap(self):
        self.assertEqual(
            E.Observer(100, 2, "a").step(98, 96, 97, 101, []), ["跳空穿越"]
        )

    def test_prefix(self):
        m, v, d = fixture()
        i = len(v) - 140

        def obs(frame):
            return E.decisions(m, "TEST", frame, d, set())

        before = obs(v.iloc[:i])
        after = obs(v)
        self.assertTrue(before)
        self.assertEqual(before, after[: len(before)])
        v.loc[i:, ["o", "h", "l", "c", "v"]] *= 2
        self.assertEqual(before, obs(v)[: len(before)])
        self.assertEqual(before[0]["at"][11:], "10:00")
        self.assertFalse(obs(v.iloc[:390]))

    def test_half_and_missing(self):
        m, v, d = fixture()
        self.assertEqual(len(E.aggregate(v[v.d == m.days[18]], 30)), 7)
        self.assertEqual(len(E.aggregate(v.iloc[:5], 30)), 0)
        self.assertEqual(len(E.aggregate(v.drop(index=3).iloc[:11], 30)), 1)

    def test_paths(self):
        m, v, d = fixture()
        v[["o", "h", "l", "c"]] = 100.0
        j = 77
        r = {"j": j, "lo": 98}

        def scan(*args, **kw):
            return E.Paths(m, v).label(r, *args, **kw)

        self.assertEqual(scan()["y"], 2)
        self.assertEqual(scan()["entry_at"], m.days[1] + " 09:30")
        self.assertEqual(scan()["label_end"], m.days[5] + " 16:00")
        v.loc[j, "h"] = 200
        self.assertEqual(scan()["y"], 2)
        v.loc[j + 1, ["h", "l"]] = [106, 96]
        self.assertEqual(scan()["status"], "歧义")
        self.assertEqual(scan()["y"], 1)
        self.assertEqual(scan(optimistic=True)["y"], 0)
        self.assertEqual(scan(1)["y"], 2)
        v.loc[j + 1, ["h", "l"]] = [100, 100]
        v.loc[j + 2, ["o", "h", "l"]] = [106, 107, 96]
        self.assertEqual(scan()["y"], 0)
        self.assertAlmostEqual(scan()["gross"], 0.06)
        self.assertEqual(E.Paths(m, v.iloc[: j + 3]).label(r)["y"], 0)
        self.assertEqual(E.Paths(m, v.iloc[: j + 2]).label(r)["status"], "删失")
        self.assertEqual(E.Paths(m, v.drop(index=j + 1)).label(r)["status"], "不可成交")
        v.loc[j + 1, "v"] = 0
        self.assertEqual(scan()["status"], "不可成交")

    def test_filter_prefix(self):
        a = np.random.default_rng(1).normal(size=200)
        params = filters.fit(a[:50])
        out = filters.filter_path(a, params)
        np.testing.assert_allclose(out[:100], filters.filter_path(a[:100], params))
        np.testing.assert_allclose(out[:, :3].sum(1), 1)

    def test_neighbors(self):
        m, v, d = fixture()

        def go():
            return search.neighbors(
                m, {"TEST": (v, d, set())}, "TEST", v.stamp.iloc[-40], 78, "profile"
            )

        first = go()
        self.assertTrue(first["items"])
        v.loc[len(v) - 30 :, "c"] = 300
        self.assertEqual(go(), first)
        for it in first["items"]:
            self.assertLess(it["until"], v.stamp.iloc[-117])

    def test_costs(self):
        items = [
            (
                dict(symbol="X", at="a"),
                dict(
                    status="确定",
                    entry_at="2020-05-01 09:30",
                    exit_at="2020-05-01 10:00",
                    gross=0.05,
                    P0=100,
                ),
            )
        ] * 2
        t = sim.simulate(items, cash=300, buy=2, sell=1.99, bp=0)
        self.assertAlmostEqual(t["expected"], 6.01)
        self.assertEqual(t["trades"], 1)
        self.assertEqual(t["skips"], 1)

    def test_unresolved_label_does_not_truncate_later_trades(self):
        items = [
            (
                dict(symbol="X", at="2020-05-01 09:30"),
                dict(
                    status="删失",
                    entry_at="2020-05-01 09:30",
                    exit_at="2020-05-01 10:00",
                    gross=0.05,
                    P0=100,
                ),
            ),
            (
                dict(symbol="Y", at="2020-05-01 10:05"),
                dict(
                    status="确定",
                    entry_at="2020-05-01 10:05",
                    exit_at="2020-05-01 10:30",
                    gross=0.05,
                    P0=100,
                ),
            ),
        ]
        out = sim.simulate(items, cash=1000, bp=0, fraction=True)
        self.assertEqual(out["unresolved"], 1)
        self.assertEqual(out["trades"], 1)

    def test_simulate_rejects_invalid_prices_and_reversed_timestamps(self):
        items = [
            (
                dict(symbol="X", at="2020-05-01 09:30"),
                dict(
                    status="确定",
                    entry_at="2020-05-01 10:00",
                    exit_at="2020-05-01 09:59",
                    gross=0.05,
                    P0=100,
                ),
            ),
            (
                dict(symbol="Y", at="2020-05-01 10:05"),
                dict(
                    status="确定",
                    entry_at="2020-05-01 10:05",
                    exit_at="2020-05-01 10:30",
                    gross=0.05,
                    P0=0,
                ),
            ),
        ]
        out = sim.simulate(items, cash=1000, bp=0, fraction=True)
        self.assertEqual(out["trades"], 0)
        self.assertEqual(out["skips"], 2)

    def test_folds(self):
        days = [str(j + 1000) for j in range(200)]
        rows = [dict(day=d, j=390, episode=str(j // 10)) for j, d in enumerate(days)]
        y = [
            dict(label_end=days[min(i + 5, 199)], status="确定")
            for i in range(len(days))
        ]
        a, b, c, d = study.partitions(days, [0.35, 0.45, 0.55, 0.70], rows, y)
        self.assertTrue(a[-1] + 5 < b[0] < c[0] < d[0])
        self.assertTrue(d[-1] < 140)

    def test_input(self):
        self.assertEqual(symbols(["ABC", "../../", "A;", "ABC", "A.B"]), ["ABC", "A.B"])

    def test_models(self):
        rng = np.random.default_rng(731)
        x = rng.normal(size=(270, 4))
        x[:, 2] = x[:, 1] > 0
        x[:, 3] = np.nan
        y = np.digitize(x[:, 0], [-0.4, 0.4])
        seq = rng.normal(size=(270, 390, 11)).astype("float32")
        seq[:, :, 0] += x[:, 0, None]
        tr = np.arange(160)
        va = np.arange(160, 220)
        te = np.arange(220, 270)
        with tempfile.TemporaryDirectory() as tmp:
            for name in M.ROUTES:
                dst = Path(tmp) / name
                obj = M.train(
                    name,
                    dst,
                    [0, 1, 2, 3],
                    ["a", "b", "hit", "missing"],
                    x,
                    y,
                    tr,
                    va,
                    lambda i: seq[i],
                    731,
                    True,
                    lambda: None,
                )
                p = M.infer(obj, x[te], seq[te])
                np.testing.assert_allclose(p.sum(1), 1)
                self.assertTrue((p >= 0).all())
                np.testing.assert_allclose(p, M.infer(M.load(dst), x[te], seq[te]))
                if name == "Logistic":
                    self.assertGreater((p.argmax(1) == y[te]).mean(), 0.8)
                    self.assertLess(
                        (p.argmax(1) == rng.permutation(y[te])).mean(), 0.65
                    )
            (dst / "model.npz").write_bytes(b"bad")
            with self.assertRaises(ValueError):
                M.load(dst)
            write(dst / "meta.json", {"version": -1})
            with self.assertRaises(ValueError):
                M.load(dst)
