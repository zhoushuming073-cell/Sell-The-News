"""Read public article text transiently. Never pass feed/API credentials to a page."""

import ipaddress
import json
import re
import socket
import threading
import time
from urllib.parse import urljoin, urlsplit

LIMIT = 4 * 1024 * 1024
COOLDOWN = {}


class Unavailable(Exception):
    def __init__(self, message, retry=0):
        super().__init__(message)
        self.retry = retry


class BrowserCandidate(Unavailable):
    """Only a plain 403 on a checked public HTTPS page gets one browser attempt."""

    url = ""


BROWSER_SLOTS = threading.BoundedSemaphore(2)


def public_address(url):
    parsed = urlsplit(url)
    host = parsed.hostname or ""
    if (
        parsed.scheme != "https"
        or parsed.port not in (None, 443)
        or parsed.username is not None
        or len(url) > 4096
        or not re.fullmatch(r"(?:[a-z0-9-]{1,63}\.)+[a-z]{2,63}", host)
        or host.endswith((".local", ".internal", ".localhost", ".home.arpa"))
        or any(ord(c) < 33 for c in url)
        or "\\" in url
    ):
        raise Unavailable("链接不符合公开 HTTPS 要求")
    cooldown = COOLDOWN.get(host, 0) - time.monotonic()
    if cooldown > 0:
        raise Unavailable("来源暂时限流", int(cooldown) + 1)
    # Pin the checked address for the connection, retaining the original TLS/SNI name.
    addresses = socket.getaddrinfo(host, 443, socket.AF_INET, socket.SOCK_STREAM)
    for entry in addresses:
        ip = ipaddress.ip_address(entry[4][0])
        if not ip.is_global or ip.is_multicast:
            raise Unavailable("链接指向非公开地址")
    return (
        host,
        addresses[0][4][0],
        parsed._replace(
            scheme="", netloc="", fragment="", path=parsed.path or "/"
        ).geturl(),
    )


def _retry_after(value, default):
    """Respect Retry-After whether the publisher provided seconds or an HTTP date."""
    from email.utils import parsedate_to_datetime

    if value:
        try:
            if value.isdecimal():
                return max(default, min(int(value), 86400 * 365))
            return max(
                default, int(parsedate_to_datetime(value).timestamp() - time.time()) + 1
            )
        except (ValueError, TypeError, OverflowError, OSError):
            pass
    return default


def _html(response, deadline):
    """Bound both transferred and decoded sizes; never accept truncated gzip."""
    import zlib

    if response.headers.get("Content-Type", "").split(";")[0].strip().lower() not in (
        "text/html",
        "application/xhtml+xml",
    ):
        raise Unavailable("原文不是网页")
    coding = response.headers.get("Content-Encoding", "identity").lower().strip()
    if coding not in ("identity", "gzip", "x-gzip", "deflate"):
        raise Unavailable("来源编码暂不支持")
    decoder = (
        None
        if coding == "identity"
        else zlib.decompressobj(15 if coding == "deflate" else 31)
    )
    size = 0
    raw = bytearray()
    try:
        for buf in response.stream(65536, decode_content=False):
            size += len(buf)
            raw.extend(
                decoder.decompress(buf, LIMIT - len(raw) + 1) if decoder else buf
            )
            if len(raw) > LIMIT or size > LIMIT:
                raise Unavailable("页面过大，未完整读取")
            if time.monotonic() > deadline:
                raise Unavailable("读取超时", 300)
    except zlib.error:
        raise Unavailable("网页压缩内容损坏", 300) from None
    if decoder and (not decoder.eof or decoder.unused_data):
        raise Unavailable("压缩网页未完整读取", 300)
    return bytes(raw)


