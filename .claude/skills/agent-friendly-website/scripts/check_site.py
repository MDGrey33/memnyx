#!/usr/bin/env python3
"""Receiving-edge check of a site's agent files, as an agent without scripts meets them.

Usage: python3 check_site.py https://example.com
Prints one tab-separated row per check: what, HTTP status, content type, note. It reports what answered; reading the
rows (is this right for the site?) is yours. Standard library only.
"""
import html.parser
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

AGENT_FILES = ['/', '/llms.txt', '/llms-full.txt', '/robots.txt', '/sitemap.xml', '/index.md']
BROWSER_ACCEPT = 'text/html,application/xhtml+xml'
HEADERS_SHOWN = ('link', 'vary', 'content-signal')


def parse_llms_links(text):
    """Return one dict per Markdown link in llms.txt: {"raw", "url" (None when uncheckable), "note"}.

    The URL runs to the parenthesis that balances the one opening it, so a URL holding "(...)" stays whole; an
    optional quoted title after the URL is dropped. A link whose parentheses never balance is reported, not guessed.
    """
    links = []
    for m in re.finditer(r'\[[^\]]*\]\(', text):
        start = m.end()
        depth, i = 1, start
        while i < len(text) and text[i] != '\n':
            if text[i] == '(':
                depth += 1
            elif text[i] == ')':
                depth -= 1
                if depth == 0:
                    break
            i += 1
        if depth != 0:
            raw = text[m.start():i]
            links.append({'raw': raw, 'url': None, 'note': 'cannot check: parentheses do not close'})
            continue
        target = text[start:i].strip()
        target = re.sub(r'\s+("[^"]*"|\'[^\']*\')$', '', target)
        if target.startswith('<') and target.endswith('>'):
            target = target[1:-1]
        links.append({'raw': text[m.start():i + 1], 'url': target, 'note': ''})
    return links


class _OgImage(html.parser.HTMLParser):
    def __init__(self):
        super().__init__()
        self.url = None

    def handle_starttag(self, tag, attrs):
        if tag != 'meta' or self.url is not None:
            return
        a = {k.lower(): (v or '') for k, v in attrs}
        if (a.get('property') or a.get('name') or '').lower() == 'og:image' and a.get('content'):
            self.url = a['content'].strip()


def find_og_image(html_text):
    """Return the og:image URL in a page's head, or None."""
    p = _OgImage()
    p.feed(html_text)
    return p.url


def _fetch(url, accept=None, method='GET'):
    req = urllib.request.Request(url, method=method, headers={'User-Agent': 'agent-friendly-check/1'})
    if accept:
        req.add_header('Accept', accept)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.headers, r.read()
    except urllib.error.HTTPError as e:
        with e:
            return e.code, e.headers, e.read()
    except (urllib.error.URLError, OSError) as e:
        return None, {}, str(e).encode()


def _type(headers):
    return (headers.get('Content-Type') if headers else None) or ''


def check(base, fetch=None):
    """Run every check against base; return rows of (what, status, content_type, note)."""
    fetch = fetch or _fetch
    base = base.rstrip('/')
    rows = []
    bodies = {}
    made_up = '/no-such-page-%s' % os.urandom(4).hex()
    for path in AGENT_FILES + [made_up]:
        status, headers, body = fetch(base + path)
        bodies[path] = body
        rows.append((path, status, _type(headers), ''))
    llms = bodies.get('/llms.txt') or b''
    for link in parse_llms_links(llms.decode('utf-8', 'replace')):
        if link['url'] is None:
            rows.append((link['raw'], None, '', link['note']))
            continue
        url = urllib.parse.urljoin(base + '/llms.txt', link['url'])
        status, headers, _ = fetch(url)
        rows.append((url, status, _type(headers), 'as listed' if url == link['url'] else 'relative, resolved'))
    og = find_og_image((bodies.get('/') or b'').decode('utf-8', 'replace'))
    if og is None:
        rows.append(('og:image', None, '', 'none in the page head'))
    else:
        url = urllib.parse.urljoin(base + '/', og)
        status, headers, _ = fetch(url)
        rows.append(('og:image ' + url, status, _type(headers), ''))
    for accept in ['text/markdown', BROWSER_ACCEPT, 'text/markdown', BROWSER_ACCEPT]:
        status, headers, _ = fetch(base + '/', accept=accept)
        rows.append(('Accept: ' + accept, status, _type(headers), ''))
    status, headers, _ = fetch(base + '/', accept=BROWSER_ACCEPT)
    shown = ['%s: %s' % (h, headers.get(h)) for h in HEADERS_SHOWN if headers and headers.get(h)]
    rows.append(('headers on /', status, _type(headers), '; '.join(shown) or 'no Link, Vary or Content-Signal'))
    return rows


def main(argv):
    if len(argv) != 2:
        print(__doc__.strip().splitlines()[2], file=sys.stderr)
        return 2
    for row in check(argv[1]):
        print('\t'.join('' if x is None else str(x) for x in row))
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv))
