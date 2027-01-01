"""Local news journal, bounded incremental collectors and independent failure domains."""

import concurrent.futures
import contextlib
import datetime as dt
import hashlib
import html
import json
import math
import re
import time
import urllib.parse
import urllib.robotparser
import xml.etree.ElementTree as ET
from collections import defaultdict

FEEDS = {
    "Fed": "https://www.federalreserve.gov/feeds/press_all.xml",
    "BEA": "https://apps.bea.gov/rss/rss.xml",
    "GlobeNewswire": "https://www.globenewswire.com/RssFeed/subjectcode/1-Company%20Announcement/feedTitle/GlobeNewswire%20-%20Company%20Announcements",
    "PRNewswire": "https://www.prnewswire.com/rss/news-releases-list.rss",
    "SEC-Atom": "https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent&count=100&output=atom",
    "BIS": "https://www.federalregister.gov/api/v1/documents.json?conditions%5Bagencies%5D%5B%5D=industry-and-security-bureau&per_page=20",
}
DEFAULT = {
    "collect": True,
    "official": True,
    "rss": False,
    "events": True,
    "shadow": True,
    "multiples": True,
    "aliases": True,
    "priority": [],
    "holdings": [],
    "feeds": {},
    "burstUntil": 0,
}


def now():
    return dt.datetime.now(dt.UTC).isoformat(timespec="milliseconds")


def epoch(t):
    return dt.datetime.fromisoformat(t).timestamp()


def iso(t):
    return dt.datetime.fromtimestamp(t, dt.UTC).isoformat(timespec="seconds")


def digest(t):
    return hashlib.sha256(t.encode()).hexdigest()


def clean(text):
    return re.sub(
        r"\s+", " ", html.unescape(re.sub("<[^>]*>", " ", text or ""))
    ).strip()


def norm(t):
    return re.sub(r"[^\w]+", " ", t.casefold()).strip()


def urlkey(url):
    u = urllib.parse.urlsplit(url)
    return urllib.parse.urlunsplit(
        (
            u.scheme,
            u.netloc.lower(),
            u.path.rstrip("/"),
            urllib.parse.urlencode(
                [
                    (k, v)
                    for k, v in urllib.parse.parse_qsl(u.query)
                    if not k.lower().startswith(("utm_", "ref", "fbclid", "gclid"))
                ]
            ),
            "",
        )
    )


def setup(c):
    c.executescript("""
 CREATE TABLE IF NOT EXISTS wire(id INTEGER PRIMARY KEY,story TEXT,rev TEXT,provider TEXT,original TEXT,published TEXT,occurred TEXT,seen TEXT,stored TEXT,processed TEXT,scored TEXT,displayed TEXT,raw TEXT,hash TEXT,urlkey TEXT,model_ms REAL,UNIQUE(story,rev,hash));
 CREATE INDEX IF NOT EXISTS wire_seen ON wire(seen);
 CREATE INDEX IF NOT EXISTS wire_story ON wire(story,rev);
 CREATE TABLE IF NOT EXISTS wire_job(name TEXT PRIMARY KEY,due REAL,fail INTEGER,cursor TEXT,state TEXT,success TEXT,budget INTEGER,attempt TEXT);
 CREATE TABLE IF NOT EXISTS wire_log(at TEXT,name TEXT,status TEXT,n INTEGER,ms REAL);
 CREATE INDEX IF NOT EXISTS wire_log_at ON wire_log(at);
 CREATE TABLE IF NOT EXISTS wire_event(wid INTEGER PRIMARY KEY,payload TEXT,processed TEXT);
 CREATE TABLE IF NOT EXISTS wire_reject(at TEXT,provider TEXT,reason TEXT,raw TEXT);
 """)


def config(e):
    return DEFAULT | (e.cached("wire:config")[1] or {})