def _hop(host, ip, path, deadline):
    import certifi
    import urllib3

    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise Unavailable("读取超时", 300)
    with (
        urllib3.HTTPSConnectionPool(
            ip,
            port=443,
            server_hostname=host,
            assert_hostname=host,
            ca_certs=certifi.where(),
            cert_reqs="CERT_REQUIRED",
            timeout=urllib3.Timeout(connect=7, read=14, total=remaining),
        ) as pool,
        pool.urlopen(
            "GET",
            path,
            headers={
                "Host": host,
                "User-Agent": "SellTheNews (Macintosh; local financial news reader)",
                "Accept": "text/html,application/xhtml+xml",
                "Accept-Encoding": "gzip, deflate",
            },
            preload_content=False,
            redirect=False,
            retries=False,
        ) as response,
    ):
        if response.status in (301, 302, 303, 307, 308) and response.headers.get(
            "Location"
        ):
            return response.headers["Location"], None
        after = response.headers.get("Retry-After")
        if response.status == 429:
            wait = _retry_after(after, 900)
            COOLDOWN[host] = time.monotonic() + wait
            raise Unavailable("来源限流，稍后重试", wait)
        if (
            response.status == 403
            and not after
            and not response.headers.get("WWW-Authenticate")
        ):
            raise BrowserCandidate(f"{host} 限制客户端访问（HTTP 403）")
        if response.status == 403 and after:
            COOLDOWN[host] = time.monotonic() + _retry_after(after, 900)
        if response.status in (401, 403, 451):
            raise Unavailable(f"{host} 限制客户端访问（HTTP {response.status}）")
        if response.status == 202:
            raise Unavailable("来源暂未返回正文（HTTP 202）", _retry_after(after, 900))
        if response.status != 200:
            transient = response.status in (408, 425, 500, 502, 503, 504)
            wait = _retry_after(after, 300) if transient else 0
            if response.status == 503 and after:
                COOLDOWN[host] = time.monotonic() + wait
            raise Unavailable("来源返回 HTTP " + str(response.status), wait)
        return None, _html(response, deadline)


def fetch(url, engine=None):
    import urllib3

    deadline = time.monotonic() + 40
    visited = set()
    # A transient read/transport failure retries the current hop once. Revalidate the
    # destination for every connection. HTTP denials are never followed or retried here.
    retried = False
    for _ in range(6):
        if url in visited:
            raise Unavailable("原文链接循环跳转")
        visited.add(url)
        while True:
            try:
                if engine:
                    import wire

                    try:
                        wire.public(engine, url, True)
                    except Exception:
                        raise Unavailable(
                            "无法确认来源允许自动阅读，请手动查看公开页面"
                        ) from None
                host, ip, path = public_address(url)
                redirect, raw = _hop(host, ip, path, deadline)
                break
            except BrowserCandidate as denial:
                denial.url = url
                raise
            except urllib3.exceptions.SSLError:
                raise Unavailable("来源 HTTPS 验证失败") from None
            except (urllib3.exceptions.HTTPError, OSError) as exc:
                if not retried and deadline - time.monotonic() > 6:
                    retried = True
                    time.sleep(0.6)
                    continue
                if isinstance(exc, socket.gaierror):
                    reason = "来源域名解析失败"
                elif isinstance(exc, (TimeoutError, urllib3.exceptions.TimeoutError)):
                    reason = "来源连接或读取超时"
                else:
                    reason = "来源网络连接中断"
                raise Unavailable(reason, 300) from None
        if redirect is None:
            return host, raw
        url = urljoin(url, redirect)
    raise Unavailable("原文跳转过多")


def related(title, headline):
    def words(s):
        return set(re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]", s.lower()))

    tokens = words(title)
    return bool(tokens) and len(tokens & words(headline)) >= 0.6 * len(tokens)


def _container(doc, title):
    """Prefer publisher-specific body markup and avoid nested related story cards."""
    for selector in (
        '[data-testid="article-body"]',
        '[itemprop="articleBody"]',
        '[data-testid="story-body"]',
        '[data-test-locator="articleBody"]',
        '[data-module="ArticleBody"]',
        ".default-content-wrap > .section-text",
        '[class*="NewsArticle_body__"]',
        ".caas-body",
        ".release-body",
        ".article-body",
        ".article__body",
        ".article-content",
        ".article__content",
        ".articleBody",
        ".entry-content",
        ".story-body",
        ".post-content",
        "#article-body",
        "#articleBody",
        ".news-article-body",
        ".story-content",
        "article",
    ):
        candidates = doc.select(selector)
        if len(candidates) == 1:
            return candidates[0]
        if candidates:
            # Some publishers divide a single article into sibling body blocks.
            if selector != "article" and all(
                c.parent is candidates[0].parent and not c.select_one("h1")
                for c in candidates
            ):
                section = doc.new_tag("section")
                candidates[0].insert_before(section)
                for c in candidates:
                    section.append(c.extract())
                return section
            for c in candidates:
                heading = c.select_one("h1") or (
                    c.find_parent("article") or c
                ).select_one("h1")
                if heading and related(title, heading.get_text(" ", strip=True)):
                    return c
    # Fallback to a tightly bounded block on the matched article page, not all
    # text on the site. Only choose dense paragraphs under one container.
    main = doc.select_one("main,[role=main]")
    if (
        main
        and main.select_one("h1")
        and related(title, main.select_one("h1").get_text(" ", strip=True))
    ):
        groups = {}
        for node in main.find_all("p"):
            if len(node.get_text(" ", strip=True)) >= 80:
                groups.setdefault(id(node.parent), []).append(node)
        blocks = [nodes[0].parent for nodes in groups.values() if len(nodes) >= 3]
        if len(blocks) == 1:
            return blocks[0]
    return None


