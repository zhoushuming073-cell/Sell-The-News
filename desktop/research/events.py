"""Event extraction. Facts are confined to source spans, never free-form model numbers."""

import contextlib
import json
import re
import time

import wire
import ai_router

TYPES = {
    "破产退市": r"bankrupt|chapter (?:7|11)|delist|going concern|insolven|liquidation",
    "审计会计": r"restatement|restates?|accounting irregular|material weakness|auditor|non-reliance",
    "召回安全": r"recall|safety incident|fatal|explosion|data breach",
    "临床审批": r"clinical trial|phase (?:[123]|i+)|fda|drug approval|pivotal trial|primary endpoint",
    "司法监管": r"appeals? court|court ruling|patent appeal|court rules|circuit rules|penalt|lawsuit|litigation|antitrust|settlement|indict|subpoena|fine[ds]?\b|investigation",
    "政策贸易": r"tariff|geopolitic|export (?:control|ban|limit|restrict|licen)|sanction|embargo|geopolitical",
    "融资稀释": r"public offering|direct offering|dilut|share issuance|equity financing|private placement|424b5|s-3\b",
    "债务偿付": r"debt|convertible notes|default|credit facility|refinanc|liquidity crisis|bond issue",
    "并购处置": r"merger|acqui[rs]|takeover|divest|asset sale|buyout",
    "资本回报": r"repurchase|buyback|dividend",
    "业绩指引": r"guidance|profit warning|cuts? forecast|raises? forecast|outlook|lowers? forecast",
    "财报": r"quarterly results|earnings|reports? (?:first|second|third|fourth)|financial results|10-[kq]\b|2\.02\b|20-f\b",
    "商业合同": r"contract|order\b|agreement|letter of intent|memorandum of understanding|awarded",
    "商业化": r"installs? |deliver(?:s|ed) |launch|unveil|commerciali[zs]|product|prototype|first shipment",
    "供应链": r"suppl|shipment|production|capacity|shortage|inventory|chip price",
    "公司治理": r"resign|appoint|ceo|cfo|executive|board of directors|5\.02\b",
    "竞争格局": r"compet|market share|rival|price war|loses? ground",
    "宏观": r"federa[l] reserve|treasury|monetary|inflation|employment|payroll|interest rate|gdp|credit spread|oil price",
    "评级": r"price target|upgrade|downgrade|analyst|reiterat|overweight|outperform",
    "传闻": r"rumo[u]?r|sources? say|unconfirmed|reportedly|in talks",
}
HALF = {
    "传闻": 4,
    "评级": 10,
    "财报": 96,
    "业绩指引": 120,
    "商业合同": 168,
    "政策贸易": 336,
    "司法监管": 240,
    "破产退市": 504,
    "审计会计": 336,
    "召回安全": 168,
    "临床审批": 120,
}
RISK = {"破产退市", "审计会计", "召回安全", "司法监管", "债务偿付", "融资稀释"}
QUALIFIERS = r"non[- ]binding|letter of intent|memorandum of understanding|potential|propos|seeks?|could|may\b|expects?|intent to|authoriz|submitted|application|accepted for review|initiates?|starts? (?:a )?trial|plans? to|prototype|demonstrat|showcas|aims? to|possible|targets?\b|estimates?"


# SEC Form 8-K item headings identify subject matter only. The order is
# risk triage, never a directional signal. Generic 7.01 / 8.01 / 9.01
# disclosures need the filing text. Do not interpret numbers in other feeds.
ITEMS = {
    "1.03": ("破产退市", "破产或接管"),
    "3.01": ("破产退市", "上市资格或退市通知"),
    "4.02": ("审计会计", "历史财报可靠性通知"),
    "1.05": ("召回安全", "重大网络安全事件"),
    "2.04": ("债务偿付", "债务或或有义务触发事项"),
    "2.03": ("债务偿付", "新增直接或或有财务义务"),
    "3.02": ("融资稀释", "未注册股权证券出售"),
    "4.01": ("审计会计", "审计师变更"),
    "2.02": ("财报", "经营与财务结果"),
    "2.01": ("并购处置", "收购或处置完成"),
    "5.01": ("公司治理", "控制权变动"),
    "5.02": ("公司治理", "董事高管或薪酬事项"),
    "5.03": ("公司治理", "章程或财年变更"),
    "5.07": ("公司治理", "股东表决事项"),
}


