---
name: agent-friendly-website
description: Make a website easy for AI agents to find, read and understand, and check what an agent reading only text would miss (films, diagrams, animations, pictures). Use when asked to make a site agent-friendly, agent-ready or readable by AI, to add llms.txt or Markdown copies, or to check what agents can't get from a site.
---

# Make a website agent-friendly

An agent reading a website fetches it over plain HTTP, usually without running scripts, and works from text. A site is
agent-friendly when that agent can find every page, read all of its meaning as text from as few fetches as possible,
and learn plainly what the site does not offer. People should see no change except fixes. Worked example throughout:
[LysRev](references/lysrev-example.md), a one-page React story site tuned this way in December 2026.

## The flow

1. **See the site as an agent does first.** Fetch each page with no scripts (`curl`), read what text comes back, and
   probe the usual agent addresses (`/llms.txt`, `/robots.txt`, `/sitemap.xml`, a made-up page, `Accept:
   text/markdown`). Write down what answers and how. On LysRev the first fetch returned the title and one quote; the
   whole story only existed after the JavaScript ran. That one finding mattered more than every agent file.
2. **Go through the full requirement list** in [requirements](references/requirements.md). For each item decide:
   build, already holds, or leave out, and write the reason in one line. Leave out what the site has no use for (an
   API catalogue for a site with no API, RSS for a site with no dated items, search for two pages); say so rather than
   building an empty file. Put the owner's policy choices to the owner (whether search engines may index the site, whether AI
   training crawlers may read it) with a default, instead of choosing for them.
3. **Make every page's meaning reachable as text from one source.** Generate the page text in the HTML, the Markdown
   copies, `llms.txt`, `llms-full.txt` and the sitemap from the same content files in the same build, so a new page or
   chapter reaches all of them with no extra step. Generators only reformat content; they do not write new meaning.
4. **Check what the Markdown still misses** with [what text misses](references/markdown-gaps.md): the film, the
   diagram, animated scenes, pictures, details shown on hover or tap, the link-preview image. Give each one words
   (a transcript, the diagram in words, a scene description, alt text) and say plainly what you left out and why.
5. **Verify at the receiving edge**, on the live address, with `scripts/check_site.py` as [verify](references/verify.md) says: plain fetches of
   every file exactly as `llms.txt` lists it, Markdown on request twice in both orders, a real 404, and the page's
   own text counted against its content. A local build passing is not the live site working.

## Things to keep in mind

- Build in waves, most value first: text in the page and Markdown copies before headers at the CDN, and those before
  discovery files for protocols the site doesn't run.
- Anything served differently by request header (Markdown on `Accept`) is a caching risk: the Markdown answer must
  never be cached for a browser or the reverse. Rewrite on the request so the cache key differs, then check it live.
- Keep the people's experience unchanged: the text put into the HTML for agents is replaced by the app when it
  starts; check first paint in each browser engine for a flash of it.
- Say what each check covered. "The agent check passes" on a preview host says the files exist there, not that the
  links in `llms.txt` work as listed on the real address.
- Before publishing anything about the site or these files, check them for secrets and private details.

## Sources

Salih Güler, "Building an agent-friendly personal website with specs" (AWS Builder Center, 22 Jul 2026) and "Making
my personal website callable for AI agents with WebMCP" (same site); the llms.txt proposal, llmstxt.org (v2.1);
the Loose Neurons and LysRev builds that applied them.
