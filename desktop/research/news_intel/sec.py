"""Public SEC EDGAR filing adapter.

The adapter consumes SEC submissions JSON and Atom feeds. It never authenticates
or uses a private endpoint and requires a descriptive User-Agent with contact.
"""
from __future__ import annotations
import json, re
from datetime import UTC, datetime
from collections.abc import Iterable, Mapping
from urllib.parse import urlencode
from .adapters import SourceAdapter
from .contracts import NewsEvent
from .http import HTTPClient

SEC_FORMS = frozenset({"8-K","8-K/A","10-K","10-K/A","10-Q","10-Q/A","6-K","6-K/A","20-F","20-F/A","40-F","S-1","S-3","S-4","424B5","DEF 14A","DEFA14A","SC 13D","SC 13G","4","3","5","25","NT 10-K","NT 10-Q"})

def _utc(value: str | datetime | None) -> datetime | None:
    if not value: return None
    if isinstance(value, datetime): d=value
    else:
        text=str(value).strip().replace("Z","+00:00")
        try: d=datetime.fromisoformat(text)
        except ValueError:
            try: d=datetime.strptime(text[:10], "%Y-%m-%d")
            except ValueError: return None
    return (d if d.tzinfo else d.replace(tzinfo=UTC)).astimezone(UTC)

def _cik(value: str | int) -> str:
    digits = re.sub(r"\D", "", str(value))
    if not digits: raise ValueError("CIK is required")
    return digits.zfill(10)

def _filing_url(cik: str, accession: str, document: str | None) -> str:
    acc = accession.replace("-", "")
    doc = document or f"{accession}.txt"
    return f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc}/{doc}"

def parse_submissions(payload: bytes | str | Mapping, *, cik: str | int, source: str = "SEC EDGAR", symbol: str | None = None, available_at: datetime | None = None, forms: Iterable[str] = SEC_FORMS) -> list[NewsEvent]:
    data = json.loads(payload) if isinstance(payload, (bytes, str)) else dict(payload)
    recent = data.get("filings", {}).get("recent", data.get("recent", data))
    if not isinstance(recent, Mapping): return []
    allowed = {str(f).upper() for f in forms}; c = _cik(cik); available = (available_at or datetime.now(UTC)).astimezone(UTC)
    fields = ["accessionNumber","filingDate","acceptanceDateTime","form","primaryDocument","primaryDocDescription","items","reportDate"]
    n = max((len(recent.get(k, [])) for k in fields), default=0); out=[]
    for i in range(n):
        def val(k, default=""):
            arr=recent.get(k, []); return arr[i] if i < len(arr) else default
        form=str(val("form")).upper().strip()
        if form not in allowed: continue
        accession=str(val("accessionNumber")).strip()
        if not accession: continue
        published = _utc(val("acceptanceDateTime")) or _utc(val("filingDate"))
        if not published: continue
        desc = str(val("primaryDocDescription") or "").strip(); items = str(val("items") or "").strip()
        headline = f"{form} {items} {desc}".strip()
        meta={"cik":c,"form":form,"accession":accession,"filing_date":str(val("filingDate")),"report_date":str(val("reportDate")),"primary_document":str(val("primaryDocument"))}
        if not _utc(val("acceptanceDateTime")):
            meta["dateOnly"] = str(val("filingDate"))
        out.append(NewsEvent(headline=headline[:500] or form, source=source, published_at=published, available_at=max(available,published), source_url=_filing_url(c,accession,str(val("primaryDocument"))), symbols=(symbol.upper(),) if symbol else (), metadata=meta))
    return out

def parse_atom(payload: bytes | str, *, cik: str | int | None = None, symbol: str | None = None, available_at: datetime | None = None) -> list[NewsEvent]:
    from .rss import parse_feed
    return parse_feed(payload, source="SEC EDGAR", feed_url="https://www.sec.gov/", symbol=symbol, available_at=available_at)

class SECAdapter(SourceAdapter):
    name="sec_edgar"
    def __init__(self, cik: str | int, *, symbol: str | None = None, contact: str | None = None, client: HTTPClient | None = None, forms: Iterable[str] = SEC_FORMS):
        if not contact or "@" not in contact: raise ValueError("SEC adapter requires contact email in User-Agent")
        super().__init__(source_name=self.name); self.cik=_cik(cik); self.symbol=symbol.upper() if symbol else None; self.contact=contact; self.forms=frozenset(forms)
        self.client=client or HTTPClient(user_agent=f"SellTheNews news research {contact}", rate=2.0)
        self.submissions_url=f"https://data.sec.gov/submissions/CIK{self.cik}.json"
    def can_handle(self,url: str) -> bool:
        host=(url.split("/",3)[2] if "://" in url else "").lower(); return host.endswith("sec.gov") or host.endswith("sec.gov.cn")
    def fetch(self, symbol: str | None = None, *, since: datetime | None = None, now: datetime | None = None) -> list[NewsEvent]:
        response=self.client.get(self.submissions_url, headers={"User-Agent":f"SellTheNews news research {self.contact}","Accept":"application/json"})
        rows=parse_submissions(response.body,cik=self.cik,symbol=symbol or self.symbol,available_at=now,forms=self.forms)
        return [r for r in rows if since is None or r.published_at >= since.astimezone(UTC)]

__all__=["SEC_FORMS","SECAdapter","parse_submissions","parse_atom"]
