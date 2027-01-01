"""Dependency-free RSS 2.0 and Atom feed adapter."""
from __future__ import annotations
import re
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin
from typing import Iterable
from .adapters import SourceAdapter
from .contracts import NewsEvent
from .http import HTTPClient

_TAG = lambda node, name: node.findtext(f"{{*}}{name}") or node.findtext(name)

def _date(value: str | None) -> datetime | None:
    if not value: return None
    text=value.strip()
    try:
        if text.endswith("Z"): text=text[:-1]+"+00:00"
        dt=datetime.fromisoformat(text)
    except ValueError:
        try: dt=parsedate_to_datetime(value)
        except (TypeError, ValueError): return None
    return (dt if dt.tzinfo else dt.replace(tzinfo=UTC)).astimezone(UTC)

def _link(node, base_url: str) -> str | None:
    links=[]
    for child in node.findall("{*}link") + node.findall("link"):
        href=(child.get("href") or (child.text or "")).strip()
        if href: links.append((child.get("rel","alternate"),href))
    for rel, href in links:
        if rel in ("alternate", "self"): return urljoin(base_url, href)
    return urljoin(base_url, links[0][1]) if links else None

def _symbols(text: str, mapping: dict[str,str] | None = None, requested: str | None = None) -> tuple[str,...]:
    out=[]; mapping=mapping or {}
    for token in re.findall(r"(?<![A-Za-z])\$?([A-Z][A-Z0-9.]{0,5})(?![A-Za-z])", text.upper()):
        if token in mapping or (len(token) <= 5 and token in set(mapping) | ({requested.upper()} if requested else set())):
            if token not in out: out.append(token)
    if requested and requested.upper() not in out: out.append(requested.upper())
    return tuple(out[:32])

def parse_feed(payload: bytes | str, *, source: str, feed_url: str = "", symbols: dict[str,str] | None = None, symbol: str | None = None, available_at: datetime | None = None) -> list[NewsEvent]:
    root=ET.fromstring(payload)
    available=(available_at or datetime.now(UTC)).astimezone(UTC)
    rows=[]
    # RSS item and Atom entry both use local-name matching via wildcard
    nodes=root.findall(".//{*}item") + root.findall(".//{*}entry")
    for node in nodes:
        title=(_TAG(node,"title") or "").strip()
        if not title: continue
        published=_date(_TAG(node,"pubDate") or _TAG(node,"published") or _TAG(node,"updated") or _TAG(node,"date"))
        if not published: continue
        link=_link(node, feed_url)
        summary=(_TAG(node,"description") or _TAG(node,"summary") or _TAG(node,"content") or "").strip() or None
        text=f"{title} {summary or ''}"
        syms=_symbols(text, symbols, symbol)
        rows.append(NewsEvent(headline=title, source=source, published_at=published, available_at=max(available,published), source_url=link, summary=summary, symbols=syms, metadata={"feed_url":feed_url,"format":"atom" if node.tag.lower().endswith("entry") else "rss"}))
    return rows

class RSSAtomAdapter(SourceAdapter):
    name="rss"
    def __init__(self, feed_url: str, *, source_name: str | None = None, client: HTTPClient | None = None, symbol_map: dict[str,str] | None = None):
        super().__init__(source_name=source_name or self.name)
        self.feed_url=feed_url; self.client=client or HTTPClient(); self.symbol_map=symbol_map or {}
    def can_handle(self, url: str) -> bool: return url == self.feed_url
    def fetch(self, symbol: str | None = None, *, since: datetime | None = None, now: datetime | None = None) -> Iterable[NewsEvent]:
        response=self.client.get(self.feed_url)
        events=parse_feed(response.body, source=self.name, feed_url=self.feed_url, symbols=self.symbol_map, symbol=symbol, available_at=now)
        return [e for e in events if since is None or e.published_at >= since.astimezone(UTC)]

RSSAdapter = RSSAtomAdapter
AtomAdapter = RSSAtomAdapter
