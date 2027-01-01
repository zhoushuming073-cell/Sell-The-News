"""Independent live probes. Does not change the installed news databases."""

import sys, datetime as dt, time, json, re, urllib.robotparser, urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research"))
import engine as e, requests

import argparse

cli = argparse.ArgumentParser(description="Local research probe, keep captures private")
cli.add_argument("destination", type=Path)
cli.add_argument("modes", nargs="+", choices=["live", "sec", "companies", "docs"])
D = Path(".")
ua = ""


def get(url, **kw):
    return requests.get(
        url,
        allow_redirects=False,
        timeout=(6, 18),
        headers={
            "User-Agent": ua
            if urllib.parse.urlsplit(url).hostname in ("www.sec.gov", "data.sec.gov")
            else "SellTheNews/1.2 public research reader"
        },
        **kw,
    )


sources = dict(
    AlpacaREST="https://docs.alpaca.markets/reference/news-3",
    AlpacaWS="https://docs.alpaca.markets/docs/streaming-real-time-news",
    Finnhub="https://finnhub.io/docs/api/company-news",
    FinnDocs="https://finnhub.io/docs/api/market-news",
    SECdocs="https://www.sec.gov/search-filings/edgar-application-programming-interfaces",
    SECpolicy="https://www.sec.gov/about/developer-resources",
    Fed="https://www.federalreserve.gov/feeds/press_all.xml",
    FDA="https://www.fda.gov/about-fda/contact-fda/stay-informed/rss-feeds/press-releases/rss.xml",
    BLS="https://www.bls.gov/feed/news_release/rss.xml",
    BEA="https://www.bea.gov/news/rss.xml",
    Treasury="https://home.treasury.gov/news/press-releases",
    DOJ="https://www.justice.gov/feeds/press-releases.xml",
    Commerce="https://www.commerce.gov/rss.xml",
    BIS="https://www.bis.gov/press-releases",
    FederalRegister="https://www.federalregister.gov/api/v1/documents.json?per_page=5",
    SAM="https://open.gsa.gov/api/get-opportunities-public-api/",
    GlobeNewswire="https://www.globenewswire.com/RssFeed/subjectcode/1-Company%20Announcement/feedTitle/GlobeNewswire%20-%20Company%20Announcements",
    BusinessWire="https://www.businesswire.com/portal/site/home/news/industry/",
    PRNewswire="https://www.prnewswire.com/rss/news-releases-list.rss",
    ACCESS="https://www.accessnewswire.com/newsroom",
    Newsfile="https://www.newsfilecorp.com/rss/recent",
    SECAtom="https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent&count=40&output=atom",
    IR="https://investor.apple.com/rss/news-releases.xml",
    Newsroom="https://www.apple.com/newsroom/rss-feed.rss",
    FinnPricing="https://finnhub.io/pricing",
    FRED="https://fred.stlouisfed.org/docs/api/fred/series_observations.html",
    Regulations="https://www.sec.gov/newsroom/press-releases/rss",
)


def probe(kv):
    k, url = kv
    try:
        a = urllib.parse.urlsplit(url)
        rob = get(a.scheme + "://" + a.netloc + "/robots.txt")
        rp = urllib.robotparser.RobotFileParser()
        rp.parse(rob.text.splitlines())
        if (
            rob.status_code == 200 and not rp.can_fetch("SellTheNews", url)
        ) or rob.status_code not in (200, 404):
            return [k, url, "robots", rob.status_code]
        r = get(url)
        (D / k).write_bytes(r.content)
        return [
            k,
            url,
            r.status_code,
            len(r.content),
            len(re.findall(b"<(?:item|entry)[ >]", r.content)),
            r.headers.get("Content-Type", "")[:30],
            rob.status_code,
        ]
    except Exception as ex:
        return [k, url, type(ex).__name__]


def docs():
    rows = []
    for item in sources.items():
        if item[0] in ("BEA", "FDA", "Commerce", "DOJ", "SECdocs", "BLS"):
            continue
        rows.append(probe(item))
        time.sleep(1)
    (D / "sources.json").write_text(json.dumps(rows))
    for row in rows:
        print(row[0], row[2:])


