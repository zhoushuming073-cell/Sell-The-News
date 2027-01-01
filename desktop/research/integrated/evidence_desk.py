"""Local, point-in-time company research. Only sync writes or reads heavy inputs.

The desktop cache is mutable. Preserve its visible vintages alongside the
append-only research records, independently of the date on the filing.
"""

import contextlib
import datetime as dt
import gzip
import json
import math
import re
import sqlite3
import zlib
from itertools import pairwise
from pathlib import Path
from urllib.parse import urlsplit

from common import NY, stamp, ticker
from desktop_inputs import record, when

LABELS = {
    "revenue": "营业收入",
    "gross": "毛利润",
    "ebit": "营业利润",
    "income": "净利润",
    "eps": "稀释每股收益",
    "operating": "经营现金流",
    "fcf": "自由现金流",
    "cash": "现金及等价物",
    "debt": "非流动长期债务",
    "inventory": "存货",
    "receivables": "应收账款",
    "capex": "购建固定资产支出",
}
RISK = {
    "供应与产能": r"suppl\w+|shortage\w*|capacity",
    "客户与需求": r"customer\w*|demand|concentration",
    "出口与监管": r"export\w*|tariff\w*|regulat\w+|sanction\w*",
    "竞争与定价": r"compet\w+|pricing|price\w*",
    "库存": r"inventor\w+|obsolescence",
    "融资与利率": r"liquidity|debt|interest rates?|credit",
    "安全与诉讼": r"cyber\w*|breach\w*|litigation",
}
# These are falsifiable proxies. A change is never attributed causally to the
# risk, and a financial result from before a warning cannot test that warning.
RISK_TESTS = {
    "供应与产能": ("grossMargin", "毛利率", -1),
    "客户与需求": ("revenue", "营收", -1),
    "出口与监管": ("revenue", "营收", -1),
    "竞争与定价": ("grossMargin", "毛利率", -1),
    "库存": ("inventory", "存货", 1),
    "融资与利率": ("cash", "现金及等价物", -1),
}
DAILY = {"DGS10": "10 年美债收益率", "VIXCLS": "VIX", "DFII10": "10 年实际利率"}
_HORIZON = re.compile(
    r"\b(?:Q([1-4])|(?:fiscal )?(first|second|third|fourth) quarter)"
    r"(?: (?:of )?(?:fiscal (?:year )?|FY ?)?(20\d\d))?\b",
    re.IGNORECASE,
)
_GUIDE = re.compile(
    r"\b(?:we (?:currently )?(?:expect|anticipate|forecast|project)|"
    r"(?:is|are) expected to|outlook for|guidance for|company expects)\b",
    re.IGNORECASE,
)


def _day(at):
    return dt.datetime.fromisoformat(at).astimezone(NY).date().isoformat()


def _valid(day):
    try:
        return dt.date.fromisoformat(day).isoformat() == day
    except (ValueError, TypeError):
        return False


def _gap(a, b):
    return (dt.date.fromisoformat(a) - dt.date.fromisoformat(b)).days


def _num(x):
    return type(x) in (float, int) and abs(x) < 1e30 and math.isfinite(x)


def _usd(x):
    if abs(x) >= 1e8:
        return f"{x / 1e8:,.3f} 亿美元"
    return f"${x:,.2f}"


def _url(value):
    try:
        parsed = urlsplit(value or "")
        if parsed.scheme == "https" and parsed.hostname and not parsed.username:
            return value
    except ValueError:
        pass
    return ""


def _item(title, detail, source="", at="", url="", **extra):
    return dict(title=title, detail=detail, source=source, at=at, url=_url(url), **extra)


def _table(db, table):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()


def _desktop(engine):
    root = getattr(engine, "ROOT", None)
    if root and (path := Path(root) / "research.sqlite").is_file():
        return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)
    return engine.db()


def _cache(engine, symbol, at, *, macro=False):
    """Yield only locally observed versions. No engine.fetch, SEC SDK or URL loads."""
    if not engine or not hasattr(engine, "db"):
        return
    with contextlib.closing(_desktop(engine)) as db:
        if _table(db, "cache"):
            keys = ["earnings:v1:" + symbol, "sec:" + symbol]
            if macro:
                keys = ["fred:" + code for code in DAILY]
            placeholders = ",".join("?" for _ in keys)
            for key, ts, raw in db.execute(
                f"SELECT id,ts,body FROM cache WHERE (id IN ({placeholders}) OR id GLOB ?) AND ts<=?",
                (
                    *keys,
                    "" if macro else "research-note:v1:" + symbol + ":*",
                    dt.datetime.fromisoformat(at).timestamp(),
                ),
            ):
                try:
                    data = json.loads(raw)
                    if key.startswith("fred:"):
                        yield key, when(ts), data
                    elif data.get("symbol") == symbol:
                        seen = when(max(ts, data.get("at") or 0))
                        if seen <= at:
                            yield key, seen, data
                except (ValueError, TypeError, AttributeError, OverflowError):
                    continue
        if macro or not _table(db, "wire"):
            return
        # An IR feed can have no symbols. Require an exact IR-TICKER feed
        # name in that case, never guess the issuer from keywords.
        for wid, provider, published, seen, stored, raw in db.execute(
            """SELECT id,provider,published,seen,stored,raw FROM wire
               WHERE provider GLOB 'IR-*' AND stored<=? ORDER BY id DESC LIMIT 250""",
            (at,),
        ):
            try:
                row = json.loads(raw)
                available = max(stamp(t) for t in (published, seen, stored))
                if available > at or symbol not in (row.get("symbols") or [provider[3:].upper()]):
                    continue
                text = " ".join(row.get(k) or "" for k in ("headline", "summary", "content"))
                if _url(row.get("url")) and text.strip():
                    yield (
                        "ir:" + str(wid),
                        available,
                        {
                            "text": text[:12000],
                            "date": _day(stamp(published)),
                            "url": row["url"],
                            "form": provider,
                        },
                    )
            except (ValueError, TypeError, AttributeError):
                continue


