from datetime import UTC, datetime
import unittest
from research.news_intel import NewsEvent, event
from research.news_intel.adapters import SourceAdapter, SourceRegistry
class ContractsTests(unittest.TestCase):
    def test_legacy_wire_roundtrip_and_clamps_available(self):
        row = event({"headline":"  Earnings   beat  ","source":"Example","published":"2026-01-01T00:00:00Z","available":"2025-12-31T00:00:00Z","score":.4,"confidence":.8})
        self.assertEqual(row["headline"], "Earnings beat"); self.assertEqual(row["available"], row["published"]); self.assertEqual(NewsEvent.from_wire(row).to_wire(legacy=True), row)
    def test_aliases_and_stable_id(self):
        a=NewsEvent.from_wire({"title":"Headline","publisher":"Wire","pubDate":"2026-02-01T00:00:00+00:00","link":"https://example.test/a","ticker":"aapl","sentiment":"0.2","relevance":"0.5"}); b=NewsEvent.from_wire(a.to_wire())
        self.assertEqual(a.event_id,b.event_id); self.assertEqual(a.symbols,("AAPL",)); self.assertEqual(a.score,.2)
    def test_validation(self):
        with self.assertRaises(ValueError): NewsEvent("","x",datetime.now(UTC),datetime.now(UTC))
        with self.assertRaises(ValueError): NewsEvent("x","x",datetime.now(UTC),datetime.now(UTC),score=2)
    def test_registry_and_normalize(self):
        class Adapter(SourceAdapter):
            name="demo"
            def can_handle(self,url): return url.startswith("https://demo")
            def fetch(self,symbol=None,*,since=None,now=None): return [{"headline":"x","source":"demo","published":"2026-01-01T00:00:00Z"}]
        reg=SourceRegistry([Adapter()]); self.assertEqual(reg.get("DEMO").name,"demo"); self.assertEqual(len(reg.matching("https://demo/x")),1); self.assertEqual(reg.get("demo").collect("AAPL")[0].symbols,("AAPL",))
if __name__ == "__main__": unittest.main()
