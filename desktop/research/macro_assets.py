"""Public market observations that are not FRED series.

Each origin is timestamped on receipt. An old date printed on today's web
page cannot make that page available to an earlier backtest.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import math
import re
import sqlite3
import time
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
XAU = "https://api.gold-api.com/price/XAU"
ECB = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist-90d.xml"
MPT = "https://www.atlantafed.org/research-and-data/data/market-probability-tracker"
ICE = "https://www.ice.com/publicdocs/data/ICE_FX_Indexes_Methodology.pdf"
PREFIX = "macro:pulse:v1:"
SOURCES = ("gold", "fx", "path", "orders", "cot", "auction", "treasury")
CONTRACTS = ("XAU", "DGS10", "DXY")
MAX_AGE = {
    "gold": 3,
    "fx": 7,
    "path": 8,
    "orders": 76,
    "auction": 55,
    "treasury": 12,
    **{"cot:" + k: 21 for k in CONTRACTS},
}
# H.10 quotes per USD, except for EUR and GBP (USD per foreign unit).
DOLLAR = dict(
    DEXUSEU=-0.576, DEXJPUS=0.136, DEXUSUK=-0.119, DEXCAUS=0.091, DEXSDUS=0.042, DEXSZUS=0.036
)


def positive(x):
    return type(x) in (float, int) and 0 < x < 1e9 and math.isfinite(x)


def dxy(quotes):
    """ICE basket formula using non-ICE same-day fixings. Never an official tick."""
    if not all(positive(quotes.get(k)) for k in DOLLAR):
        return None
    return round(50.14348112 * math.prod(quotes[k] ** w for k, w in DOLLAR.items()), 5)


def ecb_rows(raw, end):
    from xml.etree import ElementTree as xml

    if b"<!DOCTYPE" in raw.upper():
        raise ValueError("unexpected type")
    out = {}
    for node in xml.fromstring(raw).findall(".//*[@time]"):
        date = str(dt.date.fromisoformat(node.get("time")))
        if date > end:
            continue
        fx = {
            child.get("currency"): float(child.get("rate")) for child in node if child.get("rate")
        }
        if not all(positive(fx.get(code)) for code in ("USD", "JPY", "GBP", "CAD", "SEK", "CHF")):
            continue
        usd = fx["USD"]
        q = dict(
            DEXUSEU=usd,
            DEXJPUS=fx["JPY"] / usd,
            DEXUSUK=usd / fx["GBP"],
            DEXCAUS=fx["CAD"] / usd,
            DEXSDUS=fx["SEK"] / usd,
            DEXSZUS=fx["CHF"] / usd,
        )
        out[date] = dxy(q)
    if not out:
        raise ValueError("no complete fixing")
    return dict(date=max(out), rows=sorted(out.items()), url=ECB)


def gold(raw, now):
    data = json.loads(raw)
    stamp = dt.datetime.fromisoformat(data["updatedAt"])
    if (
        data["symbol"] != "XAU"
        or data["currency"] != "USD"
        or not positive(data["price"])
        or stamp.tzinfo is None
        or stamp.timestamp() > now + 30
        or now - stamp.timestamp() > 86400
    ):
        raise ValueError("invalid gold quotation")
    return dict(
        date=str(stamp.astimezone(ET).date()),
        value=data["price"],
        observed=int(stamp.timestamp()),
        url=XAU,
    )


def rate_path(raw, end):
    """Read the public Atlanta Fed chart as JSON arrays, never execute JavaScript."""
    text = raw.decode("utf-8")

    def field(name):
        match = re.search(r"\bvar\s+" + name + r"\s*=\s*(\[[^\n;]+\])\s*;", text)
        if not match:
            raise ValueError("chart format")
        return json.loads(match[1])

    columns = field("RateMovesHeadings")
    if not 3 <= len(columns) <= 60 or len(columns) % 3:
        raise ValueError("invalid contracts")
    series = {}
    for i in range(0, len(columns), 3):
        contract = str(dt.date.fromisoformat(columns[i].split("_")[0]))
        if not all(c.startswith(contract + "_") for c in columns[i : i + 3]) or contract <= end:
            continue
        rows = field("RateMovesMidpoint" + str(1 + i // 3))
        data = {
            str(dt.date.fromisoformat(date)): round(rate / 100, 5)
            for date, rate in rows
            if date <= end
            and type(rate) in (float, int)
            and math.isfinite(rate)
            and -1000 < rate < 3000
        }
        if data:
            series[contract] = data
    if len(series) < 2:
        raise ValueError("not enough contracts")
    latest = max(max(s) for s in series.values())
    aligned = [[k, series[k][latest]] for k in sorted(series) if latest in series[k]]
    if len(aligned) < 2 or aligned[0][0] != min(series):
        raise ValueError("misaligned contracts")
    return dict(date=latest, rows=aligned, url=MPT)


def orders(raw, pmi, date, url):
    from bs4 import BeautifulSoup

    found = {}
    doc = BeautifulSoup(raw, "lxml")
    for row in doc.select("tr"):
        cells = [" ".join(tag.stripped_strings) for tag in row.find_all(["td", "th"])]
        if len(cells) < 3 or cells[0] not in (
            "New Orders",
            "Inventories",
            "Manufacturing PMI®",
            "Manufacturing PMI",
        ):
            continue
        if not all(re.fullmatch(r"\d{1,2}\.\d+", s) for s in cells[1:3]):
            continue
        found[cells[0].rstrip("®")] = list(map(float, cells[1:3]))
    if "Manufacturing PMI" in found and abs(found["Manufacturing PMI"][0] - pmi) > 0.01:
        raise ValueError("release mismatch")
    if not all(k in found for k in ("New Orders", "Inventories")):
        raise ValueError("missing release rows")
    return dict(
        date=date,
        value=found["New Orders"][0],
        prior=found["New Orders"][1],
        inventory=found["Inventories"][0],
        url=url,
    )


def fetch(session, name, e):
    end = str(dt.datetime.now(ET).date())
    if name == "treasury":
        import macro_treasury

        return macro_treasury.fetch(session, end)
    if name == "auction":
        import macro_auction

        return macro_auction.fetch(session, end)
    if name == "cot":
        import macro_cot

        return macro_cot.fetch(session, end)
    if name == "orders":
        report = e.cached("fred:ISM_PMI")[1]
        date, value = report["rows"][-1]
        url = report["reports"][date][2]
        parts = urlsplit(url)
        if (
            parts.scheme != "https"
            or parts.netloc != "www.prnewswire.com"
            or not parts.path.startswith("/news-releases/")
        ):
            raise ValueError("unexpected publisher")
    else:
        url = {"fx": ECB, "gold": XAU, "path": MPT}[name]
    with session.get(url, stream=True, timeout=(4, 12), allow_redirects=False) as response:
        if response.status_code != 200:
            raise ValueError("provider unavailable")
        raw = bytearray()
        for part in response.iter_content(65536):
            raw.extend(part)
            if len(raw) > 8_000_000:
                raise ValueError("oversized response")
        raw = bytes(raw)
    if name == "fx":
        return ecb_rows(raw, end)
    if name == "path":
        return rate_path(raw, end)
    if name == "gold":
        return gold(raw, time.time())
    return orders(raw, value, date, url)


def _treasury_capture(old, obj, day, now):
    """Merge independent releases by series. Never re-date a missing or delayed leg."""
    items = dict((old or {}).get("items", {}))
    failed = set(obj.get("failed", []))
    for code in ("DGS2", "DGS10", "DFII10"):
        entry = obj["items"].get(code)
        prior = items.get(code)
        if not entry or entry["date"] > day or (entry.get("observed") or 0) > now:
            failed.add(code)
            continue
        if prior and (entry["date"], entry.get("observed") or 0) < (
            prior["date"],
            prior.get("observed") or 0,
        ):
            failed.add(code)
            continue
        items[code] = entry
    if not items:
        raise ValueError("no verified Treasury observations")
    result = dict(date=max(row["date"] for row in items.values()), items=items)
    if failed:
        result["failed"] = sorted(failed)
    return result


def publish(e, name, obj):
    if name == "cot":
        # A delayed release for one contract must not re-date, erase or
        # refresh the first-seen time of another contract's last report.
        saved = 0
        for symbol in CONTRACTS:
            if symbol in obj["items"]:
                try:
                    publish(e, "cot:" + symbol, obj["items"][symbol])
                    saved += 1
                except (TypeError, ValueError, KeyError):
                    continue
        if not saved:
            raise ValueError("no valid futures observations")
        return
    if name not in MAX_AGE:
        raise ValueError("unknown data source")
    now = int(time.time())
    day = str(dt.datetime.fromtimestamp(now, ET).date())
    if (
        not obj.get("date")
        or obj["date"] > day
        or dt.date.fromisoformat(obj["date"]).isoformat() != obj["date"]
    ):
        raise ValueError("invalid observation date")
    key = PREFIX + name + ":"
    with contextlib.closing(e.db()) as db, db:
        prior = db.execute(
            "SELECT body FROM cache WHERE id GLOB ? ORDER BY ts DESC LIMIT 1", (key + "*",)
        ).fetchone()
        if name == "gold":
            # Persist bounded intraday samples alongside the day-end capture. The
            # same provider timestamp replaces the prior quote, never a new tick.
            obj = dict(obj, samples=[[obj["observed"], obj["value"]]])
        try:
            old = json.loads(prior[0]) if prior else None
            if old and not isinstance(old["date"], str):
                old = None
        except (TypeError, ValueError, KeyError):
            old = None
        if name == "treasury":
            obj = _treasury_capture(old, obj, day, now)
        if old:
            if obj["date"] < old["date"] or obj.get("observed", 0) < old.get("observed", 0):
                raise ValueError("older data")
            if name == "gold":
                if old["date"] != obj["date"]:
                    obj = dict(obj, previous=old["value"], previousDate=old["date"])
                else:
                    samples = old.get("samples") or [[old["observed"], old["value"]]]
                    # Retain the last observed spot quote per five-minute bucket.
                    obj["samples"] = [
                        pair for pair in samples if pair[0] // 300 < obj["observed"] // 300
                    ][-299:] + obj["samples"]
                    if old.get("previous"):
                        obj = dict(obj, previous=old["previous"], previousDate=old["previousDate"])
            if old == obj:
                return
        db.execute(
            "REPLACE INTO cache VALUES(?,?,?)", (key + day, now, json.dumps(obj, allow_nan=False))
        )


def snapshot(e, cut, live):
    """No network, no website values discovered after the requested date."""
    stop = dt.datetime.combine(
        dt.date.fromisoformat(cut) + dt.timedelta(days=1), dt.time(), ET
    ).timestamp()
    stop = min(stop, time.time() + 1)
    out = {}
    path = Path(e.ROOT) / "research.sqlite"
    if not path.is_file():
        return out
    with contextlib.closing(
        sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)
    ) as db:
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='cache'"
        ).fetchone():
            return out
        for name, max_age in MAX_AGE.items():
            row = db.execute(
                "SELECT ts,body FROM cache WHERE id GLOB ? AND ts<? ORDER BY ts DESC LIMIT 1",
                (PREFIX + name + ":*", stop),
            ).fetchone()
            if not row:
                continue
            try:
                obj = json.loads(row[1])
                age = (dt.date.fromisoformat(cut) - dt.date.fromisoformat(obj["date"])).days
                if age < 0 or age > max_age:
                    continue
                if name == "gold" and (
                    not positive(obj["value"])
                    or obj["observed"] >= stop
                    or (live and time.time() - obj["observed"] > 3600)
                ):
                    continue
            except (TypeError, ValueError, KeyError):
                continue
            if name == "gold":
                # Use only captures available before the cut, even when the
                # supplier labels tomorrow's late update with today's date.
                daily = {}
                for (body,) in db.execute(
                    "SELECT body FROM cache WHERE id GLOB ? AND ts<? ORDER BY ts DESC LIMIT 90",
                    (PREFIX + name + ":*", stop),
                ):
                    try:
                        past = json.loads(body)
                        if past["date"] <= cut and positive(past["value"]):
                            daily.setdefault(past["date"], past["value"])
                    except (TypeError, ValueError, KeyError):
                        continue
                obj["daily"] = sorted(daily.items())
            if name.startswith("cot:"):
                out.setdefault("cot", {})[name.split(":", 1)[1]] = dict(obj, at=row[0])
            else:
                out[name] = dict(obj, at=row[0])
        if live:
            scan = db.execute(
                "SELECT body FROM cache WHERE id='macro:last-scan:treasury'"
            ).fetchone()
            if scan:
                with contextlib.suppress(ValueError, TypeError):
                    status = json.loads(scan[0])
                    if status is False or isinstance(status, dict) and status.get("outage"):
                        out.setdefault("treasury", {})["failed"] = ["DGS2", "DGS10", "DFII10"]
    return out


def monitor(e):
    """Retain the last successful capture on network or parsing failure."""
    import requests

    last_premium = 0
    with requests.Session() as session:
        while True:
            for name in SOURCES:
                if name == "gold":
                    continue  # The live worker owns spot refreshes and their rate limit.
                try:
                    key = "macro:last-scan:" + name
                    checked, ok = e.cached(key)
                    interval = 14400
                    if name == "treasury":
                        if isinstance(ok, dict):
                            if time.time() - checked < max(600, ok.get("retryAfter", 0)):
                                continue
                            ok = False
                        now = dt.datetime.now(ET)
                        if now.weekday() < 5 and 14 <= now.hour < 19:
                            interval = 900
                    if name == "orders" and checked < e.cached("fred:ISM_PMI")[0]:
                        checked = 0
                    if time.time() - checked < (interval if ok else 600):
                        continue
                    try:
                        data = fetch(session, name, e)
                        publish(e, name, data)
                        if name == "treasury" and data.get("failed"):
                            e.store(
                                key,
                                dict(failed=data["failed"], retryAfter=data.get("retryAfter", 0)),
                            )
                        else:
                            e.store(key, True)
                    except Exception as exc:
                        if name == "treasury":
                            e.store(
                                key, dict(outage=True, retryAfter=getattr(exc, "retry_after", 0))
                            )
                        else:
                            e.store(key, False)
                except Exception:
                    continue
            if time.time() - last_premium >= 7200:
                last_premium = time.time()
                try:
                    import macro_earnings_public

                    macro_earnings_public.refresh_public(e)
                except Exception:
                    # Independent public supplement, never suppress a quote update.
                    pass
            time.sleep(45)
