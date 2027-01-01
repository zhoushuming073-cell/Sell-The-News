"""Read only. No article bodies, portfolio names or credentials in the summary."""

import argparse
import datetime as dt
import json
import pathlib
import sqlite3
from collections import Counter


def connect(path):
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)


def report(root):
    db = connect(root / "research.sqlite")
    store = connect(root / "Integrated" / "research.sqlite")
    try:
        status = {
            k: json.loads(v)
            for k, v in db.execute(
                "select id,body from cache where id in ('auto-news','stream','wire:heartbeat')"
            )
        }
        output = {
            "observed": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
            "status": status,
        }
        output["shareJobs"] = dict(
            db.execute(
                "select state,count(*) from wire_job where name like 'Shares:%' group by state"
            )
        )
        output["reviewedStories"] = db.execute(
            "select count(distinct story) from briefs where json_extract(body,'$.event.method')='issuer-v2'"
        ).fetchone()[0]
        entries = Counter()
        for (raw,) in db.execute(
            "select payload from wire_event where json_extract(payload,'$.method')='issuer-v2'"
        ):
            v = json.loads(raw)
            for k, item in v["perEntity"].items():
                value = item.get("direction")
                if value in (-1, 1):
                    assert (
                        item.get("verifiedSpan")
                        and item.get("evidence")
                        and item.get("fullVote") == {1: "利好", -1: "利空"}[value]
                    )
                entries[str(value) if value is not None else "abstain"] += 1
        output["issuerVersions"] = dict(entries)
        views = [
            json.loads(v)
            for (v,) in store.execute(
                "select body from research_cut where id in (select max(id) from research_cut group by symbol) and model='V9-shadow'"
            )
        ]
        output["snapshots"] = len(views)
        output["valuationCoverage"] = dict(
            Counter((v.get("multiples") or {}).get("status", "disabled") for v in views)
        )
        output["multiples"] = sum(
            bool((v.get("multiples") or {}).get("metrics")) for v in views
        )
        output["yieldScores"] = sum(
            bool((v.get("multiples") or {}).get("used")) for v in views
        )
        output["newsScores"] = sum(v["scores"]["news"] is not None for v in views)
        output["pairCounts"] = [
            dict(arm=a, entry=day, locked=n)
            for a, day, n in store.execute(
                "select arm,entry,count(*) from research_pair group by arm,entry order by entry"
            )
        ]
        output["pairedResults"] = store.execute(
            """select count(*) from research_pair p join research_result r using(symbol,entry) where r.settled>p.issued and (p.arm='news' or r.horizon>3)"""
        ).fetchone()[0]
        output["agent"] = dict(
            (k, json.loads(v))
            for k, v in store.execute(
                "select k,body from agent_state where k in ('checked','issue')"
            )
        )
        return output
    finally:
        db.close()
        store.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--root",
        type=pathlib.Path,
        default=pathlib.Path.home()
        / "Library/Application Support/com.sellthenews.desktop/Research",
    )
    args = parser.parse_args()
    print(json.dumps(report(args.root), indent=2, ensure_ascii=False))
