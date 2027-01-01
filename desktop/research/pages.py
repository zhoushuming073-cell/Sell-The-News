"""Session-only public article text shared across Tauri's short-lived Python tasks."""

import contextlib
import hashlib
import json
import os
import socket
import socketserver
import sys
import threading
import time
from collections import OrderedDict
from concurrent.futures import Future

import articles

BUDGET = 24 * 1024 * 1024
LIFETIME = 12 * 3600


def revision(n):
    # Changing the watchlist should not fetch a different copy of the same text.
    fields = [n.get(k) for k in ("id", "published", "updated", "title", "url")]
    # Preserve existing session keys until a publisher corrects the source
    # without changing its timestamp, title or URL.
    if n.get("sourceChange"):
        fields.append(n["sourceChange"])
    return hashlib.sha256(json.dumps(fields, ensure_ascii=False).encode()).hexdigest()


def text_id(key, text):
    return hashlib.sha256(key.encode() + text.encode()).hexdigest()


class Pages:
    def __init__(self, limit=BUDGET):
        self.limit = limit
        self.lock = threading.Lock()
        self.entries = OrderedDict()
        self.reading = set()
        self.inflight = {}
        self.size = 0

    def prune(self):
        stale = time.monotonic() - LIFETIME
        while self.entries:
            key = next(iter(self.entries))
            at, size, _ = self.entries[key]
            if self.size <= self.limit and at > stale and len(self.entries) <= 1024:
                break
            self.entries.pop(key)
            self.size -= size
            self.reading.discard(key)

    def opened(self):
        with self.lock:
            self.prune()
            return {k: self.entries[k][2]["textId"] for k in self.reading}

    def remember(self, key, host, text, *, manual=False):
        value = {"host": host, "text": text, "textId": text_id(key, text)}
        size = sys.getsizeof(text) + sys.getsizeof(host)
        with self.lock:
            # If the user supplied text while a network task was in progress,
            # retain the copy they confirmed in the reader.
            if key in self.entries:
                if not manual:
                    return self.entries[key][2]
                self.size -= self.entries.pop(key)[1]
            if manual:
                self.reading.add(key)
            self.entries[key] = (time.monotonic(), size, value)
            self.size += size
            self.prune()
        return value

    def get(self, n, *, opened=False, expected=None):
        key = revision(n)
        with self.lock:
            self.prune()
            if key in self.entries:
                _, size, value = self.entries.pop(key)
                self.entries[key] = (time.monotonic(), size, value)
                if expected and expected != value["textId"]:
                    raise articles.Unavailable("原文版本已变化，请重新打开")
                if opened:
                    self.reading.add(key)
                return value
            if expected:
                raise articles.Unavailable("本次阅读的正文已过期，请重新打开原文")
            future = self.inflight.get(key)
            owner = future is None
            if owner:
                future = self.inflight[key] = Future()
        if owner:
            try:
                host, text = articles.read(n)
                value = self.remember(key, host, text)
                future.set_result(value)
            except Exception as err:
                # Share failures only with concurrent callers; the next read can retry.
                future.set_exception(err)
            finally:
                with self.lock:
                    self.inflight.pop(key, None)
        value = future.result()
        if opened:
            with self.lock:
                if key in self.entries:
                    self.reading.add(key)
        return value


def request(path, payload):
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(3 if payload.get("list") else 110)
        for i in range(40):
            try:
                client.connect(path)
                break
            except (FileNotFoundError, ConnectionRefusedError):
                if i == 39:
                    raise
                time.sleep(0.05)
        client.sendall(json.dumps(payload, ensure_ascii=False).encode() + b"\n")
        with client.makefile("rb") as wire:
            reply = json.loads(wire.readline(28 * 1024 * 1024))
    if "error" in reply:
        raise articles.Unavailable(reply["error"], reply.get("retry", 0))
    return reply


def acquire(n, *, opened=False, expected=None):
    path = os.environ.get("STN_PAGES")
    if not path:  # Standalone command-line task (outside the desktop session).
        if expected:
            raise articles.Unavailable("阅读会话已结束，请重新打开原文")
        host, text = articles.read(n)
        return dict(host=host, text=text, textId=text_id(revision(n), text))
    try:
        return request(
            path, dict(id=n["id"], rev=revision(n), opened=opened, expected=expected)
        )
    except (ValueError, OSError):
        raise articles.Unavailable("本地正文服务暂不可用", 30) from None


def import_page(n, host, text):
    path = os.environ.get("STN_PAGES")
    if not path:
        raise articles.Unavailable("请在客户端中导入正文")
    try:
        return request(
            path,
            {"id": n["id"], "rev": revision(n), "import": {"host": host, "text": text}},
        )
    except (ValueError, OSError):
        raise articles.Unavailable("导入失败，请重新打开原文") from None


def opened_pages():
    path = os.environ.get("STN_PAGES")
    if path and os.path.exists(path):
        with contextlib.suppress(OSError, ValueError, articles.Unavailable):
            return request(path, {"list": True})
    return {}


class LocalServer(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True
    request_queue_size = 20

    def __init__(self, path, engine):
        self.engine = engine
        self.pages = Pages()
        super().__init__(path, Handler)


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        self.request.settimeout(115)
        try:
            p = json.loads(self.rfile.readline(768 * 1024))
            if p.get("list"):
                out = self.server.pages.opened()
            else:
                # Always resolve the provider record here, including for explicit text imports.
                with contextlib.closing(self.server.engine.db()) as c:
                    row = c.execute(
                        "SELECT body FROM news WHERE id=?", (p["id"],)
                    ).fetchone()
                n = json.loads(row[0]) if row else None
                if not n or revision(n) != p["rev"]:
                    raise articles.Unavailable("该新闻已更新，请刷新后重读")
                if "import" in p:
                    item = p["import"]
                    text = item["text"]
                    host = item["host"]
                    if not 300 <= len(text) <= 120000 or len(host) > 300:
                        raise articles.Unavailable("导入正文长度不符合要求")
                    out = self.server.pages.remember(
                        revision(n), host, text, manual=True
                    )
                else:
                    n["_engine"] = self.server.engine
                    out = self.server.pages.get(
                        n, opened=bool(p.get("opened")), expected=p.get("expected")
                    )
        except articles.Unavailable as exc:
            out = dict(error=str(exc), retry=exc.retry)
        except Exception:
            out = dict(error="本地正文读取失败", retry=60)
        with contextlib.suppress(OSError):
            self.wfile.write(json.dumps(out, ensure_ascii=False).encode() + b"\n")


def serve(engine):
    path = os.environ["STN_PAGES"]
    with contextlib.suppress(FileNotFoundError):
        os.unlink(path)
    with LocalServer(path, engine) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        sys.stdin.read()
        server.shutdown()
