"""CFTC Legacy Futures Only observations. The caller records actual first receipt."""

from __future__ import annotations

import datetime as dt
import json
import re
import time

API = "https://publicreporting.cftc.gov/resource/6dca-aqww.json"
SOURCE = (
    "https://publicreporting.cftc.gov/Commitments-of-Traders/"
    "Legacy-Futures-Only/6dca-aqww/about_data"
)
DATE = "report_date_as_yyyy_mm_dd"
CODE = "cftc_contract_market_code"
FIELDS = (
    CODE,
    DATE,
    "futonly_or_combined",
    "cftc_market_code",
    "contract_market_name",
    "open_interest_all",
    "noncomm_positions_long_all",
    "noncomm_positions_short_all",
)
# Preserve leading zeros. In particular, 043602 excludes the Ultra 10-Year Note.
CONTRACTS = {
    "088691": ("XAU", "CMX", "GOLD", "COMEX 黄金期货"),
    "043602": ("DGS10", "CBT", "UST 10Y NOTE", "CBOT 10 年期美债期货"),
    "098662": ("DXY", "ICUS", "USD INDEX", "ICE 美元指数期货"),
}
MAX_BYTES = 65_536
MAX_ROWS = 32
MAX_AGE = dt.timedelta(days=21)
WEEK = dt.timedelta(days=7)


def _date(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError("invalid COT date")
    return dt.date.fromisoformat(value)


def _download(session, start, end):
    codes = ",".join(f"'{code}'" for code in CONTRACTS)
    params = {
        "$select": ",".join(FIELDS),
        "$where": (
            f"{CODE} IN ({codes}) AND {DATE} BETWEEN '{start}T00:00:00' AND '{end}T00:00:00'"
        ),
        "$order": f"{DATE} DESC,{CODE}",
        "$limit": str(MAX_ROWS),
    }
    deadline = time.monotonic() + 20
    with session.get(
        API, params=params, stream=True, timeout=(4, 10), allow_redirects=False
    ) as response:
        typ = response.headers.get("Content-Type", "").split(";")[0].strip().lower()
        if response.status_code != 200 or typ != "application/json":
            raise ValueError("unexpected CFTC response")
        if not 0 <= int(response.headers.get("Content-Length", 0)) <= MAX_BYTES:
            raise ValueError("invalid CFTC length")
        data = bytearray()
        for block in response.iter_content(8192):
            if time.monotonic() > deadline or len(data) + len(block) > MAX_BYTES:
                raise ValueError("CFTC response exceeds limits")
            data.extend(block)

    rows = json.loads(data)
    if not isinstance(rows, list) or len(rows) >= MAX_ROWS:
        raise ValueError("invalid or truncated CFTC batch")
    return rows


def _contracts(value):
    if not re.fullmatch(r"[0-9]{1,12}", str(value)):
        raise ValueError("invalid COT contract count")
    return int(value)


def _position(row, market, contract):
    if (
        row.get("futonly_or_combined") != "FutOnly"
        or str(row.get("cftc_market_code")).strip() != market
        or str(row.get("contract_market_name")).strip() != contract
    ):
        return None
    try:
        oi = _contracts(row["open_interest_all"])
        long = _contracts(row["noncomm_positions_long_all"])
        short = _contracts(row["noncomm_positions_short_all"])
    except (KeyError, ValueError):
        return None
    if not oi or max(long, short) > oi:
        return None
    return long - short, oi


def fetch(session, end: str) -> dict:
    """Return one as-of date across contracts, skipping missing or ambiguous observations."""
    stop = _date(end)
    if stop - dt.date.min < MAX_AGE + WEEK:
        raise ValueError("COT date outside supported range")
    # Fetch an extra week so a delayed but admissible report still has its comparison.
    start = stop - MAX_AGE - WEEK
    positions = {}
    for row in _download(session, start, stop):
        code = row.get(CODE) if isinstance(row, dict) else None
        if not isinstance(code, str) or code not in CONTRACTS:
            continue
        # CFTC dates are civil dates serialized as floating timestamps, never UTC instants.
        raw = row.get(DATE)
        if not isinstance(raw, str) or raw[10:] not in ("", "T00:00:00", "T00:00:00.000"):
            continue
        try:
            day = _date(raw[:10])
        except ValueError:
            continue
        if not start <= day <= stop or day.weekday() >= 5:
            continue
        series = positions.setdefault(day, {})
        _, market, contract, _ = CONTRACTS[code]
        # Even if one duplicate is malformed we cannot verify which record to use.
        series[code] = None if code in series else _position(row, market, contract)

    if not positions or max(positions) < stop - MAX_AGE:
        raise ValueError("no recent CFTC observation")
    day = max(positions)
    # Reports can occur twice per week. CFTC's change fields are relative to
    # the previous report, which may be only two days earlier.
    previous = positions.get(day - WEEK, {})
    items = {}
    for code, (symbol, _, _, name) in CONTRACTS.items():
        current = positions[day].get(code)
        if not current:
            continue
        net, oi = current
        prior = previous.get(code)
        items[symbol] = dict(
            date=str(day),
            name=name,
            group="非商业交易者",
            net=net,
            openInterest=oi,
            share=100 * net / oi,
            weekly=net - prior[0] if prior else None,
            url=SOURCE,
        )
    if not items:
        raise ValueError("no verified contract on latest CFTC date")
    return dict(date=str(day), items=items)
