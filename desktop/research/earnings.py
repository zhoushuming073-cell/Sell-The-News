"""Point-in-time events and latest revised SEC financials for the research workspace."""

import re
from bisect import bisect_left, bisect_right
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from math import isfinite
from zoneinfo import ZoneInfo

# Only compare like-for-like USD concepts. Never difference EPS or balance sheet stocks.
INCOME = {
    "营业收入": (
        "RevenueFromContractWithCustomerExcludingAssessedTax",
        "Revenues",
        "SalesRevenueNet",
        "RevenueFromContractWithCustomerIncludingAssessedTax",
    ),
    "营业成本": ("CostOfRevenue", "CostOfGoodsAndServicesSold", "CostOfGoodsSold"),
    "毛利润": ("GrossProfit",),
    "研发费用": ("ResearchAndDevelopmentExpense",),
    "销售及管理费用": ("SellingGeneralAndAdministrativeExpense",),
    "营业费用": ("OperatingExpenses",),
    "营业利润": ("OperatingIncomeLoss",),
    "所得税费用": ("IncomeTaxExpenseBenefit",),
    "净利润": ("NetIncomeLoss", "ProfitLoss"),
    "基本每股收益": ("EarningsPerShareBasic",),
    "稀释每股收益": ("EarningsPerShareDiluted",),
}
BALANCE = {
    "现金及等价物": ("CashAndCashEquivalentsAtCarryingValue",),
    "应收账款": ("AccountsReceivableNetCurrent",),
    "存货": ("InventoryNet",),
    "流动资产": ("AssetsCurrent",),
    "固定资产净额": ("PropertyPlantAndEquipmentNet",),
    "商誉": ("Goodwill",),
    "资产": ("Assets",),
    "应付账款": ("AccountsPayableCurrent",),
    "流动负债": ("LiabilitiesCurrent",),
    "非流动长期债务": ("LongTermDebtNoncurrent",),
    "负债": ("Liabilities",),
    "股东权益": (
        "StockholdersEquity",
        "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
    ),
}
CASH = {
    "经营现金流": ("NetCashProvidedByUsedInOperatingActivities",),
    "投资现金流": ("NetCashProvidedByUsedInInvestingActivities",),
    "融资现金流": ("NetCashProvidedByUsedInFinancingActivities",),
    "购建固定资产支出": ("PaymentsToAcquirePropertyPlantAndEquipment",),
    "购置生产性资产": ("PaymentsToAcquireProductiveAssets",),
    "回购普通股": ("PaymentsForRepurchaseOfCommonStock",),
    "支付股利": ("PaymentsOfDividends", "PaymentsOfDividendsCommonStock"),
}
MARGINS = {"毛利率 %": "毛利润", "营业利润率 %": "营业利润", "净利率 %": "净利润"}
GROUPS = dict(
    income=[*INCOME, *MARGINS], balance=list(BALANCE), cash=[*CASH, "自由现金流"]
)
TAGS = {tag: name for name, tags in (INCOME | BALANCE | CASH).items() for tag in tags}
FORMS = {"10-Q", "10-Q/A", "10-K", "10-K/A"}


def _doc(f):
    report = str(getattr(f, "report_date", "") or "")
    items = str(getattr(f, "items", "") or "")
    hour = None
    # This is only a proxy for a release, never an exact press timestamp.
    if f.form == "8-K" and "2.02" in items:
        accepted = getattr(f, "reported_acceptance_datetime", None)
        if accepted and accepted.tzinfo:
            t = accepted.astimezone(ZoneInfo("America/New_York"))
            if t.date().isoformat() == report:
                hour = (
                    "bmo"
                    if (t.hour, t.minute) < (9, 30)
                    else "amc"
                    if t.hour >= 16
                    else "dmh"
                )
    return dict(
        form=f.form,
        date=str(f.filing_date),
        id=f.accession_no,
        url=f.homepage_url,
        period=report,
        items=items,
        hour=hour,
    )


def _span(start, end):
    days = (end - start).days + 1
    for n in range(1, 5):
        if 91 * n - 13 <= days <= 91 * n + 14:
            return n
    return 0


