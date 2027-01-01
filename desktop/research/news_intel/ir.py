"""Public company Investor Relations announcement adapter."""
from __future__ import annotations
from collections.abc import Iterable
from datetime import UTC, datetime
from html.parser import HTMLParser
import re
from urllib.parse import urljoin, urlsplit
from .adapters import SourceAdapter
from .contracts import NewsEvent
from .http import HTTPClient
from .web import extract_page, discover_sitemaps, parse_sitemap
_IR_HINTS = re.compile(r"(?:investor|ir(?:\.|/)|investors|news|press|release|events|announcement|financial)", re.I)
_FEED_HINTS = re.compile(r"(?:rss|atom|feed)(?:\.|/|$)", re.I)
class _LinkParser(HTMLParser):
    def __init__(self): super().__init__(); self.links=[]
    def handle_starttag(self, tag, attrs):
        if tag.lower() in {"a","link"}:
            href=(dict(attrs).get("href") or "").strip()
            if href: self.links.append(href)
def _homepage_links(payload, base_url):
    p=_LinkParser()
    try: p.feed(payload.decode("utf-8","replace") if isinstance(payload,bytes) else payload)
    except Exception: return []
    return [urljoin(base_url,x) for x in p.links]
def _same_origin(url, base_url):
    a,b=urlsplit(url),urlsplit(base_url)
    return a.scheme=="https" and bool(a.hostname) and a.hostname.lower()==(b.hostname or "").lower() and not a.username and not a.password and not a.fragment
def discover_ir_links(base_url: str, *, client: HTTPClient|None=None, limit: int=100) -> list[str]:
    client=client or HTTPClient()
    try: home=client.get(base_url)
    except Exception: return []
    links=_homepage_links(home.body,base_url)
    page=extract_page(home.body,url=base_url)
    if page and page.source_url and _IR_HINTS.search(page.source_url): links.append(page.source_url)
    for sm in discover_sitemaps(base_url,client=client)[:5]:
        try:
            pages,nested=parse_sitemap(client.get(sm).body,base_url=sm); links.extend(pages); links.extend(nested)
        except Exception: continue
    out=[]; seen=set()
    for link in links:
        if not _same_origin(link,base_url): continue
        path=urlsplit(link).path
        if not (_IR_HINTS.search(link) or _FEED_HINTS.search(path)): continue
        clean=link.rstrip("/")
        if clean in seen: continue
        seen.add(clean); out.append(clean)
        if len(out)>=max(1,limit): break
    return out
class CompanyIRAdapter(SourceAdapter):
    name="company-ir"
    def __init__(self,base_url: str, *, client: HTTPClient|None=None, source_name: str|None=None):
        super().__init__(source_name=source_name); self.base_url=base_url; self.client=client or HTTPClient()
    def can_handle(self,url: str)->bool: return _same_origin(url,self.base_url)
    def fetch(self,symbol: str|None=None, *, since: datetime|None=None, now: datetime|None=None)->Iterable[NewsEvent]:
        available=now or datetime.now(UTC)
        for link in discover_ir_links(self.base_url,client=self.client):
            try:
                item=extract_page(self.client.get(link).body,url=link,source=self.name,available_at=available,symbol=symbol)
                if item is None or (since and item.published_at < since.astimezone(UTC)): continue
                yield item
            except Exception: continue
IRAdapter=CompanyIRAdapter
__all__=["CompanyIRAdapter","IRAdapter","discover_ir_links"]