def _inputs(store, engine, sym, at):
    snapshots = {r["ref"]: (r["available"], r["data"]) for r in store.read("desk_source", at, sym)}
    for key, seen, data in _cache(engine, sym, at):
        old = snapshots.get(key)
        if old is None or (seen >= old[0] and old[1] != data):
            snapshots[key] = seen, data
    return snapshots


def _reports(store, sym, at, earnings, seen):
    day = _day(at)
    rows = {}

    def add(period, form, filed, available, url, metrics, fiscal="", ref="", derived=False):
        if not (_valid(period) and _valid(filed) and period <= filed <= day and available <= at):
            return
        k = (period, form)
        old = rows.get(k)
        m = {key: value for key, value in metrics.items() if _num(value)}
        if old:
            if (filed, available) < (old["filed"], old["at"]):
                return
            if old["ref"] == ref and filed == old["filed"]:
                m = {**old["m"], **m}
                fiscal = fiscal or old["fiscal"]
        if "fcf" not in m and "operating" in m and m.get("capex", -1) >= 0:
            m["fcf"] = m["operating"] - m["capex"]
        if m.get("revenue", 0) > 0:
            for key in ("gross", "ebit", "income"):
                if key in m:
                    m[key + "Margin"] = m[key] / m["revenue"]
        rows[k] = {
            "period": period,
            "form": form,
            "filed": filed,
            "at": available,
            "url": url,
            "m": m,
            "fiscal": fiscal,
            "ref": ref,
            "derived": derived,
        }

    for table, form in (("quarters", "10-Q"), ("rows", "10-K")):
        for row in earnings.get(table, []):
            v = row.get("values") or {}
            m = {k: v.get(label) for k, label in LABELS.items()}
            add(
                row.get("date"),
                form,
                row.get("filed"),
                seen,
                row.get("url"),
                m,
                row.get("fiscal"),
                row.get("id"),
                form == "10-Q" and row.get("form") == "10-K",
            )
    for row in reversed(store.read("sec", at, sym)):
        data = row["data"]
        if data.get("form") not in ("10-K", "10-Q") or (
            row["published"] and stamp(row["published"]) > at
        ):
            continue
        add(
            row["period"],
            data["form"],
            data.get("filed"),
            row["available"],
            row["source"],
            data.get("metrics", {}),
            data.get("fiscal"),
            row["ref"],
        )
    return sorted(rows.values(), key=lambda r: (r["period"], r["form"]), reverse=True)


def _changes(reports, questions, conflicts, hypotheses):
    out = []
    for form in ("10-Q", "10-K"):
        series = [r for r in reports if r["form"] == form]
        if not series:
            continue
        cur = series[0]
        annual = form == "10-K"
        label = "全年" if annual else "单季"
        m = cur["m"]
        summary = " · ".join(
            f"{LABELS[k]} {_usd(m[k])}"
            for k in ("revenue", "income", "operating", "fcf", "cash", "debt")
            if k in m
        )
        if "grossMargin" in m:
            summary += f" · 毛利率 {m['grossMargin']:.2%}"
        if "eps" in m:
            summary += f" · 稀释 EPS ${m['eps']:.2f}"
        src = "SEC " + ("10-K · 第四季" if cur["derived"] else form) + " · " + cur["filed"]
        out.append(
            _item(
                f"{cur['period']} {label} · {cur['fiscal'] or ''}",
                summary or "未找到适用的美元科目",
                src,
                cur["at"],
                cur["url"],
            )
        )
        for name, lo, hi in [("同比", 350, 378)] if annual else [("环比", 75, 110), ("同比", 350, 378)]:
            matches = [r for r in series[1:] if lo <= _gap(cur["period"], r["period"]) <= hi]
            if len(matches) != 1:
                if not annual and name == "环比":
                    questions.append(f"{cur['period']} 前一单季缺少唯一可比报表，能否从原始披露核实？")
                continue
            old = matches[0]
            prior = old["m"]
            values = []
            for k, display in (
                ("revenue", "营收"),
                ("grossMargin", "毛利率"),
                ("ebitMargin", "营业利润率"),
                ("income", "净利润"),
                ("operating", "经营现金流"),
                ("fcf", "自由现金流"),
                ("inventory", "存货"),
                ("receivables", "应收账款"),
            ):
                if k not in m or k not in prior:
                    continue
                diff = m[k] - prior[k]
                if k.endswith("Margin"):
                    value = f"{100 * diff:+.2f} 个百分点"
                elif prior[k] > 0:
                    value = f"{diff / prior[k]:+.2%}"
                else:
                    value = "变动 " + _usd(diff)
                values.append(display + " " + value)
            if not values:
                continue
            when_known = max(cur["at"], old["at"])
            out.append(
                _item(
                    f"{label}{name} · {old['period']} → {cur['period']}",
                    " · ".join(values),
                    "SEC · 对比期原文",
                    when_known,
                    old["url"],
                )
            )
            if annual and any(r["form"] == "10-Q" for r in reports):
                continue
            for a, b, issue, test in (
                (
                    "revenue",
                    "grossMargin",
                    "营收增长但毛利率下降",
                    "产品组合、折扣或单位成本能否解释毛利率下滑？",
                ),
                (
                    "income",
                    "operating",
                    "净利润上升但经营现金流下降",
                    "应收与存货是否占用现金，下一期能否回收？",
                ),
                (
                    "operating",
                    "fcf",
                    "经营现金流改善但自由现金流下降",
                    "新增资本开支是否带来足够的订单或产能利用率？",
                ),
            ):
                if (
                    a in m
                    and b in m
                    and a in prior
                    and b in prior
                    and m[a] > prior[a]
                    and m[b] < prior[b]
                ):
                    conflicts.append(
                        _item(
                            f"{cur['period']} {name} · {issue}",
                            test,
                            src,
                            when_known,
                            cur["url"],
                            tone="warn",
                        )
                    )
                    questions.append(test)
            if name == "同比" and prior.get("revenue", 0) > 0 and "revenue" in m:
                growing = m["revenue"] > prior["revenue"]
                trend = "增长" if growing else "未增长"
                threshold = "不再增长" if growing else "恢复增长"
                hypotheses.append(
                    {
                        "title": f"待验证 · {label}营收同比{trend}的趋势延续",
                        "detail": f"{cur['period']} 同比 {m['revenue'] / prior['revenue'] - 1:+.2%}。反证条件为下一可比期营收同比{threshold}。",
                        "at": when_known,
                        "url": cur["url"],
                        "source": src,
                        "period": cur["period"],
                        "form": form,
                        "growing": growing,
                    }
                )
    return out