def live():
    now = dt.datetime.now(dt.UTC)
    then = now - dt.timedelta(hours=24)
    key, secret = e.alpaca()
    head = {"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret}
    for provider in ["Alpaca", "Finnhub", "Company"]:
        out = []
        times = []
        token = None
        for page in range(35 if provider == "Alpaca" else 1):
            t = time.monotonic()
            if provider == "Alpaca":
                r = requests.get(
                    "https://data.alpaca.markets/v1beta1/news",
                    params=dict(
                        limit=50,
                        sort="desc",
                        start=then.isoformat(timespec="seconds"),
                        end=now.isoformat(timespec="seconds"),
                        include_content="true",
                        page_token=token,
                    ),
                    headers=head,
                    timeout=20,
                    allow_redirects=False,
                )
            else:
                ep = "news" if provider == "Finnhub" else "company-news"
                p = (
                    {"category": "general"}
                    if provider == "Finnhub"
                    else {
                        "symbol": e.watchlist()[0],
                        "from": str(then.date()),
                        "to": str(now.date()),
                    }
                )
                r = requests.get(
                    "https://finnhub.io/api/v1/" + ep,
                    params=p,
                    headers={"X-Finnhub-Token": e.token("Finnhub")},
                    timeout=20,
                    allow_redirects=False,
                )
            times.append(
                [
                    r.status_code,
                    round(time.monotonic() - t, 3),
                    {k: v for k, v in r.headers.items() if "ratelimit" in k.lower()},
                ]
            )
            if r.status_code != 200:
                break
            raw = r.json()
            rows = raw["news"] if provider == "Alpaca" else raw
            out.extend(rows)
            token = raw.get("next_page_token") if isinstance(raw, dict) else None
            if not token:
                break
            time.sleep(0.6)
        (D / (provider + ".json")).write_text(json.dumps(out))
        print(
            provider,
            len(out),
            len(times),
            times[0],
            bool(token),
            sum(bool(x.get("content")) for x in out),
            flush=True,
        )


def sec():
    r = get("https://www.sec.gov/files/company_tickers.json")
    print("tickers", r.status_code, flush=True)
    if r.status_code != 200:
        return
    lookup = {n["ticker"]: n for n in r.json().values()}
    (D / "tickers.json").write_text(json.dumps(lookup))
    for sym in e.watchlist():
        if sym not in lookup:
            continue
        time.sleep(0.65)
        try:
            r = get(
                "https://data.sec.gov/submissions/CIK%010d.json"
                % lookup[sym]["cik_str"]
            )
            print(sym, r.status_code, flush=True)
            if r.status_code == 200:
                (D / (sym + ".sec")).write_text(
                    json.dumps(r.json()["filings"]["recent"])
                )
            if r.status_code in (403, 429):
                break
        except Exception as ex:
            print(sym, type(ex).__name__)


def companies():
    now = dt.datetime.now(dt.UTC)
    for sym in e.watchlist():
        try:
            r = requests.get(
                "https://finnhub.io/api/v1/company-news",
                params={
                    "symbol": sym,
                    "from": str((now - dt.timedelta(days=7)).date()),
                    "to": str(now.date()),
                },
                headers={"X-Finnhub-Token": e.token("Finnhub")},
                timeout=(4, 12),
                allow_redirects=False,
            )
            print(sym, r.status_code)
            if r.status_code in (401, 403, 429):
                break
            if r.status_code == 200:
                (D / (sym + ".fh")).write_text(json.dumps(r.json()))
        except Exception as ex:
            print(sym, type(ex).__name__)
        time.sleep(4)


if __name__ == "__main__":
    args = cli.parse_args()
    D = args.destination
    D.mkdir(mode=0o700, exist_ok=False)
    if set(args.modes).intersection(["sec", "docs"]):
        ua = "SellTheNews research " + (e.ROOT / "sec-identity.txt").read_text().strip()
        if "@" not in ua:
            sys.exit("Missing SEC contact")
    for mode in dict.fromkeys(args.modes):
        try:
            globals()[mode]()
        except Exception as ex:
            sys.exit(mode + " failed " + type(ex).__name__)
        time.sleep(4)