def filing_topics(n):
    if n.get("via") != "SEC":
        return []
    form = n.get("filing", "").removesuffix("/A")
    if form == "DEF 14A":
        return [("公司治理", "股东委托书")]
    if form in ("10-K", "10-Q", "20-F", "40-F"):
        return [("财报", form + " 定期报告")]
    if form != "8-K":
        return []
    items = n.get("items")
    if items is None:
        match = re.search(r"· 8-K(?:/A)? ([0-9.,]+)(?: |$)", n["title"])
        items = match[1] if match else ""
    codes = {x.strip() for x in items.split(",")}
    return [
        (kind, code + " " + desc)
        for code, (kind, desc) in ITEMS.items()
        if code in codes
    ]


def topic(n):
    topics = filing_topics(n)
    return topics[0][0] if topics else classify(n["title"])


def classify(t):
    if ai_router.is_schedule(t):
        return ai_router.SCHEDULE
    return next((k for k, p in TYPES.items() if re.search(p, t, re.IGNORECASE)), "其他")


def stage(t):
    if ai_router.is_schedule(t):
        return "预告"
    if ai_router.CORRECTION.search(t):
        return "修正"
    if re.search(TYPES["传闻"], t, re.IGNORECASE):
        return "传闻"
    if re.search(
        r"\b(?:reports|posts|releases)\b.{0,60}\b(?:results|earnings|eps)\b", t, re.I
    ):
        return "结果"
    if re.search(QUALIFIERS, t, re.IGNORECASE):
        return "初步"
    if re.search(
        r"completed|closed the|received .*approval|approved|met .*endpoint|failed|actual repurchases|recognized revenue|final judgment",
        t,
        re.IGNORECASE,
    ):
        return "结果"
    if re.search(
        r"commences|execution|delivered|underway|progress|begins", t, re.IGNORECASE
    ):
        return "执行"
    if re.search(
        r"announce|filed|reports?|entered|signed|signs|finalized|awarded|declares?",
        t,
        re.IGNORECASE,
    ):
        return "公告"
    return "未知"


def words(t):
    return set(re.findall(r"[a-z]{3,}|\d+(?:\.\d+)?", t.lower())) - {
        "the",
        "for",
        "with",
        "from",
        "and",
        "that",
        "its",
        "has",
        "are",
        "will",
        "this",
        "now",
        "new",
        "stock",
        "shares",
        "news",
    }


def similar(a, b):
    x, y = words(a), words(b)
    return len(x & y) / max(1, len(x | y))


def amounts(text):
    return sorted(
        set(
            re.findall(
                r"(?:\$|USD\s*)[\d.,]+(?:\s*(?:billion|million|thousand|bn|mn|[KMB]))?\b|[\d.]+%",
                text,
                re.IGNORECASE,
            )
        )
    )