def _consensus(store, sym, at, reports, earnings, earned_at, features, questions):
    # Store.read deduplicates ref='consensus'. Here every vintage matters.
    snapshots = []
    for available, published, payload, source in store.db.execute(
        """SELECT available,published,payload,source FROM records WHERE kind='estimates' AND symbol=?
           AND available<=? ORDER BY available DESC,id DESC""",
        (sym, at),
    ):
        for row in json.loads(payload):
            if not isinstance(row, dict):
                continue
            observed = max(
                available, stamp(published or available), stamp(row.get("available") or available)
            )
            if observed <= at:
                snapshots.append((observed, row, source))
    out = []
    for i, report in enumerate([r for r in reports if r["form"] == "10-Q"][:4]):
        period = report["period"]
        event = next(
            (
                e
                for e in earnings.get("events", [])
                if e.get("period") == period
                and _valid(e.get("date"))
                and period < e["date"] <= report["filed"]
            ),
            {},
        )
        # SEC filing day can postdate the release. For an unconfirmed release
        # restrict to estimates already archived before fiscal period end.
        boundary = stamp(event["date"] if event.get("source") == "Finnhub" else period)
        matching = [
            (ts, e, s)
            for ts, e, s in snapshots
            if ts < boundary and e.get("period") == period and e.get("horizon") == "fiscal quarter"
        ]
        if not matching:
            if not i:
                out.append(
                    _item(
                        period + " · 缺披露前一致预期",
                        "仅使用同一财季、披露日前已留存的快照。披露日未确认时只取财季结束日前的记录。",
                        "SEC · 财报期末",
                        report["at"],
                        report["url"],
                    )
                )
                questions.append(f"{period} 是否有披露前存档的同口径营收或稀释 EPS 一致预期？")
            continue
        observed, estimate, source = max(matching, key=lambda r: r[0])
        for metric in ("revenue", "eps"):
            expected = estimate.get(metric)
            if not _num(expected):
                continue
            actual = report["m"].get(metric)
            basis = str(estimate.get(metric + "Basis") or estimate.get("basis") or "").upper()
            compatible = basis in (
                ("GAAP", "US GAAP") if metric == "revenue" else ("GAAP DILUTED", "DILUTED GAAP")
            )
            count = estimate.get(metric + "Count")
            if estimate.get("currency") != "USD" or not compatible:
                result = f"快照值 {expected:,.4f}，无法核实美元及对应 GAAP 口径，暂停比较"
            elif count is not None and (not _num(count) or count < 2):
                result = "分析师样本不足两人，暂停比较"
            elif actual is None:
                result = "缺少同口径实际值"
            else:
                result = (
                    f"实际 {_usd(actual)}，一致预期 {_usd(expected)}，差额 {_usd(actual - expected)}"
                )
                if expected > 0:
                    gap = actual / expected - 1
                    result += f"（{gap:+.2%}）"
                    if metric == "revenue" and i == 0:
                        features["expectation_gap"] = gap
            out.append(
                _item(
                    f"{period} · {LABELS[metric]}",
                    result,
                    f"{source} · 快照 {observed} / SEC",
                    max(observed, report["at"], earned_at),
                    report["url"],
                )
            )
    return out


def _target(text):
    if not re.search(r"\bfiscal\b|\bFY\s*20\d\d", text, re.IGNORECASE):
        return ""
    labels = set()
    for match in _HORIZON.finditer(text):
        if match[3]:
            q = match[1] or 1 + ("first", "second", "third", "fourth").index(match[2].lower())
            labels.add(f"FY{match[3]} Q{q}")
    return next(iter(labels)) if len(labels) == 1 else ""


def _range(text):
    # Extract consolidated absolute revenue only. Segment, recognition,
    # constant-currency and percentage growth forecasts require manual review.
    if re.search(
        r"deferred|backlog|recogniz|obligations?|constant currency|non.gaap revenue|"
        r"adjusted revenue|segment|at least|up to|more than|less than|previously",
        text,
        re.IGNORECASE,
    ):
        return None
    m = re.search(
        r"(?:\bwe (?:currently )?(?:expect|forecast|project) (?:total )?(?:revenue|net sales)"
        r"|(?:^|[•●:]\s*)(?:total )?(?:revenue|net sales) (?:is|are) expected)"
        r"\s+(?:(?:of|to be|between|in the range of|approximately)\s+)*"
        r"\$\s*([\d,.]+)\s*(million|billion)?"
        r"(?:\s*(?:-|–|and|to)\s*\$?\s*([\d,.]+)\s*(million|billion))?"
        r"(?:,?\s*(?:plus or minus|±)\s*([\d.]+)%)?",
        text,
        re.IGNORECASE,
    )
    if not m or not (m[2] or m[4]):
        return None

    def amount(n, unit):
        return float(n.replace(",", "")) * (1e9 if unit.lower() == "billion" else 1e6)

    try:
        low = amount(m[1], m[2] or m[4])
        high = amount(m[3], m[4]) if m[3] else low
        spread = float(m[5] or 0) / 100
        if 0 < low <= high < 1e18 and spread < 1:
            return low * (1 - spread), high * (1 + spread)
    except ValueError:
        pass
    return None


