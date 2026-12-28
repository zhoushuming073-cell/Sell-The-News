"""Read-only SPY integration checks against the published 5m partitions."""

from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
import os
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lab"))
import _duckdb as sql
from intervals import query, job_files, MinuteFeed
from strategy import Context

root = Path(os.environ["LAB_SOURCE"])
root = next(
    p
    for p in [root, root / "parquet", root / "US_Equities/parquet"]
    if (p / "intraday_5m").is_dir()
)
paths = [str(p) for p in (root / "intraday_5m").glob("year=*/bucket=*/bars.parquet")]


def bars(until, **args):
    return query(
        dict(files=paths, until=until, symbol="SPY", width=5, limit=200) | args
    )


def day(d, **args):
    return [b for b in bars(d + "T23:59", **args) if b["time"].startswith(d)]


def check():
    print(query(dict(files=paths, catalog=True)))
    for d, count in [("2026-07-01", 78), ("2026-12-23", 78), ("2026-12-24", 42)]:
        rows = day(d)
        assert len(rows) == count and rows[0]["time"] == d + "T09:30"
        assert rows[-1]["finish"] == d + ("T13:00" if count == 42 else "T16:00")
        for w in (15, 30, 60):
            agg = day(d, width=w)
            assert len(agg) == (count * 5 + w - 1) // w
            for i, a in enumerate(agg):
                group = rows[i * w // 5 : (i + 1) * w // 5]
                assert (
                    a["time"] == group[0]["time"] and a["finish"] == group[-1]["finish"]
                )
                assert (
                    a["open"] == group[0]["open"] and a["close"] == group[-1]["close"]
                )
                assert a["high"] == max(b["high"] for b in group) and a["low"] == min(
                    b["low"] for b in group
                )
                assert a["volume"] == sum(b["volume"] for b in group)
                assert a["trades"] == sum(b["trades"] for b in group)
                assert (
                    abs(
                        a["vwap"]
                        - sum(b["volume"] * b["vwap"] for b in group) / a["volume"]
                    )
                    < 1e-8
                )
        print(
            d, count, rows[0]["open"], rows[-1]["close"], sum(b["volume"] for b in rows)
        )
    assert sum(b["volume"] for b in rows) == 21246196
    allbars = day(d, extended=True)
    assert [
        sum(b["session"] == s for b in allbars) for s in ("pre", "regular", "post")
    ] == [66, 42, 47]
    assert allbars[0]["time"].endswith("04:00") and allbars[-1]["finish"].endswith(
        "17:00"
    )
    assert (
        sum(b["expected"] - b["observed"] for b in day(d, extended=True, width=60)) == 1
    )
    assert bars(d + "T09:34")[-1]["finish"] == "2026-12-23T16:00"
    assert bars(d + "T09:35")[-1] == rows[0]
    assert bars(d + "T09:35", step=-1)[0]["finish"] == "2026-12-23T16:00"
    assert bars("2026-12-23T16:00", step=1) == [rows[0]]
    assert bars(d + "T10:29", width=60)[-1]["finish"] == "2026-12-23T16:00"
    until = "2026-01-05T12:30"
    page = bars(until, limit=40)
    older = bars(until, before=page[0]["time"], limit=160)
    assert older + page == bars(until)
    assert older[0]["time"][:4] == "2025"
    cfg = dict(symbols=["SPY"], start=d, end=d)
    feed = SimpleNamespace(
        cfg=cfg,
        db=sql.connect(),
        files=dict(minutes=job_files(paths, cfg)),
        audit={},
        warnings=set(),
    )
    ctx = Context.__new__(Context)
    ctx._minutes = MinuteFeed(feed).at_close(datetime.fromisoformat(d + "T13:00"))
    assert tuple(b.close for b in ctx.bars_5m("SPY")) == tuple(b["close"] for b in rows)
    assert not feed.audit["minuteGaps"]
    print(
        "Passed exchange times, aggregation, gaps, paging, replay and strategy context"
    )


if __name__ == "__main__":
    check()
