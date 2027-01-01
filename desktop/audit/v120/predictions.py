"""Export SEC exact-ID predictions for blinded review without using audit labels."""

import argparse
import csv
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path


def export(db, reference, out, cutoff):
    if cutoff.tzinfo is None:
        raise ValueError("UTC offset required")
    start = cutoff - timedelta(days=7)
    with reference.open(encoding="utf-8-sig") as fh:
        ids = {
            x["id"]
            for x in csv.DictReader(fh)
            if start <= datetime.fromisoformat(x["accepted"]) <= cutoff
        }
    rows = {}
    conn = sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        for (
            story,
            seen,
            processed,
            scored,
            payload,
        ) in conn.execute("""select w.story,w.seen,v.processed,w.scored,v.payload
                from wire w left join wire_event v on w.id=v.wid where w.provider='SEC' order by w.id"""):
            key = story.removeprefix("SEC:")
            if key not in ids or datetime.fromisoformat(seen) > cutoff:
                continue
            event = (
                json.loads(payload)
                if payload and datetime.fromisoformat(processed) <= cutoff
                else {}
            )
            syms = event.get("affected_entities", [])
            rows[key] = [
                key,
                syms[0] if len(syms) == 1 else None,
                event.get("event_type"),
                event.get("direction"),
                event.get("materiality"),
                int(bool(scored and datetime.fromisoformat(scored) <= cutoff)),
                event.get("evidence"),
                seen,
                event.get("verifiedSpan"),
            ]
    finally:
        conn.close()
    with out.open("x", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(
            "id symbol kind direction materiality scored evidence seen verifiedSpan".split()
        )
        w.writerows(rows.values())
    print(
        "SEC seven-day window ending",
        cutoff.isoformat(),
        "reference",
        len(ids),
        "matched",
        len(rows),
        "unknown type",
        sum(r[2] in ("其他", None) for r in rows.values()),
        "without direction",
        sum(r[3] is None for r in rows.values()),
    )
    print("missed", sorted(ids - set(rows)))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("news", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument(
        "--reference", type=Path, default=Path(__file__).with_name("official.csv")
    )
    p.add_argument(
        "--cutoff", type=datetime.fromisoformat, default=datetime.now(timezone.utc)
    )
    a = p.parse_args()
    export(a.news, a.reference, a.output, a.cutoff)
