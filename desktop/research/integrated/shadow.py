"""Forward research only. Never alter locked calls, the official score or analyst labels."""

import contextlib
import datetime as dt
import json
import math
import re

import agent_factors as af
import agent_review as ar
import industry
import multiples
from common import NY, encode, now, stamp

HORIZONS = {
    "impact": (3, [45, 5, 0, 15, 25, 10]),
    "swing": (10, [25, 20, 10, 15, 20, 10]),
    "quality": (126, [5, 40, 25, 10, 5, 15]),
}


def setup(s):
    s.db.executescript("""
 CREATE TABLE IF NOT EXISTS research_cut(id INTEGER PRIMARY KEY,symbol TEXT,at TEXT,model TEXT,body TEXT);
 CREATE INDEX IF NOT EXISTS research_symbol ON research_cut(symbol,id DESC);
 CREATE TABLE IF NOT EXISTS research_forward(symbol TEXT,entry TEXT,issued TEXT,cut INTEGER REFERENCES research_cut(id),PRIMARY KEY(symbol,entry));
 CREATE TABLE IF NOT EXISTS research_pair(symbol TEXT,entry TEXT,arm TEXT,issued TEXT,cut INTEGER REFERENCES research_cut(id),PRIMARY KEY(symbol,entry,arm));
 CREATE TABLE IF NOT EXISTS research_result(symbol TEXT,entry TEXT,horizon INTEGER,settled TEXT,body TEXT,PRIMARY KEY(symbol,entry,horizon));
 """)


def ratio(a, b):
    return (
        a / b
        if a is not None and b is not None and b > 0 and math.isfinite(a / b)
        else None
    )


def product(a, b):
    return a * b if a is not None and b is not None else None


def finance(s, sym, at, price):
    data = s.read("sec", at, sym)
    years = sorted(
        [r for r in data if r["data"]["form"] == "10-K"],
        key=lambda r: r["period"],
        reverse=True,
    )
    if (
        not years
        or (
            dt.datetime.fromisoformat(at).date()
            - dt.date.fromisoformat(years[0]["period"])
        ).days
        > 500
    ):
        return {}, [], None
    recent = years[0]
    m = recent["data"]["metrics"]
    prior = next(
        (
            r["data"]["metrics"]
            for r in years[1:]
            if 330
            <= (
                dt.date.fromisoformat(recent["period"])
                - dt.date.fromisoformat(r["period"])
            ).days
            <= 380
        ),
        {},
    )
    cap = product(price, m.get("shares"))
    fcf = m.get("fcf")
    if fcf is None and m.get("operating") is not None and m.get("capex") is not None:
        fcf = m["operating"] - abs(m["capex"])
    equity = m.get("equity")
    growth = ratio(m.get("shares"), prior.get("shares"))
    cash = ratio(m.get("current_assets"), m.get("current_debt"))
    cover = ratio(m.get("ebit"), m.get("interest"))
    flags = []
    for cond, text in [
        (m.get("income", 0) < 0, "年报亏损"),
        (m.get("operating", 0) < 0, "经营现金净流出"),
        (fcf is not None and fcf < 0, "自由现金流为负"),
        (cash is not None and cash < 1, "流动比率低于 1"),
        (cover is not None and cover < 1, "营业利润未覆盖利息"),
        (growth is not None and growth > 1.1, "加权股数增逾 10%，核实拆股"),
    ]:
        if cond:
            flags.append(text)
    history = [
        r
        for r in years[1:]
        if 695
        <= (
            dt.date.fromisoformat(recent["period"]) - dt.date.fromisoformat(r["period"])
        ).days
        <= 760
    ]
    prev = history[0]["data"]["metrics"] if history else {}
    a, b = (
        ratio(m.get("revenue"), prior.get("revenue")),
        ratio(prior.get("revenue"), prev.get("revenue")),
    )
    metrics = {
        "营收增长加速度": a - b if a is not None and b is not None else None,
        "毛利率": ratio(m.get("gross"), m.get("revenue")),
        "资本开支": m.get("capex"),
        "营业利润": m.get("ebit"),
        "营收": m.get("revenue"),
        "净利润": m.get("income"),
        "营业利润率": ratio(m.get("ebit"), m.get("revenue")),
        "经营现金流": m.get("operating"),
        "自由现金流": fcf,
        "现金利润比": ratio(m.get("operating"), m.get("income")),
        "流动比率": cash,
        "利息保障": cover,
        "非流动长期债务/资产": ratio(m.get("debt"), m.get("assets")),
        "负债率": ratio(m.get("liabilities"), m.get("assets")),
        "加权股数同比": growth - 1 if growth else None,
        "资本开支/FCF": ratio(m.get("capex"), fcf),
        "PE 近似": ratio(cap, m.get("income")),
        "PS 近似": ratio(cap, m.get("revenue")),
        "PB 近似": ratio(cap, equity),
        "FCF 收益率近似": ratio(fcf, cap),
    }
    return (
        {k: round(v, 5) for k, v in metrics.items() if v is not None},
        flags,
        {
            "period": recent["period"],
            "source": recent["source"],
            "available": recent["available"],
            "ref": recent["ref"],
        },
    )