def save_raw(c, provider, n, r, seen):
    data = json.dumps(n, ensure_ascii=False, sort_keys=True)
    h = digest(data)
    c.execute(
        """INSERT OR IGNORE INTO wire(story,rev,provider,original,published,occurred,seen,stored,raw,hash,urlkey)
 VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (
            r["id"],
            r["updated"],
            provider,
            r["published"] if n.get("_original") else None,
            None if n.get("_dateOnly") or n.get("_official") else r["published"],
            None,
            seen,
            now(),
            data,
            h,
            urlkey(r["url"]),
        ),
    )


def reject(c, provider, n, reason):
    c.execute(
        "insert into wire_reject values(?,?,?,?)",
        (now(), provider, reason, json.dumps(n, ensure_ascii=False)),
    )


def entities(title, mapping, watch):
    hits = []
    for sym in watch:
        name = mapping.get(sym, {}).get("title", "")
        name = re.split(
            r"\s+(?:CORP\.?|INC\.?|PLC|LTD\.?|CORPORATION|LIMITED|HOLDINGS?|N\.?V\.?|CO\.?|GROUP)\b",
            name.strip(),
            flags=re.IGNORECASE,
        )[0].strip(" ,.")
        if re.search(
            r"(?<!\w)(?:\$|(?:NASDAQ|NYSE)\s*:\s*)" + re.escape(sym) + r"\b",
            title,
            re.IGNORECASE,
        ) or (
            len(name) >= 5
            and re.search(r"\b" + re.escape(name) + r"\b", title, re.IGNORECASE)
        ):
            hits.append(sym)
    return sorted(hits)


def disclosures(sym, info, data, since):
    rows = []
    for i, form in enumerate(data["form"]):
        t = data["acceptanceDateTime"][i]
        if epoch(t) < since:
            continue
        if form.split("/")[0] not in (
            "8-K",
            "6-K",
            "10-Q",
            "10-K",
            "20-F",
            "S-1",
            "S-3",
            "424B5",
            "SC 13D",
            "NT 10-K",
            "NT 10-Q",
            "25",
            "40-F",
            "DEF 14A",
        ):
            continue
        acc = data["accessionNumber"][i]
        items = data["items"][i]
        desc = clean(data["primaryDocDescription"][i])
        rows.append(
            {
                "id": acc,
                "created_at": t,
                "_official": True,
                "headline": f"{info['title']} · {form} {items} {desc}".strip(),
                "symbols": [sym],
                "source": "SEC EDGAR",
                "url": f"https://www.sec.gov/Archives/edgar/data/{info['cik_str']}/{acc.replace('-', '')}/{data['primaryDocument'][i]}",
                "form": form,
                "items": items,
                "accession": acc,
                "filing_date": data["filingDate"][i],
                "accepted": t,
            }
        )
    return rows


def parse_feed(name, raw, mapping, watch):
    if name == "BIS":
        return [
            {
                "id": x["document_number"],
                "created_at": now(),
                "_official": True,
                "_dateOnly": x["publication_date"],
                "url": x["html_url"],
                "headline": x["title"],
                "summary": x.get("abstract"),
                "source": "Federal Register · BIS",
            }
            for x in json.loads(raw)["results"]
        ]
    if b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
        raise ValueError
    root = ET.fromstring(raw)
    out = []
    for item in root.findall(".//{*}item") + root.findall(".//{*}entry"):
        title = clean(item.findtext("{*}title"))
        pub = item.findtext("{*}pubDate") or item.findtext("{*}published")
        t = pub or item.findtext("{*}updated")
        link = item.find("{*}link")
        url = (link.get("href") or link.text or "").strip() if link is not None else ""
        if not title or not t:
            continue
        syms = []
        if name == "SEC-Atom":
            issuer = re.search(r"\((\d{10})\)", title)
            syms = [
                s
                for s in watch
                if issuer and mapping.get(s, {}).get("cik_str") == int(issuer[1])
            ]
            if not syms:
                continue
            url = urllib.parse.urljoin("https://www.sec.gov/", url)
        if not url.startswith("https://"):
            continue
        row = {
            "id": digest(url),
            "headline": title,
            "url": url,
            "created_at": t,
            "symbols": syms,
            "_official": True,
            "source": name,
            "summary": clean(
                item.findtext("{*}description") or item.findtext("{*}summary")
            ),
        }
        if name == "SEC-Atom":
            row["id"] = item.findtext("{*}id").split("=")[-1]
            row["accession"] = row["id"]
        if pub:
            row["_original"] = pub
        out.append(row)
    return out


class Offline(Exception):
    pass


def fetch(e, url, **kw):
    import requests

    headers = {"User-Agent": "SellTheNews/1.2 local research"}
    if ".sec.gov/" in url:
        identity = (e.ROOT / "sec-identity.txt").read_text().strip()
        if "@" not in identity:
            raise Offline("缺 SEC 联系信息")
        headers["User-Agent"] = "SellTheNews " + identity
    r = requests.get(url, headers=headers, timeout=(5, 14), allow_redirects=False, **kw)
    return r


def public(e, url, check_only=False):
    u = urllib.parse.urlsplit(url)
    if u.scheme != "https" or not u.hostname or u.username or u.port or u.fragment:
        raise Offline("需公开 HTTPS")
    import articles

    articles.public_address(url)
    key = "wire:robots:" + u.hostname
    ts, rules = e.cached(key)
    if not ts or time.time() - ts > 43200:
        r = fetch(e, "https://" + u.hostname + "/robots.txt")
        if r.status_code not in (200, 404):
            raise Offline("robots 未确认")
        rules = r.text[:500000] if r.ok else ""
        e.store(key, rules)
    rp = urllib.robotparser.RobotFileParser()
    rp.parse(rules.splitlines())
    if not rp.can_fetch("SellTheNews", url):
        raise Offline("robots 限制")
    return True if check_only else fetch(e, url)


def step(e, name, cursor, opts, watch, mapping):
    """One network page per dispatch. Advance cursor only after durable ingestion."""
    import requests

    t = time.time()
    provider = name.split(":")[0]
    if name == "FRED-USD":
        result = e.macro({"series": "DTWEXBGS", "refresh": True})
        if result.get("stale"):
            raise Offline("旧缓存")
        return len(result["rows"]), {}, None, False
    if name == "Alpaca":
        key, secret = e.alpaca()
        start = cursor.get("start", int(t) - 86400)
        end = cursor.get("end", min(int(t), start + 86400))
        r = requests.get(
            "https://data.alpaca.markets/v1beta1/news",
            headers={"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret},
            params={
                "limit": 50,
                "start": iso(start),
                "end": iso(end),
                "sort": "desc",
                "include_content": "true",
                "page_token": cursor.get("token"),
            },
            timeout=(5, 18),
            allow_redirects=False,
        )
    elif name == "Finnhub":
        r = e.finn(
            requests, "news", {"category": "general", "minId": cursor.get("last", 0)}
        )
    elif name.startswith("Finnhub:"):
        sym = name.split(":")[1]
        start = (
            dt.date.fromisoformat(cursor["day"])
            if cursor.get("day")
            else dt.datetime.now(dt.UTC).date() - dt.timedelta(days=1)
        )
        end = (
            start
            if cursor.get("single")
            else min(dt.datetime.now(dt.UTC).date(), start + dt.timedelta(days=1))
        )
        r = e.finn(
            requests,
            "company-news",
            {"symbol": sym, "from": str(start), "to": str(end)},
        )
    elif name == "tickers":
        r = fetch(e, "https://www.sec.gov/files/company_tickers.json")
    elif name.startswith("Shares:"):
        sym = name.split(":")[1]
        if sym not in mapping:
            raise Offline("待匹配 CIK")
        url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{mapping[sym]['cik_str']:010d}.json"
        r = fetch(e, url)
    elif name.startswith("SEC:"):
        sym = name.split(":")[1]
        if sym not in mapping:
            raise Offline("待匹配 CIK")
        r = fetch(
            e,
            f"https://data.sec.gov/submissions/CIK{mapping[sym]['cik_str']:010d}.json",
        )
    else:
        url = (FEEDS | opts["feeds"])[name]
        r = public(e, url)
    seen = now()
    budget = r.headers.get("X-Ratelimit-Remaining")
    if r.status_code != 200:
        wait = r.headers.get("Retry-After", "")
        if r.status_code == 400 and name == "Alpaca":
            cursor.pop("token", None)
        raise Offline("HTTP " + str(r.status_code), int(wait) if wait.isdigit() else 0)
    if provider == "Shares":
        doc = r.json()
        if int(doc["cik"]) != int(mapping[sym]["cik_str"]):
            raise Offline("CIK 不一致")
        rows = (
            doc["facts"]
            .get("dei", {})
            .get("EntityCommonStockSharesOutstanding", {})
            .get("units", {})
            .get("shares", [])
        )
        save_shares(e, sym, url, rows)
        return len(rows), {}, None, False
    if name == "tickers":
        lookup = {x["ticker"]: x for x in r.json().values()}
        if not lookup:
            raise Offline("空映射")
        e.store("wire:tickers", lookup)
        return len(lookup), {}, None, False
    more = False
    if name == "Alpaca":
        data = r.json()
        rows = data["news"]
        token = data.get("next_page_token")
        if token and token == cursor.get("token"):
            raise Offline("重复分页令牌")
        next_cursor = (
            {"start": start, "end": end, "token": token}
            if token
            else {"start": end - 120}
        )
        more = bool(token) or end < t - 125
    elif provider == "Finnhub":
        rows = r.json()
        if not isinstance(rows, list):
            raise Offline("响应结构异常")
        if name == "Finnhub":
            next_cursor = {
                "last": max([cursor.get("last", 0)] + [int(x["id"]) for x in rows]),
                "possibleGap": len(rows) >= 100,
            }
        else:
            for x in rows:
                if not x.get("related"):
                    x["related"] = sym
            more = end < dt.datetime.now(dt.UTC).date()
            if len(rows) >= 240 and start < end:
                next_cursor = {"day": str(start), "single": True, "possibleGap": True}
                more = True
            elif cursor.get("single"):
                next_cursor = {
                    "day": str(end + dt.timedelta(days=int(more))),
                    "single": True,
                    "possibleGap": len(rows) >= 240,
                }
            else:
                next_cursor = {
                    "day": str(end if more else end - dt.timedelta(days=1)),
                    "possibleGap": len(rows) >= 240,
                }
    elif provider == "SEC":
        report = r.json()
        sector = report.get("sicDescription")
        if sector and e.cached("wire:sector:" + sym)[1] != sector:
            e.store("wire:sector:" + sym, sector)
        data = report["filings"]["recent"]
        if not data.get("accessionNumber"):
            raise Offline("申报列表为空")
        rows = disclosures(sym, mapping[sym], data, cursor.get("from", t - 7 * 86400))
        next_cursor = {
            "from": int(t) - 3600,
            "possibleGap": bool(
                cursor.get("from")
                and epoch(data["acceptanceDateTime"][-1]) > cursor["from"]
            ),
        }
    else:
        rows = parse_feed(name, r.content, mapping, watch)
        if not rows and name != "SEC-Atom":
            raise Offline("无可解析项目")
        if name == "BIS":
            for x in rows:
                x["created_at"] = cursor.get("dates", {}).get(x["id"], seen)
        next_cursor = (
            {"dates": {x["id"]: x["created_at"] for x in rows}} if name == "BIS" else {}
        )
    if not isinstance(rows, list):
        raise Offline("错误数据类型")
    if name == "Alpaca" and not rows and (cursor.get("token") or end - start > 3600):
        raise Offline("补抓区间为空，保留游标")
    changed = e.ingest(
        provider,
        rows,
        seen=seen,
        aliases=mapping if opts["aliases"] else {},
        watch=watch,
    )
    if (
        changed
        and provider == "SEC"
        and any(epoch(r["created_at"]) > time.time() - 3600 for r in rows)
    ):
        e.store("wire:burst:" + sym, True)
    return len(rows), next_cursor, int(budget) if budget is not None else None, more


def save_shares(e, sym, url, rows):
    valid = [
        {k: r[k] for k in ("end", "filed", "form", "accn", "val")}
        for r in rows
        if type(r.get("val")) in (float, int)
        and math.isfinite(r["val"])
        and r["val"] > 0
    ]
    e.store("wire:shares:" + sym, dict(source=url, rows=valid[-32:]))


def run_job(e, name, interval, opts, watch, mapping):
    t = time.time()
    with contextlib.closing(e.db()) as c:
        prior = c.execute(
            "select fail,cursor,success,budget from wire_job where name=?", (name,)
        ).fetchone()
    fail, raw, success, budget = prior or (0, "{}", None, None)
    cursor = json.loads(raw)
    count = 0
    try:
        count, cursor, budget, more = step(e, name, cursor, opts, watch, mapping)
        status = (
            "补抓中"
            if more
            else "窗口可能截断"
            if cursor.get("possibleGap")
            else "正常"
            if count
            else "空响应"
        )
        delay = 2 if more else interval
        if budget is not None and budget < 5:
            delay = max(65, delay)
        success = now()
        fail = 0
    except Exception as exc:  # noqa: BLE001 - do not leak provider error payloads
        fail += 1
        status = (
            str(exc.args[0])
            if isinstance(exc, (Offline, e.Problem))
            else type(exc).__name__
        )
        delay = max(
            60 if status == "HTTP 429" else 0,
            min(1800, 10 * 2 ** min(8, fail)),
            exc.args[1] if isinstance(exc, Offline) and len(exc.args) > 1 else 0,
        )
    with contextlib.closing(e.db()) as c, c:
        c.execute(
            "insert or replace into wire_job values(?,?,?,?,?,?,?,?)",
            (
                name,
                time.time() + delay,
                fail,
                json.dumps(cursor),
                status,
                success,
                budget,
                iso(t),
            ),
        )
        c.execute(
            "insert into wire_log values(?,?,?,?,?)",
            (now(), name, status, count, round((time.time() - t) * 1000)),
        )
        if status == "HTTP 429" or budget is not None and budget < 5:
            group = name.split(":")[0]
            if group in ("tickers", "SEC-Atom", "Shares"):
                group = "SEC"
            c.execute(
                "update wire_job set due=max(due,?) where name=? or name like ?",
                (time.time() + max(65, delay), group, group + ":%"),
            )
            c.execute(
                "insert or replace into cache values(?,?,?)",
                (
                    "wire:limit:" + group,
                    int(time.time()),
                    json.dumps(time.time() + max(65, delay)),
                ),
            )
    if name in ("Alpaca", "Finnhub"):
        e.store(name, status)
    if name.startswith("Finnhub:"):
        e.store("watch-poll", name[8:] + " · " + status)


def schedule(e, opts, watch):
    urgent = set(opts["priority"] + opts["holdings"])
    with contextlib.closing(e.db()) as c:
        urgent.update(
            r[0].split(":")[-1]
            for r in c.execute(
                "select id from cache where id like 'wire:burst:%' and ts>?",
                (time.time() - 1800,),
            )
        )
    burst = opts["burstUntil"] > time.time()
    _, calendar = e.cached("release:calendar:v2")
    if calendar and any(
        abs(time.time() - r.get("at", 0)) <= 900 for r in calendar.get("events", [])
    ):
        burst = True
    yield "Alpaca", 30 if burst else 60
    yield "Finnhub", 30 if burst else 50
    for s in watch:
        yield "Finnhub:" + s, 90 if burst or s in urgent else 300
    if opts["official"]:
        yield "FRED-USD", 21600
        yield "tickers", 86400
        yield "SEC-Atom", 35 if burst else 60
        for s in watch:
            yield "SEC:" + s, 90 if burst or s in urgent else 300
        if opts.get("multiples") and opts["shadow"]:
            for s in watch:
                yield "Shares:" + s, 86400
        for name in ("Fed", "BIS"):
            yield name, 120 if burst else 600
    if opts["rss"]:
        for name in ("GlobeNewswire", "PRNewswire", *opts["feeds"]):
            yield name, 300


def worker(e):
    pool = concurrent.futures.ThreadPoolExecutor(5)
    active = {}
    last = defaultdict(float)
    mapping = {}
    changed = 0
    cleanup = 0
    while True:
        try:
            opts = config(e)
            watch = e.watchlist()
            if not opts["collect"]:
                time.sleep(3)
                continue
            t = time.time()
            with contextlib.closing(e.db()) as c:
                due = {n: d for n, d in c.execute("select name,due from wire_job")}
                ts = c.execute(
                    "select ts from cache where id='wire:tickers'"
                ).fetchone()
                if ts and changed != ts[0]:
                    changed, mapping = e.cached("wire:tickers")
                if t - cleanup > 3600:
                    with c:
                        c.execute(
                            "delete from wire_log where at<?", (iso(t - 7 * 86400),)
                        )
                    cleanup = t
            jobs = sorted(
                schedule(e, opts, watch), key=lambda x: (due.get(x[0], 0), x[1])
            )
            for name, interval in jobs:
                group = name.split(":")[0]
                if group in ("tickers", "SEC-Atom", "Shares"):
                    group = "SEC"
                if due.get(name, 0) > t or t - last[group] < (
                    3 if group == "Finnhub" else 1.5
                ):
                    continue
                if group in active and not active[group].done():
                    continue
                if sum(not f.done() for f in active.values()) >= 5:
                    break
                if (e.cached("wire:limit:" + group)[1] or 0) > t:
                    continue
                if name.startswith(("SEC:", "Shares:")) and not mapping:
                    continue
                active[group] = pool.submit(
                    run_job, e, name, interval, opts, watch, mapping
                )
                last[group] = t
            if t - e.cached("wire:heartbeat")[0] >= 12:
                e.store("wire:heartbeat", True)
        except Exception as exc:  # noqa: BLE001 - do not leak provider error payloads
            with contextlib.suppress(Exception):
                e.store("wire:heartbeat", type(exc).__name__)
        time.sleep(2)


def latency(rows):
    a = sorted(v for v in rows if v is not None and v >= 0)
    if not a:
        return {"n": 0, "mean": None, "p50": None, "p95": None, "p99": None}
    return {
        "n": len(a),
        "mean": round(sum(a) / len(a), 3),
        **{f"p{p}": round(a[math.ceil(len(a) * p / 100) - 1], 3) for p in (50, 95, 99)},
    }


def diff(a, b):
    return epoch(a) - epoch(b) if a and b else None


def health(e):
    import ai_router
    start = iso(time.time() - 86400)
    with contextlib.closing(e.db()) as c:
        jobs = c.execute(
            "select name,due,fail,cursor,state,success,budget,attempt from wire_job order by name"
        ).fetchall()
        counts = {
            n: (num, fail)
            for n, num, fail in c.execute(
                """select name,count(*),sum(status not in ('正常','空响应','窗口可能截断','补抓中')) from wire_log where at>=? group by name""",
                (start,),
            )
        }
        rows = c.execute(
            """select w.provider,w.story,w.original,w.published,w.seen,w.stored,w.processed,w.scored,w.displayed,w.model_ms,json_extract(v.payload,'$.event_id'),json_extract(v.payload,'$.materiality'),json_extract(v.payload,'$.headline') from wire w left join wire_event v on w.id=v.wid where seen>=?""",
            (start,),
        ).fetchall()
        rejected = c.execute(
            "select count(*) from wire_reject where at>=?", (start,)
        ).fetchone()[0]
        pending = c.execute(
            "select count(*) from wire where processed is null"
        ).fetchone()[0]
        back = c.execute(
            "select count(*) from briefs where body is null and retry>0"
        ).fetchone()[0]
    times = defaultdict(list)
    stories = defaultdict(set)
    groups = defaultdict(set)
    major = set()
    for provider, story, o, p, a, b, d, f, g, ms, k, m, title in rows:
        stories[provider].add(story)
        if k:
            groups[k].add(provider)
        if k and m is not None and m >= 0.75 and not ai_router.is_schedule(title):
            major.add(k)
        for key, end, begin in [
            ("上游收录", p, o),
            ("供应商到捕捉", a, p),
            ("入库", b, a),
            ("内部处理", d, b),
            ("处理至评分", f, d),
            ("捕捉至呈现", g, a),
            ("原始发布至呈现", g, o),
            ("源 " + provider, a, p or o),
        ]:
            times[key].append(diff(end, begin))
        times["模型耗时"].append(ms / 1000 if ms else None)
    config_now = config(e)
    expected = dict(schedule(e, config_now, e.watchlist()))
    out = []
    for name, due, fail, raw, state, ok, budget, attempt in jobs:
        if name not in expected:
            continue
        cursor = json.loads(raw)
        calls, errors = counts.get(name, (0, 0))
        out.append(
            {
                "name": name,
                "state": state,
                "success": ok,
                "budget": budget,
                "due": iso(due),
                "stale": time.time() > due + max(90, expected[name]),
                "fail": fail,
                "errorRate": errors / calls if calls else None,
                "attempt": attempt,
                "gap": iso(cursor["start"])
                if cursor.get("start") and time.time() - cursor["start"] > 300
                else cursor.get("day")
                if fail
                else None,
            }
        )
    beat, value = e.cached("wire:heartbeat")
    stream, last = e.cached("stream")
    return {
        "options": config_now,
        "heartbeat": iso(beat) if beat else None,
        "active": config_now["collect"] and value is True and time.time() - beat < 45,
        "stream": last if time.time() - stream < 45 else "等待连接",
        "live": e.cached("live")[0],
        "jobs": out,
        "pending": pending,
        "rejected": rejected,
        "modelRetries": back,
        "total": sum(map(len, stories.values())),
        "events": len(groups),
        "major": len(major),
        "overlap": sum(len(v) > 1 for v in groups.values()),
        "counts": {k: len(v) for k, v in stories.items()},
        "timing": {k: latency(v) for k, v in times.items()},
    }


def control(e, p):
    action = p.get("action")
    if action == "display":
        with contextlib.closing(e.db()) as c, c:
            c.executemany(
                "update wire set displayed=? where story=? and rev=? and displayed is null",
                [(now(), r["id"], r["rev"]) for r in p["rows"][:120]],
            )
        return True
    if action == "retry":
        with contextlib.closing(e.db()) as c, c:
            c.execute(
                "update wire_job set due=0 where name=? and fail>0 and state not in ('HTTP 403','HTTP 429','HTTP 401','robots 限制')",
                (p["name"],),
            )
    if action == "configure":
        opts = config(e)
        k = p["name"]
        v = p["value"]
        if k not in DEFAULT:
            raise ValueError
        if k in ("priority", "holdings"):
            v = sorted({e.ticker(x) for x in v} & set(e.watchlist()))
        elif k == "burstUntil":
            v = int(time.time() + 1800) if v else 0
        elif k == "feeds":
            if not isinstance(v, dict) or len(v) > 16:
                raise ValueError
            for name, url in v.items():
                if (
                    not re.fullmatch(r"IR-[A-Za-z0-9.-]{1,24}", name)
                    or "?" in url
                    or not url.startswith("https://")
                ):
                    raise ValueError
        elif type(v) != bool:
            raise ValueError
        opts[k] = v
        e.store("wire:config", opts)
    return health(e)
