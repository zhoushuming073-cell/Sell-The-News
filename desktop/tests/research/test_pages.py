"""Exercise reader and inference through the desktop session socket, offline."""

import os
import sys
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research"))
import engine as e
import pages


class SharedText(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory(dir="/tmp"))
        root = Path(folder) / "Research"
        root.mkdir()
        (root.parent / "settings.json").write_text('{"watch":["AA"]}')
        self.enterContext(patch.object(e, "ROOT", root))
        path = str(root / "p")
        self.enterContext(patch.dict(os.environ, STN_PAGES=path))
        self.server = self.enterContext(pages.LocalServer(path, e))
        threading.Thread(
            target=self.server.serve_forever, args=(0.02,), daemon=True
        ).start()
        self.addCleanup(self.server.shutdown)
        self.row = dict(
            id=1,
            headline="Company signs new supplier",
            related="AA",
            summary="Only the wire teaser",
            datetime=int(time.time()) - 30,
            url="https://example.org/article",
        )
        e.ingest("Finnhub", [self.row])
        self.key = {"id": "Finnhub:1"}
        self.body = "Company signs a new supplier.\nFinal paragraph with a correction."
        self.source = ("example.org", self.body)
        self.fetch = self.enterContext(
            patch.object(e.articles, "read", return_value=self.source)
        )
        self.answer = dict(
            title="公司签订新合同",
            summary="新供应商已签约",
            points=["订单下季交货"],
            impact={"AA": dict(direction="利好", reason="新订单")},
        )
        self.generate = e.generate
        self.model = self.enterContext(
            patch.object(e, "generate", return_value=self.answer)
        )

    def read(self):
        return e.articles.reader(self.key, e)

    def test_open_then_summarize_and_reopen(self):
        e.set_auto({"enabled": False})
        view = self.read()
        p = dict(self.key, textId=view["textId"], text="replacement", url="invalid")
        result = e.read_story(p)
        self.assertEqual(self.model.call_args.args[2]["article"], view["text"])
        self.assertEqual(self.body, view["text"])
        self.assertEqual(result["textId"], view["textId"])
        self.assertTrue(result["full"])
        self.assertEqual(self.read(), view)
        self.assertEqual(e.read_story(p), result)
        self.fetch.assert_called_once()
        self.model.assert_called_once()
        self.assertFalse(e.automatic())
        with e.db() as c:
            self.assertNotIn("Final paragraph", "\n".join(c.iterdump()))

    def test_auto_then_reader(self):
        self.assertEqual(e.run_one(3)[0], "已读全文")
        self.assertFalse(pages.opened_pages())
        view = self.read()
        item = e.feed({})["items"][0]
        self.assertEqual(view["textId"], item["brief"]["textId"])
        self.assertEqual(view["textId"], item["openedText"])
        self.fetch.assert_called_once()

    def test_open_recovers_timeout_before_backoff_and_newer_tasks(self):
        self.fetch.side_effect = [
            e.articles.Unavailable("来源连接或读取超时", 600),
            self.source,
        ]
        e.run_one(3)
        self.assertFalse(e.feed({})["items"][0]["brief"]["full"])
        self.assertIn("等待", e.run_one(3)[0])
        view = self.read()
        e.ingest(
            "Finnhub",
            [
                dict(
                    self.row,
                    id=2,
                    headline="Another story",
                    datetime=int(time.time()) - 2,
                )
            ],
        )
        self.assertEqual(e.run_one(3)[0], "已读全文")
        brief = e.feed(dict(query="supplier"))["items"][0]["brief"]
        self.assertEqual(brief["textId"], view["textId"])
        self.assertEqual(self.fetch.call_count, 2)
        self.assertEqual(self.model.call_args.args[2]["article"], view["text"])

    def test_model_failure_does_not_require_second_download(self):
        view = self.read()
        p = dict(self.key, textId=view["textId"])
        self.model.side_effect = [TimeoutError(), self.answer]
        with self.assertRaisesRegex(e.Problem, "Ollama"):
            e.read_story(p)
        self.assertTrue(e.read_story(p)["full"])
        self.fetch.assert_called_once()

    def test_changed_revision_does_not_substitute_text(self):
        view = self.read()
        e.ingest("Finnhub", [dict(self.row, related="AA,BB")])
        self.assertEqual(view, self.read())
        e.ingest("Finnhub", [dict(self.row, headline="Corrected article")])
        with self.assertRaisesRegex(e.Problem, "重新打开"):
            e.read_story(dict(self.key, textId=view["textId"]))
        self.fetch.assert_called_once()
        self.model.assert_not_called()
        self.assertNotEqual(view["textId"], self.read()["textId"])

    def test_concurrent_reads(self):
        fetching = threading.Event()
        finish = threading.Event()

        def fetch(n):
            fetching.set()
            self.assertTrue(finish.wait(3))
            return self.source

        self.fetch.side_effect = fetch
        with ThreadPoolExecutor(max_workers=2) as pool:
            reader = pool.submit(self.read)
            self.assertTrue(fetching.wait(2))
            with self.server.pages.lock:
                future = next(iter(self.server.pages.inflight.values()))
            waiting = threading.Event()
            result = future.result

            def wait():
                waiting.set()
                return result()

            with patch.object(future, "result", side_effect=wait):
                ai = pool.submit(e.read_story, self.key)
                try:
                    self.assertTrue(waiting.wait(2))
                finally:
                    finish.set()
                self.assertEqual(reader.result()["textId"], ai.result()["textId"])
        self.fetch.assert_called_once()

    def test_expiration_and_budget(self):
        view = self.read()
        with patch.object(
            pages.time, "monotonic", return_value=time.monotonic() + pages.LIFETIME + 1
        ):
            self.assertFalse(pages.opened_pages())
        with self.assertRaisesRegex(e.Problem, "过期"):
            e.read_story(dict(self.key, textId=view["textId"]))
        self.fetch.assert_called_once()
        self.server.pages.limit = 5
        self.read()
        self.assertEqual(self.server.pages.size, 0)
        self.assertFalse(pages.opened_pages())

    def test_recovered_network_error_does_not_hide_model_error(self):
        self.fetch.side_effect = [
            e.articles.Unavailable("来源连接或读取超时", 600),
            self.source,
        ]
        e.run_one(3)
        self.read()
        self.model.side_effect = [
            ValueError("invalid"),
            ValueError("invalid"),
            self.answer,
        ]
        self.assertIn("稍后重试", e.run_one(3)[0])
        self.assertIn("全文汇总", e.feed({})["items"][0]["brief"]["reason"])
        self.assertIn("等待", e.run_one(3)[0])
        with e.db() as c:
            c.execute("UPDATE briefs SET retry=1 WHERE retry>0")
        self.assertEqual(e.run_one(3)[0], "已读全文")
        self.assertEqual(self.fetch.call_count, 2)

    def test_long_notes_and_retry_only_bad_part(self):
        self.fetch.return_value = (
            "example.org",
            ("First part. " * 480) + "Correction.",
        )
        note = "中文" * 240
        self.model.side_effect = [
            {"facts": note},
            {"facts": ""},
            {"facts": "末段更正"},
            dict(self.answer, points=["要点"] * 7),
        ]
        r = e.read_story(self.key)
        calls = self.model.call_args_list
        self.assertEqual(r["parts"], 2)
        self.assertEqual([call.args[2]["part"] for call in calls[:-1]], [1, 2, 2])
        self.assertEqual(calls[-1].args[2]["articleSections"], [note, "末段更正"])
        self.assertTrue(calls[2].args[-1])
        self.assertEqual(len(r["points"]), 7)
        self.fetch.assert_called_once()

    def test_report_failed_stage(self):
        self.model.side_effect = ValueError("length")
        with self.assertRaisesRegex(
            e.Problem, "全文汇总重试后仍失败（模型已达输出上限）"
        ):
            e.read_story(self.key)
        self.assertEqual(self.model.call_count, 2)
        self.fetch.assert_called_once()

    def test_browser_and_paste_share_text_after_403(self):
        self.fetch.side_effect = e.articles.Unavailable(
            "example.org 限制客户端访问（HTTP 403）"
        )
        e.run_one(3)
        source = "Company signs a new supplier. " * 30
        item = dict(self.key, title=self.row["headline"])
        with patch.object(
            e.articles, "browser_copy", return_value=("example.org · 内置网页", source)
        ):
            view = e.articles.reader(dict(item, mode="browser"), e)
        self.assertEqual(e.run_one(3)[0], "已读全文")
        self.assertEqual(self.read(), view)
        self.assertEqual(self.model.call_args.args[2]["article"], source.strip())
        imported = e.articles.reader(
            dict(item, mode="paste", body=source + " Correction."), e
        )
        self.assertNotEqual(view["textId"], imported["textId"])
        self.assertEqual(self.read(), imported)
        self.assertTrue(e.read_story(dict(self.key, textId=imported["textId"]))["full"])
        self.assertEqual(self.model.call_args.args[2]["article"], imported["text"])
        self.fetch.assert_called_once()

    def test_deny_wrong_article_short_preview_and_unauthorized_navigation(self):
        with self.assertRaises(e.Problem):
            e.articles.reader(
                dict(
                    self.key,
                    mode="paste",
                    title=self.row["headline"],
                    body=self.row["summary"],
                ),
                e,
            )
        with self.assertRaises(e.Problem):
            e.articles.reader(
                dict(self.key, mode="paste", title="Other", body="Example. " * 80), e
            )
        with patch.object(e.articles, "public_address"), patch("subprocess.run") as run:
            run.return_value.returncode = 0
            run.return_value.stdout = b'{"heading":"different article","host":"example.org","body":"unrelated"}'
            with self.assertRaisesRegex(e.Problem, "不匹配"):
                e.articles.reader(
                    dict(
                        self.key,
                        mode="browser",
                        title=self.row["headline"],
                        url="https://other.example/",
                    ),
                    e,
                )
            self.assertEqual(
                run.call_args.kwargs["input"], (self.row["url"] + "\n").encode()
            )
        self.assertFalse(pages.opened_pages())
        self.model.assert_not_called()

    def test_token_allowance_for_news_only(self):
        with patch("requests.Session.post") as post:
            post.return_value.json.return_value = {
                "done": True,
                "message": {"content": "{}"},
            }
            for name, limit in [("facts", 2048), ("title", 2048), ("drivers", 1100)]:
                self.generate({name: {"type": "string"}}, "task", {}, False)
                options = post.call_args.kwargs["json"]["options"]
                self.assertEqual(options["num_ctx"], 8192)
                self.assertEqual(options["num_predict"], limit)

    def legacy403(self):
        self.fetch.side_effect = e.articles.Unavailable("来源限制访问（HTTP 403）")
        e.run_one(3)
        with e.db() as db:
            db.execute("UPDATE briefs SET body=json_set(body,'$.articleReader',3)")
        self.fetch.side_effect = None
        self.assertEqual(e.feed({})["auto"]["pending403"], 1)

    def test_recover_legacy_403_and_share_exact_text(self):
        self.legacy403()
        self.fetch.return_value = ("example.org · 后台网页", self.body)
        self.assertEqual(e.run_one(3)[0], "已读全文")
        view = self.read()
        self.assertEqual(self.model.call_args.args[2]["article"], view["text"])
        self.assertEqual(e.feed({})["auto"]["pending403"], 0)
        self.assertEqual(e.feed({})["items"][0]["brief"]["textId"], view["textId"])
        self.assertIn("等待", e.run_one(3)[0])
        self.assertEqual(self.fetch.call_count, 2)

    def test_repeat_denial_is_not_requeued(self):
        self.legacy403()
        self.fetch.side_effect = e.articles.Unavailable(
            "HTTP 403 · 发布方未提供公开网页"
        )
        self.assertEqual(e.run_one(3)[0], "仅译标题")
        self.assertEqual(e.feed({})["auto"]["pending403"], 0)
        self.assertIn("等待", e.run_one(3)[0])
        self.assertEqual(self.fetch.call_count, 2)
        self.model.assert_called_once()

    def test_manual_browser_after_reader_preserves_or_replaces_copy(self):
        before = self.read()
        item = dict(self.key, title=self.row["headline"], mode="browser")
        with patch.object(e.articles, "browser_copy", return_value=None):
            self.assertIsNone(e.articles.reader(item, e))
        self.assertEqual(self.read(), before)
        fresh = "Company signed a new deal last quarter. " * 18
        with patch.object(
            e.articles, "browser_copy", return_value=("example.org · 内置网页", fresh)
        ):
            imported = e.articles.reader(item, e)
        self.assertNotEqual(imported["textId"], before["textId"])
        self.assertEqual(self.read(), imported)
        result = e.read_story(dict(self.key, textId=imported["textId"]))
        self.assertTrue(result["full"])
        self.assertEqual(self.model.call_args.args[2]["article"], fresh.strip())
        self.fetch.assert_called_once()