def _tables(facts, docs):
    # Anchor every row on a filing's own period. Comparative values can later be
    # restated, but later comparative periods must not relabel historical quarters.
    by_accession = {d["id"]: d for d in docs if d["form"] in FORMS}
    anchors = {}
    periods = defaultdict(dict)
    instant = defaultdict(dict)
    annual_inputs = defaultdict(set)
    for f in facts:
        tag = f.concept.split(":")[-1]
        # Annual-only DCF hints must match this accession. Never subtract YTD shares.
        if tag in (
            "WeightedAverageNumberOfDilutedSharesOutstanding",
            "InterestExpenseNonOperating",
        ):
            doc = by_accession.get(f.accession)
            shares = tag.startswith("Weighted")
            if (
                doc
                and doc["form"] == "10-K"
                and f.period_start
                and f.period_end
                and doc["period"] == f.period_end.isoformat()
                and 330 <= (f.period_end - f.period_start).days + 1 <= 380
                and not getattr(f, "dimensions", None)
                and f.numeric_value is not None
                and str(f.unit).upper() == ("SHARES" if shares else "USD")
                and isfinite(float(f.numeric_value))
            ):
                annual_inputs[f.accession, "shares" if shares else "interest"].add(
                    float(f.numeric_value)
                )
            continue
        if (
            tag not in TAGS
            or f.form_type not in FORMS
            or f.numeric_value is None
            or not f.period_end
            or not f.filing_date
            or getattr(f, "dimensions", None)
        ):
            continue
        name = TAGS[tag]
        value = float(f.numeric_value)
        unit = str(f.unit).upper().replace("USD PER SHARE", "USD/SHARES")
        if unit != ("USD/SHARES" if "每股" in name else "USD") or not isfinite(value):
            continue
        start, end = f.period_start, f.period_end
        if name in BALANCE:
            if start:
                continue
            out = instant[end]
        else:
            if not start:
                continue
            span = _span(start, end)
            if not span:
                continue
            out = periods[end, span]
            d = by_accession.get(f.accession)
            if (
                d
                and d["period"] == end.isoformat()
                and name in ("营业收入", "净利润", "营业利润", "经营现金流")
            ):
                if (span == 4 and f.form_type.startswith("10-K")) or (
                    span <= 3 and f.form_type.startswith("10-Q")
                ):
                    fiscal = str(f.fiscal_period)
                    if fiscal == "FY":
                        fiscal = "Q4"
                    label = (
                        f"FY{f.fiscal_year} {fiscal}"
                        if f.fiscal_year and fiscal in ("Q1", "Q2", "Q3", "Q4")
                        else ""
                    )
                    if end not in anchors or anchors[end][0]["date"] > d["date"]:
                        anchors[end] = (d, label)
        if tag not in out or out[tag][0] <= f.filing_date:
            out[tag] = (f.filing_date, value, start)

    def row(end, annual):
        doc, label = anchors[end]
        values = {}
        derived = []
        for name, tags in (INCOME | BALANCE | CASH).items():
            bucket = (
                instant[end] if name in BALANCE else periods[end, 4 if annual else 1]
            )
            data = next((bucket[t] for t in tags if t in bucket), None)
            val = data[1] if data else None
            if (
                val is None
                and not annual
                and name not in BALANCE
                and "每股" not in name
            ):
                # YTD(current) - YTD(previous), same fiscal start AND same concept.
                for span in range(2, 5):
                    current = periods[end, span]
                    for tag in tags:
                        if tag not in current:
                            continue
                        _, total, start = current[tag]
                        for prior in anchors:
                            if _span(prior + timedelta(days=1), end) != 1:
                                continue
                            base = periods[prior, span - 1].get(tag)
                            if base and base[2] == start:
                                val = total - base[1]
                                derived.append(name)
                                break
                        if val is not None:
                            break
                    if val is not None:
                        break
            values[name] = val

        def calc(key, a, b, op):
            values[key] = None
            if values[a] is not None and values[b] is not None:
                values[key] = op(values[a], values[b])
                derived.append(key)

        if values["毛利润"] is None:
            calc("毛利润", "营业收入", "营业成本", lambda a, b: a - b)
        for ratio, numerator in MARGINS.items():
            values[ratio] = None
            if values["营业收入"]:
                calc(ratio, numerator, "营业收入", lambda a, b: round(a / b * 100, 3))
        capex = (
            "购建固定资产支出"
            if values["购建固定资产支出"] is not None
            else "购置生产性资产"
        )
        calc("自由现金流", "经营现金流", capex, lambda a, b: a - b)
        return dict(
            date=end.isoformat(),
            **(
                {
                    "valuation": {
                        field: next(iter(nums))
                        for (accession, field), nums in annual_inputs.items()
                        if doc["id"] == accession and len(nums) == 1
                    }
                }
                if annual
                else {}
            ),
            values=values,
            derived=derived,
            form=doc["form"],
            filed=doc["date"],
            id=doc["id"],
            url=doc["url"],
            fiscal=label.split()[0] if label and annual else label,
        )

    order = sorted(anchors, reverse=True)
    years = [x for x in order if anchors[x][0]["form"].startswith("10-K")][:5]
    return [row(x, True) for x in years], [row(x, False) for x in order[:12]]


