import unittest
from datetime import UTC, datetime, timedelta
from research.news_intel.content import clean_text, canonical_url, deduplicate
from research.news_intel.scoring import score_text, aggregate_events
class ContentScoringTests(unittest.TestCase):
 def test_clean_and_canonical(self):
  self.assertEqual(clean_text('<script>x</script><p>Hello&nbsp; world</p>'),'Hello world'); self.assertEqual(canonical_url('HTTPS://EXAMPLE.TEST/a/?utm_source=x&x=1'),'https://example.test/a?x=1')
 def test_dedupe(self):
  row={'headline':'Beat','source':'x','published':'2026-01-01T00:00:00Z','available':'2026-01-01T00:00:00Z','url':'https://x.test/a?utm_source=z'}
  self.assertEqual(len(deduplicate([row,row])),1)
 def test_score_and_aggregate(self):
  self.assertGreater(score_text('earnings beat, strong growth')[0],0)
  now=datetime(2026,1,2,tzinfo=UTC); row={'headline':'Results beat','source':'x','published':'2026-01-01T12:00:00Z','available':'2026-01-01T12:00:00Z'}
  out=aggregate_events([row],at=now); self.assertGreater(out['score'],0)
if __name__=='__main__': unittest.main()
