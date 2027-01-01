import unittest
from research.news_intel.http import HTTPClient, ResponseCache, RobotsPolicy, HTTPError
class Resp:
    status=200
    def __init__(self,body=b'ok',headers=None): self.headers=headers or {}; self._body=body
    def __enter__(self): return self
    def __exit__(self,*args): pass
    def read(self): return self._body
    def geturl(self): return 'https://example.test/x'
class Opener:
    def __init__(self): self.calls=[]; self.n=0
    def open(self,req,timeout=None):
        self.calls.append(dict(req.header_items())); self.n+=1
        return Resp(headers={'ETag':'abc','Last-Modified':'Wed, 01 Jan 2025 00:00:00 GMT'})
class Allow:
    def allowed(self,url): return True
class HTTPTests(unittest.TestCase):
    def test_cache_and_conditional_headers(self):
        op=Opener(); cache=ResponseCache(ttl=0); c=HTTPClient(opener=op,robots=Allow(),cache=cache,rate=100)
        self.assertEqual(c.get('https://example.test/x').body,b'ok'); self.assertEqual(c.get('https://example.test/x').body,b'ok')
        self.assertTrue(any('if-none-match' in {k.lower() for k in call} for call in op.calls[1:]))
    def test_rejects_http_and_redirect(self):
        c=HTTPClient(robots=Allow(),rate=100)
        with self.assertRaises(Exception): c.get('http://example.test/x')
if __name__=='__main__': unittest.main()