def _finnhub(e, symbol, calendar):
    import requests
    from requests.adapters import HTTPAdapter
    from urllib3.util.retry import Retry

    endpoint = "calendar/earnings" if calendar else "stock/earnings"
    params = {"symbol": symbol}
    if calendar:
        params.update(
            {"from": str(date.today() - timedelta(days=365)), "to": str(date.today())}
        )
    try:
        with requests.Session() as client:
            # Retry only interrupted reads/connections, never authorization or rate limits.
            client.mount(
                "https://",
                HTTPAdapter(
                    max_retries=Retry(
                        total=1,
                        connect=1,
                        read=1,
                        status=0,
                        other=0,
                        respect_retry_after_header=False,
                    )
                ),
            )
            r = e.finn(client, endpoint, params, timeout=(4, 10))
        r.raise_for_status()
        body = r.json()
        data = body["earningsCalendar"] if calendar else body
        return {
            f"FY{item['year']} Q{item['quarter']}": item
            for item in data
            if item.get("symbol") == symbol
        }
    except Exception:
        return {}


def _number(x):
    return float(x) if type(x) in (float, int) and isfinite(x) else None


def _events(quarters, releases, eps, calendar):
    events = []
    for q in quarters:
        label = q["fiscal"]
        end = date.fromisoformat(q["date"])
        stats = eps.get(label, {})
        rec = calendar.get(label, {})
        src = url = ""
        day = hour = None

        def window(raw):
            try:
                return 1 <= (date.fromisoformat(raw) - end).days <= 90 and raw <= str(
                    date.today()
                )
            except (ValueError, TypeError):
                return False

        if window(rec.get("date")) and (
            rec.get("epsActual") is not None or rec.get("revenueActual") is not None
        ):
            day, hour = rec["date"], rec.get("hour")
            src = "Finnhub"
            url = "https://finnhub.io/calendar/earnings"
        else:
            rec = {}
            candidates = [
                d for d in releases if window(d["period"]) and d["period"] <= q["filed"]
            ]
            # Some issuers file both delivery volumes and results under 2.02.
            # Only disambiguate when one report closely accompanies the filing
            # and every other one was at least two weeks earlier.
            if len(candidates) > 1:
                gaps = [
                    (
                        date.fromisoformat(q["filed"]) - date.fromisoformat(d["period"])
                    ).days
                    for d in candidates
                ]
                if sorted(gaps)[0] <= 4 and sorted(gaps)[1] >= 14:
                    candidates = [candidates[gaps.index(min(gaps))]]
            if len(candidates) == 1:
                choice = candidates[0]
                day, hour, url = choice["period"], choice["hour"], choice["url"]
                src = "SEC 8-K 2.02 代理"
        event = dict(
            period=q["date"],
            fiscal=label,
            date=day,
            hour=hour,
            source=src,
            url=url,
            epsActual=_number(stats.get("actual") if stats else rec.get("epsActual")),
            epsEstimate=_number(
                stats.get("estimate") if stats else rec.get("epsEstimate")
            ),
            revenueActual=_number(rec.get("revenueActual")),
            revenueEstimate=_number(rec.get("revenueEstimate")),
            baseDate=None,
            day1=None,
            day5=None,
            end1=None,
            end5=None,
        )
        events.append(event)
    return events


def _reaction(events, sessions, prices):
    for item in events:
        day = item["date"]
        if not day or item["hour"] not in ("amc", "bmo", "dmh"):
            continue
        # After close uses that close as the base. Before/during use prior close.
        point = (bisect_right if item["hour"] == "amc" else bisect_left)(sessions, day)
        if not point or point >= len(sessions):
            continue
        base = sessions[point - 1]
        if (
            base not in prices
            or abs((date.fromisoformat(base) - date.fromisoformat(day)).days) > 7
        ):
            continue
        item["baseDate"] = base
        for step in (1, 5):
            j = point + step - 1
            if j < len(sessions) and sessions[j] in prices:
                item[f"end{step}"] = sessions[j]
                item[f"day{step}"] = round(
                    100 * (prices[sessions[j]] / prices[base] - 1), 4
                )


