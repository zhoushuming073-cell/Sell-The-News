from pathlib import Path
import json
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research"))
import articles as a

TITLE = "Company changes annual guidance"
BODY = "The company announced its revised outlook at a shareholder meeting. " * 8
HEAD = f"<title>{TITLE}</title>"


class ExtractTests(unittest.TestCase):
    def test_mid_article_continuation_and_table(self):
        html = (
            HEAD
            + f"""<nav>Bad</nav><article><div data-testid="article-body"><p>{BODY}</p>
          <button class="readmore-button">Story Continues</button>
          <aside>Bad</aside><p>{BODY}Final correction</p><table><tr><td>USD</td><td>42</td></tr></table></div></article>"""
        )
        text = a.extract(html, TITLE)
        self.assertIn("Final correction", text)
        self.assertIn("42", text)
        self.assertNotIn("Bad", text)
        self.assertNotIn("Story Continues", text)

    def test_mismatch_excerpt_and_subscriptions(self):
        for suffix in [
            "Subscribe to read",
            "Story Continues",
            "...",
            "<a rel=next>more</a>",
            '<div class="paywall"></div>',
        ]:
            with self.subTest(suffix=suffix), self.assertRaises(a.Unavailable):
                a.extract(HEAD + "<article>" + BODY + suffix + "</article>", TITLE)
        for h in [
            HEAD + "<article>Short teaser</article>",
            "<title>Other page</title><article>" + BODY + "</article>",
            HEAD + "<div>" + BODY + "</div>",
        ]:
            with self.assertRaises(a.Unavailable):
                a.extract(h, TITLE)
        with self.assertRaises(a.Unavailable):
            a.extract(HEAD + "<article>" + BODY + "</article>", TITLE, BODY)

    def test_schema(self):
        schema = dict(headline=TITLE, articleBody=BODY)

        def page():
            return (
                HEAD
                + '<script type="application/ld+json">'
                + json.dumps(schema)
                + "</script>"
            )

        self.assertEqual(a.extract(page(), TITLE), BODY.strip())
        schema["isAccessibleForFree"] = False
        with self.assertRaises(a.Unavailable):
            a.extract(page(), TITLE)

    def test_public_network_only(self):
        for url in [
            "file:///tmp/test",
            "https://localhost",
            "http://example.org",
            "https://example.org:9999",
            "https://user@example.org",
            "https://127.0.0.1/",
        ]:
            with self.assertRaises(a.Unavailable):
                a.public_address(url)
        with (
            patch.object(
                a.socket,
                "getaddrinfo",
                return_value=[(0, 0, 0, 0, ("192.168.0.1", 443))],
            ),
            self.assertRaises(a.Unavailable),
        ):
            a.public_address("https://private.example.org/path")

    def test_redirect_is_rechecked(self):
        with (
            patch.object(
                a.socket, "getaddrinfo", return_value=[(0, 0, 0, 0, ("8.8.8.8", 443))]
            ),
            patch("urllib3.HTTPSConnectionPool") as pool,
        ):
            request = pool.return_value.__enter__.return_value.urlopen
            response = request.return_value.__enter__.return_value
            response.status = 302
            response.headers = {"Location": "https://localhost/private"}
            with self.assertRaises(a.Unavailable):
                a.fetch("https://example.org/news")
            self.assertEqual(request.call_count, 1)

    def test_dense_main_fallback_and_unrelated_sidebar(self):
        html = (
            HEAD
            + f"<main><h1>{TITLE}</h1><div><p>{BODY}</p><p>{BODY}</p><p>{BODY}Correction.</p></div><aside>noise</aside></main>"
        )
        result = a.extract(html, TITLE)
        self.assertIn("Correction.", result)
        self.assertNotIn("noise", result)

    def test_split_article_blocks(self):
        html = (
            HEAD
            + f'<article><div class="story-body"><p>{BODY}</p></div><div class="story-body"><p>End correction</p></div></article>'
        )
        self.assertIn("End correction", a.extract(html, TITLE))

    def test_compression_and_limit(self):
        import gzip
        import zlib
        from unittest.mock import Mock

        data = (HEAD + BODY).encode()
        response = Mock()
        for coding, compressed in (
            ("gzip", gzip.compress(data)),
            ("deflate", zlib.compress(data)),
        ):
            response.headers = {
                "Content-Type": "text/html; charset=utf-8",
                "Content-Encoding": coding,
            }
            response.stream.return_value = [compressed[:5], compressed[5:]]
            self.assertEqual(a._html(response, float("inf")), data)
            with patch.object(a, "LIMIT", 250), self.assertRaises(a.Unavailable):
                a._html(response, float("inf"))
            response.stream.return_value = [compressed[:-4]]
            with self.assertRaises(a.Unavailable):
                a._html(response, float("inf"))

    def test_transient_error_rechecks_target(self):
        with (
            patch.object(
                a, "public_address", return_value=("example.org", "1.1.1.1", "/")
            ) as check,
            patch.object(a, "_hop", side_effect=[TimeoutError(), (None, b"body")]),
            patch.object(a.time, "sleep"),
        ):
            self.assertEqual(a.fetch("https://example.org"), ("example.org", b"body"))
            self.assertEqual(check.call_count, 2)

    def test_retry_after_and_http_limits(self):
        with (
            patch.object(a, "COOLDOWN", {}),
            patch("urllib3.HTTPSConnectionPool") as pool,
        ):
            response = pool.return_value.__enter__.return_value.urlopen.return_value.__enter__.return_value
            response.headers = {"Retry-After": "3600"}
            for status, wait in ((403, 0), (202, 3600), (429, 3600)):
                response.status = status
                with self.assertRaises(a.Unavailable) as caught:
                    a._hop("example.org", "1.1.1.1", "/", float("inf"))
                self.assertEqual(caught.exception.retry, wait)
            with self.assertRaises(a.Unavailable):
                a.public_address("https://example.org/")
        self.assertEqual(a._retry_after("malformed", 300), 300)

    def test_access_limits_not_mistaken_for_public_content(self):
        for page in [
            "<title>Just a moment</title>",
            "<title>App</title><script src='x'></script>",
        ]:
            with self.assertRaises(a.Unavailable):
                a.extract(page, TITLE)

    def test_publication_specific_body_and_related_links(self):
        text = a.extract(
            HEAD
            + f"""<article><h1>{TITLE}</h1></article>
        <div class="default-content-wrap"><div class="section-text">
        <p>{BODY}</p><p>Read Next: <a href="/other">Unrelated content from another story</a></p>
        <p>Revised date.</p><div>Advertisement | <a>Remove ads.</a></div>
        <div>All Newsletters <div>Subscribe to our newsletter</div></div>
        </div></div>""",
            TITLE,
        )
        self.assertIn("Revised date", text)
        self.assertNotIn("Unrelated", text)
        self.assertNotIn("Subscribe", text)
        self.assertNotIn("Advertisement", text)