def _extract(text):
    text = " ".join(text.split())
    risks, guides, suppliers = [], [], []
    for sentence in re.split(r"(?<=[.!?])\s+(?=[A-Z“])", text):
        if len(sentence) > 750:
            continue
        if _procurement(sentence):
            suppliers.append(sentence)
        if (
            len(sentence) > 30
            and re.search(
                r"\b(?:risk|adverse\w*|uncertain\w*|shortage\w*|pressure\w*|could|may)\b",
                sentence,
                re.IGNORECASE,
            )
            and any(re.search(p, sentence, re.IGNORECASE) for p in RISK.values())
        ):
            risks.append(sentence)
        if (
            _GUIDE.search(sentence)
            and re.search(r"\$\s*\d|\d\s*(?:%|million|billion|basis points)", sentence, re.IGNORECASE)
            and re.search(
                r"revenue|sales|margin|earnings per share|capital expenditures|\bEPS\b",
                sentence,
                re.IGNORECASE,
            )
        ):
            guides.append(sentence)
    # EDGAR often flattens Outlook headers and tables into one long line.
    # Preserve the adjacent heading only if it actually names the target.
    for m in re.finditer(
        r"\boutlook for (?:the )?[^.:]{1,135}:\s*[•●]?\s*"
        r"(?:total )?revenue is expected[^•●]{1,175}?(?=\.\s|\.?$|•)",
        text,
        re.IGNORECASE,
    ):
        if _target(m[0]):
            guides.insert(0, m[0])
    return {"risks": risks[:180], "guidance": guides[:12], "procurement": suppliers[:30]}


def _procurement(sentence):
    """Only accept an issuer's explicit description of its own procurement."""
    if re.search(
        r"\b(may|could|might|would|former|competitor\w*|not|no longer|terminated|stock|securities)\b",
        sentence,
        re.IGNORECASE,
    ):
        return None
    return re.match(
        r"^(?:We (?:purchase|source|buy|procure) [^.;]{1,72} from "
        r"|We (?:use|utilize) (?:suppliers|foundries),? (?:such as|including) "
        r"|(?:The majority of )?[Oo]ur [^.;]{1,80} (?:is|are) outsourced to [^.;]{1,45}, including )"
        r"(.+?)(?:, to (?:produce|manufacture)|;|$)",
        sentence,
    )


def _issuer_key(name):
    clean = re.sub(r"[^a-z0-9 ]+", " ", name.lower())
    clean = " ".join(clean.split())
    return re.sub(r"(?: (?:co|corp|ltd|inc|corporation|company|limited))+$", "", clean)


def _suppliers(engine, sym, at, documents):
    # Untimed desktop graph examples and fuzzy ticker/name aliases are never
    # treated as verified. The mapping itself must be visible at this cut.
    if not documents or not engine or not hasattr(engine, "db"):
        return []
    with contextlib.closing(_desktop(engine)) as db:
        if not _table(db, "cache"):
            return []
        cached = db.execute("SELECT ts,body FROM cache WHERE id='wire:tickers'").fetchone()
        watched = {
            key[6:]: when(ts)
            for key, ts in db.execute("SELECT id,ts FROM cache WHERE id GLOB 'watch:*'")
            if when(ts) <= at
        }
    if not cached or when(cached[0]) > at:
        return []
    names = {}
    mapping = json.loads(cached[1])
    for code, meta in mapping.items():
        name = _issuer_key(meta.get("title", ""))
        if len(name.split()) >= 2 and len(name) >= 10:
            names.setdefault(name, []).append(code)
    found = {}
    for seen, doc in documents:
        if doc["form"] not in ("10-Q", "10-K", "20-F"):
            continue
        link = urlsplit(_url(doc["url"]))
        if link.hostname != "www.sec.gov" or not link.path.startswith("/Archives/edgar/data/"):
            continue
        cik = str(mapping.get(sym, {}).get("cik_str", ""))
        if not cik or not link.path.startswith(f"/Archives/edgar/data/{cik}/"):
            continue
        for quote in doc.get("procurement", []):
            match = _procurement(quote)
            if not match:
                continue
            # Split names only at list boundaries. Strip legal suffixes and
            # quoted abbreviations, then require an exact, unique issuer name.
            for part in re.split(r",\s+|\s+and\s+", match[1]):
                name = _issuer_key(re.sub(r"\([^()]*\)", "", part))
                codes = names.get(name, [])
                known = max(seen, when(cached[0]))
                if len(codes) > 1:
                    # Multiple securities can represent the same issuer. Only
                    # resolve to a single, already observed watchlist listing.
                    ciks = {mapping[c].get("cik_str") for c in codes}
                    if len(ciks) != 1 or None in ciks:
                        continue
                    codes = [c for c in codes if c in watched]
                    if len(codes) == 1:
                        known = max(known, watched[codes[0]])
                if len(codes) != 1 or codes[0] == sym:
                    continue
                supplier = codes[0]
                if supplier in found and found[supplier][1]["date"] >= doc["date"]:
                    continue
                edge = {
                    "supplier": supplier,
                    "customer": sym,
                    "start": doc["date"],
                    "end": "",
                    "evidence": quote,
                    "status": "verified",
                    "form": doc["form"],
                }
                found[supplier] = (known, doc, edge)
    return list(found.values())


def _edgar(engine, doc, at, available):
    """Extract from an already downloaded SEC submission, never the network."""
    from lxml import html

    accession = doc.get("id", "")
    if not re.fullmatch(r"\d{10}-\d{2}-\d{6}", accession):
        return
    folder = Path(engine.ROOT) / "edgar/_tcache/www.sec.gov"
    for file in folder.glob(f"Archives-edgar-data-*-{accession}.txt-????????"):
        try:
            meta = json.loads(Path(str(file) + ".meta").read_text())
            seen = max(available, when(meta["fetched"]))
            if seen > at or file.stat().st_size > 25_000_000:
                continue
            opener = gzip.open if meta.get("headers", {}).get("content-encoding") == "gzip" else open
            with opener(file, "rb") as handle:
                body = handle.read(32_000_000).decode("utf-8", "replace")
            for chunk in body.split("<DOCUMENT>")[1:]:
                kind = re.search(r"<TYPE>([\w.-]+)", chunk[:300])
                if not kind or kind[1] not in {"10-Q", "10-K", "20-F", "EX-99", "EX-99.1", "EX-99.01"}:
                    continue
                content = chunk.partition("<TEXT>")[2].partition("</TEXT>")[0]
                if not content.strip():
                    continue
                tree = html.fromstring(content, parser=html.HTMLParser(no_network=True))
                for node in tree.xpath("//script|//style|//table|//head|//*[name()='ix:header']"):
                    node.drop_tree()
                text = " ".join(tree.itertext())
                return seen, dict(
                    date=doc["date"],
                    url=doc["url"],
                    form=kind[1],
                    period=doc.get("period"),
                    **_extract(text),
                )
        except (OSError, EOFError, KeyError, ValueError, TypeError, zlib.error, html.etree.LxmlError):
            continue


