"""Article text extraction, canonical URLs and deterministic deduplication."""
from __future__ import annotations
import hashlib, html, re
from collections.abc import Iterable, Mapping
from html.parser import HTMLParser
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from .contracts import NewsEvent

class _TextParser(HTMLParser):
    def __init__(self): super().__init__(convert_charrefs=True); self.parts=[]; self.skip=0
    def handle_starttag(self, tag, attrs):
        if tag.lower() in {"script","style","noscript","template","svg"}: self.skip += 1
    def handle_endtag(self, tag):
        if tag.lower() in {"script","style","noscript","template","svg"} and self.skip: self.skip -= 1
    def handle_data(self, data):
        if not self.skip and data.strip(): self.parts.append(data)

def clean_text(text: str | bytes, *, max_chars: int = 200_000) -> str:
    if isinstance(text, bytes): text=text.decode("utf-8", "replace")
    parser=_TextParser()
    try: parser.feed(text)
    except Exception: pass
    out=html.unescape(re.sub(r"\s+", " ", " ".join(parser.parts))).strip()
    return out[:max_chars]

extract_text = clean_text

def canonical_url(url: str) -> str:
    url = (url or "").strip()
    if not url:
        return ""
    p=urlsplit(url); q=[(k,v) for k,v in parse_qsl(p.query, keep_blank_values=True) if not k.lower().startswith(("utm_","fbclid","gclid","ref"))]
    return urlunsplit((p.scheme.lower(), p.netloc.lower(), p.path.rstrip("/") or "/", urlencode(q), ""))

def dedupe_key(item: NewsEvent | Mapping) -> str:
    e=item if isinstance(item, NewsEvent) else NewsEvent.from_wire(item)
    basis=canonical_url(e.source_url) if e.source_url else ""
    if not basis: basis=" ".join(e.headline.casefold().split()) + "|" + e.published_at.isoformat()
    return hashlib.sha256(basis.encode()).hexdigest()[:32]

def deduplicate(events: Iterable[NewsEvent | Mapping]) -> list[NewsEvent]:
    out: dict[str, NewsEvent] = {}
    for item in events:
        event=item if isinstance(item, NewsEvent) else NewsEvent.from_wire(item)
        key=dedupe_key(event); prior=out.get(key)
        if prior is None or len(event.content or "") > len(prior.content or "") or event.available_at > prior.available_at: out[key]=event
    return list(out.values())

dedupe_events = deduplicate
__all__=["clean_text","extract_text","canonical_url","dedupe_key","deduplicate","dedupe_events"]