def extract(raw, title, teaser=""):
    from bs4 import BeautifulSoup

    doc = BeautifulSoup(raw, "lxml")
    headings = [x.get_text(" ", strip=True) for x in doc.select("h1,title")]
    headings.extend(
        x.get("content", "")
        for x in doc.select('meta[property="og:title"], meta[name="twitter:title"]')
    )
    if doc.select_one(
        "link[rel=next], a[rel=next], [itemprop=isAccessibleForFree][content=false i], .paywall, .article-paywall, [data-testid=paywall]"
    ):
        raise Unavailable("正文需要订阅或存在分页")
    structured = ""
    for tag in doc.select('script[type="application/ld+json"]'):
        try:
            obj = json.loads(tag.string or "")
        except (ValueError, RecursionError):
            continue
        stack = [obj]
        while stack:
            item = stack.pop()
            if isinstance(item, list):
                stack.extend(item)
            if not isinstance(item, dict):
                continue
            stack.extend(item.values())
            if str(item.get("isAccessibleForFree", "")).lower() == "false":
                raise Unavailable("来源标注为订阅内容")
            text = item.get("articleBody")
            headline = str(item.get("headline", ""))
            if (
                isinstance(text, str)
                and related(title, headline)
                and len(text) > len(structured)
            ):
                structured = text
    if not any(related(title, t) for t in headings) and not (
        structured and not any(headings)
    ):
        if re.search(
            "just a moment|access denied|captcha|are you a (bot|robot)|security check",
            " ".join(headings),
            re.IGNORECASE,
        ):
            raise Unavailable("网站要求人工验证")
        if len(doc.get_text(" ", strip=True)) < 150 and doc.find("script"):
            raise Unavailable("页面需要浏览器动态加载")
        raise Unavailable("网页标题与新闻不匹配")
    for x in doc.select(
        "script,style,aside,footer,nav,form,noscript,iframe,figure,video,.advertisement,.related-posts,.related-articles,.recommended,.share-buttons,.newsletter-signup,.comments,[hidden],[aria-hidden=true]"
    ):
        x.decompose()
    container = _container(doc, title)
    scope = (
        (container.find_parent("article") if container else None) or container or doc
    )
    if container:
        for button in container.select("button.readmore-button"):
            if any(
                len(x.get_text(" ", strip=True)) >= 60
                for x in button.find_all_next("p")
                if container in x.parents
            ):
                button.decompose()
    if re.search(
        r"story continues|continue reading|read (?:the )?(?:full|rest of (?:this|the)) (?:story|article)|(?:subscribe|register|sign in|log in) (?:now )?to (?:keep |continue )?(?:read|access|unlock)|subscribers? only|unlock (?:the|this) article|订阅后阅读|登录后阅读",
        scope.get_text(" ", strip=True),
        re.IGNORECASE,
    ):
        raise Unavailable("页面仅提供预览或需要登录")
    body = ""
    if container:
        # Recommendations and newsletter cards often sit *inside* article bodies.
        # Only discard explicit interface labels and link-only recommendation lines.
        for promo in container.select(
            '[class*="NewsComments_"],[class*="NewsArticle_editorial"],.related-stories,.article-recommendations'
        ):
            promo.decompose()
        for widget in container.find_all("div", recursive=False):
            widget_label = widget.get_text(" ", strip=True)
            if (
                widget_label.startswith("All Newsletters")
                or (
                    widget_label.startswith("Read Next ")
                    and widget.find("a")
                    and not widget.find("p")
                )
                or re.fullmatch(
                    r"Advertisement\s*\|\s*Remove ads?\.?", widget_label, re.IGNORECASE
                )
            ):
                widget.decompose()
        for node in container.find_all(["p", "div"]):
            if node.name is None or node.find(["div", "p", "table"]):
                continue
            label = node.get_text(" ", strip=True)
            if (
                re.fullmatch(
                    r"(?:advertisement(?:\s*\|\s*remove ads?\.?)?|sponsored links?)",
                    label,
                    re.IGNORECASE,
                )
                or (
                    re.match(
                        r"^(?:read (?:also|next|more)|also read|related stories|see also)\s*[:：]",
                        label,
                        re.IGNORECASE,
                    )
                    and node.find("a")
                    and len(node.find("a").get_text(strip=True)) >= 0.6 * len(label)
                )
                or label.startswith("All Newsletters Subscribe")
            ):
                node.decompose()
        for br in container.select("br"):
            br.replace_with("\n")
        for node in container.select("p,li,h2,h3,h4,div,tr,blockquote"):
            node.insert_before("\n")
            node.insert_after("\n")
        body = container.get_text(" ", strip=False)
    if not body.strip() and structured:
        body = BeautifulSoup(structured, "lxml").get_text("\n")
    lines = [" ".join(s.split()) for s in body.splitlines() if s.strip()]
    text = "\n".join(lines)
    if not text:
        raise Unavailable("未识别到静态正文")
    if (
        len(text) < 300
        or len(text.split()) < 45
        and not re.search("[一-龥]", text)
        or re.search(
            r"(?:\.\.\.|…|read more|see more|continue to site)\W*$",
            text[-100:],
            re.IGNORECASE,
        )
    ):
        raise Unavailable("正文过短或疑似截断")
    if len(structured) > len(text) * 1.4:
        raise Unavailable("页面正文可能不完整")

    def normalize(s):
        return re.sub(r"\W", "", s.lower())

    if normalize(text).removeprefix(normalize(title)) in normalize(teaser):
        raise Unavailable("页面仅有标题或来源摘要")
    return text


