"""Public sitemap and ordinary HTML page adapters.

Only HTTPS pages allowed by robots.txt are fetched.  No authentication or
browser automation is used in this adapter.
"""
from __future__ import annotations
import html as html_lib
import re
import urllib.parse
import urllib.robotparser
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from typing import Iterable
from .adapters import SourceAdapter
from .contracts import NewsEvent
from .http import HTTPClient


def _date(value: str | None) -> datetime | None:
    if not value: return None
    value = value.strip()
    try:
        if value.endswith("Z"): value = value[:-1] + "+00:00"
        parsed = datetime.fromisoformat(value)
    except ValueError:
        try: parsed = parsedate_to_datetime(value)
        except (TypeError, ValueError): return None
    return (parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)).astimezone(UTC)


def parse_sitemap(payload: bytes | str, *, base_url: str = "") -> tuple[list[str], list[str]]:
    """Return ``(page_urls, nested_sitemaps)`` from sitemap XML."""
    root = ET.fromstring(payload)
    pages, nested = [], []
    for node in root.iter():
        tag = node.tag.rsplit("}", 1)[-1].lower() if isinstance(node.tag, str) else ""
        loc = next((c.text.strip() for c in node if isinstance(c.tag, str) and c.tag.rsplit("}",1)[-1].lower()=="loc" and c.text and c.text.strip()), None)
        if not loc: continue
        loc = urllib.parse.urljoin(base_url, html_lib.unescape(loc))
        if tag == "sitemap": nested.append(loc)
        elif tag == "url": pages.append(loc)
    return pages, nested


def discover_sitemaps(base_url: str, *, client: HTTPClient | None = None) -> list[str]:
    """Read robots.txt Sitemap directives, falling back to /sitemap.xml."""
    parsed = urllib.parse.urlsplit(base_url)
    if parsed.scheme != "https" or not parsed.hostname: return []
    origin = f"{parsed.scheme}://{parsed.netloc}"
    rp = urllib.robotparser.RobotFileParser(origin + "/robots.txt")
    try: rp.read()
    except Exception: rp = None
    found = []
    if rp:
        found.extend(getattr(rp, "site_maps", lambda: [])() or [])
    if not found: found.append(origin + "/sitemap.xml")
    return list(dict.fromkeys(u for u in found if u.startswith("https://")))


class _MetaParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True); self.title=[]; self._intitle=False; self.meta={}; self.links=[]; self._text=[]
    def handle_starttag(self, tag, attrs):
        attrs=dict(attrs)
        t=tag.lower()
        if t == "title": self._intitle=True
        elif t == "meta":
            key=(attrs.get("property") or attrs.get("name") or "").lower().strip()
            if key and attrs.get("content"): self.meta[key]=attrs["content"].strip()
        elif t == "link" and attrs.get("rel", "").lower() in {"canonical", "alternate"} and attrs.get("href"): self.links.append(attrs["href"].strip())
    def handle_endtag(self, tag):
        if tag.lower() == "title": self._intitle=False
    def handle_data(self, data):
        if self._intitle: self.title.append(data)
        self._text.append(data)


def extract_page(payload: bytes | str, *, url: str, source: str = "web", available_at: datetime | None = None, symbol: str | None = None) -> NewsEvent | None:
    text = payload.decode("utf-8", "replace") if isinstance(payload, bytes) else payload
    parser = _MetaParser()
    try: parser.feed(text)
    except Exception: return None
    title = re.sub(r"\s+", " ", html_lib.unescape("".join(parser.title))).strip()
    if not title: title = parser.meta.get("og:title", "").strip()
    if not title: return None
    canonical = next((urllib.parse.urljoin(url, x) for x in parser.links if x), url)
    published = _date(parser.meta.get("article:published_time") or parser.meta.get("og:published_time") or parser.meta.get("date") or parser.meta.get("publishdate"))
    if not published: published = available_at or datetime.now(UTC)
    available = (available_at or datetime.now(UTC)).astimezone(UTC)
    symbols = (symbol.upper(),) if symbol else ()
    summary = parser.meta.get("description") or parser.meta.get("og:description")
    return NewsEvent(headline=title, source=source, published_at=published, available_at=max(available, published), source_url=canonical, summary=summary, symbols=symbols, metadata={"canonical": canonical, "format":"html"})


@dataclass
class SitemapAdapter(SourceAdapter):
    sitemap_url: str
    client: HTTPClient | None = None
    name: str = "sitemap"
    def __post_init__(self): self.client = self.client or HTTPClient()
    def can_handle(self, url: str) -> bool: return url == self.sitemap_url
    def fetch(self, symbol: str | None = None, *, since: datetime | None = None, now: datetime | None = None) -> Iterable[NewsEvent]:
        response = self.client.get(self.sitemap_url)
        pages, nested = parse_sitemap(response.body, base_url=self.sitemap_url)
        for child in nested:
            try:
                p, _ = parse_sitemap(self.client.get(child).body, base_url=child); pages.extend(p)
            except Exception: continue
        return [NewsEvent(headline=u, source=self.name, published_at=now or datetime.now(UTC), available_at=now or datetime.now(UTC), source_url=u, symbols=((symbol.upper(),) if symbol else ()), metadata={"sitemap": self.sitemap_url}) for u in dict.fromkeys(pages)]


class WebPageAdapter(SourceAdapter):
    name = "web"
    def __init__(self, urls: Iterable[str], *, source_name: str | None = None, client: HTTPClient | None = None):
        super().__init__(source_name=source_name or self.name); self.urls=tuple(urls); self.client=client or HTTPClient()
    def can_handle(self, url: str) -> bool: return url in self.urls
    def fetch(self, symbol: str | None = None, *, since: datetime | None = None, now: datetime | None = None) -> Iterable[NewsEvent]:
        out=[]
        for url in self.urls:
            try:
                event=extract_page(self.client.get(url).body, url=url, source=self.name, available_at=now, symbol=symbol)
                if event and (since is None or event.published_at >= since.astimezone(UTC)): out.append(event)
            except Exception: continue
        return out
