"""Tests for check_site.py: python3 -m unittest discover -s scripts (from the skill folder)."""
import functools
import http.server
import os
import tempfile
import threading
import unittest

import check_site


class ParseLinks(unittest.TestCase):
    def test_balanced_parentheses_kept_whole(self):
        links = check_site.parse_llms_links('- [Docs](https://example.com/Guide_(overview).md): the guide\n')
        self.assertEqual([l['url'] for l in links], ['https://example.com/Guide_(overview).md'])

    def test_plain_links_and_title(self):
        text = '# Site\n\n- [A](https://example.com/a.md)\n- [B](https://example.com/b.md "B title"): b\n'
        self.assertEqual([l['url'] for l in check_site.parse_llms_links(text)],
                         ['https://example.com/a.md', 'https://example.com/b.md'])

    def test_unbalanced_link_reported_uncheckable(self):
        links = check_site.parse_llms_links('- [Broken](https://example.com/x_(y.md\n')
        self.assertEqual(len(links), 1)
        self.assertIsNone(links[0]['url'])
        self.assertIn('cannot check', links[0]['note'])


class OgImage(unittest.TestCase):
    def test_content_before_property(self):
        html = '<html><head><meta content="https://example.com/og.png" property="og:image"></head></html>'
        self.assertEqual(check_site.find_og_image(html), 'https://example.com/og.png')

    def test_property_first_and_single_quotes(self):
        html = "<meta property='og:image' content='https://example.com/p.png'>"
        self.assertEqual(check_site.find_og_image(html), 'https://example.com/p.png')

    def test_missing(self):
        self.assertIsNone(check_site.find_og_image('<html><head><title>x</title></head></html>'))


class AgainstALocalSite(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.TemporaryDirectory()
        d = cls.dir.name
        files = {
            'llms.txt': '# T\n\n> t\n\n- [Guide](BASE/Guide_(overview).md)\n- [Gone](BASE/gone.md)\n',
            'Guide_(overview).md': '# Guide\n',
            'index.md': '# Home\n',
            'index.html': '<html><head><meta content="BASE/og.png" property="og:image"></head><body>Hi</body></html>',
            'og.png': 'png',
        }
        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=d)
        handler.log_message = lambda *a: None
        cls.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), handler)
        cls.base = 'http://127.0.0.1:%d' % cls.server.server_address[1]
        for name, body in files.items():
            with open(os.path.join(d, name), 'w') as f:
                f.write(body.replace('BASE', cls.base))
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.rows = check_site.check(cls.base)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.dir.cleanup()

    def row(self, what):
        found = [r for r in self.rows if r[0] == what]
        self.assertTrue(found, 'no row for %r in %r' % (what, self.rows))
        return found[0]

    def test_listed_link_with_parentheses_fetched_as_listed(self):
        self.assertEqual(self.row(self.base + '/Guide_(overview).md')[1], 200)

    def test_missing_listed_link_shows_404(self):
        self.assertEqual(self.row(self.base + '/gone.md')[1], 404)

    def test_og_image_checked(self):
        self.assertEqual(self.row('og:image ' + self.base + '/og.png')[1], 200)

    def test_made_up_page_is_checked(self):
        made_up = [r for r in self.rows if r[0].startswith('/no-such-page-')]
        self.assertEqual(len(made_up), 1)
        self.assertEqual(made_up[0][1], 404)

    def test_accept_rounds_report_types(self):
        rounds = [r for r in self.rows if r[0].startswith('Accept: ')]
        self.assertEqual(len(rounds), 4)
        self.assertTrue(all(r[2].startswith('text/html') for r in rounds))


if __name__ == '__main__':
    unittest.main()