def magnitude(v, m):
    if not v.get("verifiedSpan") or v["stage"] not in ("公告", "执行", "结果"):
        return None
    text = v["evidence"]
    matches = re.findall(
        r"(?:\$|USD\s*)([\d,.]+)\s*(billion|million|thousand|bn|mn|[KMB])?\b",
        text,
        re.IGNORECASE,
    )
    if len(matches) != 1 or re.search(
        r"up to|potential|proposed|expects?", text, re.IGNORECASE
    ):
        return None
    fields = [
        ("商业合同", r"contract|order", "营收"),
        ("司法监管", r"fine|penalty", "经营现金流"),
        ("商业化", r"capital expenditure|capex", "自由现金流"),
    ]
    for kind, pattern, den in fields:
        if v["event_type"] == kind and re.search(pattern, text, re.IGNORECASE):
            n, unit = matches[0]
            try:
                value = (
                    float(n.replace(",", ""))
                    * {
                        "billion": 1e9,
                        "bn": 1e9,
                        "b": 1e9,
                        "mn": 1e6,
                        "million": 1e6,
                        "m": 1e6,
                        "thousand": 1000,
                        "k": 1000,
                        "": 1,
                    }[unit.lower()]
                )
            except (KeyError, ValueError):
                return None
            q = ratio(value, m.get(den))
            if q is not None:
                return {"usd": value, "relative": q, "basis": den}
    return None


def read_events(e, at, watch):
    out = {k: {} for k in watch}
    with contextlib.closing(e.db()) as c:
        rows = c.execute(
            """SELECT w.id,w.seen,w.provider,v.processed,v.payload,w.original,w.published,w.stored,w.model_ms FROM wire w JOIN wire_event v ON v.wid=w.id
    WHERE julianday(v.processed)<=julianday(?) AND julianday(w.seen)>=julianday(?)-90
    ORDER BY w.id""",
            (at, at),
        )
        for (
            wid,
            seen,
            name,
            processed,
            raw,
            original,
            provider,
            stored,
            model_ms,
        ) in rows:
            v = json.loads(raw)
            if stamp(v["time"]) > at:
                continue
            for sym in set(v["affected_entities"]).intersection(watch):
                v = json.loads(raw)
                if "perEntity" in v:
                    entity = v.pop("perEntity").get(sym)
                    if entity:
                        v.update(entity)
                    else:
                        v.update(direction=None, direct_impact=None, verifiedSpan=False)
                group = out[sym]
                key = v["event_id"]
                old = group.get(key)
                if (
                    old
                    and not v["novelty"]
                    and (old["verifiedSpan"] or not v["verifiedSpan"])
                ):
                    old["reports"] += 1
                    continue
                group[key] = dict(
                    v,
                    wid=wid,
                    source=name,
                    seen=seen,
                    processed=processed,
                    original=original,
                    provider=provider,
                    stored=stored,
                    model_ms=model_ms,
                    reports=1 + (old or {}).get("reports", 0),
                )
    return out


