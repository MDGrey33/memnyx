# The requirement list

Contents: reading the page; finding the pages; saying what the site offers; policy for AI crawlers; for people too;
usually left out.

The list combines Salih Güler's spec (AWS Builder Center, 22 Jul 2026), the llms.txt proposal (llmstxt.org v2.1) and
what the Loose Neurons and LysRev builds added. For each item: what to build, how to tell it holds, and when to leave it
out. Write your decision for every item, including the ones you leave out, with a one-line reason.

## Reading the page (most value)

| Item | Build | It holds when | Leave out when |
|---|---|---|---|
| The page's text in its HTML | When the site renders text with JavaScript, put the same text into the HTML at build time (pre-render into the app's root; the app replaces it on start). Server rendering also works but adds a server | `curl` of the page returns every heading, paragraph, caption and link the visitor sees | The HTML already carries it |
| A Markdown copy of every page | `page.md` beside `page.html`; `index.md` for `/`. Same content, no navigation chrome, links absolute on the site's public address (one build setting, also used by `llms.txt`, the sitemap and canonical; ask for it when unknown, not a preview or local address) | Each `.md` answers 200 `text/markdown` and carries the page's whole text | Never for a content page |
| One heading (`h1`) per page, landmarks, alt text | A real `h1` (it can be visually hidden), `main`, `nav`, `footer`; alt text on every picture that carries meaning | The accessibility tree names them; alt text says what the picture shows | |
| Markdown on request | When a request's `Accept` prefers `text/markdown`, answer the page's `.md` (a CDN function or middleware rewriting the request path, from a fixed table of known pages) | `curl -H 'Accept: text/markdown'` returns Markdown; a browser `Accept` returns HTML, both twice, in both orders | Static hosting with no edge logic and no budget for it: the `.md` files and the `alternate` links still cover most agents |
| `Link` and `Vary` headers | `Link: <url>; rel="canonical"`, `<url.md>; rel="alternate"; type="text/markdown"`, `</llms.txt>; rel="describedby"`; `Vary: Accept` when negotiating | `curl -I` shows them on HTML answers | `service-desc` only when the site has an API description |

## Finding the pages

| Item | Build | It holds when | Leave out when |
|---|---|---|---|
| `llms.txt` | Generated from content at build time, in the llmstxt.org format: `# Site name`, a `>` one-paragraph summary, then `##` sections of `[name](url): what it holds` lines pointing at the Markdown copies | Every link answers 200 exactly as listed, on the live address | |
| `llms-full.txt` | Every page's Markdown in one file, linked from `llms.txt` | Its text equals the `.md` files joined | A very large site: link per-section files instead |
| `robots.txt` | Allows what the owner allows and names the sitemap | 200 `text/plain` | |
| `sitemap.xml` | Every page and every Markdown file agents should read | Each `<loc>` answers 200 | |
| A real 404 | A missing address answers status 404 with a short page that links home and to `llms.txt` | A made-up address answers 404, not 403 or 200 | |
| `rel="alternate"` links in the HTML head | One per Markdown file that belongs to the page | The head lists them | |

## Saying what the site offers

| Item | Build | It holds when | Leave out when |
|---|---|---|---|
| JSON-LD | `WebSite` / `Article` / `Organization` as fits, on every page | Parses as JSON; type and URL right | |
| A short "For AI agents" note on the page | Where the agent files are and what may be used | Linked from the footer | |
| `/.well-known/` discovery files (agent-readiness, skills index, WebMCP, MCP server card) | Static JSON that says plainly what is and isn't offered, so agents stop probing | Each parses and is true | The site offers no protocol and nobody asked for them: a 404 at those addresses is also a plain answer. LysRev built them and cut them for this reason |
| API catalogue and OpenAPI | Only for a site with an API | | No API: `llms.txt` is the catalogue |
| WebMCP tools, MCP server | Only for a site where agents act (book, buy, search a catalogue) | | A read-only site: the Markdown covers reading |
| "Unavailable" answers for OAuth, commerce protocols, DNS-AID | Only alongside the discovery files above | | Left out with them |
| Web Bot Auth | Salih's spec names it without building it | | Usually left out |

## Policy for AI crawlers (the owner decides)

| Item | Options | Default to propose |
|---|---|---|
| Training crawlers in `robots.txt` (GPTBot, CCBot, Google-Extended, ClaudeBot, anthropic-ai) | Allow all; or allow search and user-directed bots and disallow training crawlers (Salih's spec) | The owner's earlier choice for their other sites if there is one; otherwise ask |
| `Content-Signal` header (`search=yes, ai-input=yes, ai-train=no`) | Send it or not; goes with the choice above | Same as the choice above |
| `noindex` (search and answer engines indexing the pages) | Keep it, or remove it, by the owner's intent. Find where an existing one came from (its commit, a decision record, the owner's words): one kept on purpose stays; one left over from a preview that a later decision superseded may go, with that decision named. Being public, or being asked to be agent-friendly, does not by itself decide indexing | Keep what is there and ask, naming where it came from and what indexing would change |

## For people too (agents and people share these)

| Item | Build | It holds when |
|---|---|---|
| Title, description, canonical, Open Graph with an image and `og:image:alt` | In every page's head | A shared link shows a card; the image has words |
| Responsive, no sideways scroll | A `viewport` meta tag; check phone, tablet and desktop sizes in the browser engines people use | No overflow at 390-1440 px wide |
| Speed on a slow phone | First content and main content within the project's web targets | Measured on a simulated slow phone, and once on a real one |
| Keyboard order and a footer | The main actions come first; tap targets at least 44 px | Tab order and sizes checked in a browser |
| Every internal link works; no third-party script before a tap | Embeds and booking widgets load when tapped | Each internal link answers 200; the first load makes no third-party request |

## Usually left out

RSS (no dated items), search (a few pages), an API catalogue (no API), WebMCP and MCP (read-only site). Revisit each
when the site gains what it serves: articles, many pages, an API, actions.