class ReaderTests(unittest.TestCase):
    def setUp(self):
        import engine as e
        from tempfile import TemporaryDirectory

        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = patch.object(e, "ROOT", Path(temp.name))
        root.start()
        self.addCleanup(root.stop)
        self.e = e
        e.ingest(
            "Finnhub",
            [
                dict(
                    id=1,
                    datetime=1798515000,
                    source="Example",
                    related="AA",
                    headline=TITLE,
                    url="https://example.org/article",
                )
            ],
        )

    def test_only_original_record_url_and_no_storage(self):
        with patch.object(
            a,
            "fetch",
            return_value=("example.org", HEAD + "<article>" + BODY + "</article>"),
        ) as request:
            data = a.reader({"id": "Finnhub:1", "url": "https://localhost"}, self.e)
            request.assert_called_once_with("https://example.org/article")
        self.assertEqual(
            set(data), {"title", "source", "host", "published", "text", "url", "textId"}
        )
        self.assertEqual(data["text"], BODY.strip())
        self.assertEqual(data["source"], "Example")
        self.assertNotIn(BODY, "\n".join(self.e.db().iterdump()))

    def test_no_network_when_id_not_found(self):
        with patch.object(a, "read") as read:
            for request in [
                {},
                {"id": "missing"},
                {"id": ["Finnhub:1"]},
                {"url": "https://example.org"},
            ]:
                with self.assertRaises(self.e.Problem):
                    a.reader(request, self.e)
            read.assert_not_called()

    def test_reader_explains_access_error(self):
        with (
            patch.object(
                a, "read", side_effect=a.Unavailable("来源限制访问（HTTP 403）")
            ),
            self.assertRaisesRegex(self.e.Problem, "403"),
        ):
            a.reader({"id": "Finnhub:1"}, self.e)


