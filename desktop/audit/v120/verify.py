"""Recompute the evidence audit on a fixed local capture. Does not use network or production writes."""

import argparse
import csv
import json
import math
import sqlite3
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "research"))
import wire

sys.path.insert(0, str(ROOT / "research/integrated"))
import agent_factors as af
from common import stamp


def corr(a, b):
    if len(a) < 3 or len(set(a)) < 2 or len(set(b)) < 2:
        return None

    def ranks(v):
        sv = sorted(v)
        return [sv.index(x) + 0.5 * (sv.count(x) - 1) for x in v]

    return statistics.correlation(ranks(a), ranks(b))


def benchmark(data, baseline):
    with (HERE / "official.csv").open() as f:
        truth = list(csv.DictReader(f))
    assert len(set(r["id"] for r in truth)) == len(truth)
    mapping = json.loads((data / "tickers.json").read_text())
    retrieved = set()
    for p in sorted(data.glob("*.sec")):
        retrieved.update(
            r["id"]
            for r in wire.disclosures(
                p.stem, mapping[p.stem], json.loads(p.read_text()), 0
            )
        )
    a = json.loads((data / "Alpaca.json").read_text())
    d = sqlite3.connect(f"file:{baseline}?mode=ro", uri=True)
    old = {k: json.loads(v) for k, v in d.execute("select id,body from news")}
    fh = {p.stem: json.loads(p.read_text()) for p in data.glob("*.fh")}
    key = lambda n: n["id"].replace("-", "")

    def match(r, rows):
        return any(
            key(r)
            in (
                (x.get("url") or "")
                + " "
                + (x.get("headline") or "")
                + " "
                + (x.get("summary") or "")
            ).replace("-", "")
            for x in rows
        )

    blocked = [x for x in truth if x["id"] not in retrieved]
    print(
        "official reference",
        len(truth),
        "symbols",
        len(set(r["symbol"] for r in truth)),
        "dates",
        len(set(r["accepted"][:10] for r in truth)),
        Counter(r["form"] for r in truth),
    )
    print(
        "SEC adapter same-source identifier recovery",
        len(truth) - len(blocked),
        "missed",
        len(blocked),
    )
    print(
        "Alpaca page 1 / all / local / absent",
        len(a[:50]),
        len(a),
        sum("Alpaca:" + str(n["id"]) in old for n in a),
        sum("Alpaca:" + str(n["id"]) not in old for n in a),
    )
    print(
        "Finnhub files, total, peak",
        len(fh),
        sum(map(len, fh.values())),
        max(map(len, fh.values()), default=0),
    )
    print("same-window identifier checks only (not economic recall)")
    for label, rows in [
        ("Alpaca", a),
        ("Finnhub", [x for v in fh.values() for x in v]),
    ]:
        times = [
            wire.epoch(x["created_at"]) if x.get("created_at") else x["datetime"]
            for x in rows
        ]
        if not times:
            continue
        group = [
            r for r in truth if min(times) <= wire.epoch(r["accepted"]) <= max(times)
        ]
        print(label, len(group), sum(match(r, rows) for r in group))
    print(
        "provisional: original upper-bound difference in identifiers; no historical latency inferred"
    )


