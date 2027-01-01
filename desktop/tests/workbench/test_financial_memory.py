import sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'research' / 'integrated'))
import agent_factors as af
import memory
from common import Store
AT='2026-05-01T16:00:00+00:00'; FUTURE='2026-05-02T16:00:00+00:00'
class FinancialMemory(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.s=Store(self.tmp.name); self.addCleanup(self.s.db.close); memory.setup(self.s)
    def add_fact(self, period, available=AT, revenue=100, income=20, operating=25):
        memory.add_fact(self.s, entity_type='symbol', entity_key='AAA', fact_type='sec_fundamentals',
            value={'form':'10-Q','period':period,'prior_period':str(int(period[:4])-1)+period[4:],
                   'metrics':{'revenue':revenue,'income':income,'operating':operating},
                   'prior_metrics':{'revenue':revenue-10,'income':income-5,'operating':operating-5}},
            valid_from=period, available_at=available, source='SEC', confidence=.8)
    def test_trend_contains_period_series_and_score(self):
        self.add_fact('2025-03-31'); self.add_fact('2026-03-31', revenue=130, income=30, operating=35)
        trend=af.financial_trend(self.s,'AAA',AT)
        self.assertEqual(trend['periods'],['2025-03-31','2026-03-31']); self.assertIn('revenue',trend['metrics'])
        self.assertIn('yoy',trend['growth']['revenue'][0]); self.assertGreater(trend['score'],0); self.assertEqual(trend['direction'],'改善')
        self.assertIsNotNone(trend['memory_fact_id'])
    def test_future_fact_is_hidden(self):
        self.add_fact('2025-03-31'); self.add_fact('2026-03-31', available=FUTURE, revenue=20, income=2, operating=2)
        trend=af.financial_trend(self.s,'AAA',AT)
        self.assertEqual(trend['periods'],['2025-03-31']); self.assertGreater(trend['score'],0); self.assertEqual(trend['direction'],'改善')
    def test_trend_fact_is_pit_visible(self):
        self.add_fact('2025-03-31'); self.add_fact('2026-03-31'); trend=af.financial_trend(self.s,'AAA',AT)
        rows=memory.facts(self.s,entity_type='symbol',entity_key='AAA',fact_type='sec_financial_trend',as_of=AT)
        self.assertEqual(len(rows),1); self.assertEqual(rows[0]['id'],trend['memory_fact_id'])
        self.assertEqual(memory.facts(self.s,entity_type='symbol',entity_key='AAA',fact_type='sec_financial_trend',as_of='2026-01-01T00:00:00+00:00'),[])
if __name__=='__main__': unittest.main()