class BackgroundBrowserTests(unittest.TestCase):
    def setUp(self):
        self.story = {"title": TITLE, "url": "https://wire.example/item"}
        self.enterContext(patch.object(a, "COOLDOWN", {}))
        self.enterContext(
            patch.object(
                a.socket, "getaddrinfo", return_value=[(0, 0, 0, 0, ("8.8.8.8", 443))]
            )
        )
        self.pool = self.enterContext(patch("urllib3.HTTPSConnectionPool"))
        self.response = self.pool.return_value.__enter__.return_value.urlopen.return_value.__enter__.return_value
        self.response.status = 403
        self.response.headers = {}
        self.web = self.enterContext(patch("subprocess.run"))
        self.web.return_value.returncode = 0
        self.web.return_value.stdout = json.dumps(
            dict(host="wire.example", heading=TITLE, body=BODY)
        ).encode()

    def test_plain_403_uses_hidden_browser(self):
        host, text = a.read(self.story)
        self.assertEqual(host, "wire.example · 后台网页")
        self.assertEqual(text, BODY.strip())
        self.web.assert_called_once()
        self.assertEqual(
            self.web.call_args.args[0][1:], ["--background", "wire.example"]
        )
        self.assertEqual(
            self.web.call_args.kwargs["input"], b"https://wire.example/item\n"
        )
        self.assertEqual(self.web.call_args.kwargs["timeout"], 30)

    def test_skip_authentication_rate_limit_and_legal_denials(self):
        for status, headers in [
            (401, {}),
            (451, {}),
            (403, {"WWW-Authenticate": "Basic"}),
            (403, {"Retry-After": "120"}),
            (429, {}),
        ]:
            a.COOLDOWN.clear()
            self.response.status = status
            self.response.headers = headers
            with self.assertRaises(a.Unavailable):
                a.read(self.story)
        self.web.assert_not_called()

    def test_no_automatic_acceptance_of_partial_or_wrong_body(self):
        for update in [
            {"host": "other.example"},
            {"heading": "Different company"},
            {"body": BODY + "Subscribe to continue reading"},
            {"body": BODY + "…"},
        ]:
            self.web.return_value.stdout = json.dumps(
                dict({"host": "wire.example", "heading": TITLE, "body": BODY}, **update)
            ).encode()
            with self.assertRaisesRegex(a.Unavailable, "403"):
                a.read(self.story)
        self.web.return_value.returncode = 4
        with self.assertRaisesRegex(a.Unavailable, "403"):
            a.read(self.story)
        self.assertEqual(self.web.call_count, 5)


class ResearchLinkTests(unittest.TestCase):
    def setUp(self):
        import engine

        self.e = engine
        self.open = self.enterContext(patch("subprocess.run"))
        self.open.return_value.returncode = 0
        self.open.return_value.stdout = b""
        self.dns = self.enterContext(
            patch.object(
                a.socket, "getaddrinfo", return_value=[(0, 0, 0, 0, ("8.8.8.8", 443))]
            )
        )

    def test_reference_accepts_selected_text_without_news_association(self):
        url = "https://fred.stlouisfed.org/series/EXAMPLE"
        self.open.return_value.stdout = json.dumps(
            {
                "host": "fred.stlouisfed.org",
                "heading": "Economic data",
                "body": "Date\tValue\nJune\t4.1",
            }
        ).encode()
        with patch.object(
            self.e, "db", side_effect=AssertionError("No database writes")
        ):
            ref = self.e.TASKS["link"][0]({"url": url})
        self.assertEqual(
            ref,
            {
                "title": "Economic data",
                "host": "fred.stlouisfed.org",
                "text": "Date\tValue\nJune\t4.1",
            },
        )
        command = self.open.call_args.args[0]
        self.assertEqual(Path(command[0]).name, "WebReader")
        self.assertEqual(command[1:], ["--reference"])
        self.assertEqual(self.open.call_args.kwargs["input"], (url + "\n").encode())

    def test_closed_viewer_does_not_import(self):
        self.assertIsNone(a.reference({"url": "https://www.sec.gov/foo"}, self.e))
        self.assertIsNone(
            a.browser_copy({"url": "https://wire.example/article", "title": TITLE})
        )
        self.assertEqual(len(self.open.call_args.args[0]), 1)

    def test_bad_links_do_not_launch_viewer(self):
        for url in [
            "http://example.org/",
            "file:///private",
            "https://localhost/",
            "https://name:pass@example.org/",
            "https://example.org/\nother",
            "https://127.0.0.1/",
            None,
        ]:
            with self.assertRaises(self.e.Problem):
                a.reference({"url": url}, self.e)
        self.dns.return_value = [(0, 0, 0, 0, ("192.168.1.1", 443))]
        with self.assertRaises(self.e.Problem):
            a.reference({"url": "https://research.example/"}, self.e)
        self.open.assert_not_called()