def economic(s, sym, at, m):
    panel = {}
    for code in (
        "DFII10",
        "BAMLH0A0HYM2",
        "DTWEXBGS",
        "VIXCLS",
        "DGS10",
        "CPIAUCSL",
        "UNRATE",
        "FEDFUNDS",
        "INDPRO",
    ):
        rows = sorted(
            [r for r in s.read("macro", at, code) if r["data"]["value"] is not None],
            key=lambda r: r["period"],
        )
        if not rows:
            continue
        row = rows[-1]
        value = row["data"]["value"]
        old = (
            dt.datetime.fromisoformat(at).date() - dt.date.fromisoformat(row["period"])
        ).days
        if old > (100 if code in ("CPIAUCSL", "UNRATE", "FEDFUNDS", "INDPRO") else 10):
            continue
        panel[code] = {
            "value": value,
            "date": row["period"],
            "delta": value - rows[-2]["data"]["value"] if len(rows) > 1 else None,
            "available": row["available"],
        }
    exposure = []
    if m.get("负债率", 0) > 0.7 or m.get("利息保障", 999) < 2:
        exposure.append("杠杆较高，核对融资成本")
    if m.get("自由现金流", 0) < 0:
        exposure.append("现金消耗，关注信用利差")
    if m.get("PS 近似", 0) > 10:
        exposure.append("高销售倍数，关注实际利率")
    return panel, exposure


def routes(s, sym, source, at):
    out = []
    for side, path, proof in industry._paths(s, sym, at):
        if path[0] not in source:
            continue
        for ev in source[path[0]].values():
            if (
                sym in ev["affected_entities"]
                or ev["materiality"] < 0.75
                or af.age(at, ev["time"]) > 7
            ):
                continue
            out.append(
                {
                    "path": path,
                    "side": side,
                    "event": ev["headline"],
                    "url": ev["url"],
                    "links": [r["source"] for r in proof],
                    "attention": round(0.5 ** len(proof) * ev["confidence"], 4),
                    "impact": None,
                }
            )
    return out[:8]


