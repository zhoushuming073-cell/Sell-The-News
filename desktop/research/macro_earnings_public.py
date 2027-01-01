"""NYU Stern's monthly implied US equity premium. No consensus EPS or P/E proxies.

Use only the author's own published monthly estimate and matching model column.
A historical workbook helps describe the current result, but never creates a
backdated point-in-time record. Network access belongs to the monitor only.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import io
import json
import re
import time
import zipfile
from pathlib import Path
from urllib.robotparser import RobotFileParser

from macro_earnings import FILENAME, _cut, _day, _days, _reader, _serialize, _writer

BASE = "https://pages.stern.nyu.edu"
HOME = BASE + "/~adamodar/New_Home_Page/home.htm"
BOOK = BASE + "/~adamodar/pc/implprem/ERPbymonth.xlsx"
AGENT = "SellTheNews-Macro/1.0"
SOURCE = "Aswath Damodaran · NYU Stern"
MONTH_NAMES = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)
MONTHS = tuple(x[:3] for x in MONTH_NAMES)
UPDATE = 86400
RETRY = 7200


def parse_home(raw, cut):
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(raw, "lxml")
    if not soup.title or "damodaran" not in soup.title.get_text().lower():
        raise ValueError("unknown source")
    pattern = re.compile(
        r"^Implied ERP on ([A-Za-z]+) (\d{1,2}), (\d{4})\s*=\s*"
        r"([+-]?\d{1,2}(?:\.\d{1,4})?)\s*%\s*\(Trailing 12 months?,\s*with adjusted payout\)",
        re.IGNORECASE,
    )
    hits = []
    for p in soup.select("p"):
        text = " ".join(p.get_text(" ", strip=True).split())
        match = pattern.match(text)
        if not match:
            continue
        month, day, year, percent = match.groups()
        month_num = MONTH_NAMES.index(month.title()) + 1
        date = str(dt.date(int(year), month_num, int(day)))
        value = float(percent)
        if date > cut or date < "2008-09-01" or not -20 <= value <= 50:
            raise ValueError("invalid date or premium")
        hits.append({"date": date, "value": value, "source": SOURCE, "url": HOME})
    if len(hits) != 1:
        raise ValueError("monthly payout model not unambiguously identified")
    return hits[0]


def _book_date(value, epoch):
    if value.isdigit():
        return epoch + dt.timedelta(days=int(value))
    # One of the author's September 2024 observations is an Excel string.
    m = re.fullmatch(r"(\d{1,2})-([A-Za-z]{3})-(\d{2}|\d{4})", value)
    if m:
        year = int(m[3]) + (2000 if len(m[3]) == 2 else 0)
        return dt.date(year, MONTHS.index(m[2].title()) + 1, int(m[1]))
    return None


def parse_context(raw, headline):
    """Last 60 prior months in the same ERP column. Never execute Excel formulas."""
    from lxml import etree

    with zipfile.ZipFile(io.BytesIO(raw)) as book:
        if len(book.infolist()) > 250 or sum(f.file_size for f in book.infolist()) > 8000000:
            raise ValueError("oversized workbook")

        def xml(path):
            parser = etree.XMLParser(resolve_entities=False, load_dtd=False, no_network=True)
            return etree.fromstring(book.read("xl/" + path), parser=parser)

        info = xml("workbook.xml")
        cfg = info.find("{*}workbookPr")
        epoch = (
            dt.date(1904, 1, 1)
            if cfg is not None and cfg.get("date1904") in ("1", "true")
            else dt.date(1899, 12, 30)
        )
        sheets = [s for s in info.findall(".//{*}sheet") if s.get("name") == "Historical ERP"]
        if len(sheets) != 1:
            raise ValueError("unknown workbook")
        ref = next(v for k, v in sheets[0].attrib.items() if k.endswith("}id"))
        target = next(s.get("Target", "") for s in xml("_rels/workbook.xml.rels") if s.get("Id") == ref)
        if not re.fullmatch(r"worksheets/sheet\d+\.xml", target):
            raise ValueError("invalid sheet")
        strings = ["".join(s.itertext()).strip() for s in xml("sharedStrings.xml")]
        table = {}
        for row in xml(target).findall(".//{*}row"):
            cells = {}
            for c in row.findall("{*}c"):
                address = c.get("r", "")
                if not re.fullmatch("[ABI][0-9]+", address):
                    continue
                val = c.findtext("{*}v", default="").strip()
                cells[address[0]] = strings[int(val)] if c.get("t") == "s" else val
            if row.get("r") == "1":
                if (
                    cells.get("A") != "Start of month"
                    or cells.get("B") != "S&P 500"
                    or cells.get("I") != "ERP (T12 m with sustainable payout)"
                ):
                    raise ValueError("different ERP definition")
                table["header"] = True
                continue
            if not cells.get("A") or not cells.get("I"):
                continue
            date = _book_date(cells["A"], epoch)
            if not date or date.day != 1 or str(date) > headline["date"]:
                continue
            v = cells["I"]
            pct = float(v[:-1]) if v.endswith("%") else 100 * float(v)
            if not -20 <= pct <= 50:
                raise ValueError("invalid ERP")
            tick = date.year * 12 + date.month
            if tick in table:
                raise ValueError("ambiguous ERP")
            table[tick] = round(pct, 4)
    date = dt.date.fromisoformat(headline["date"])
    last = date.year * 12 + date.month
    if (
        date.day != 1
        or not table.get("header")
        or last not in table
        or abs(table[last] - headline["value"]) > 0.005
    ):
        raise ValueError("workbook and published premium disagree")
    previous = [table[m] for m in range(last - 60, last)]
    rank = 100 * sum((v < table[last]) + 0.5 * (v == table[last]) for v in previous) / len(previous)
    return {
        "previous": previous[-1],
        "changeBP": round(100 * (table[last] - previous[-1]), 2),
        "rank": round(rank, 1),
        "months": len(previous),
        "historyUrl": BOOK,
    }


def _fetch(session, url, maximum):
    with session.get(url, timeout=(4, 10), allow_redirects=False, stream=True) as r:
        if r.status_code != 200:
            raise ValueError("public source unavailable")
        result = bytearray()
        for chunk in r.iter_content(32768):
            if len(result) + len(chunk) > maximum:
                raise ValueError("public response too large")
            result.extend(chunk)
        return bytes(result)


def _download(cut):
    import requests

    with requests.Session() as session:
        session.headers["User-Agent"] = AGENT
        rules = RobotFileParser()
        rules.parse(_fetch(session, BASE + "/robots.txt", 65536).decode("utf-8").splitlines())
        if not rules.can_fetch(AGENT, HOME):
            raise ValueError("source opt-out")
        result = parse_home(_fetch(session, HOME, 500000), cut)
        if rules.can_fetch(AGENT, BOOK):
            # A stale or reformatted workbook cannot replace the identified headline.
            with contextlib.suppress(
                OSError,
                ValueError,
                LookupError,
                SyntaxError,
                TypeError,
                OverflowError,
                StopIteration,
                RuntimeError,
                zipfile.BadZipFile,
            ):
                result.update(parse_context(_fetch(session, BOOK, 2000000), result))
        return result


def snapshot(e, cut):
    day, end, live = _cut(e, cut)
    with _reader(Path(e.ROOT) / FILENAME, "public_erp_v1") as db:
        if not db:
            return None
        row = db.execute(
            "SELECT at,first_at,payload FROM public_erp_v1 WHERE at<=? AND day<=? ORDER BY at DESC,id DESC LIMIT 1",
            (end, day),
        ).fetchone()
        if not row:
            return None
        status = (
            db.execute("SELECT failed FROM public_meta_v1 WHERE id=1 AND at<=?", (end,)).fetchone()
            if live
            else None
        )
        at, first, raw = row
        data = json.loads(raw)
        return dict(
            data,
            at=at,
            firstAt=first,
            available=_day(at),
            stale=_days(day, data["date"]) > 45,
            failed=bool(status and status[0]),
        )


def _reserve(e, now):
    with _writer(e) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS public_meta_v1(
                   id INTEGER PRIMARY KEY,at INTEGER,next_at INTEGER,failed INTEGER)""")
        db.execute("""CREATE TABLE IF NOT EXISTS public_erp_v1(
                   id INTEGER PRIMARY KEY,day TEXT,at INTEGER,first_at INTEGER,payload TEXT)""")
        gate = db.execute("SELECT at,next_at FROM public_meta_v1 WHERE id=1").fetchone()
        if gate and gate[0] <= now < gate[1]:
            return False
        db.execute("REPLACE INTO public_meta_v1 VALUES(1,?,?,0)", (now, now + RETRY))
    return True


