# Verify at the receiving edge

Run the check against the live address after each release, and once before you start (step 1 of the flow) to see what
an agent gets today. A preview host proves the files exist there, not that the links in `llms.txt` work as listed: run
it on the real address. Before the site has one, build a scratch copy with the address set to a local test server's
and check that; it shows the files and their links, and the live run still follows the release.

```sh
python3 scripts/check_site.py https://example.com    # from this skill's folder; Python 3 standard library only
```

It prints one row per check (what, status, content type, note): `/`, `/llms.txt`, `/llms-full.txt`, `/robots.txt`,
`/sitemap.xml`, `/index.md` and a made-up page; every link in `llms.txt` exactly as listed (a URL holding parentheses
stays whole; a link whose parentheses never close is printed as "cannot check" instead of being guessed); the
`og:image` in the page head, in any attribute order ("none in the page head" when missing); `/` with `Accept:
text/markdown` and with a browser's `Accept`, twice each in turn (a cache mix-up shows as the wrong type in the second
round); and the `Link`, `Vary` and `Content-Signal` headers on the HTML answer. Its tests: `python3 -m unittest
test_check_site` in `scripts/`.

What to look for: every agent file 200 with a text type (`text/plain`, `text/markdown`, `application/xml` or
`text/xml` for the sitemap); the made-up page 404 (not 403 or 200); each listed link 200; `text/markdown` only for the
Markdown requests, `text/html` for the browser ones, in both rounds; `Link` (and `Vary: Accept` when negotiating) on
the HTML. Rows for what you decided not to build will show it missing: say so rather than call it a failure. Reading
the rows is yours; the script only reports what answered.

## The page's own text, without scripts

Take the text pieces a visitor sees (headings, paragraphs, captions, link labels) from the site's content source, not
from the rendered page. Fetch the page with `curl` and count how many pieces appear in it; then fetch only the files
`llms.txt` lists, as listed, and count again. Both counts should be all of them. A small script that does this is
worth keeping in the project's tests (LysRev's reader found 1 of 55 pieces before the fix and 55 of 55 after).

## In a browser too

The text put into the HTML for agents must not flash for people. Look at first paint and after start in each engine
people use (Chromium, Firefox, WebKit for Safari) at phone and desktop sizes, with page errors and console errors
recorded. Check the keyboard order and that the page is no wider than the screen.

## What the checks don't show

A plain fetch is the nearest thing to an agent, not any particular agent. Whether a given AI product reads `llms.txt`
or sends `Accept: text/markdown` is up to that product; say which you tried. A link-preview card is only shown by the
app that unfurls it; the tags existing is not the card appearing.