def evaluate(s, row, events, at, sector="", facts=None, splits=None):
    sym = row["symbol"]
    m, alerts, filing = finance(
        s, sym, at, None if "行情待更新" in row["flags"] else row["price"]
    )
    financial = bool(
        re.search(r"bank|financ|insurance|broker|depository", sector, re.IGNORECASE)
    )
    if financial:
        alerts = [
            v
            for v in alerts
            if v not in ("流动比率低于 1", "经营现金净流出", "营业利润未覆盖利息")
        ]
        alerts.append("金融业需核对资本充足率与资产质量")
        for key in ("FCF 收益率近似", "PS 近似", "利息保障", "流动比率"):
            m.pop(key, None)
    macro, exposure = economic(s, sym, at, m)
    f = row["factors"]
    valuation = (
        multiples.evaluate(
            s,
            sym,
            at,
            row.get("day"),
            row.get("price"),
            facts,
            splits,
            macro.get("DGS10"),
            financial,
        )
        if facts is not None
        else None
    )
    if (
        valuation
        and valuation["signal"] is not None
        and f["valuation"]["score"] is None
    ):
        f = {
            **f,
            "valuation": af.describe(
                valuation["signal"], valuation["confidence"], at, valuation["status"]
            ),
        }
        valuation["used"] = True
    scores = {
        k: round(50 + 50 * v["score"], 2) if v["score"] is not None else None
        for k, v in f.items()
    }
    if financial:
        exposure = ["金融业 · 关注利差及资本充足率"]
    if sector and re.search(
        r"mining|crude|steel|semiconductor|petroleum", sector, re.IGNORECASE
    ):
        exposure.append("周期行业 · 单年盈利可能偏离正常水平")
    if m.get("净利润", 1) <= 0:
        exposure.append("未盈利 · 不使用负市盈率")
    candidates = []
    for event in events.values():
        v = event.copy()
        hours = af.age(at, v["time"]) * 24
        half = v["impact_horizon"]
        if hours > half * 6:
            continue
        v["financial_impact"] = magnitude(v, m)
        weight = (
            v["materiality"]
            * v["confidence"]
            * (v["relevance"] or 0)
            * 2 ** (-hours / half)
        )
        v["weight"] = weight
        v["effect"] = (
            weight * v["direction"]
            if v["verifiedSpan"] and v["direction"] is not None
            else None
        )
        candidates.append(v)
        if v["materiality"] >= 0.75 and v["risk_flags"]:
            alerts.append(v["event_type"] + " · 需查原文")
    candidates.sort(key=lambda v: v["weight"], reverse=True)
    # One issuer, same short-window mechanism, overlapping specific proof.
    # Keep both citations but never let a reworded report cast another vote.
    seen_proofs = []
    for v in candidates:
        if not v["effect"] or not v.get("mechanism"):
            continue
        words = set(
            re.findall(
                r"[a-z]{5,}|[0-9]+[.,]?[0-9]*",
                (v["headline"] + " " + v["evidence"]).lower(),
            )
        )
        for previous, terms in seen_proofs:
            if (
                previous["mechanism"] != v["mechanism"]
                or abs(af.age(at, previous["time"]) - af.age(at, v["time"])) > 2
            ):
                continue
            if (
                len(words & terms) >= 5
                and len(words & terms) / max(1, min(len(words), len(terms))) >= 0.38
            ):
                v["effect"] = None
                v["risk_flags"] = [*v["risk_flags"], "相似事实仅保留一票"]
                v["duplicateOf"] = previous["event_id"]
                break
        if v["effect"] is not None:
            seen_proofs.append((v, words))
    usable = [v for v in candidates if v["effect"] is not None]

    def signal(skip=None):
        rows = [v for v in usable if v["event_id"] != skip][:8]
        return sum(v["effect"] for v in rows) / max(1, sum(v["weight"] for v in rows))

    scores["news"] = round(50 + 50 * signal(), 2) if usable else None
    # No additional network propagation until direction and exposure are verified.
    if "传导" in f["industry"]["detail"] or "上下游" in f["industry"]["detail"]:
        scores["industry"] = None
    risks = sum(
        a in ("年报亏损", "经营现金净流出", "流动比率低于 1", "营业利润未覆盖利息")
        for a in alerts
    )
    penalty = min(15, risks * 4)
    for v in usable:
        if (
            v["direction"] == -1
            and v["materiality"] >= 0.75
            and v["stage"] in ("公告", "结果", "执行")
            and v["event_type"] in ("破产退市", "审计会计", "召回安全")
        ):
            alerts.append(v["event_type"] + " · 核查原始披露")
    out = {}
    for name, (days, weights) in HORIZONS.items():
        parts = {}
        coverage = 0
        for k, weight in zip(af.NAMES, weights):
            value = scores[k]
            if value is None or not weight:
                continue
            confidence = (
                min(1, sum(v["weight"] for v in usable[:8]))
                if k == "news"
                else af.confidence(k, f[k], at)
            )
            coverage += confidence * weight
            parts[k] = round(
                (value - 50) * weight / 100 * (1 if k == "news" else confidence), 4
            )
        enough = len(parts) >= 2 and coverage >= 25
        raw = 50 + sum(parts.values())
        risk = penalty * (0.25 if name == "impact" else 1)

        def score(value, risk=risk, enough=enough):
            return round(max(0, min(100, value - risk)), 3) if enough else None

        out[name] = {
            "days": days,
            "score": score(raw),
            "linear": score(raw, 0),
            "penalty": risk,
            "coverage": round(coverage, 2),
            "parts": parts,
            "confidence": round(coverage * min(1, len(parts) / 4), 2),
        }
        if name == "swing":
            for v in candidates:
                v["marginal"] = (
                    round(
                        score(raw)
                        - score(
                            raw - weights[0] / 2 * (signal() - signal(v["event_id"]))
                        ),
                        4,
                    )
                    if enough and v["effect"] is not None
                    else None
                )
    return {
        "symbol": sym,
        "at": at,
        "baseline": row["baseline"],
        "scores": scores,
        "risk": penalty if m else None,
        "alerts": list(dict.fromkeys(alerts)),
        "metrics": m,
        "multiples": valuation,
        "filing": filing,
        "macro": macro,
        "exposure": exposure,
        "events": sorted(candidates, key=lambda r: r["effect"] is None)[:25],
        "bands": out,
    }


def lock_pairs(s, data, entry, issued, cut):
    if issued >= stamp(entry + "T09:30") or data["at"] > issued:
        return
    # Separate first-exposure locks; never overwrite the production ledger.
    for arm in ("news", "valuation"):
        if arm == "valuation" and not (data.get("multiples") or {}).get("used"):
            continue
        if arm == "news" and not any(
            v.get("method") == "issuer-v2" and v["effect"] for v in data["events"]
        ):
            continue
        if not any(
            b["score"] is not None and b["parts"].get(arm)
            for b in data["bands"].values()
        ):
            continue
        s.db.execute(
            "insert or ignore into research_pair values(?,?,?,?,?)",
            (data["symbol"], entry, arm, issued, cut),
        )