def _prices(p, symbol, events):
    import duckdb

    dates = [date.fromisoformat(x["date"]) for x in events if x["date"]]
    if not dates or not p.get("files"):
        return
    left, right = min(dates) - timedelta(days=12), max(dates) + timedelta(days=12)
    with duckdb.connect(config={"threads": 2}) as db:
        data = db.execute(
            """SELECT symbol,trade_date,close FROM read_parquet(?)
            WHERE symbol in (?, 'SPY') AND trade_date BETWEEN ? AND ? AND isfinite(close) AND close>0
            QUALIFY row_number() OVER (PARTITION BY symbol,trade_date ORDER BY ingested_at DESC,feed DESC,close DESC)=1
            ORDER BY trade_date""",
            [p["files"], symbol, left, right],
        ).fetchall()
        if p.get("calendar"):
            sessions = [
                str(r[0])
                for r in db.execute(
                    """SELECT DISTINCT trade_date FROM read_parquet(?)
               WHERE CAST(trade_date AS DATE) BETWEEN ? AND ? ORDER BY trade_date""",
                    [p["calendar"], left, right],
                ).fetchall()
            ]
        else:
            sessions = [str(day) for ticker, day, _ in data if ticker == "SPY"]
        _reaction(
            events,
            sessions,
            {str(day): v for ticker, day, v in data if ticker == symbol},
        )


def _exhibit_eps(html, annual):
    """Strict GAAP four-column table only. Check annual EPS against 10-K."""
    from bs4 import BeautifulSoup

    period = date.fromisoformat(annual["date"])
    stamp = period.strftime("%B ") + str(period.day) + ","
    for table in BeautifulSoup(html, "lxml").select("table"):
        rows = [" ".join(x.stripped_strings) for x in table.select("tr")]
        rows = [r for r in rows if r]
        if (
            len(rows) < 6
            or rows[0] != "Three Months Ended Twelve Months Ended"
            or not rows[1].startswith(stamp)
        ):
            continue
        dates = rows[1] + " " + rows[2]
        years = re.findall(r"\b20\d\d\b", dates)
        if (
            years[:4] != [str(period.year), str(period.year - 1)] * 2
            or rows[1].count(stamp) != 2
        ):
            continue
        for row in rows:
            if not row.startswith("Diluted $"):
                continue
            values = re.fullmatch(r"Diluted" + r" \$\s*(\d+\.\d+)" * 4, row)
            if values and float(values[3]) == annual["values"].get("稀释每股收益"):
                return float(values[1])


def _latest_q4_eps(c, rows, quarters, events, releases):
    # 10-K does not generally contain standalone quarter EPS. Use the actual
    # Exhibit 99.1 single-quarter figure when it can be positively identified.
    if (
        not quarters
        or not rows
        or quarters[0]["date"] != rows[0]["date"]
        or quarters[0]["values"]["稀释每股收益"] is not None
    ):
        return
    hit = next((d for d in releases if d["period"] == events[0]["date"]), None)
    if not hit:
        return
    try:
        filing = c.get_filings(accession_number=hit["id"], trigger_full_load=False)[0]
        ex = next(
            x
            for x in filing.attachments
            if x.document_type == "EX-99.1" and x.is_text()
        )
        eps = _exhibit_eps(ex.download(), rows[0])
        if eps is not None:
            quarters[0]["epsSource"] = ex.url
            quarters[0]["values"]["稀释每股收益"] = eps
    except Exception:
        return