def cluster(c, ev, n, row):
    title = n["title"]
    syms = ev["affected_entities"]
    kind = ev["event_type"]
    key = wire.digest(wire.norm(title) + str(syms) + n["published"][:10])
    for raw, url, ts in c.execute(
        """select v.payload,w.urlkey,w.seen from wire_event v join wire w on v.wid=w.id
  where w.seen>=? and w.id<? order by w.id desc limit 3500""",
        (wire.iso(wire.epoch(row["seen"]) - 7 * 86400), row["id"]),
    ):
        other = json.loads(raw)
        if set(syms) != set(other["affected_entities"]) and not set(syms).intersection(
            other["affected_entities"]
        ):
            continue
        if abs(wire.epoch(n["published"]) - wire.epoch(other["time"])) > 7 * 86400:
            continue
        old = other["headline"]
        same = (
            bool(url and url == row["urlkey"])
            or (other.get("accession") and other["accession"] == ev.get("accession"))
            or (
                other.get("contentHash")
                and other["contentHash"] == ev.get("contentHash")
            )
        )
        if (
            not same
            and kind != other["event_type"]
            and not (similar(old, title) >= 0.86)
        ):
            continue
        score = similar(old, title)
        if (
            not same
            and score < 0.72
            and not (
                syms
                and kind != "其他"
                and score >= 0.45
                and amounts(old)
                and amounts(old) == amounts(title)
            )
        ):
            continue
        # A vendor changing its timestamp is not a correction. Keep both
        # versions when the economic terms, polarity or delivery stage change.
        old_rev = other.get("effectiveRevision") or ai_router.revision(old, stage(old))
        old_change = other.get("sourceChange")
        source_change = ev.get("sourceChange") and ev.get("sourceChange") != old_change
        if ev["effectiveRevision"] == old_rev and not source_change:
            ev["sameRevision"] = True
            return other["event_id"], 0, other["story"]
        change = (
            source_change
            or ev["stage"] == "修正"
            or bool(ev.get("bodyCorrection"))
            or (
                other["story"] == ev["story"]
                and other.get("contentHash")
                and ev.get("contentHash")
                and ev["contentHash"] != other["contentHash"]
            )
            or re.findall(r"[-+]?\d+(?:\.\d+)?", old)
            != re.findall(r"[-+]?\d+(?:\.\d+)?", title)
            or re.findall(
                r"\b(?:not|no|beats?|misses|raises?|cuts?|approved|rejected|cancelled)\b",
                old.lower(),
            )
            != re.findall(
                r"\b(?:not|no|beats?|misses|raises?|cuts?|approved|rejected|cancelled)\b",
                title.lower(),
            )
            or amounts(old) != amounts(title)
            or other["stage"] != ev["stage"]
            or (other["direction"] != ev["direction"] and ev["direction"] is not None)
        )
        return other["event_id"], 0.65 if change else 0, other["story"]
    return key, 1, None


def choice_disagrees(kind, selection):
    return selection.get("kind") in TYPES and kind != selection["kind"]


def extract(n, body="", selection=None):
    title = n["title"]
    source = n["via"]
    kind = topic(n)
    span = (selection or {}).get("quote", "")
    valid = bool(span and len(span) >= 12 and span in body)
    if (
        valid
        and kind == "其他"
        and selection.get("kind") in TYPES
        and re.search(TYPES[selection["kind"]], span, re.IGNORECASE)
    ):
        kind = selection["kind"]
    evidence = span if valid else title
    phase = stage(title + " " + evidence)
    quality = (
        1
        if source in ("SEC", "SEC-Atom", "Fed", "BEA", "BIS")
        else 0.8
        if source.startswith("IR-")
        else 0.65
    )
    qualified = phase in ("初步", "传闻") or re.search(
        QUALIFIERS, evidence, re.IGNORECASE
    )
    direction = (selection or {}).get("direction") if valid else None
    if (
        direction not in (-1, 0, 1)
        or phase in ("未知", "修正")
        or qualified
        or len(n["symbols"]) != 1
        or kind in ("其他", "传闻")
    ):
        direction = None
    risks = [v for _, v in filing_topics(n)]
    if kind in RISK:
        risks.append(kind + "待核实")
    if phase == "未知":
        risks.append("披露阶段不明")
    if valid and choice_disagrees(kind, selection):
        risks.append("类别冲突，待复核")
        direction = None
    if (
        valid
        and direction == 1
        and kind == "商业合同"
        and not re.search(
            r"awarded|wins?|supplier|will provide|received .*order",
            evidence,
            re.IGNORECASE,
        )
    ):
        risks.append("合同收付角色待确认")
        direction = None
    if n.get("filing", "").endswith("/A") or len(filing_topics(n)) > 1:
        direction = None
        risks.append("修订或多事项，核对全文")
    if qualified:
        risks.append("非最终结果")
    if not valid:
        risks.append("缺逐字正文证据")
    if len(n["symbols"]) > 1:
        risks.append("多实体需分开核对")
    certainty = 0.25 if qualified else 0.8 if valid else 0.5
    importance = (
        0.9
        if kind in RISK | {"财报", "业绩指引", "临床审批", "政策贸易"}
        else 0.6
        if kind not in ("其他", "评级", "传闻")
        else 0.2
    )
    if qualified:
        importance *= 0.45
    source_text = body or n.get("summary") or ""
    return ai_router.correct_event(
        {
            "effectiveRevision": ai_router.revision(title, stage(title), source_text),
            "sourceChange": n.get("sourceChange"),
            "bodyCorrection": bool(ai_router.CORRECTION.search(source_text))
            or bool(n.get("sourceChange")),
            "event_id": None,
            "event_type": kind,
            "event_summary": evidence[:600],
            "affected_entities": n["symbols"],
            "direct_impact": direction,
            "indirect_impact": None,
            "direction": direction,
            "materiality": importance,
            "novelty": None,
            "certainty": certainty,
            "surprise": None,
            "relevance": 0.55 if n.get("matched") else 1 if n["symbols"] else None,
            "source_quality": quality,
            "financial_impact": None,
            "impact_horizon": HALF.get(kind, 24),
            "confidence": round(certainty * quality * (1 if valid else 0.4), 3),
            "evidence": evidence[:600],
            "risk_flags": risks,
            "stage": phase,
            "story": n["id"],
            "headline": title,
            "time": n["published"],
            "url": n["url"],
            "contentHash": wire.digest(body) if body else None,
            "verifiedSpan": valid,
            "model": selection.get("model") if valid else None,
        }
    )