def labels(truth, predictions):
    with open(truth, encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    with open(predictions, encoding="utf-8-sig") as fh:
        items = list(csv.DictReader(fh))
    pred = {x["id"]: x for x in items}
    if len(pred) != len(items) or "" in pred:
        raise ValueError("Predictions require a single row per nonempty accession")
    for x in items:
        if x.get("direction", "") not in ("", "-1", "0", "1") or (
            x.get("materiality") and not 0 <= float(x["materiality"]) <= 1
        ):
            raise ValueError("Invalid prediction")
    assert len({r["id"] for r in rows}) == len(rows)
    reviewed = [
        r
        for r in rows
        if r["reviewer"] and r["manualDirection"] and r["manualType"] and r["severity"]
    ]
    if not reviewed:
        return {"reviewed": 0, "status": "pending"}

    for x in reviewed:
        if (
            x["manualDirection"] not in ("-1", "0", "1")
            or not 0 <= float(x["severity"]) <= 1
        ):
            raise ValueError("Invalid review")
    clusters = defaultdict(list)
    for x in reviewed:
        clusters[x["duplicateOf"] or x["id"]].append(x["id"])
    duplicates = [
        group
        for group in clusters.values()
        if len(group) > 1
        and all(i not in pred or pred[i].get("scored") in ("0", "1") for i in group)
    ]

    def get(r, k):
        return pred.get(r["id"], {}).get(k, "")

    def acc(rows, field, expected):
        return mean(get(r, field) == r[expected] for r in rows) if rows else None

    f = []
    for k in ["-1", "0", "1"]:
        tp = sum(get(r, "direction") == r["manualDirection"] == k for r in reviewed)
        denom = sum(
            int(get(r, "direction") == k) + int(r["manualDirection"] == k)
            for r in reviewed
        )
        if denom:
            f.append(2 * tp / denom)
    bad = [
        r
        for r in reviewed
        if r["manualDirection"] == "-1" and float(r["severity"]) >= 0.75
    ]
    major = [r for r in reviewed if float(r["severity"]) >= 0.75]
    ordinary = [r for r in reviewed if float(r["severity"]) < 0.75]
    both = [r for r in reviewed if get(r, "materiality")]
    return {
        "reviewed": len(reviewed),
        "duplicateGroupsWithScoreStatus": len(duplicates),
        "doubleVoteRate": mean(
            sum(pred.get(i, {}).get("scored") == "1" for i in group) > 1
            for group in duplicates
        )
        if duplicates
        else None,
        "reviewedEvidenceRate": mean(bool(get(r, "evidence")) for r in reviewed),
        "directionCoverage": mean(bool(get(r, "direction")) for r in reviewed),
        "unreviewed": len(rows) - len(reviewed),
        "entity": acc(reviewed, "symbol", "symbol"),
        "type": acc(reviewed, "kind", "manualType"),
        "majorRecall": mean(r["id"] in pred for r in major) if major else None,
        "ordinaryRecall": mean(r["id"] in pred for r in ordinary) if ordinary else None,
        "macroF1": mean(f)
        if len({x["manualDirection"] for x in reviewed}) == 3
        else None,
        "negativeMiss": mean(get(r, "direction") != "-1" for r in bad) if bad else None,
        "strengthN": len(both),
        "strengthCorr": corr(
            [float(r["severity"]) for r in both],
            [float(get(r, "materiality")) for r in both],
        ),
    }


def ablate(db):
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    data = [
        json.loads(x[0])
        for x in c.execute(
            "select body from research_cut where id in (select max(id) from research_cut group by symbol)"
        )
    ]
    for name, legacy in zip(
        ("impact", "swing", "quality"), ("short", "medium", "long")
    ):
        pairs = [
            (
                v["baseline"][legacy]["value"],
                v["bands"][name]["linear"],
                v["bands"][name]["score"],
            )
            for v in data
            if v["baseline"][legacy]["value"] is not None
            and v["bands"][name]["score"] is not None
        ]
        print(
            name,
            "paired baseline / linear / risk",
            len(pairs),
            [
                (
                    round(mean(col), 4),
                    round(statistics.pstdev(col), 4),
                    sum(abs(x - 50) <= 5 for x in col),
                )
                for col in zip(*pairs)
            ],
        )
    for k in ("impact", "swing", "quality"):
        rows = [r["bands"][k] for r in data if r["bands"][k]["score"] is not None]
        if not rows:
            continue
        print(
            k,
            len(rows),
            "std",
            round(statistics.pstdev(x["score"] for x in rows), 4),
            "penalty",
            round(mean(x["penalty"] for x in rows), 4),
        )
        print(
            "fixed-mask mean abs change",
            {
                n: round(mean(abs(r["parts"].get(n, 0)) for r in rows), 4)
                for n in af.NAMES
            },
        )
        print(
            "with coverage", {n: sum(n in r["parts"] for r in rows) for n in af.NAMES}
        )
    print(
        "event marginal observations",
        sum(v["marginal"] is not None for x in data for v in x["events"]),
    )


def forward(db, n, cost=10, k=5):
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    sessions = defaultdict(list)
    locked = dict(
        c.execute("select entry,count(*) from research_forward group by entry")
    )
    excluded = set()
    for sym, entry, x, y, issued in c.execute(
        """SELECT f.symbol,f.entry,c.body,r.body,f.issued FROM research_forward f join research_result r using(symbol,entry)
 JOIN research_cut c ON c.id=f.cut WHERE r.horizon=? AND c.at<=f.issued AND f.issued<r.settled ORDER BY f.entry,f.symbol""",
        (n,),
    ):
        if issued >= stamp(entry + "T09:30") or json.loads(y)["available"] < stamp(
            entry + "T09:30"
        ):
            excluded.add(entry)
            continue
        score = json.loads(x)["bands"][
            "impact" if n <= 3 else "quality" if n == 126 else "swing"
        ]["score"]
        y = json.loads(y)
        if score is not None:
            sessions[entry].append((score, sym, y["actual"] - y["spy"], y["end"]))
    previous = ""
    ics = []
    ret = []
    turn = []
    picks = set()
    groups = []
    equity = peak = 1
    dd = 0
    for day, rows in sorted(sessions.items()):
        if (
            len(rows) != locked[day]
            or day in excluded
            or len({r[-1] for r in rows}) != 1
        ):
            continue
        if day <= previous or len(rows) < max(10, k * 2):
            continue
        previous = rows[0][-1]
        ranked = sorted(rows, reverse=True)
        ic = corr([v[0] for v in rows], [v[2] for v in rows])
        if ic is not None:
            ics.append(ic)
        groups.append(
            [
                mean(
                    x[2] for x in ranked[i * len(rows) // 5 : (i + 1) * len(rows) // 5]
                )
                for i in range(5)
            ]
        )
        fresh = {x[1] for x in ranked[:k]}
        turnover = 1 - len(fresh & picks) / k
        turn.append(turnover)
        picks = fresh
        net = mean(x[2] for x in ranked[:k]) - cost / 10000 * 2
        ret.append(net)
        equity *= 1 + net
        peak = max(peak, equity)
        dd = min(dd, equity / peak - 1)
    return {
        "days": n,
        "sessions": len(ret),
        "lockedEntries": sum(locked.values()),
        "scorableSettled": sum(map(len, sessions.values())),
        "invalidDays": len(excluded),
        "rankIC": mean(ics) if ics else None,
        "ICIR": mean(ics) / statistics.stdev(ics)
        if len(ics) > 1 and statistics.stdev(ics) > 0
        else None,
        "quintiles": list(map(mean, zip(*groups))),
        "netExcess": mean(ret) if ret else None,
        "maxRelativeDrawdown": dd if ret else None,
        "turnover": mean(turn) if turn else None,
        "downside": math.sqrt(mean(min(x, 0) ** 2 for x in ret)) if ret else None,
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--capture", type=Path)
    p.add_argument("--baseline", type=Path)
    p.add_argument("--db", type=Path)
    p.add_argument("--labels", type=Path, default=HERE / "official.csv")
    p.add_argument("--predictions", type=Path)
    a = p.parse_args()
    if a.capture:
        benchmark(a.capture, a.baseline)
    if a.predictions:
        print(labels(a.labels, a.predictions))
    if a.db:
        ablate(a.db)
        for h in [1, 3, 5, 10, 126]:
            print(forward(a.db, h))