def _load(e, symbol):
    with ThreadPoolExecutor(max_workers=2) as pool:
        eps = pool.submit(_finnhub, e, symbol, False)
        calendar = pool.submit(_finnhub, e, symbol, True)
        c = e.company(symbol)
        docs = [
            _doc(f)
            for f in c.get_filings(
                form=[*FORMS, "8-K", "20-F", "6-K"], trigger_full_load=False
            ).head(180)
        ]
        if not docs:
            raise e.Problem("未找到 SEC 披露，请检查公司代码")
        try:
            facts = c.get_facts()
        except Exception:
            # Preserve either a full prior snapshot or, on first load, the SEC index.
            if e.cached("earnings:v1:" + symbol)[1]:
                raise
            facts = None
        rows, quarters = _tables(facts if facts is not None else (), docs)
        if not rows and not quarters:
            old = e.cached("earnings:v1:" + symbol)[1]
            if old and (old.get("quarters") or old.get("rows")):
                raise e.Problem("SEC 财务数据暂不可用")
        releases = [d for d in docs if d["form"] == "8-K" and "2.02" in d["items"]][:12]
        events = _events(quarters, releases, eps.result(), calendar.result())
    _latest_q4_eps(c, rows, quarters, events, releases)
    # A transient provider outage should not wipe out a matched past event.
    previous = e.cached("earnings:v1:" + symbol)[1] or {}
    # Keep verified exhibit EPS after the next quarter arrives, unless the
    # corresponding annual amount was restated or SEC added a direct fact.
    old_annual = {
        r["date"]: r["values"].get("稀释每股收益") for r in previous.get("rows", [])
    }
    current = {r["date"]: r["values"].get("稀释每股收益") for r in rows}
    verified = {r["id"]: r for r in previous.get("quarters", []) if r.get("epsSource")}
    for row in quarters:
        old = verified.get(row["id"])
        end = row["date"]
        if (
            old
            and row["values"]["稀释每股收益"] is None
            and current.get(end) is not None
            and old_annual.get(end) == current[end]
        ):
            row["epsSource"] = old["epsSource"]
            row["values"]["稀释每股收益"] = old["values"]["稀释每股收益"]
    prior = {
        (item["period"], item["fiscal"]): item for item in previous.get("events", [])
    }
    for item in events:
        old = prior.get((item["period"], item["fiscal"]))
        if not old:
            continue
        if old["source"] == "Finnhub" and item["source"] != "Finnhub":
            for k in (
                "date",
                "hour",
                "url",
                "source",
                "revenueActual",
                "revenueEstimate",
            ):
                item[k] = old[k]
        if item["epsEstimate"] is None and old["epsEstimate"] is not None:
            item["epsActual"], item["epsEstimate"] = (
                old["epsActual"],
                old["epsEstimate"],
            )
    return dict(
        symbol=symbol,
        name=c.name,
        cik=str(c.cik),
        industry=c.industry or "",
        exchange=", ".join(c.get_exchanges() or []),
        docs=docs[:30],
        rows=rows,
        quarters=quarters,
        releases=releases,
        events=events,
    )


def workspace(p, e):
    symbol = e.ticker(p["symbol"])
    try:
        data = e.fetch(
            "earnings:v1:" + symbol, p.get("refresh"), lambda: _load(e, symbol)
        )
    except Exception:
        # The previous version persisted annual rows and disclosures only.
        stamp, old = e.cached("sec:" + symbol)
        if not old:
            raise
        data = dict(
            old,
            quarters=[],
            events=[],
            releases=[],
            cik="",
            exchange="",
            industry="",
            stale=True,
            fetched=stamp,
        )
        data["docs"] = [dict(d, period="", items="") for d in old["docs"]]
        data["rows"] = [
            dict(r, derived=[], form="10-K", filed="", url="", id="", fiscal="")
            for r in old["rows"]
        ]

    data["statements"] = GROUPS
    data["report"] = e.report_text(data)
    data["notes"] = notes = []
    if any(
        "自由现金流" in row["derived"] and row["values"].get("购建固定资产支出") is None
        for row in data["quarters"] + data["rows"]
    ):
        notes.append(
            "自由现金流按经营现金流减购建固定资产支出，缺该科目时减购置生产性资产。"
        )
    if data["quarters"] and data["quarters"][0].get("epsSource"):
        notes.append("最新第四季稀释 EPS 提取自 SEC 8-K 附件 EX-99.1 的单季列。")
    if not data["quarters"]:
        notes.append("SEC 暂无可比的美元季度数据，请查阅披露原文。")
    if not any(ev["epsEstimate"] is not None for ev in data["events"]):
        notes.append("Finnhub 暂无匹配财季的 EPS 预期。")
    if any(ev["source"].startswith("SEC") for ev in data["events"]):
        notes.append("8-K 代理使用 2.02 报告日及同日提交时段，可能偏离新闻稿发布时间。")
    try:
        _prices(p, symbol, data["events"])
    except Exception:
        notes.append("本机拆股复权行情读取失败。")
    return data