def refresh_public(e):
    """Called by the desktop monitor, never by a renderer request."""
    now = int(time.time())
    if _reserve(e, now):
        try:
            data = _download(_day(now))
            at = int(time.time())
            with _writer(e) as db:
                old = db.execute(
                    "SELECT day, first_at,payload FROM public_erp_v1 ORDER BY at DESC,id DESC LIMIT 1"
                ).fetchone()
                if old and old[0] > data["date"]:
                    raise ValueError("source regressed")
                first_at = at
                if old and old[0] == data["date"] and json.loads(old[2])["value"] == data["value"]:
                    first_at = old[1]
                    if "rank" not in data:
                        data = json.loads(old[2])
                packed = _serialize(data)
                if not old or old[2] != packed:
                    db.execute(
                        "INSERT INTO public_erp_v1(day,at,first_at,payload) VALUES(?,?,?,?)",
                        (data["date"], at, first_at, packed),
                    )
                db.execute(
                    "UPDATE public_meta_v1 SET at=?,next_at=?,failed=0 WHERE id=1", (at, at + UPDATE)
                )
        except (OSError, ValueError, LookupError, OverflowError, RuntimeError):
            # Serve the prior capture, with a visible failure flag and bounded retry.
            with _writer(e) as db:
                db.execute("UPDATE public_meta_v1 SET failed=1 WHERE id=1")
    return snapshot(e, _day(time.time()))
