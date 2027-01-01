"""Read-only cross-checks. Rebuild clusters in an isolated DB without network or model access."""

import argparse
import json
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research"))
import engine as e
import events
import wire


def opened(path):
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)


def audit(a):
    old = opened(a.baseline)
    new = opened(a.live)
    journal = opened(a.capture / "events.sqlite")
    listing = json.loads((a.capture / "tickers.json").read_text())
    assets = sorted(p.stem for p in a.capture.glob("*.sec"))
    original = {k: json.loads(v) for k, v in old.execute("select id,body from news")}
    installed = {k for (k,) in new.execute("select id from news")}
    batch = json.loads((a.capture / "Alpaca.json").read_text())
    missing = {
        "Alpaca:" + str(row["id"]): row
        for row in batch
        if "Alpaca:" + str(row["id"]) not in original
    }
    print("old_ids_absent_now", len(set(original) - installed))
    print(
        "Alpaca absent, recovered, watch",
        len(missing),
        len(installed.intersection(missing)),
        sum(bool(set(assets).intersection(x["symbols"])) for x in missing.values()),
    )
    print(
        "alias replay, old titles with no watch tag",
        sum(
            bool(wire.entities(o["title"], listing, assets))
            for o in original.values()
            if not set(assets).intersection(o["symbols"])
        ),
    )
    print("input article count, provider, novel clusters, valid quotes, eligible")
    groups = {}
    for name, raw in journal.execute(
        "select provider,payload from wire join wire_event on wid=wire.id"
    ):
        v = json.loads(raw)
        row = groups.setdefault(name, [0, set(), 0, 0])
        row[0] += 1
        row[1].add(v["event_id"])
        row[2] += int(v["verifiedSpan"])
        row[3] += int(v["direction"] is not None)
    for name, (count, ids, valid, eligible) in sorted(groups.items()):
        others = set().union(*(r[1] for k, r in groups.items() if k != name))
        print(count, name, len(ids - others), valid, eligible)
    with tempfile.TemporaryDirectory() as d:
        root = e.ROOT
        try:
            e.ROOT = Path(d)
            db = e.db()
            opened(a.capture / "capture.sqlite").backup(db)
            t = time.perf_counter()
            while events.drain(e, 100):
                pass
            print("rule extraction seconds", round(time.perf_counter() - t, 3))
            print(
                "items, clusters, major candidates, missing evidence",
                db.execute("""
              select count(*),count(distinct json_extract(payload,'$.event_id')),
              count(distinct case when json_extract(payload,'$.materiality')>=0.75
                    then json_extract(payload,'$.event_id') end),
              sum(coalesce(length(json_extract(payload,'$.evidence')),0)=0) from wire_event""").fetchone(),
            )
            db.close()
        finally:
            e.ROOT = root
    print("observed at", wire.now())
    print(
        "jobs",
        new.execute("select status,count(*) from wire_log group by status").fetchall(),
    )
    print(
        "raw versions per provider",
        new.execute(
            "select provider,count(*),count(distinct story) from wire group by provider"
        ).fetchall(),
    )
    for start, end in [
        ("original", "published"),
        ("published", "seen"),
        ("seen", "stored"),
        ("stored", "processed"),
        ("processed", "scored"),
        ("seen", "displayed"),
        ("original", "displayed"),
    ]:
        rows = new.execute(
            f"select {end},{start} from wire where {start} is not null and {end} is not null"
        )
        print(start, end, wire.latency([wire.diff(x, y) for x, y in rows]))
    print(
        "model",
        wire.latency(
            [
                r[0] / 1000
                for r in new.execute("select model_ms from wire where model_ms>0")
            ]
        ),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    for name in ("capture", "baseline", "live"):
        p.add_argument("--" + name, type=Path, required=True)
    audit(p.parse_args())
