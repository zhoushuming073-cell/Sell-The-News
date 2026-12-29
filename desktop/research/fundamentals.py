"""Match US-GAAP facts to one accession, date, currency and duration."""

import datetime as dt
import re
from common import ticker, stamp, next_day, digest

TAGS = {
    "revenue": [
        "RevenueFromContractWithCustomerExcludingAssessedTax",
        "Revenues",
        "SalesRevenueNet",
    ],
    "gross": ["GrossProfit"],
    "income": ["NetIncomeLoss", "ProfitLoss"],
    "assets": ["Assets"],
    "liabilities": ["Liabilities"],
    "cash": ["CashAndCashEquivalentsAtCarryingValue"],
    "operating": ["NetCashProvidedByUsedInOperatingActivities"],
    "investing": ["NetCashProvidedByUsedInInvestingActivities"],
    "financing": ["NetCashProvidedByUsedInFinancingActivities"],
}


def metrics(facts, acc, end, annual):
    result = {}
    for key, tags in TAGS.items():
        for tag in tags:
            rows = facts.get(tag, {}).get("units", {}).get("USD", [])
            suitable = []
            for row in rows:
                if row.get("accn") != acc or row.get("end") != end:
                    continue
                if key in ("assets", "liabilities", "cash"):
                    if not row.get("start"):
                        suitable.append(row)
                elif row.get("start"):
                    n = (
                        dt.date.fromisoformat(end) - dt.date.fromisoformat(row["start"])
                    ).days + 1
                    if 330 <= n <= 380 if annual else 75 <= n <= 105:
                        suitable.append(row)
            if len({r["val"] for r in suitable}) == 1:
                result[key] = suitable[0]["val"]
                break
        # Interim cash flows are usually reported year to date. Never label them as standalone quarters.
        if not annual and key in ("operating", "investing", "financing"):
            ytd = [
                r
                for r in rows
                if r.get("accn") == acc and r.get("end") == end and r.get("start")
            ]
            if ytd:
                r = min(ytd, key=lambda x: x["start"])
                result[key + "Ytd"] = r["val"]
                result["cashFlowStart"] = r["start"]
    if result.get("revenue") and "gross" in result:
        result["margin"] = result["gross"] / result["revenue"]
    return result


def excerpt(text, pattern):
    matches = list(re.finditer(pattern, text, re.I | re.M))
    if not matches:
        return ""
    start = matches[-1].start()
    section = text[start : start + 35000]
    end = re.search(r"\n\s*Item\s+\d+[A-Z]?\.", section[90:], re.I)
    return section[: 90 + end.start()] if end else section


def sync(store, p):
    from edgar import Company, set_identity
    from edgar.httprequests import download_text

    name = ticker(p["symbol"])
    identity = p.get("identity", "").strip()
    if not identity or len(identity) > 200 or "\n" in identity or "\r" in identity:
        raise ValueError("请输入 SEC 请求身份（姓名及联系邮箱）")
    set_identity(identity)
    company = Company(name)
    cik = int(company.cik)
    url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
    import json

    facts = {}
    issues = []
    try:
        body = download_text(url)
        facts = json.loads(body)["facts"].get("us-gaap", {})
    except Exception:
        issues.append("Company Facts 暂不可用，保留申报原文")
    saved = 0
    for form in ("10-K", "10-Q", "8-K"):
        filings = company.get_filings(form=form, amendments=False, predecessors=False)
        for i in range(min(len(filings), max(1, min(int(p.get("depth", 2)), 8)))):
            f = filings[i]
            acc = f.accession_no
            previous = store.db.execute(
                "SELECT payload FROM records WHERE kind='sec' AND symbol=? AND ref=? ORDER BY id DESC LIMIT 1",
                (name, acc),
            ).fetchone()
            if previous and (form == "8-K" or json.loads(previous[0])["metrics"]):
                continue
            try:
                day = str(f.filing_date)
                end = str(f.report_date or day)
                try:
                    accepted = stamp(f.accepted_at.isoformat())
                except Exception:
                    accepted = None
                text = f.text()
                if not text.strip():
                    raise ValueError()
                data = dict(
                    cik=cik,
                    form=form,
                    filingDate=day,
                    accession=acc,
                    company=f.company,
                    metrics=metrics(facts, acc, end, form == "10-K")
                    if form != "8-K"
                    else {},
                    factsSource=url,
                    items=str(f.items or ""),
                    discussion=excerpt(
                        text, r"^\s*Item\s+(?:2|7)\.?\s+Management.s Discussion"
                    )
                    if form != "8-K"
                    else "",
                    risks=excerpt(text, r"^\s*Item\s+1A\.?\s+Risk Factors")
                    if form != "8-K"
                    else "",
                )
                with store.db:
                    if data["metrics"]:
                        data["factsHash"] = digest(body)
                        store.db.execute(
                            "INSERT OR IGNORE INTO raw VALUES (?,?)",
                            (data["factsHash"], body),
                        )
                    store.put(
                        "sec",
                        name,
                        acc,
                        end,
                        accepted,
                        max(next_day(day), accepted or ""),
                        f.filing_url,
                        text,
                        data,
                    )
                saved += 1
            except Exception as e:
                issues.append(f"{acc} 读取失败 ({type(e).__name__})")
    return dict(saved=saved, issues=issues)