def select(e, body):
    sentences = []
    for line in re.split(
        r"(?<!\b[A-Z]\.)(?<!Mr\.)(?<!Ms\.)(?<!Dr\.)(?<!Inc\.)(?<!Corp\.)(?<=[.!?。])\s+|\n+",
        body.strip(),
    ):
        if (
            12 <= len(line) <= 600
            and sum(len(t.encode()) for t in sentences) + len(line.encode()) < 3700
        ):
            sentences.append(line)
        if len(sentences) >= 16:
            break
    if not sentences:
        return None
    schema = {
        "kind": {"type": "string", "enum": [*TYPES, "其他"]},
        "sentence": {"type": "integer", "enum": list(range(len(sentences)))},
        "direction": {"type": "integer", "enum": [-1, 0, 1, 2]},
    }
    data = e.generate(
        schema,
        "只用原文。选择含关键事实的原文句子序号，保留否定和限定词。区分获批与受理、授权与执行、意向与合同、收入与潜在金额、试验启动与成功、流动性和稀释。已证实经济影响用方向 -1/0/1，不确定用 2，不猜预期。",
        {"source": dict(enumerate(sentences))},
        False,
    )
    i = data.get("sentence")
    if type(i) != int or not 0 <= i < len(sentences):
        return None
    return {**data, "quote": sentences[i], "model": ai_router.model_name(e)}


def refine(e, n, body):
    with e.inference_lock(background=getattr(e._worker, "auto", False)):
        choice = select(e, body)
    return extract(n, body, choice) if choice else None


def attach(c, n, event):
    if not event:
        return
    event["revision"] = n["updated"]
    row = c.execute(
        "select v.wid,v.payload from wire w join wire_event v on w.id=v.wid where w.story=? and w.rev=? order by w.id desc limit 1",
        (n["id"], n["updated"]),
    ).fetchone()
    if not row:
        return
    previous = json.loads(row[1])
    for k in [
        "event_id",
        "previous",
        "novelty",
        "accession",
        "sameRevision",
        "effectiveRevision",
    ]:
        event[k] = previous.get(k)
    c.execute(
        "update wire_event set payload=?,processed=? where wid=?",
        (json.dumps(event, ensure_ascii=False), wire.now(), row[0]),
    )


