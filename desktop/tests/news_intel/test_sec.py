import unittest, json
from datetime import UTC, datetime
from research.news_intel.sec import SECAdapter, parse_submissions
PAYLOAD={"filings":{"recent":{"accessionNumber":["0000123456-26-000001","0000123456-26-000002"],"filingDate":["2026-01-02","2026-01-03"],"acceptanceDateTime":["2026-01-02T15:00:00.000Z","2026-01-03T15:00:00.000Z"],"form":["8-K","OTHER"],"primaryDocument":["x8k.htm","x.txt"],"primaryDocDescription":["Current report","Other"],"items":["2.02",""],"reportDate":["2025-12-31",""]}}}
class SecTests(unittest.TestCase):
    def test_parse_submissions(self):
        rows=parse_submissions(PAYLOAD,cik='123456',symbol='AAPL',available_at=datetime(2026,1,4,tzinfo=UTC))
        self.assertEqual(len(rows),1); self.assertEqual(rows[0].symbols,('AAPL',)); self.assertIn('/Archives/edgar/data/123456/000012345626000001/x8k.htm', rows[0].source_url); self.assertEqual(rows[0].metadata['form'],'8-K')
    def test_requires_contact(self):
        with self.assertRaises(ValueError): SECAdapter('123456')
    def test_can_handle(self):
        a=SECAdapter('123456',contact='research@example.test'); self.assertTrue(a.can_handle('https://data.sec.gov/submissions/CIK0000123456.json')); self.assertFalse(a.can_handle('https://example.test/x'))
if __name__=='__main__': unittest.main()
