import unittest
from research.news_intel.dynamic import DynamicPageAdapter
class Backend:
    def render(self, url, timeout_ms=0):
        return '<html><head><title>Dynamic headline</title><meta property="article:published_time" content="2026-01-01T00:00:00Z"></head></html>'
class PublicClient:
    class Robots:
        @staticmethod
        def allowed(url): return True
    robots = Robots()
    @staticmethod
    def _validate(url): return None
class DynamicTests(unittest.TestCase):
    def test_mock_backend(self):
        a=DynamicPageAdapter(['https://example.test/news'], backend=Backend(), client=PublicClient())
        rows=list(a.fetch('AAPL')); self.assertEqual(len(rows),1); self.assertEqual(rows[0].symbols, ('AAPL',))
    def test_blocks_auth_and_http(self):
        a=DynamicPageAdapter(['https://example.test/login','http://example.test/x'], backend=Backend())
        self.assertEqual(list(a.fetch()),[])
if __name__=='__main__': unittest.main()