def drain(e, limit=60):
    with contextlib.closing(e.db()) as c:
        c.row_factory = __import__("sqlite3").Row
        pending = c.execute(
            """select * from wire where processed is null order by (provider='SEC') desc,id limit ?""",
            (limit,),
        ).fetchall()
        for row in pending:
            n = json.loads(row["raw"])
            try:
                story = c.execute(
                    "select body from news where id=? and updated=?",
                    (row["story"], row["rev"]),
                ).fetchone()
                if story:
                    obj = json.loads(story[0])
                    # Use the captured headline and summary even if the vendor
                    # reused its timestamp for a later correction.
                    if c.execute(
                        "SELECT 1 FROM wire WHERE story=? AND rev=? AND id>? LIMIT 1",
                        (row["story"], row["rev"], row["id"]),
                    ).fetchone():
                        import html

                        obj["title"] = html.unescape(
                            (n.get("headline") or n["title"]).strip()
                        )[:800]
                        obj["summary"] = wire.clean(
                            n.get("summary") or n.get("teaser") or ""
                        )
                        obj.pop("sourceChange", None)
                else:
                    obj = {
                        "id": row["story"],
                        "title": n.get("headline") or n["title"],
                        "symbols": n.get("symbols") or [],
                        "published": row["published"] or row["original"] or row["seen"],
                        "via": row["provider"],
                        "url": n.get("url", ""),
                    }
                if row["provider"] == "SEC":
                    obj.update(filing=n.get("form", ""), items=n.get("items", ""))
                body = wire.clean(n.get("content", ""))
                ev = extract(obj, body)
                ev["accession"] = n.get("accession")
                ev["event_id"], ev["novelty"], ev["previous"] = cluster(c, ev, obj, row)
                result = c.execute(
                    "SELECT body FROM briefs WHERE story=? AND body IS NOT NULL ORDER BY json_extract(body,'$.at') DESC LIMIT 1",
                    (obj["id"],),
                ).fetchone()
                if result:
                    saved = json.loads(result[0]).get("event")
                    if (
                        saved
                        and saved.get("revision") == row["rev"]
                        and saved.get("headline") == obj["title"]
                        and saved.get("time") == obj["published"]
                        and saved.get("url") == obj.get("url")
                        and saved.get("sourceChange") == obj.get("sourceChange")
                    ):
                        for k in (
                            "event_id",
                            "novelty",
                            "previous",
                            "accession",
                            "sameRevision",
                            "effectiveRevision",
                        ):
                            saved[k] = ev.get(k)
                        ev = ai_router.correct_event(saved)
                stamp = wire.now()
                with c:
                    c.execute(
                        "insert or ignore into wire_event values(?,?,?)",
                        (row["id"], json.dumps(ev, ensure_ascii=False), stamp),
                    )
                    c.execute(
                        "update wire set processed=? where id=?", (stamp, row["id"])
                    )
            except (ValueError, TypeError, KeyError):
                with c:
                    wire.reject(c, row["provider"], n, "事件解析失败")
                    c.execute(
                        "update wire set processed=? where id=?",
                        (wire.now(), row["id"]),
                    )
    return len(pending)


def refresh_filing_topics(e):
    # Re-index only preliminary, unscored classifications, retain the prior
    # payload, original clocks, already locked cuts and first-seen keys.
    with contextlib.closing(e.db()) as c, c:
        if c.execute("select 1 from cache where id='wire:items-v1'").fetchone():
            return
        rows = c.execute("""select w.id,w.raw,v.payload,v.processed from wire w join wire_event v on w.id=v.wid
                     where w.provider='SEC' and w.scored is null and json_extract(v.payload,'$.verifiedSpan')=0""").fetchall()
        for wid, raw, previous, ts in rows:
            data = json.loads(raw)
            old = json.loads(previous)
            obj = dict(
                via="SEC",
                filing=data.get("form", ""),
                items=data.get("items", ""),
                title=old["headline"],
                id=old["story"],
                published=old["time"],
                symbols=old["affected_entities"],
                url=old["url"],
            )
            if not filing_topics(obj):
                continue
            update = extract(obj)
            if (
                update["risk_flags"] == old["risk_flags"]
                and update["event_type"] == old["event_type"]
            ):
                continue
            payload = {
                **old,
                **update,
                "event_id": old["event_id"],
                "novelty": old["novelty"],
                "beforeItems": {"at": ts, "payload": old},
            }
            c.execute(
                "update wire_event set payload=?,processed=? where wid=? and payload=?",
                (json.dumps(payload, ensure_ascii=False), wire.now(), wid, previous),
            )
        c.execute(
            "insert or ignore into cache values(?,?,?)",
            ("wire:items-v1", int(time.time()), "true"),
        )


