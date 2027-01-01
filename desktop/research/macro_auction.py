"""US Treasury nominal ten-year auctions. Persistence and as-of visibility belong to the caller."""

from __future__ import annotations

import datetime as dt
import json
import re
from decimal import Decimal

API = "https://api.fiscaldata.treasury.gov/services/api/fiscal_service/v1/accounting/od/treasury_securities_auctions_v2"
DATASET = "https://fiscaldata.treasury.gov/datasets/treasury-securities-auctions-data/treasury-securities-auctions-data-updated/"
RESULTS = "https://www.treasurydirect.gov/instit/annceresult/press/preanre"
MAX_BYTES = 512 * 1024


def _day(value) -> dt.date:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError("美债拍卖日期缺失或格式异常")
    return dt.date.fromisoformat(value)


def _number(row, key, low, high) -> Decimal:
    raw = str(row.get(key))
    if re.fullmatch(r"-?[0-9]{1,16}(?:\.[0-9]{1,9})?", raw):
        value = Decimal(raw)
        if low <= value <= high:
            return value
    raise ValueError(f"美债拍卖字段异常 · {key}")


def _indirect(row) -> float | None:
    # Both amounts must cover the same competitive allocation inside the offering.
    if row.get("indirct_ppt_inside_amt") != "Yes":
        return None
    try:
        total = _number(row, "subtot_comp_inside_awrd", 1, 10**15)
        indirect = _number(row, "indir_bid_comp_par_awarded", 0, total)
    except ValueError:
        return None
    return round(float(100 * indirect / total), 4)


def _result_url(row, day) -> str:
    name = row.get("pdf_filenm_comp_results")
    if isinstance(name, str) and re.fullmatch(rf"R_{day:%Y%m%d}_[0-9]{{1,3}}\.pdf", name):
        return f"{RESULTS}/{day.year}/{name}"
    return DATASET


def _parse(body, start: dt.date, end: dt.date) -> dict:
    if not isinstance(body, dict) or not isinstance(body.get("data"), list):
        raise TypeError("美债拍卖响应格式异常")
    rows = body["data"]
    meta = body.get("meta")
    if not isinstance(meta, dict) or meta.get("total-count") != len(rows):
        raise ValueError("美债拍卖数据不完整")
    by_day = {}
    for row in rows:
        if not isinstance(row, dict):
            raise TypeError("美债拍卖记录异常")
        # Reopenings reuse CUSIPs and have e.g. 9-Year 11-Month remaining, so key by auction day.
        if row.get("security_type") != "Note" or row.get("original_security_term") != "10-Year":
            continue
        flags = row.get("inflation_protected"), row.get("floating_rate")
        if "Yes" in flags:
            continue
        if flags != ("No", "No"):
            raise ValueError("美债拍卖付息类型无法核实")
        day = _day(row.get("comp_auction_close_date"))
        if not start <= day <= end:
            continue
        if day in by_day and by_day[day] != row:
            raise ValueError("美债拍卖同日出现冲突记录")
        by_day[day] = row
    if not by_day:
        raise ValueError("区间内无十年期名义美债拍卖结果")
    days = sorted(by_day, reverse=True)
    day = days[0]
    row = by_day[day]
    maturity = _day(row.get("maturity_date"))
    if not 9 * 365 <= (maturity - day).days <= 10 * 366 + 31:
        raise ValueError("美债拍卖到期日与十年期不符")
    if row.get("reopening") not in ("Yes", "No"):
        raise ValueError("美债拍卖续发标记缺失")
    amount = _number(row, "offering_amt", 1, 10**15)
    if amount != int(amount):
        raise ValueError("美债拍卖发行额并非整美元")
    previous = None
    if len(days) > 1 and (day - days[1]).days <= 50:
        try:
            previous = float(_number(by_day[days[1]], "bid_to_cover_ratio", Decimal("0.01"), 100))
        except ValueError:
            pass  # A missing figure must not cause an older auction to be labelled as previous.
    return {
        "date": day.isoformat(),
        "maturity": maturity.isoformat(),
        "amount": int(amount),
        "bidCover": float(_number(row, "bid_to_cover_ratio", Decimal("0.01"), 100)),
        "highYield": float(_number(row, "high_yield", -10, 100)),
        "indirect": _indirect(row),
        "previousBidCover": previous,
        "reopening": row["reopening"] == "Yes",
        "url": _result_url(row, day),
    }


def fetch(session, end: str) -> dict:
    """Query by US Eastern auction date. Historical publication visibility is enforced by the caller."""
    through = _day(end)
    start = through - dt.timedelta(days=min(120, through.toordinal() - 1))
    params = {
        "filter": (
            f"security_type:eq:Note,comp_auction_close_date:gte:{start},"
            f"comp_auction_close_date:lte:{through},original_security_term:eq:10-Year"
        ),
        "sort": "-comp_auction_close_date",
        "page[size]": 100,
    }
    with session.get(API, params=params, timeout=(4, 10), allow_redirects=False, stream=True) as res:
        if res.status_code != 200:
            raise ValueError(f"美债拍卖数据 HTTP {res.status_code}")
        if res.headers.get("Content-Type", "").partition(";")[0].strip().lower() != "application/json":
            raise ValueError("美债拍卖接口未返回 JSON")
        if not 0 <= int(res.headers.get("Content-Length", "0")) <= MAX_BYTES:
            raise ValueError("美债拍卖响应过大")
        buf = bytearray()
        for part in res.iter_content(chunk_size=16384):
            if len(buf) + len(part) > MAX_BYTES:
                raise ValueError("美债拍卖响应过大")
            buf.extend(part)
    try:
        body = json.loads(buf.decode("utf-8"))
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise ValueError("美债拍卖 JSON 无效") from exc
    return _parse(body, start, through)
