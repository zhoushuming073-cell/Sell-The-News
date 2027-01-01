import unittest
from datetime import UTC, datetime
from research.news_intel.rss import parse_feed
class RSSTests(unittest.TestCase):
    def test_rss_and_atom(self):
        xml='''<rss><channel><item><title>$AAPL beats estimates</title><pubDate>Thu, 01 Jan 2026 12:00:00 GMT</pubDate><link>/story</link><description>Strong quarter</description></item></channel></rss>'''
        rows=parse_feed(xml,source='Feed',feed_url='https://example.test/rss',symbols={'AAPL':'Apple'})
        self.assertEqual(len(rows),1); self.assertEqual(rows[0].symbols,('AAPL',)); self.assertTrue(rows[0].source_url.endswith('/story'))
        atom='<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Headline</title><id>x</id><updated>2026-01-01T12:00:00Z</updated><link href="https://example.test/a"/></entry></feed>'
        self.assertEqual(parse_feed(atom,source='A')[0].headline,'Headline')
if __name__=='__main__': unittest.main()