def pair_report(s, sym):
    result = []
    for arm in ("news", "valuation"):
        for days, label in [
            (1, "impact"),
            (3, "impact"),
            (5, "swing"),
            (10, "swing"),
            (126, "quality"),
        ]:
            if not HORIZONS[label][1][list(af.NAMES).index(arm)]:
                continue
            pending = 0
            pairs = []
            for entry, issued, at, raw, y, settled in s.db.execute(
                """select p.entry,p.issued,c.at,c.body,r.body,r.settled from research_pair p
                join research_cut c on c.id=p.cut and p.symbol=c.symbol
                left join research_result r on r.symbol=p.symbol and r.entry=p.entry and r.horizon=?
                where p.symbol=? and arm=? order by p.entry""",
                (days, sym, arm),
            ):
                if not at <= issued < stamp(entry + "T09:30"):
                    continue
                b = json.loads(raw)["bands"][label]
                if b["score"] is None or not b["parts"].get(arm):
                    continue
                if not y:
                    pending += 1
                    continue
                if settled <= issued:
                    continue
                y = json.loads(y)
                if y["available"] < stamp(entry + "T09:30") or y["available"] > settled:
                    continue
                # A bounded exposure times actual excess return. This is an
                # attribution diagnostic, not the return of a tradable strategy.
                control = max(
                    0,
                    min(
                        100,
                        50
                        + sum(v for k, v in b["parts"].items() if k != arm)
                        - b["penalty"],
                    ),
                )
                pairs.append((b["score"] - control) / 50 * (y["actual"] - y["spy"]))
            result.append(
                dict(
                    arm=arm,
                    days=days,
                    pending=pending,
                    settled=len(pairs),
                    attribution=round(sum(pairs) / len(pairs) * 10000, 3)
                    if pairs
                    else None,
                )
            )
    return result