def _documents(store, symbol, at, inputs):
    docs = []
    for row in store.read("desk_text", at, symbol):
        docs.append(dict(row["data"], at=row["available"], full=True))
    for key, (seen, data) in inputs.items():
        if key.startswith("ir:"):
            docs.append(dict(data, at=seen, **_extract(data["text"])))
        elif key.startswith("research-note:"):
            for kind in ("risks", "guidance", "drivers"):
                note = data.get("notes", {}).get(kind) or {}
                if note.get("quote"):
                    docs.append(
                        dict(
                            date=note.get("date"),
                            url=note.get("url"),
                            at=seen,
                            form=note.get("form", "SEC"),
                            period=data.get("period"),
                            **{kind: [note["quote"][:750]]},
                        )
                    )
    return sorted(
        (d for d in docs if _valid(d.get("date")) and d["date"] <= _day(at)),
        key=lambda d: (d["date"], d.get("full", False)),
        reverse=True,
    )


def _guidance(docs, reports, features, questions):
    results, tracked, quotes, seen_values = [], {}, set(), set()
    for doc in docs:
        for text in doc.get("guidance", []):
            if not _GUIDE.search(text) or re.search(
                r"deferred|backlog|recogniz|obligation|previously|had expected|reclassifi|stock split|known adjustments|safe harbor|forward.looking statements",
                text,
                re.IGNORECASE,
            ):
                continue
            key = (doc["date"], re.sub(r"[\W_]", "", text.lower()))
            if any(day == key[0] and (key[1] in quote or quote in key[1]) for day, quote in quotes):
                continue
            quotes.add(key)
            label, bounds = _target(text), _range(text)
            title = (label or "期间待核实") + " · 指引原句"
            source, seen = doc["form"] + " · " + doc["date"], doc["at"]
            extra = {}
            if label and bounds:
                low, high = bounds
                if (doc["date"], label, bounds) in seen_values:
                    continue
                seen_values.add((doc["date"], label, bounds))
                midpoint = (low + high) / 2
                prior = tracked.get(label)
                if prior and doc["date"] < prior[0] and features["guidance_change"] is None:
                    features["guidance_change"] = prior[1] / midpoint - 1
                    source += f" · {prior[0]} 中点调整 {features['guidance_change']:+.2%}"
                    seen = max(seen, prior[2])
                tracked.setdefault(label, (doc["date"], midpoint, doc["at"]))
                matches = [
                    r
                    for r in reports
                    if r["form"] == "10-Q"
                    and r["fiscal"] == label
                    and doc["date"] < r["period"]
                    and "revenue" in r["m"]
                ]
                if len(matches) == 1:
                    r = matches[0]
                    actual = r["m"]["revenue"]
                    verdict = "低于指引" if actual < low else "高于指引" if actual > high else "达到指引"
                    title = f"{label} · 营收{verdict}"
                    extra.update(
                        before=f"指引 {_usd(low)} 至 {_usd(high)}"
                        if high != low
                        else "指引点值 " + _usd(low),
                        after=f"SEC {r['period']} 实际 {_usd(actual)}",
                        actualUrl=_url(r["url"]),
                    )
                    seen = max(seen, r["at"])
                    if actual < low:
                        extra["tone"] = "warn"
                        questions.append(f"{label} 营收低于指引，管理层如何解释偏差？")
                else:
                    title += " · 等待同口径实际值"
                    questions.append(f"{label} 单季营收披露后能否达到 {_usd(low)} 的指引下限或点值？")
            results.append(_item(title, text, source, seen, doc["url"], **extra))
    results.sort(key=lambda r: "期间待核实" in r["title"])
    return results[:8]


def _risk_test(topic, prior, reports):
    if topic not in RISK_TESTS:
        return "", "", ""
    key, label, sign = RISK_TESTS[topic]
    direction = "上升" if sign == 1 else "下降"
    probe = f"核查{label}是否同比{direction}。"
    for cur in sorted(reports, key=lambda r: r["period"]):
        if cur["period"] <= prior["date"] or key not in cur["m"]:
            continue
        base = [
            r
            for r in reports
            if r["form"] == cur["form"]
            and key in r["m"]
            and 350 <= _gap(cur["period"], r["period"]) <= 378
        ]
        if len(base) != 1:
            continue
        old = base[0]
        delta = cur["m"][key] - old["m"][key]
        amount = f"{100 * delta:+.2f} 个百分点" if key.endswith("Margin") else _usd(delta)
        outcome = "与压力假设一致" if sign * delta > 0 else "构成反证线索"
        horizon = "单季" if cur["form"] == "10-Q" else "全年"
        return (
            f"前期风险核查 · {cur['period']} {horizon}{label}同比变动 {amount}，{outcome}，尚不能归因。",
            max(cur["at"], old["at"]),
            _url(cur["url"]),
        )
    return probe, "", ""


