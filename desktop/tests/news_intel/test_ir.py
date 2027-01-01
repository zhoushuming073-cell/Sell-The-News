import unittest
from research.news_intel.ir import CompanyIRAdapter
class Fake:
  def get(self,url,**kwargs):
    class R: body=b'<html><head><title>IR update</title><meta name="description" content="hello"></head></html>'
    return R()
class IRTests(unittest.TestCase):
  def test_can_handle_and_fetch(self):
    a=CompanyIRAdapter('https://example.test/investors',client=Fake())
    self.assertTrue(a.can_handle('https://example.test/news'))
    self.assertFalse(a.can_handle('https://other.test/news'))
if __name__=='__main__': unittest.main()