def monitor(e):
    refreshed = False
    while True:
        try:
            enabled = wire.config(e)["events"]
            if enabled and not refreshed:
                refresh_filing_topics(e)
                refreshed = True
            if enabled and drain(e):
                continue
        except Exception as exc:  # noqa: BLE001 - isolate collector task
            with contextlib.suppress(Exception):
                e.store("wire:analysis", type(exc).__name__)
        time.sleep(3)


# Classifiers route work. A vote needs a named entity, an exact sentence,
# a realized mechanism with lexical support and a separate full-text vote.
MECHANISMS = {
    "胜诉或免责": (
        1,
        "司法监管",
        r"in favou?r of|protected from|dismissed|avoid(?:s|ed) .*liabilit|cleared of|won .*appeal|overturn|reversed",
    ),
    "确定罚款或败诉": (
        -1,
        "司法监管",
        r"\bpenalty\b|\bfined?\b|ordered to pay|lost .*appeal|liable for",
    ),
    "取得订单": (
        1,
        "商业合同",
        r"awarded|secured|won|wins?|received .*(?:order|contract)|to supply|will (?:supply|provide)",
    ),
    "订单取消": (
        -1,
        "商业合同",
        r"cancel(?:s|led|ed)|terminat(?:es|ed)|lost (?:the |a )?contract",
    ),
    "实际交付": (
        1,
        "商业化",
        r"deliver(?:ed|s)|install(?:ed|s)|installation and customer acceptance|customer accepted|shipped|began shipping|entered commercial service",
    ),
    "获批上市": (1, "临床审批", r"approved|granted .*approval|received .*clearance"),
    "审批拒绝或试验失败": (
        -1,
        "临床审批",
        r"reject(?:s|ed)|denied|failed|missed .*endpoint",
    ),
    "召回或安全事故": (-1, "召回安全", r"recall(?:ed|s)|data breach|safety incident"),
    "破产或违约": (
        -1,
        "破产退市",
        r"filed .*bankrupt|filed .*chapter|defaulted|insolven",
    ),
    "上调业绩指引": (
        1,
        "业绩指引",
        r"rais(?:es|ed)|lift(?:ed|s)|increas(?:ed|es)|upward",
    ),
    "下调业绩指引": (
        -1,
        "业绩指引",
        r"lower(?:ed|s)|cut[s]?|reduc(?:ed|es)|downward|slash(?:ed|es)",
    ),
    "财报改善": (1, "财报", r"grew|increas(?:ed|es)|rose|growth|higher|narrowed"),
    "财报恶化": (
        -1,
        "财报",
        r"fell|declin(?:e|ed)|decreas(?:ed|es)|widened|lower|dropped",
    ),
    "已增发稀释": (-1, "融资稀释", r"issued|completed .*offering|closed .*offering"),
    "已执行回购": (1, "资本回报", r"repurchased|bought back|completed .*repurchase"),
}
HOLD = r"\b(?:could|might|may (?!\d)|rumou?red|reportedly|non.binding|propos\w*|if|scheduled|would|intends?|seeking|expected to|plans? to|not|never|didn.t|denied reports|letter of intent|unconfirmed|considering|aims? to)\b"


def issuer_pattern(sym, name):
    stem = re.split(
        r"[, ]+(?:pbc|inc|corp|holdings?|plc|ltd|limited|co|group|class)\b",
        name.strip(),
        flags=re.I,
    )[0].strip(" ,.")
    terms = [re.escape(sym)] if len(sym) >= 4 else [r"\$" + re.escape(sym)]
    if len(stem) >= 4:
        terms.append(re.escape(stem))
        first = stem.split()[0]
        if len(first) >= 5 and first.lower() not in (
            "united",
            "american",
            "general",
            "first",
            "national",
            "international",
            "china",
            "global",
            "advanced",
            "super",
        ):
            terms.append(re.escape(first))
    return re.compile(r"(?<!\w)(?:" + "|".join(terms) + r")(?!\w)", re.I)