def update(s, e, watch, at, days, prices, files=None):
    import wire

    if not wire.config(e)["shadow"]:
        return
    setup(s)
    source = read_events(e, at, watch)
    valuationOn = wire.config(e).get("multiples", False)
    facts = multiples.read(e, at) if valuationOn else {}
    splits = None
    if facts:
        with contextlib.suppress(Exception):
            splits = multiples.actions(files or {}, at)
    sectors = {}
    with contextlib.closing(e.db()) as c:
        for symbol, sector, ts in c.execute(
            "select json_extract(body,'$.symbol'),json_extract(body,'$.industry'),ts from cache where id like 'earnings:v1:%'"
        ):
            if ts <= dt.datetime.fromisoformat(at).timestamp() and sector:
                sectors[symbol] = sector
        for key, sector in c.execute(
            "select id,body from cache where id like 'wire:sector:%' and ts<=?",
            (dt.datetime.fromisoformat(at).timestamp(),),
        ):
            sectors[key.split(":")[-1]] = json.loads(sector)
    comparables = {}
    for peer in watch:
        if peer in sectors and prices.get(peer):
            bars = prices[peer]
            if af.age(at, bars[-1][3]) <= 5:
                comparables[peer] = finance(s, peer, at, bars[-1][1])[0]
    touched = set()
    with s.db:
        for sym in watch:
            raw = s.db.execute(
                "select body from agent_snap where symbol=? and at<=? order by id desc limit 1",
                (sym, at),
            ).fetchone()
            if not raw:
                continue
            row = json.loads(raw[0])
            if not row.get("baseline"):
                continue
            sector = sectors.get(sym, "")
            data = evaluate(
                s,
                row,
                source[sym],
                at,
                sector,
                facts.get(sym, {}) if valuationOn else None,
                splits,
            )
            data["sector"] = sector
            data["peers"] = {}
            for metric in ("PE 近似", "PS 近似", "PB 近似", "FCF 收益率近似"):
                if not sector or metric not in data["metrics"]:
                    continue
                available = {
                    k: v[metric]
                    for k, v in comparables.items()
                    if k != sym and sectors.get(k) == sector and metric in v
                }
                if len(available) >= 2:
                    data["peers"][metric] = {
                        "names": sorted(available),
                        "percentile": round(
                            100
                            * sum(
                                v <= data["metrics"][metric] for v in available.values()
                            )
                            / len(available),
                            1,
                        ),
                    }
            data["baseAt"] = row["at"]
            data["revision"] = 2
            data["paths"] = routes(s, sym, source, at)
            prev = latest(s, sym)
            issued = now()
            entry = ar.next_open(days, issued)
            if (
                prev
                and prev.get("revision") == data["revision"]
                and prev.get("multiples") == data["multiples"]
                and prev.get("sector") == sector
                and prev["bands"] == data["bands"]
                and prev["baseAt"] == row["at"]
                and prev.get("paths") == data["paths"]
                and prev["events"] == data["events"]
                and prev.get("peers") == data["peers"]
                and prev["macro"] == data["macro"]
            ):
                cut = prev["id"]
            else:
                cut = s.db.execute(
                    "insert into research_cut(symbol,at,model,body) values(?,?,?,?)",
                    (sym, at, "V9-shadow", encode(data)),
                ).lastrowid
            if (
                entry
                and prices.get("SPY")
                and row["day"]
                and row["day"] < entry
                and issued < stamp(entry + "T09:30")
                and row["day"] == prices["SPY"][-1][0]
                and "行情待更新" not in row["flags"]
            ):
                s.db.execute(
                    "insert or ignore into research_forward values(?,?,?,?)",
                    (sym, entry, issued, cut),
                )
                lock_pairs(s, data, entry, issued, cut)
            touched.update(
                v["wid"]
                for v in data["events"]
                if v["effect"] is not None and v["marginal"] is not None
            )
        bars = {k: {r[0]: r for r in rows} for k, rows in prices.items()}
        for sym, entry in s.db.execute(
            "select symbol,entry from research_forward where entry>=? and entry<?",
            (str(dt.date.fromisoformat(at[:10]) - dt.timedelta(days=365)), at[:10]),
        ):
            if sym not in bars:
                continue
            for n in (1, 3, 5, 10, 126):
                if s.db.execute(
                    "select 1 from research_result where symbol=? and entry=? and horizon=?",
                    (sym, entry, n),
                ).fetchone():
                    continue
                end = ar.maturity(days, entry, n)
                if not end:
                    continue
                result = ar.result(bars, sym, entry, end, at)
                if result:
                    s.db.execute(
                        "insert into research_result values(?,?,?,?,?)",
                        (sym, entry, n, at, encode(dict(result, end=end))),
                    )
    if touched:
        with contextlib.closing(e.db()) as c, c:
            c.executemany(
                "update wire set scored=coalesce(scored,?) where id=?",
                [(wire.now(), i) for i in touched],
            )


def latest(s, sym):
    row = s.db.execute(
        "select id,body from research_cut where symbol=? order by id desc limit 1",
        (sym,),
    ).fetchone()
    return dict(json.loads(row[1]), id=row[0]) if row else None


def view(s, sym):
    setup(s)
    d = latest(s, sym)
    if not d:
        return None
    d["pairs"] = pair_report(s, sym)
    d["history"] = [
        {"at": r[0], "score": r[1]}
        for r in s.db.execute(
            "select at,json_extract(body,'$.bands.swing.score') from research_cut where symbol=? order by id desc limit 30",
            (sym,),
        )
    ]
    day = str(dt.datetime.fromisoformat(d["at"]).astimezone(NY).date())
    first = s.db.execute(
        "select json_extract(body,'$.bands.swing.score') from research_cut where symbol=? and at>=? order by id limit 1",
        (sym, stamp(day)),
    ).fetchone()
    v = d["bands"]["swing"]["score"]
    d["percentiles"] = {}
    for key in ("PE 近似", "PS 近似", "PB 近似", "FCF 收益率近似"):
        if key not in d["metrics"]:
            continue
        prior = s.db.execute(
            """SELECT json_extract(body,?) FROM research_cut WHERE id IN
   (SELECT max(id) FROM research_cut WHERE symbol=? AND at<? GROUP BY substr(at,1,10))""",
            ('$."metrics"."' + key + '"', sym, stamp(day)),
        ).fetchall()
        valid = [r[0] for r in prior if r[0] is not None]
        if len(valid) >= 20:
            d["percentiles"][key] = round(
                100 * sum(v <= d["metrics"][key] for v in valid) / len(valid), 1
            )
    d["delta"] = (
        round(v - first[0], 3)
        if first and first[0] is not None and v is not None
        else None
    )
    return d
