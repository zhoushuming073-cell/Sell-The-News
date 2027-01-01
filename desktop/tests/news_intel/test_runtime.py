import asyncio, unittest
from research.news_intel import AsyncNewsRuntime, SourceAdapter, SourceRegistry
class Adapter(SourceAdapter):
    def __init__(self,name,delay=0,fail=False): super().__init__(source_name=name); self.delay,self.fail=delay,fail
    def can_handle(self,url): return True
    async def fetch(self,symbol=None,**kwargs):
        await asyncio.sleep(self.delay)
        if self.fail: raise RuntimeError("boom")
        return [{"headline":self.name,"source":self.name,"published":"2026-01-01T00:00:00Z","available":"2026-01-01T00:00:00Z"}]
class RuntimeTests(unittest.TestCase):
    def test_collects_async_and_isolates_failure(self):
        result=AsyncNewsRuntime(SourceRegistry([Adapter("ok"),Adapter("bad",fail=True)])).run_sync("AAPL"); self.assertEqual(len(result.events),1); self.assertEqual(len(result.errors),1)
    def test_timeout(self): self.assertTrue(AsyncNewsRuntime([Adapter("slow",delay=.05)],timeout=.001).run_sync().sources[0].timed_out)
if __name__ == "__main__": unittest.main()
