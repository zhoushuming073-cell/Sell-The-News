"""Optional Playwright-backed adapter for public dynamic pages.

Playwright is imported lazily.  Environments without it receive an empty result
instead of a hard dependency.  Authentication, captcha, paywall and robots-
blocked URLs are refused before rendering.
"""
from __future__ import annotations
import asyncio, re
from datetime import UTC, datetime
from collections.abc import Iterable, Callable
from urllib.parse import urlsplit
from .adapters import SourceAdapter
from .contracts import NewsEvent
from .http import HTTPClient, RobotsDenied, InvalidURL
from .web import extract_page

_BLOCKED = re.compile(r"(?:/login|/signin|/auth|captcha|paywall|subscribe|subscription)", re.I)

class DynamicPageError(RuntimeError):
    pass

class DynamicPageAdapter(SourceAdapter):
    name = "dynamic"
    def __init__(self, urls: Iterable[str], *, client: HTTPClient | None = None,
                 backend: object | None = None, timeout_ms: int = 15000,
                 max_bytes: int = 2_000_000, source_name: str | None = None):
        super().__init__(source_name=source_name or self.name)
        self.urls = tuple(urls)
        self.client = client or HTTPClient()
        self.backend, self.timeout_ms, self.max_bytes = backend, max(100, int(timeout_ms)), max(1024, int(max_bytes))
    def can_handle(self, url: str) -> bool:
        return url in self.urls and url.startswith("https://") and not _BLOCKED.search(url)
    def fetch(self, symbol: str | None = None, *, since: datetime | None = None,
              now: datetime | None = None) -> Iterable[NewsEvent]:
        out=[]
        for url in self.urls:
            if not self.can_handle(url): continue
            try:
                html = self._render(url)
                if not html or len(html) > self.max_bytes: continue
                if _BLOCKED.search(html[:100_000]): continue
                event = extract_page(html, url=url, source=self.name, available_at=now, symbol=symbol)
                if event and (since is None or event.published_at >= since.astimezone(UTC)): out.append(event)
            except Exception:
                continue
        return out
    def _render(self, url: str) -> str:
        self.client._validate(url)
        if not self.client.robots.allowed(url):
            raise RobotsDenied(url)
        # A supplied backend is useful for tests and for embedding in a host app.
        if self.backend is not None:
            result = self.backend.render(url, timeout_ms=self.timeout_ms)
            if asyncio.iscoroutine(result):
                try: result = asyncio.run(result)
                except RuntimeError: result = None
            return result or ""
        try:
            from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeout
        except ImportError:
            return ""
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                try:
                    page = browser.new_page()
                    page.set_default_timeout(self.timeout_ms)
                    page.goto(url, wait_until="domcontentloaded", timeout=self.timeout_ms)
                    # Do not follow a public page into another origin or an
                    # authentication wall through browser automation.
                    final = urlsplit(page.url)
                    original = urlsplit(url)
                    if final.scheme != "https" or final.hostname != original.hostname or _BLOCKED.search(page.url):
                        return ""
                    return page.content()
                finally:
                    browser.close()
        except Exception:
            return ""

# Alias used by callers that prefer an explicit Playwright name.
PlaywrightAdapter = DynamicPageAdapter

__all__ = ["DynamicPageAdapter", "PlaywrightAdapter", "DynamicPageError"]