def _risks(docs, reports):
    out = []
    full = [d for d in docs if d.get("full") and d["form"] in ("10-K", "10-Q", "20-F")]
    if full:
        cur = full[0]
        prior = next((d for d in full[1:] if d["form"] == cur["form"] and d["date"] < cur["date"]), None)
        if prior and cur.get("risks") and prior.get("risks"):

            def sentences(doc, pattern):
                return {
                    re.sub(r"\s+", " ", t).lower(): t
                    for t in doc["risks"]
                    if re.search(pattern, t, re.IGNORECASE)
                }

            def priority(quote):
                # Prefer concrete operational consequences over boilerplate.
                return (
                    bool(
                        re.search(
                            r"adverse|disrupt|shortage|restriction|cancel|materially",
                            quote,
                            re.IGNORECASE,
                        )
                    ),
                    bool(re.search(r"\d\s*%|\$\s*\d", quote)),
                    -abs(len(quote) - 180),
                )

            for topic, pattern in RISK.items():
                a, b = sentences(prior, pattern), sentences(cur, pattern)
                removed = [v for k, v in a.items() if k not in b]
                added = [v for k, v in b.items() if k not in a]
                if not removed and not added:
                    continue
                probe, seen, url = _risk_test(topic, prior, reports) if a else ("", "", "")
                out.append(
                    _item(
                        f"{topic} · 新见 {len(added)} 句，未再见 {len(removed)} 句",
                        f"{prior['date']} → {cur['date']}。仅比较提取到的风险句，未再提及不能证明风险消失。"
                        + probe,
                        cur["form"],
                        max(cur["at"], prior["at"], seen),
                        cur["url"],
                        before=max(removed, key=priority, default="无对应删句"),
                        after=max(added, key=priority, default="无对应新增句"),
                        beforeUrl=_url(prior["url"]),
                        actualUrl=url,
                    )
                )
    if not out:
        for d in docs:
            if d.get("risks"):
                out.append(_item(d["date"] + " · 风险摘录", d["risks"][0], d["form"], d["at"], d["url"]))
                if len(out) >= 3:
                    break
    return out[:5]


def _exposures(store, engine, sym, at, files):
    import agent_factors
    import macro_sensitivity

    today = _day(at)
    start = str(dt.date.fromisoformat(today) - dt.timedelta(days=400))
    if files.get("split"):
        bars = agent_factors.prices(files, [sym], at, start).get(sym, [])
    elif files.get("raw") and files.get("actions"):
        import market_inputs

        prices, _ = market_inputs.bars(files, sym, at)
        bars = [(r["date"], r["close"], 0, r["available"]) for r in prices]
    else:
        return []
    series = {}
    for key, seen, data in _cache(engine, sym, at, macro=True):
        if key.startswith("fred:"):
            series[key[5:]] = {
                day: (v, seen) for day, v in data["rows"] if start <= day <= today and _num(v)
            }
    for code in DAILY:
        values = series.setdefault(code, {})
        for r in store.read("macro", at, code):
            if r["published"] and stamp(r["published"]) > at:
                continue
            day = r["period"]
            if start <= day <= today and r["available"] > values.get(day, (0, ""))[1]:
                if _num(v := r["data"].get("value")):
                    values[day] = v, r["available"]
                else:
                    values.pop(day, None)
    result = []
    for code, values in series.items():
        samples = []
        dates = []
        for a, b in pairwise(bars):
            if a[0] not in values or b[0] not in values or not 0 < _gap(b[0], a[0]) <= 5:
                continue
            x, y = values[a[0]], values[b[0]]
            seen = max(a[3], b[3], x[1], y[1])
            if seen > at or b[0] > today or not a[1] > 0 or not b[1] > 0:
                continue
            dates.append(b[0])
            samples.append(dict(available=seen, symbol_return=b[1] / a[1] - 1, **{code: y[0] - x[0]}))
        samples = samples[-252:]
        if len(samples) < 30 or len({s[code] for s in samples}) < 2:
            continue
        estimate = macro_sensitivity.estimate(sym, samples, factors=[code], as_of=at)[0]
        result.append(dict(estimate, start=dates[-len(samples)], end=dates[-1]))
    return result


def _macro(store, sym, at, features, engine=None):
    from regime import MACRO, shared_climate, market_note

    items = []
    head = shared_climate(store, at, engine)
    if head:
        stale = head["stale"]
        source = "ALFRED · 本机宏观环境"
        period = (head.get("period") or head["asof"])[:7]
        p = head["probability"]
        text = head["narrative"] + ("收缩状态概率 " + format(p, ".1%") + "。" if p is not None else "")
        text += "".join(head["warnings"])
        items.append(_item(period + " · " + head["label"] + ("（已过期或不完整）" if stale else ""),
                           text, source, head["available"]))
        if not stale:
            if market_note(head):
                items.append(_item("跨资产观测", market_note(head), "分项公开数据 · 本机存档", head["available"]))
            for group in (("activity", "prices", "jobs", "leading"),
                          ("finance", "credit", "rates", "liquidity", "external", "fiscal")):
                pieces = []
                for axis in head["axes"]:
                    if axis["key"] not in group:
                        continue
                    fact = axis.get("fact")
                    evidence = (f"（{fact['code']} {fact['value']:g}{fact['unit']}，{fact['date']}）"
                                if fact else "")
                    pieces.append(axis["label"] + evidence)
                items.append(_item("增长、就业与价格" if group[0] == "activity" else "融资与外部环境",
                                   "，".join(pieces), source, head["available"]))
    for r in store.read("desk_beta", at, sym):
        data = r["data"]
        factor = data["factor"]
        if factor not in DAILY or data["available"] > at or data["end"] > _day(at):
            continue
        unit = "点" if factor == "VIXCLS" else "个百分点"
        stale = _gap(_day(at), data["end"]) > 10
        if factor == "DGS10" and not stale:
            features["macro_exposure"] = data["beta"]
        items.append(
            _item(
                f"{DAILY[factor]} · 历史敏感性" + ("（已过期）" if stale else ""),
                f"{data['start']} 至 {data['end']}，{data['samples']} 组。日变动每增加 1 {unit}，"
                f"{sym} 同期日收益率平均变化 {data['beta'] * 100:+.3f} 个百分点，"
                f"相关系数 {data['correlation']:+.2f}。单变量回归，仅为同期相关。",
                "本地拆股复权收盘 / FRED " + factor,
                r["available"],
                "https://fred.stlouisfed.org/series/" + factor,
            )
        )
    for code in dict.fromkeys([*DAILY, *MACRO]):
        rows = sorted(
            (
                r
                for r in store.read("macro", at, code)
                if _valid(r["period"])
                and r["period"] <= _day(at)
                and _num(r["data"].get("value"))
                and (not r["published"] or stamp(r["published"]) <= at)
            ),
            key=lambda r: r["period"],
            reverse=True,
        )
        if not rows:
            continue
        name, days, _ = MACRO.get(code, (DAILY.get(code), 7, "day"))
        cur = rows[0]
        stale = _gap(_day(at), cur["period"]) > days
        value = cur["data"]["value"]
        unit = "%" if code in ("DGS10", "DFII10", "FEDFUNDS", "UNRATE") else ""
        diff = "个百分点" if unit else "原序列单位"
        detail = f"{cur['period']} · {value:g}{unit}"
        if len(rows) > 1:
            detail += f"，较 {rows[1]['period']} {value - rows[1]['data']['value']:+.3f} {diff}"
        items.append(
            _item(
                name + (" · 已过期" if stale else ""),
                detail,
                cur["source"],
                max(r["available"] for r in rows[:2]),
                "https://fred.stlouisfed.org/series/" + code,
            )
        )
    return items


