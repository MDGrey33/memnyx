# Worked example: LysRev (lysrev.com, December 2026)

LysRev is a one-page story site (React, TypeScript, Vite, static files on S3 behind CloudFront): a scrolling story
about a multi-session AI agent, a drawing of its parts, a short film and a blueprint page. It was tuned for agents in
two waves after one QA pass, each wave a reviewed release.

## What the first look found

A plain fetch of the page returned the title and the opening quote: the story existed only after JavaScript ran. Every
agent address (`/llms.txt`, `/robots.txt`, `/sitemap.xml`) and a made-up page answered 403 with an XML error from the
storage bucket. The page had `noindex` left over from its private preview, no `h1`, no description and no link-preview
tags.

## Wave 1: static files only, no change at the CDN

- The whole story as text inside the HTML's app root at build time, replaced by the app on start (no visual change).
- `index.md` and `blueprint.md`, `llms.txt`, `llms-full.txt`, `robots.txt` (allow all, names the sitemap),
  `sitemap.xml`, JSON-LD, description, canonical, Markdown alternate, Open Graph with a preview image, all generated
  from the content files by one build plugin.
- One `h1`, a footer with "For AI agents", keyboard order fixed. `noindex` removed: it had been added while the site
  was only on a private link, no decision kept it, and the owner had since put the site on its public address and
  asked for it to be easy for agents to navigate (the architecture it followed counts agents that index and cite
  among its readers).
- Agent check: 55 of 55 story pieces in the page's HTML and through `llms.txt`'s links (1 of 55 before).

## Wave 2: what text missed, and the CDN step

- After the owner asked "is there anything we have there that cannot be served as MD that an agent wouldn't be able
  to understand": `diagram.md` (the drawing in words, from its own data), `film-transcript.md` (43 spoken lines with
  times, 40 on-screen notes, and the limit of how the times were made), the animated scene described, "On the
  drawing" lines, `og:image:alt`. See [what text misses](markdown-gaps.md).
- Planned at the CDN, as a recorded step separate from the release: a CloudFront Function that answers Markdown for
  `Accept: text/markdown` from a fixed table of pages and adds `Link`/`Vary`, and a real 404 page (bucket list access
  for the distribution plus an error response mapping to `/404.html`).
- Built and then cut: the `/.well-known/` discovery files. Nobody had asked for them, the site offers no protocol,
  and the earlier architecture had placed them later; a 404 there is a plain answer too.

## Choices and why

- Left out: RSS (no dated items), API catalogue and OpenAPI (no API), WebMCP (read-only site; tools needed browser
  flags), search (two pages), Web Bot Auth (named in the spec, not built there either).
- Training crawlers: allowed, with no `Content-Signal`, following the owner's earlier choice for another site; put
  to the owner as their call.
- Pre-render over server rendering: no new runtime, static hosting kept.

## As seen live on 11 Dec 2026, 16:21-16:53 Riga, while the CDN step was going in

`llms.txt`, `llms-full.txt`, every page's `.md`, `diagram.md`, `film-transcript.md`, `robots.txt`, `sitemap.xml` and the
preview image answered 200 with their types, and every link in `llms.txt` answered as listed. A made-up page answered
403 with XML at 16:21 and 404 with the site's page at 16:25. `Accept: text/markdown` on `/` returned HTML with no `Link`
header at 16:25, and Markdown, with `Link` (alternate, describedby) and `Vary: Accept`, at 16:53, in both rounds. Run
the check again for today's state.
