"""Regression of the published 100-stock reference and the on-demand reveal boundary.

Supply a signals.sqlite file. Every write is to an in-memory copy or a temporary
feedback store. No user data directory, historical model project or network needed.
"""

import json
import math
import sqlite3
import sys
import tempfile
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from channels import desk, reviews


def check(db, learn, ref):
    db.row_factory = sqlite3.Row
    a, b, c, n = (
        db.execute("""select count(distinct day),count(distinct symbol),count(*),
           sum(v19_first) from signals where day between '2026-06-01' and '2026-12-31'""").fetchone()
    )
    assert (a, b, c, n) == (
        ref["sessions"],
        ref["symbols"],
        ref["stock_days"],
        ref["main_counts"]["first"],
    )
    for lower, expected in (
        ("2026-06-01", ref["states"]),
        ("2026-12-31", ref["last_session"]),
    ):
        counts = dict(
            db.execute(
                "select v0,count(*) from signals where day>=? and day<='2026-12-31' group by 1",
                (lower,),
            )
        )
        assert counts == expected, counts
    signals = db.execute(
        "select * from signals where v19_signal=1 and day between '2026-06-01' and '2026-12-31'"
    ).fetchall()
    blocked = []
    for row in signals:
        future = desk.after(db, row["symbol"], row["day"], row)
        if future and desk.outcome(row, future)["v19"]["blocked"]:
            blocked.append((row["symbol"], row["day"]))
    assert len(signals) == ref["main_counts"]["shortlist"]
    assert len(blocked) == ref["main_counts"]["aboveOpen"]
    assert ("CRWD", "2026-08-26") in blocked
    for case in ref["cases"]:
        day = case["as_of"]
        s = case["symbol"]
        req = {"day": day, "symbol": s, "pool": "fixed"}
        blind = desk.card(db, learn, dict(req, op="card", blind=True))
        assert not any(
            blind.get(k)
            for k in (
                "future",
                "model",
                "trail",
                "outcome",
                "previous",
                "personal",
                "legacy",
                "archive",
            )
        )
        assert len(blind["bars"]) <= 66 and blind["bars"][-1]["date"] == day
        board = desk.board(db, learn, dict(req, filter="all"))
        deck = desk.board(db, learn, dict(req, filter="daily"))
        assert len(deck["rows"]) == 10
        assert all(set(row) == {"symbol", "done"} for row in deck["rows"])
        # Change every future price, signal and score on every symbol at once.
        db.execute("savepoint damage")
        try:
            db.execute(
                "update prices set low=low/2,close=close*10,open=open*3,high=high*20,volume=volume*4 where day>?",
                (day,),
            )
            db.execute(
                "update signals set close=123,v0='absent',v19_shape=13.5,v19_entry=0,v18_quality=0,v18_signal=0,v19_signal=0 where day>?",
                (day,),
            )
            assert desk.card(db, learn, dict(req, op="card", blind=True)) == blind
            assert desk.board(db, learn, dict(req, filter="all")) == board
            with (
                tempfile.TemporaryDirectory() as fresh,
                closing(reviews.open_db(Path(fresh))) as new_learn,
            ):
                assert (
                    desk.board(db, new_learn, dict(req, filter="daily"))["rows"]
                    == deck["rows"]
                )
        finally:
            db.execute("rollback to damage")
            db.execute("release damage")
        normal = desk.card(db, learn, dict(req, op="card"))
        model = normal["model"]
        assert model["side"] == case["channel"]
        state = "first" if model["f19"] else "follow" if model["s19"] else None
        assert case["selection"] == state, (s, state)
        if case["rail"] is None:
            assert (
                model["v0"] is None
                and model["shape"] is None
                and model["entry"] is None
            )
        else:
            actual = [*model["v0"], model["shape"], model["entry"]]
            expected = [*case["rail"], *case["shape_entry"]]
            for x, y in zip(actual, expected, strict=True):
                assert math.isclose(x, y, abs_tol=0.00006), (s, x, y)
        if after := case["after_reveal"]:
            desk.commit(
                db,
                learn,
                dict(
                    req,
                    op="save",
                    request="check-" + s + day,
                    doc={"decision": "skip"},
                    rev=0,
                    stamp=normal["stamp"],
                ),
            )
            path = desk.card(db, learn, dict(req, op="reveal"))
            result = path["outcome"]["v19"]
            assert after["blocked"] == result["blocked"]
            assert math.isclose(after["mid"], result["mid"], abs_tol=1e-7)
            assert math.isclose(after["price"], path["future"][0]["open"], abs_tol=1e-7)
            assert len(path["future"]) == len(path["trail"]) <= 10
        print(s, day, model["side"], state or "–")
    assert reviews.status(learn)["total"] == 0 and not reviews.status(learn)["examples"]
    print(
        f"Validated {c} stock days, {len(signals)} 1.9 alerts, {len(blocked)} opening blocks, {len(ref['cases'])} reference cards and future perturbations."
    )


if __name__ == "__main__":
    file = Path(sys.argv[1]).resolve(strict=True)
    reference = json.loads((ROOT / "docs/reversal/v7-acceptance.json").read_text())
    with (
        tempfile.TemporaryDirectory() as temp,
        closing(sqlite3.connect(":memory:")) as db,
        closing(reviews.open_db(Path(temp))) as learn,
    ):
        with closing(sqlite3.connect(file.as_uri() + "?mode=ro", uri=True)) as original:
            original.backup(db)
        check(db, learn, reference)