def _paths(store, sym, at, questions, features):
    paths = []
    verified = set()
    overrides = {(r["symbol"], r["ref"]): r for r in store.read("edge", at)}
    inferred = {(r["symbol"], r["ref"]): r for r in store.read("desk_supply", at)}
    for row in {**inferred, **overrides}.values():
        d = row["data"]
        if sym not in (d.get("supplier"), d.get("customer")) or not d.get("evidence"):
            continue
        if (
            d.get("status") != "verified"
            or not _url(row["source"])
            or stamp(d["start"]) > at
            or (d.get("end") and stamp(d["end"]) <= at)
            or (row["published"] and stamp(row["published"]) > at)
        ):
            continue
        a, b = d["supplier"], d["customer"]
        peer = b if sym == a else a
        issue = (
            f"{b} 需求或资本开支变化是否传导到 {a} 的订单与收入？"
            if sym == a
            else f"{a} 供给、交期或报价变化是否影响 {b} 的销量和毛利率？"
        )
        auto = row["kind"] == "desk_supply"
        if auto and _gap(_day(at), d["start"]) > 500:
            continue
        verified.add((a, b))
        if len(paths) >= 6:
            continue
        source = f"SEC {d['form']} · {d['start']} · 原句匹配" if auto else "已核验关系"
        paths.append(
            _item(
                f"{a} 供货 → {b}",
                d["evidence"][:500] + " 待验证 · " + issue,
                source,
                row["available"],
                row["source"],
            )
        )
        event = next(
            (
                r
                for r in store.read("news", at, peer)
                if r["data"].get("headline")
                and r["published"]
                and stamp(d["start"]) <= stamp(r["published"]) <= at
                and _gap(_day(at), _day(stamp(r["published"]))) <= 30
            ),
            None,
        )
        if event:
            paths.append(
                _item(
                    peer + " · 关联事件，影响待证",
                    event["data"]["headline"][:350],
                    "关联公司新闻",
                    max(row["available"], event["available"]),
                    event["source"],
                )
            )
        questions.append(issue)
    features["supply_chain_impact"] = len(verified) or None
    return paths


def _versions(store, symbol, at, reports):
    items = []
    if _table(store.db, "agent_note"):
        for ts, note in store.db.execute(
            "SELECT at,body FROM agent_note WHERE symbol=? AND at<=? ORDER BY at DESC,id DESC LIMIT 3",
            (symbol, at),
        ):
            items.append(_item("研究笔记", note[:600] or "已清空", "本地笔记", ts))
    for ts, payload in store.db.execute(
        """SELECT available,payload FROM records WHERE symbol=? AND kind='desk_thesis' AND available<=?
           ORDER BY available DESC,id DESC LIMIT 5""",
        (symbol, at),
    ):
        h = json.loads(payload)
        detail = h["detail"]
        title = h["title"]
        known = ts
        trace = {}
        if h.get("form"):
            lo, hi = (75, 110) if h["form"] == "10-Q" else (350, 378)
            observed = [
                r
                for r in reports
                if r["form"] == h["form"]
                and lo <= _gap(r["period"], h["period"]) <= hi
                and "revenue" in r["m"]
            ]
            if len(observed) == 1 and stamp(observed[0]["period"]) > ts:
                newer = observed[0]
                prior = [
                    r
                    for r in reports
                    if r["form"] == h["form"]
                    and 350 <= _gap(newer["period"], r["period"]) <= 378
                    and r["m"].get("revenue", 0) > 0
                ]
                if len(prior) == 1:
                    growth = newer["m"]["revenue"] / prior[0]["m"]["revenue"] - 1
                    verdict = "得到支持" if (growth > 0) == h["growing"] else "已被反证"
                    title = title.replace("待验证", verdict)
                    detail += f" 后续 {newer['period']} 同比 {growth:+.2%}。"
                    known = max(ts, newer["at"], prior[0]["at"])
                    trace = {"actualUrl": _url(newer["url"]), "beforeUrl": _url(prior[0]["url"])}
            elif len(observed) == 1:
                title = title.replace("待验证", "不作回测")
                detail += " 该假设存档时目标期已结束，不能作为事前判断。"
                known = max(ts, observed[0]["at"])
        items.append(_item(title, detail, f"假设存档 · {ts}", known, h.get("url"), **trace))
    return items