def passages(body, pattern):
    lines = [
        line.strip()
        for line in re.split(
            r"(?<!\b[A-Z]\.)(?<!Mr\.)(?<!Ms\.)(?<!Dr\.)(?<!Inc\.)(?<!Corp\.)(?<=[.!?。])\s+|\n+",
            body,
        )
        if 12 <= len(line.strip()) <= 600
    ]
    ranks = []
    for i, line in enumerate(lines):
        named = bool(pattern.search(line))
        action = any(re.search(rx, line, re.I) for _, _, rx in MECHANISMS.values())
        ranks.append((-(3 * named + 2 * action + (i == 0 or i == len(lines) - 1)), i))
    use = []
    for _, i in sorted(ranks):
        if len(use) >= 18:
            break
        if sum(len(lines[k].encode()) for k in use) + len(lines[i].encode()) <= 3200:
            use.append(i)
    return [lines[i] for i in sorted(use)]


def decide(n, sym, pattern, lines, choice, full, model):
    mechanism = choice.get("mechanism")
    idx = choice.get("sentence")
    span = lines[idx] if type(idx) is int and 0 <= idx < len(lines) else ""
    base = extract(n)
    reasons = []
    direction = None
    kind = base["event_type"]
    phase = base["stage"]
    if mechanism in MECHANISMS:
        vote, kind, rx = MECHANISMS[mechanism]
        if not re.search(rx, span, re.I):
            reasons.append("原句未证实该结果")
        if kind == "财报" and not re.search(
            r"revenue|profit|earnings|net (?:income|loss)|cash flow|margin|eps",
            span,
            re.I,
        ):
            reasons.append("缺少财务科目")
        if kind == "业绩指引" and not re.search(
            r"guidance|forecast|outlook", span, re.I
        ):
            reasons.append("缺少正式指引")
        if kind == "融资稀释" and not re.search(r"shares|stock|equity", span, re.I):
            reasons.append("未确认股权融资")
        if kind == "商业合同" and vote == 1 and choice.get("role") != "供方":
            reasons.append("未确认供方角色")
        if (
            kind == "临床审批"
            and vote == 1
            and re.search(
                r"application|accepted for review|trial initiation", span, re.I
            )
        ):
            reasons.append("不能确认上市获批")
        if choice.get("role") not in ("供方", "公司自身", "诉讼当事人"):
            reasons.append("不是直接受影响方")
        if not pattern.search(span):
            reasons.append("证据未直接点名目标企业")
        if choice.get("state") != "已确认" or re.search(
            HOLD, span + " " + n["title"], re.I
        ):
            reasons.append("尚未证实或包含条件")
        if phase in ("传闻", "修正") or n.get("filing", "").endswith("/A"):
            reasons.append("传闻或修正待核实")
        if full.get("direction") != {1: "利好", -1: "利空"}[vote]:
            reasons.append("全文与经济结果不一致")
        if re.search(
            r"\b(?:opinion|estimate|projects?|could|might|prospective)\b",
            n["title"],
            re.I,
        ):
            reasons.append("预测或评论待核实")
        if not reasons:
            direction = vote
            phase = "公告" if kind in ("商业合同", "业绩指引") else "结果"
    else:
        reasons.append("无可确认的单向经济结果")
    if not span:
        reasons.append("缺逐字正文证据")
    if kind in RISK:
        reasons.append(kind + "待核实")
    imp = 0.9 if kind in RISK | {"财报", "业绩指引", "临床审批", "政策贸易"} else 0.6
    if direction is None:
        imp = base["materiality"]
    return dict(
        direction=direction,
        direct_impact=direction,
        event_type=kind,
        stage=phase,
        mechanism=mechanism,
        role=choice.get("role"),
        state=choice.get("state"),
        fullVote=full.get("direction"),
        verifiedSpan=bool(span),
        model=model,
        evidence=span or base["headline"],
        event_summary=span or base["headline"],
        risk_flags=reasons,
        certainty=0.8 if direction else base["certainty"],
        materiality=imp,
        confidence=round(base["source_quality"] * 0.8, 3)
        if direction
        else base["confidence"],
        impact_horizon=HALF.get(kind, 24),
    )


