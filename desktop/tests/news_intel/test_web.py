import unittest
from research.news_intel.web import parse_sitemap, extract_page
class WebTests(unittest.TestCase):
    def test_sitemap(self):
        payload=b'''<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><sitemap><loc>/news.xml</loc></sitemap></sitemapindex>'''
        pages,nested=parse_sitemap(payload,base_url='https://example.test/root.xml'); self.assertEqual(pages,[]); self.assertEqual(nested,['https://example.test/news.xml'])
        pages,nested=parse_sitemap(b'<urlset><url><loc>https://example.test/a</loc></url></urlset>'); self.assertEqual(pages,['https://example.test/a'])
    def test_extract_metadata_and_canonical(self):
        html=b'<html><head><title> Foo  News </title><link rel="canonical" href="/story"><meta property="article:published_time" content="2026-01-01T12:00:00Z"><meta name="description" content="Summary"></head></html>'
        e=extract_page(html,url='https://example.test/x',source='Example',symbol='aapl'); self.assertEqual(e.headline,'Foo News'); self.assertEqual(e.source_url,'https://example.test/story'); self.assertEqual(e.symbols,('AAPL',)); self.assertEqual(e.published_at.year,2026)
if __name__=='__main__': unittest.main()