def read(story):
    if story.get("via") == "Alpaca" and story.get("providerText"):
        return "Alpaca · 供应商正文", story["providerText"]
    if not story.get("url"):
        raise Unavailable("来源未提供原文链接")
    try:
        host, raw = (
            fetch(story["url"], story["_engine"])
            if story.get("_engine")
            else fetch(story["url"])
        )
    except BrowserCandidate as denial:
        if story.get("via"):
            raise Unavailable(str(denial)) from None
        # Render only the final checked destination, in an ephemeral WebKit session.
        if not BROWSER_SLOTS.acquire(timeout=5):
            raise Unavailable("内置网页正在读取其他新闻，请稍后重试", 60) from None
        try:
            host, raw = browser_copy(story, background_url=denial.url)
            return host, imported_text(story, raw)
        except Unavailable as exc:
            raise Unavailable(f"{denial} · {exc}") from None
        finally:
            BROWSER_SLOTS.release()
    except Unavailable:
        raise
    except Exception:  # noqa: BLE001 - external errors can include query strings
        raise Unavailable("原文链接格式或请求失败", 600) from None
    try:
        return host, extract(raw, story["title"], story.get("summary", ""))
    except Unavailable:
        raise
    except Exception:  # noqa: BLE001 - do not expose arbitrary publisher content
        raise Unavailable("网页结构解析失败") from None


