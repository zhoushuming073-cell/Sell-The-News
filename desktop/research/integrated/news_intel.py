"""Desktop bridge for the dependency-free public news intelligence pipeline."""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

try:
    from ..news_intel import (
        CompanyIRAdapter,
        DynamicPageAdapter,
        NewsIntelPipeline,
        NewsStore,
        RSSAtomAdapter,
        SECAdapter,
        SitemapAdapter,
        SourceRegistry,
        WebPageAdapter,
        AsyncNewsRuntime,
    )
except ImportError:  # worker launched as a stand-alone service script
    from news_intel import (
        CompanyIRAdapter,
        DynamicPageAdapter,
        NewsIntelPipeline,
        NewsStore,
        RSSAtomAdapter,
        SECAdapter,
        SitemapAdapter,
        SourceRegistry,
        WebPageAdapter,
        AsyncNewsRuntime,
    )


def _https(url: str) -> str:
    if not isinstance(url, str) or not url.startswith("https://") or len(url) > 4096 or any(ord(c) < 32 for c in url):
        raise ValueError("新闻来源仅支持公开 HTTPS 地址")
    return url


def _when(value: str | None) -> datetime | None:
    if not value:
        return None
    text = value.replace("Z", "+00:00")
    parsed = datetime.fromisoformat(text)
    return (parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)).astimezone(UTC)


def _adapters(sources: list[dict[str, Any]]) -> list:
    if not isinstance(sources, list) or len(sources) > 32:
        raise ValueError("新闻来源最多 32 个")
    out = []
    for spec in sources:
        if not isinstance(spec, dict):
            raise ValueError("新闻来源配置无效")
        kind = str(spec.get("type", "rss")).lower().strip()
        url = _https(spec.get("url", "")) if spec.get("url") else ""
        if kind in {"rss", "atom", "feed"}:
            out.append(RSSAtomAdapter(url, source_name=spec.get("name") or "rss"))
        elif kind in {"web", "html"}:
            out.append(WebPageAdapter([url], source_name=spec.get("name") or "web"))
        elif kind in {"dynamic", "playwright"}:
            out.append(DynamicPageAdapter([url], source_name=spec.get("name") or "dynamic"))
        elif kind == "sitemap":
            out.append(SitemapAdapter(url))
        elif kind in {"ir", "investor_relations"}:
            out.append(CompanyIRAdapter(url, source_name=spec.get("name") or "company-ir"))
        elif kind in {"sec", "edgar"}:
            contact = str(spec.get("contact") or "").strip()
            if not contact:
                raise ValueError("SEC 来源需要带联系邮箱的 User-Agent")
            out.append(SECAdapter(spec.get("cik", ""), symbol=spec.get("symbol"), contact=contact))
        else:
            raise ValueError("未知新闻来源类型")
    return out


def run(store, p: dict[str, Any], at: str, *, adapters=None) -> dict[str, Any]:
    action = str(p.get("action", "status"))
    db = NewsStore(store.path / "research.sqlite")
    try:
        if action == "status":
            return {"fts": db.fts, "recent": db.recent(symbol=p.get("symbol"), limit=min(100, int(p.get("limit", 20))))}
        if action == "search":
            return {"fts": db.fts, "items": db.search(str(p.get("query", "")), symbol=p.get("symbol"), limit=min(100, int(p.get("limit", 50))), as_of=_when(p.get("as_of")))}
        if action != "collect":
            raise ValueError("未知新闻情报操作")
        if p.get("at"):
            raise ValueError("新闻采集不允许回放时点，避免把未来来源带入历史")
        adapters = adapters if adapters is not None else _adapters(p.get("sources", []))
        if not adapters:
            raise ValueError("至少配置一个公开新闻来源")
        runtime = AsyncNewsRuntime(SourceRegistry(adapters), max_concurrency=min(8, max(1, int(p.get("concurrency", 4)))), timeout=min(120.0, max(2.0, float(p.get("timeout", 30)))))
        result = NewsIntelPipeline(runtime, db).collect_sync(
            p.get("symbol"), since=_when(p.get("since"))
        )
        # Mirror normalized events into the PIT Agent memory.  The separate
        # SQLite connection is already committed by the pipeline, so memory
        # writes remain atomic on the desktop Store connection.
        if __package__ and "." in __package__:
            from . import memory, news_memory
        else:
            import memory, news_memory
        memory.setup(store)
        memory_ids: list[int] = []
        cutoff = datetime.now(UTC).isoformat()
        with store.db:
            for event_id in dict.fromkeys(result["event_ids"]):
                stored = db.get(event_id)
                row = stored["raw_payload"]
                row["available"] = stored["first_seen_at"]
                for symbol in stored["symbols"]:
                    memory_ids.extend(news_memory.remember_events(
                        store, symbol, [row], as_of=cutoff, source="news_intel"
                    ))
        return {
            "events": [event.to_wire() for event in result["events"]],
            "event_ids": result["event_ids"],
            "sources": [{"adapter": item.adapter, "ok": item.ok, "error": item.error, "events": len(item.events), "timed_out": item.timed_out} for item in result["sources"]],
            "health": result["health"],
            "memory_fact_ids": memory_ids,
        }
    finally:
        db.close()


__all__ = ["run"]


def sync_sec(store, engine, p):
    """Only the locally configured issuer and SEC endpoint are reachable from IPC."""
    import time
    from datetime import timedelta
    from common import ticker
    from news_intel.http import HTTPResponse

    symbol = ticker(p["symbol"])
    if symbol not in engine.watchlist():
        raise ValueError("请先在行情中添加自选个股")
    info = (engine.cached("wire:tickers")[1] or {}).get(symbol) or {}
    cik = str(info.get("cik_str") or "")
    if not cik.isdecimal() or len(cik) > 10:
        raise ValueError("缺少 SEC 公司映射，请检查官方渠道的采集状态")
    if (engine.cached("wire:limit:SEC")[1] or 0) > time.time():
        raise ValueError("SEC 正在限流，请稍后重试")
    try:
        contact = (engine.ROOT / "sec-identity.txt").read_text().strip()
        if "@" not in contact:
            raise ValueError
    except (ValueError, OSError):
        raise ValueError("请先配置本机 SEC 联系邮箱") from None

    class PublicClient:
        def get(self, url, **kwargs):
            response = engine.wire.public(engine, url)
            if response.status_code == 429:
                delay = response.headers.get("Retry-After", "")
                engine.store("wire:limit:SEC", time.time() + max(65, int(delay) if delay.isdigit() else 0))
            if response.status_code != 200:
                raise ValueError("SEC 暂不可用")
            if str(int(response.json()["cik"])) != str(int(cik)):
                raise ValueError("SEC 公司映射不符")
            return HTTPResponse(url, 200, {}, response.content)

    adapter = SECAdapter(cik, symbol=symbol, contact=contact, client=PublicClient())
    start = datetime.now(UTC)
    result = run(store, {"action": "collect", "symbol": symbol,
                         "since": (start - timedelta(days=7)).isoformat()}, start.isoformat(),
                 adapters=[adapter])
    if result["health"]["failures"]:
        raise ValueError("未取得 SEC 申报，请检查来源权限、限流或网络状态")
    return {"symbol": symbol, "count": len(result["event_ids"])}
