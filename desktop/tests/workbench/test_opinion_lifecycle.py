import sys
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'research' / 'integrated'))
from common import Store
import memory
T0='2026-01-01T00:00:00+00:00'; T1='2026-01-02T00:00:00+00:00'; T2='2026-01-03T00:00:00+00:00'
class OpinionLifecycle(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.s=Store(self.tmp.name); self.addCleanup(self.s.db.close); memory.setup(self.s)
    def test_expiry_closes_active_and_history_remains(self):
        eid=memory.add_episode(self.s,entity_key='AAA',episode_type='view',body={'thesis':'up'},available_at=T0,expires_at=T1,invalid_when={'price_below':90})
        self.assertEqual(memory.episodes(self.s,entity_key='AAA',as_of=T0)[0]['status'],'active')
        self.assertEqual(memory.expire_episodes(self.s,T2),1)
        row=memory.episodes(self.s,entity_key='AAA',as_of=T2,include_closed=True)[0]
        self.assertEqual(row['status'],'expired'); self.assertEqual(row['closed_reason'],'expires_at'); self.assertEqual(row['invalid_when'],{'price_below':90})
    def test_settle_and_invalidate_preserve_outcome(self):
        e1=memory.add_episode(self.s,entity_key='AAA',episode_type='view',body={'x':1},available_at=T0)
        memory.settle_episode(self.s,e1,{'hit':True},at=T1)
        self.assertEqual(memory.episodes(self.s,entity_key='AAA',as_of=T2)[0]['status'],'settled')
        e2=memory.add_episode(self.s,entity_key='AAA',episode_type='view',body={'x':2},available_at=T1)
        memory.invalidate_episode(self.s,e2,at=T2,reason='evidence_changed')
        rows=memory.episodes(self.s,entity_key='AAA',as_of=T2,include_closed=True)
        self.assertEqual(rows[0]['closed_reason'],'evidence_changed'); self.assertEqual(rows[0]['status'],'expired')
    def test_invalid_status_rejected(self):
        with self.assertRaises(ValueError):
            memory.add_episode(self.s,entity_key='AAA',episode_type='view',body={},available_at=T0,status='unknown')
if __name__=='__main__': unittest.main()