def _web_page(entry, *, background_url=None, reference=False):
    """Open a public HTTPS page in WebReader. Only a confirmed import returns text."""
    from pathlib import Path
    import subprocess

    here = Path(__file__).resolve()
    binary = (
        here.parents[2] / "MacOS" / "WebReader"
        if here.parent.name == "Research"
        else here.parents[1] / ".tools" / "WebReader"
    )
    automatic = background_url is not None
    url = background_url if automatic else entry
    try:
        public_address(entry)
        host = urlsplit(url).hostname
        if automatic:
            public_address(url)
        command = [str(binary)]
        if automatic:
            command.extend(["--background", host])
        elif reference:
            command.append("--reference")
        process = subprocess.run(
            command,
            input=(entry + "\n").encode(),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=30 if automatic else 420,
        )
        if automatic and (process.returncode or not process.stdout):
            raise Unavailable(
                {
                    3: "内置网页未取得稳定的完整正文",
                    4: "发布方未提供公开网页",
                    5: "内置网页加载失败",
                    6: "网页可能需要验证、订阅或展开全文",
                }.get(process.returncode, "内置网页无法读取正文")
            )
        if process.returncode:
            raise Unavailable("内置浏览器未能打开网页")
        if not process.stdout:
            return None
        data = json.loads(process.stdout)
        if not all(isinstance(data[k], str) for k in ("host", "heading", "body")):
            raise Unavailable("网页未提供有效正文")
        if not re.fullmatch(r"[a-z0-9.-]{1,253}", data["host"]):
            raise Unavailable("网页来源无效")
        if automatic and host != data["host"].lower():
            raise Unavailable("网页来源已变化")
        return data
    except subprocess.TimeoutExpired:
        if automatic:
            raise Unavailable("后台网页读取超时") from None
        raise Unavailable("阅读窗口已超时，请重新打开") from None
    except (OSError, ValueError, KeyError, TypeError):
        raise Unavailable("内置浏览器暂时不可用") from None


def reference(p, e):
    """An imported disclosure or research page is shown locally, never linked to a news ID."""
    try:
        url = p.get("url")
        if not isinstance(url, str) or len(url) > 4096 or any(ord(c) < 32 for c in url):
            raise Unavailable("原文链接无效")
        data = _web_page(url, reference=True)
        if data is None:
            return None
        text = data["body"].strip()
        if not text or len(text) > 1_000_000:
            raise Unavailable("请在网页中选中需要的文字后再导入")
        return dict(
            title=data["heading"][:1000] or data["host"], host=data["host"], text=text
        )
    except Unavailable as exc:
        raise e.Problem(str(exc)) from None


def browser_copy(story, *, background_url=None):
    data = _web_page(story["url"], background_url=background_url)
    if data is None:
        return None
    if not related(story["title"], data["heading"]):
        raise Unavailable("网页标题与这条新闻不匹配，请核对后粘贴完整原文")
    source = "后台网页" if background_url is not None else "内置网页"
    return f"{data['host']} · {source}", data["body"]


def imported_text(story, raw):
    if not isinstance(raw, str) or len(raw) > 120000:
        raise Unavailable("正文最多可导入 12 万字符")
    text = "\n".join(
        " ".join(line.split()) for line in raw.splitlines() if line.strip()
    )
    if len(text) < 300 or (len(text.split()) < 45 and not re.search("[一-龥]", text)):
        raise Unavailable("正文过短，请提供完整原文")
    if re.search(
        r"(?i)(?:subscribe|sign in|log in|register) to (?:continue|read|unlock)|verify (?:that )?you are human|订阅后阅读|登录后阅读|(?:…|\.\.\.|read more|story continues)\W*$",
        text,
    ):
        raise Unavailable("内容疑似验证页或未展开的节选，请核对完整原文")

    def norm(s):
        return re.sub(r"\W", "", s.lower())

    if norm(text).removeprefix(norm(story["title"])) in norm(story.get("summary", "")):
        raise Unavailable("请提供完整正文，不能只导入来源摘要")
    return text


def reader(p, e):
    """Serve a text-only view for a provider record; never accept a URL from the UI."""
    from contextlib import closing
    import pages

    story_id = p.get("id") if isinstance(p, dict) else None
    if not isinstance(story_id, str) or not story_id or len(story_id) > 256:
        raise e.Problem("请从新闻列表选择文章")
    with closing(e.db()) as con:
        row = con.execute("SELECT body FROM news WHERE id=?", (story_id,)).fetchone()
    if not row:
        raise e.Problem("新闻记录已过期，请刷新列表")
    story = json.loads(row[0])
    try:
        mode = p.get("mode")
        if mode in ("browser", "paste"):
            if p.get("title") != story["title"]:
                raise Unavailable("新闻标题有更新，请刷新后重读")
            copy = (
                browser_copy(story)
                if mode == "browser"
                else ("手动导入", p.get("body"))
            )
            if copy is None:
                return None
            host, raw = copy
            page = pages.import_page(story, host, imported_text(story, raw))
        else:
            page = pages.acquire(story, opened=True)
    except Unavailable as exc:
        raise e.Problem(str(exc) + "，暂时无法在客户端内展示正文") from None
    return {
        "title": story["title"],
        "source": story["source"],
        **page,
        "published": story["published"],
        "url": story["url"],
    }
