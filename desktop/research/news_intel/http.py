"""Small public-web transport with caching, retries, rate limits and robots checks."""
from __future__ import annotations
import asyncio, email.utils, hashlib, threading, time, urllib.parse, urllib.request, urllib.error, urllib.robotparser
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Mapping

class HTTPError(RuntimeError):
    pass
class RobotsDenied(HTTPError):
    pass
class InvalidURL(HTTPError):
    pass

@dataclass(frozen=True)
class HTTPResponse:
    url: str
    status: int
    headers: Mapping[str,str]
    body: bytes
    from_cache: bool = False

class ResponseCache:
    def __init__(self, ttl: float = 300.0, max_entries: int = 512):
        self.ttl, self.max_entries = max(0.0, ttl), max(1, max_entries)
        self._items: dict[str, tuple[float, HTTPResponse]] = {}
        self._lock = threading.Lock()
    def _key(self, url: str) -> str: return hashlib.sha256(url.encode()).hexdigest()
    def get(self, url: str) -> HTTPResponse | None:
        with self._lock:
            item = self._items.get(self._key(url))
            if not item: return None
            when, response = item
            if time.monotonic() - when > self.ttl:
                return None
            return HTTPResponse(response.url,response.status,response.headers,response.body,True)
    def stale(self, url: str) -> HTTPResponse | None:
        """Return a cached response even when TTL elapsed for revalidation."""
        with self._lock:
            item = self._items.get(self._key(url))
            if not item:
                return None
            return item[1]
    def put(self, response: HTTPResponse) -> None:
        with self._lock:
            if len(self._items) >= self.max_entries:
                self._items.pop(next(iter(self._items)))
            self._items[self._key(response.url)] = (time.monotonic(), response)

class RateLimiter:
    def __init__(self, rate: float = 2.0, burst: int = 1):
        if rate <= 0 or burst < 1: raise ValueError("rate must be positive and burst >= 1")
        self.rate, self.burst = float(rate), int(burst)
        self._tokens, self._updated = float(burst), time.monotonic(); self._lock = threading.Lock()
    def wait(self) -> None:
        while True:
            with self._lock:
                now=time.monotonic(); self._tokens=min(self.burst,self._tokens+(now-self._updated)*self.rate); self._updated=now
                if self._tokens >= 1: self._tokens -= 1; return
                delay=(1-self._tokens)/self.rate
            time.sleep(delay)

class RobotsPolicy:
    def __init__(self, user_agent: str = "SellTheNews/1.0", enforce: bool = True):
        self.user_agent, self.enforce = user_agent, enforce; self._parsers: dict[str, urllib.robotparser.RobotFileParser] = {}; self._lock=threading.Lock()
    def allowed(self, url: str) -> bool:
        if not self.enforce: return True
        p=urllib.parse.urlsplit(url); origin=f"{p.scheme}://{p.netloc}"
        with self._lock:
            rp=self._parsers.get(origin)
            if rp is None:
                rp=urllib.robotparser.RobotFileParser(origin+"/robots.txt")
                try: rp.read()
                except Exception: return False
                self._parsers[origin]=rp
        return rp.can_fetch(self.user_agent, url)

class HTTPClient:
    def __init__(self, *, user_agent="SellTheNews/1.0", timeout=15.0, retries=3, backoff=0.5, rate=2.0, cache: ResponseCache|None=None, robots: RobotsPolicy|None=None, opener=None):
        self.user_agent, self.timeout, self.retries, self.backoff = user_agent, timeout, max(0,int(retries)), max(0.0,float(backoff))
        self.cache, self.robots, self.limiter = cache, robots or RobotsPolicy(user_agent), RateLimiter(rate)
        self.opener = opener or urllib.request.build_opener(_NoRedirect())
    def _validate(self,url):
        p=urllib.parse.urlsplit(url)
        if p.scheme != "https" or not p.hostname or p.username or p.password or p.fragment: raise InvalidURL("public HTTPS URL required")
    def get(self,url,*,headers=None, use_cache=True) -> HTTPResponse:
        self._validate(url)
        request_headers={"User-Agent":self.user_agent,"Accept":"*/*"}; request_headers.update(headers or {})
        if use_cache and self.cache:
            cached=self.cache.get(url)
            if cached: return cached
            stale = self.cache.stale(url)
            if stale:
                etag = stale.headers.get("ETag") or stale.headers.get("etag")
                modified = stale.headers.get("Last-Modified") or stale.headers.get("last-modified")
                if etag: request_headers.setdefault("If-None-Match", etag)
                if modified: request_headers.setdefault("If-Modified-Since", modified)
        if not self.robots.allowed(url): raise RobotsDenied(url)
        last=None
        for attempt in range(self.retries+1):
            self.limiter.wait()
            try:
                req=urllib.request.Request(url,headers=request_headers,method="GET")
                with self.opener.open(req,timeout=self.timeout) as r:
                    response=HTTPResponse(r.geturl(),getattr(r,"status",200),dict(r.headers.items()),r.read())
                if response.status == 304 and self.cache:
                    cached = self.cache.stale(url)
                    if cached:
                        response = HTTPResponse(cached.url, 200, cached.headers, cached.body, True)
                if self.cache and use_cache and response.status < 400: self.cache.put(response)
                return response
            except urllib.error.HTTPError as exc:
                last=exc
                if exc.code == 304 and self.cache:
                    cached = self.cache.stale(url)
                    if cached:
                        return HTTPResponse(cached.url, 200, cached.headers, cached.body, True)
                if exc.code not in {408,425,429,500,502,503,504} or attempt>=self.retries: raise HTTPError(f"HTTP {exc.code} for {url}") from exc
                delay=_retry_after(exc.headers.get("Retry-After")) or self.backoff*(2**attempt)
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last=exc
                if attempt>=self.retries: raise HTTPError(f"request failed for {url}: {exc}") from exc
                delay=self.backoff*(2**attempt)
            time.sleep(min(delay,30.0))
        raise HTTPError(str(last))
    async def aget(self,url,**kwargs): return await asyncio.to_thread(self.get,url,**kwargs)

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs): raise HTTPError("redirects are disabled")

def _retry_after(value: str|None) -> float|None:
    if not value: return None
    try: return max(0.0,float(value))
    except ValueError:
        try: return max(0.0,email.utils.parsedate_to_datetime(value).timestamp()-time.time())
        except Exception: return None