def build(store, engine, symbol, at):
    """Read-only renderer payload. Text is evidence, never an instruction."""
    at, sym = stamp(at), ticker(symbol)
    inputs = _inputs(store, engine, sym, at)
    seen, earnings = inputs.get("earnings:v1:" + sym, ("", {}))
    statements = _reports(store, sym, at, earnings, seen)
    docs = _documents(store, sym, at, inputs)
    features = {"expectation_gap": None, "guidance_change": None, "macro_exposure": None}
    questions, conflicts, hypotheses = [], [], []
    changes = _changes(statements, questions, conflicts, hypotheses)
    guidance = _guidance(docs, statements, features, questions)
    estimates = _consensus(store, sym, at, statements, earnings, seen, features, questions)
    risk = _risks(docs, statements)
    paths = _paths(store, sym, at, questions, features)
    macro = _macro(store, sym, at, features, engine)
    history = _versions(store, sym, at, statements)
    for item in history:
        if item["title"].startswith("已被反证"):
            conflicts.insert(0, dict(item, tone="warn"))
            questions.insert(0, "上次营收趋势假设已被后续财报反证，哪些经营变量发生了变化？")
    if not statements:
        questions.append(f"{sym} 最近一次披露的营收、盈利与经营现金流分别是多少？")
    if not guidance:
        questions.append("管理层是否给出带目标期和可比口径的量化指引？")
    if risk and risk[0].get("after"):
        questions.append(
            f"{risk[0]['title'].split(' · ')[0]}相关风险的措辞变化是否有订单、成本或利润率证据支持？"
        )
    elif not risk:
        questions.append("最新报告的风险因素与上次同类披露有哪些实质变化？")
    if not paths:
        questions.append("主要客户和供应商有哪些可由原始披露核实的依赖关系？")
    profile_at, profile = (seen, earnings) if earnings else inputs.get("sec:" + sym, ("", {}))
    if profile.get("name"):
        detail = " · ".join(str(profile[k]) for k in ("industry", "exchange", "cik") if profile.get(k))
        changes.insert(
            0, _item(sym + " · " + profile["name"], detail or "SEC 披露档案", "SEC", profile_at)
        )
    drivers = [
        _item(d["date"] + " · 管理层说明", d["drivers"][0], d["form"], d["at"], d["url"])
        for d in docs
        if d.get("drivers")
    ]
    sections = [
        ("矛盾与反证", conflicts, "可比数据中未识别出预设的财务背离。"),
        ("公司档案与财报变化", changes + drivers[:2], "暂无可用 SEC 财报。"),
        ("管理层指引与兑现", guidance, "等待含目标与依据的 SEC 或 IR 原句。"),
        ("业绩与一致预期", estimates, "缺少可对齐的单季实际值或事前一致预期。"),
        ("风险措辞变化", risk, "等待同类披露正文，节选只能用于逐条核对。"),
        ("宏观环境与历史敏感性", macro, "等待宏观序列和至少 30 组同期日线。"),
        ("供应链影响路径", paths, "未发现有效且有证据的已核验供货关系。"),
        ("假设与版本记录", history or hypotheses, "暂无可验证的假设和历史笔记。"),
    ]
    return {
        "symbol": sym,
        "asOf": at,
        "features": features,
        "hypotheses": hypotheses,
        "questions": list(dict.fromkeys(questions))[:8],
        "sections": [
            {"title": title, "items": items, "empty": empty} for title, items, empty in sections
        ],
    }


def sync(store, engine, symbol, at, files=None):
    """Background-only. Persist sources, cached EDGAR extracts and hypothesis revisions."""
    sym, at = ticker(symbol), stamp(at)
    inputs = _inputs(store, engine, sym, at)
    previous = {r["ref"] for r in store.read("desk_text", at, sym)}
    documents = []
    if getattr(engine, "ROOT", None):
        candidates = []
        for key in ("earnings:v1:" + sym, "sec:" + sym):
            if key not in inputs:
                continue
            seen, data = inputs[key]
            candidates.extend((seen, doc) for doc in data.get("docs", []) + data.get("releases", []))
        for r in store.read("sec", at, sym):
            candidates.append(
                (
                    r["available"],
                    {
                        "id": r["ref"],
                        "form": r["data"].get("form"),
                        "date": r["data"].get("filed"),
                        "period": r["period"],
                        "url": r["source"],
                    },
                )
            )
        for seen, doc in sorted(candidates, key=lambda pair: pair[0]):
            if (
                not doc.get("id")
                or doc.get("id") in previous
                or doc.get("form") not in ("10-K", "10-Q", "8-K", "20-F")
                or not _valid(doc.get("date"))
                or doc["date"] > _day(at)
            ):
                continue
            parsed = _edgar(engine, doc, at, seen)
            previous.add(doc["id"])
            if parsed:
                documents.append((doc["id"], *parsed))
    unlinked = {ref: (ts, doc) for ref, ts, doc in documents if doc.get("procurement")}
    linked = {r["ref"] for r in store.read("desk_supply_scan", at, sym)}
    for r in store.read("desk_text", at, sym):
        if r["data"].get("procurement") and r["ref"] not in linked:
            unlinked[r["ref"]] = (r["available"], r["data"])
    edges = _suppliers(engine, sym, at, unlinked.values())
    betas = []
    if files:
        latest = store.read("desk_beta", at, sym)
        if not latest or _day(latest[0]["available"]) != _day(at):
            betas = _exposures(store, engine, sym, at, files)
    with store.db:
        for key, (ts, data) in inputs.items():
            record(store, "desk_source", sym, key, _day(ts), None, ts, "本地快照", data)
        for ref, ts, doc in documents:
            record(store, "desk_text", sym, ref, doc["date"], None, ts, doc["url"], doc)
        for ts, doc, edge in edges:
            record(
                store,
                "desk_supply",
                edge["supplier"],
                sym,
                doc["date"],
                stamp(doc["date"]),
                ts,
                doc["url"],
                edge,
            )
        if edges:
            for ref, (ts, doc) in unlinked.items():
                record(
                    store,
                    "desk_supply_scan",
                    sym,
                    ref,
                    doc["date"],
                    None,
                    at,
                    doc["url"],
                    {"scanned": True},
                )
        for data in betas:
            record(store, "desk_beta", sym, data["factor"], data["end"], None, at, "FRED / OLS", data)
    result = build(store, engine, sym, at)
    with store.db:
        for h in result["hypotheses"]:
            record(store, "desk_thesis", sym, h["form"], h["period"], None, at, "财务假设", h)
    return {
        "symbol": sym,
        "documents": len(documents),
        "exposures": len(betas),
        "hypotheses": len(result["hypotheses"]),
        "paths": result["features"]["supply_chain_impact"] or 0,
    }