def assess(e, n, body, impacts):
    base = extract(n, body)
    if ai_router.is_schedule(n["title"]):
        return ai_router.correct_event(dict(base, perEntity={s: {} for s in impacts}))
    mapping = e.cached("wire:tickers")[1] or {}
    per = {}
    enum = lambda a: dict(type="string", enum=a)
    for sym, full in sorted(
        impacts.items(),
        key=lambda item: item[1].get("direction") not in ("利好", "利空"),
    )[:4]:
        name = mapping.get(sym, {}).get("title", "")
        pattern = issuer_pattern(sym, name)
        lines = passages(body, pattern)
        if not lines or not any(pattern.search(line) for line in lines):
            per[sym] = dict(
                direction=None,
                direct_impact=None,
                risk_flags=["正文缺少可确认的企业名称"],
            )
            continue
        options = [
            (i, m)
            for i, line in enumerate(lines)
            if pattern.search(line)
            for m, (_, _, regex) in MECHANISMS.items()
            if re.search(regex, line, re.I)
        ]
        if not options:
            per[sym] = dict(
                direction=None,
                direct_impact=None,
                risk_flags=["未发现主体与已实现结果的共同证据"],
            )
            continue
        options = options[:12]
        schema = dict(
            pick=dict(type="integer", enum=list(range(len(options) + 1))),
            role=enum(["公司自身", "供方", "买方", "诉讼当事人", "仅被提及", "未知"]),
            state=enum(["已确认", "计划或申请", "传闻或条件", "不明"]),
        )
        prompt = (
            "只评估指定主体。pick 选择候选编号（从1开始），不是句子编号。候选中句子编号对应原文，必须直接支持目标主体的经济变化，不匹配选0。role 是目标身份（公司自身/供方/买方/诉讼当事人/仅被提及/未知），state 是进度（已确认/计划或申请/传闻或条件/不明）。"
            "买方支出不等于卖方订单。出席听证、展示、预测、分析师评论、意向、审批受理、评级、第三方交易均选无明确方向。已生效裁决或已公布业绩与正式指引可选已确认。"
            "胜诉方与败诉方分别判断。仅凭可能性或存在矛盾选无明确方向。"
        )
        try:
            inputs = {
                "target": sym,
                "company": name[:100],
                "sentences": dict(enumerate(lines)),
                "candidates": {
                    i + 1: {"句": item[0], "结果": item[1]}
                    for i, item in enumerate(options)
                },
            }
            with e.inference_lock(background=getattr(e._worker, "auto", False)):
                choice = e.generate(schema, prompt, inputs, False)
            pick = choice.get("pick")
            if type(pick) is int and 1 <= pick <= len(options):
                choice["sentence"], choice["mechanism"] = options[pick - 1]
            else:
                choice = {"mechanism": "无明确方向"}
            per[sym] = decide(n, sym, pattern, lines, choice, full, ai_router.model_name(e))
        except Exception as exc:
            per[sym] = dict(
                direction=None,
                direct_impact=None,
                risk_flags=["证据复核失败 · " + type(exc).__name__],
            )
    for sym, full in impacts.items():
        if sym not in per:
            per[sym] = {
                "direction": None,
                "direct_impact": None,
                "risk_flags": ["关联企业过多，待单独核对"],
            }
        per[sym]["fullVote"] = full["direction"]
    if len(n["symbols"]) == 1 and n["symbols"][0] in per:
        base.update(per[n["symbols"][0]])
    base.update(perEntity=per, method="issuer-v2")
    return base


def reconcile(n, impacts, event):
    # Keep the raw label for auditing; an unconfirmed risk or a conflict
    # must not survive as a directional headline in the brief or legacy feed.
    for sym, row in event.get("perEntity", {}).items():
        full = impacts.get(sym)
        if (
            not full
            or row.get("direction") is not None
            or full.get("direction") not in ("利好", "利空")
        ):
            continue
        if re.search(HOLD, n["title"], re.I):
            msg = "有条件或尚未确认的消息，等待正式结果。"
        elif "全文与经济结果不一致" in row["risk_flags"]:
            msg = "全文判断与原句核对冲突，需核实受益方和义务方。"
        elif row.get("verifiedSpan") or row.get("risk_flags"):
            msg = "尚未核实该企业的直接经济结果，参考下方原句复核。"
        else:
            continue
        row["initialReason"] = full["reason"]
        full.update(direction="证据不足", reason=msg)
