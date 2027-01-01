# Memnyx

*Persistent memory and a spine for Claude Code — formerly Claude Code Boilerplate.*

Persistent memory and session management for Claude Code, with a pluggable semantic-memory backend.

## What This Does

- **Layered memory**: Markdown files for fast, deterministic access + an optional semantic backend ([cognee](https://github.com/topoteretes/cognee) knowledge graphs or a [Wikibase](https://wikiba.se/) provenance graph) for semantic retrieval — pick one via `/setup-cognee` or `/setup-wikibase` (see `.claude/docs/memory-systems.md`)
- **Session management**: `/hello` loads context at start, `/bye` persists it at end
- **Lessons learned**: Captures mistakes, conventions, and patterns during session wrap-up
- **Skills lifecycle**: `/skills-manager` adds, updates, removes, and reviews skills based on lessons or requests
- **MCP health monitoring**: `/mcp-doctor` checks connectivity
- **Memnyx contributions**: `/contribute` generalizes project lessons; `/pull-contributions` integrates them back into Memnyx

## Quick Start

```bash
git clone https://github.com/MDGrey33/memnyx.git ~/src/memnyx
cd ~/src/memnyx
claude
# in the session: /setup-workspace init --workspace ~/workspace
# exit, then start all future sessions from ~/workspace
```

1. **Clone** to a path outside your workspace (sibling layout — see Skills Reference)
2. **Init** — `/setup-workspace init --workspace <path>` deploys skills, generates the layered `CLAUDE.md` (base + optional fork overlay + native `CLAUDE.local.md`), bootstraps identity
3. **Add projects** — from the workspace root: `/setup-workspace add-project <slug> --repo <path>` for a repo you cloned elsewhere (recommended over cloning into `projects/<slug>`), or `mkdir projects/<slug>` and `/setup-workspace add-project <slug>` for a fresh project
4. **Start working** — `/hello` to begin each session, `/bye` to end
5. **Semantic memory (optional)** — `/setup-cognee` or `/setup-wikibase` for semantic retrieval, after the workspace is verified end-to-end. See `.claude/docs/memory-systems.md` to choose a backend.

## Requirements

- [Claude Code](https://claude.ai/code) CLI

Semantic memory (optional): markdown memory works with no extra setup. For semantic retrieval, pick one backend — `/setup-cognee` (knowledge graph; detects your environment and installs Python, uv, Docker, and PostgreSQL as needed; supports OpenAI, Anthropic, and Ollama as the LLM backend) or `/setup-wikibase` (Wikidata-style graph with claim-level provenance). See `.claude/docs/memory-systems.md` for the trade-offs.

## Skills Reference


| Skill | Trigger | Purpose |
|-------|---------|---------|
| `/setup-workspace` | Manual | (v2) Workspace lifecycle: `init` (first-time setup, deploys skills/agents/docs, generates `CLAUDE.md`), `add-project <slug> [description] [--repo <path> \| --plain]` (scaffolds a project under `<workspace>/projects/<slug>/`, with `--repo` linked to a repo elsewhere, registers it — includes `CLAUDE.md`, memory files, and `docs/architecture.md` + `docs/conventions.md`), `migrate-project <slug> [--dry-run]` (optional: moves a project's notes out of its repo, when `projects/<slug>` is itself a link to that repo), `sync` (re-copies skills/agents/hook scripts from source clone, flags conflicts before overwrite; wires the compaction-safeguard hooks into `settings.json` and adds the permission entries new in this release). |
| `/project-registry` | Auto (via `/setup-workspace`) or manual | (v2) Manage the workspace project registry — `add` / `remove` / `update` / `list`. Single mutation point; other skills read the index file directly. |
| `/hello` | Manual | Start a new session — load context, check MCP health, recap last session |
| `/bye` | Manual | End the session — summarize work, capture lessons, persist memory |
| `/lessons` | Auto (via `/bye`) or manual | Capture lessons (default) OR `scan` recent session files / `scan --deep` raw JSONL for skill-change proposals |
| `/skills-manager` | Auto (via `/lessons`) or manual | Manage skills — add, update, remove, and review |
| `/mcp-doctor` | Auto (via `/hello`, `/setup-cognee`) or manual | Health check configured MCP servers — session mode by default; `--deep` for process-level diagnosis |
| `/collect-my-activity` | Manual | Collect user's daily activity from Slack, Jira, Confluence, GitHub, Drive |
| `/collect-team-activity` | Manual | Collect a team member's daily activity (leadership roles) |
| `/one-on-one-prep` | Manual | Synthesize a member's activity into 1:1 meeting prep |
| `/log` | Auto (via skills) | Append structured entry to agent log |
| `/todo` | Manual | Persistent task list that survives across sessions — staleness detection, priority decay, blocked detection. Markdown-only, no MCP dependency. Canonical file at `<workspace>/.claude/memory/todo/TODO.md`. |
| `/contribute` | Manual | Generalize a lesson and stage it in `<workspace>/contributions/` |
| `/pull-contributions` | Manual (from Memnyx repo) | Pull staged contributions from a project into Memnyx |
| `/setup-cognee` | Manual | Install and configure cognee-mcp on this machine (semantic-memory backend option) |
| `/setup-wikibase` | Manual | Install and configure a local Wikibase Suite — a Wikidata-style knowledge graph with claim-level provenance (alternative semantic-memory backend to cognee). See `.claude/docs/memory-systems.md`. |
| `/sanitizer` | Auto (via `/contribute`, `/pull-contributions`) or manual | Scrub files for secrets, PII, private context, tone risks before publish. `--check` mode for CI gates. |
| `/finance-controller` | Manual (weekly sweep) | Audit CLAUDE.md, skills, MCPs for cost and context efficiency. Reports + delegates; never edits directly. |
| `/claude-expert` | Manual | Reference for Claude Code surfaces (skills vs hooks vs subagents vs MCPs vs memory vs settings). Answers "where should this live" and routes to the doer skill. |
| `/claude-slash-commands` | Manual | Version-pinned reference for every built-in Claude Code slash (`/`) command — what each does, aliases, Skills/Workflows vs fixed built-ins — plus how to author custom `/commands` and the `/loop` vs `/schedule` breakdown. |
| `/claude-cli-flags` | Manual | Version-pinned reference for every Claude Code CLI flag, classified by interactive vs headless (`-p`) vs both, with canonical launch recipes per mode. |
| `/scribe` | Manual | Generate or maintain a project's Claude-facing docs (`CLAUDE.md`, `.claude/docs/*`, project-context, README) from verified facts. `--deep` adds per-subsystem `scribe-explorer` exploration plus an independent `scribe-verifier` pass; unconfirmed claims go to a hazards artifact. Packaged as a skills-directory plugin (`scribe@skills-dir`), bundling its two agents. |
| `/code-auditor` | Manual | Independent, adversarial code audit. `--review` judges a change and never scores; `--inspect` scores a repo into a ranked remediation plan. Owns security, test adequacy, corpus-wide duplication and expansion beyond the change; delegates the diff-scoped pass rather than reimplementing it. Read-only — reports, never fixes. Packaged as a skills-directory plugin (`code-auditor@skills-dir`), bundling its three read-only agents. |
| `/setup-auto-memory` | Manual | Wire in the optional auto-memory system (typed atomic files in `~/.claude/projects/<slug>/memory/`). See `auto-memory/README.md`. |
| `/setup-playwright-mcp` | Manual | Install and configure Playwright MCP for browser automation |
| `/setup-aws-mcp` | Manual | Install and configure the managed AWS MCP Server (via the `mcp-proxy-for-aws` stdio proxy) for read-only AWS access. Supersedes the deprecated `awslabs.aws-api-mcp-server`. |
| `/research` | Manual | Unified research with three depth modes — `--shallow` (single-pass parallel web search via the `research-expert` agent), `--standard` (decompose → parallel subagents → synthesize → cite-check), `--deep` (9-stage pipeline: breadth, depth, gap-fill, contradiction detection, theory, fact-check, tiered output). Replaces the former `deep-research-orchestrator`. |
| `/setup-voice` | Manual | Install a local, offline neural voice interface (macOS Apple Silicon) — mlx-whisper (STT) + Kokoro TTS wired into `voice-claude` / `vtranscribe` CLI scripts. No cloud APIs. |
| `/say-it` | Manual | Speak content aloud via Kokoro neural TTS (local, offline) |
| `/prepare-for-audio` | Auto (via `/say-it` and any voice-output channel) or manual | Shared TTS-ready text cleaner — strips markdown so a TTS engine never speaks "asterisk asterisk", and in voice mode drops emoji too. One cleaner reused by every channel that speaks text aloud. |
| `/humanise` | Manual | Rewrite text so it reads like a person wrote it, not an LLM — strips AI tells (em-dash overuse, "not just X, it's Y", rule-of-three, corporate diction, hedging, mechanical transitions) while preserving meaning. Register-aware (Slack, internal email, external email, formal doc, marketing); pairs a deterministic tell-detector script with a judgment-based rewrite. |
| `/linkedin-pitch-deflector` | Manual | Sweep unread LinkedIn DMs — deflect cold sales pitches, socially probe ambiguous openers, hand genuine threads back to you. Drives logged-in Chrome via the chrome-control MCP. |
| `/content-campaign` | Manual | Research places to promote content, stage posts under community rules, and monitor replies and removals with recurring checks. |
| `/agent-friendly-website` | Manual | Make a website easy for AI agents to find and read (`llms.txt`, Markdown copies, robots, sitemap, Markdown on request), find what text misses (films, diagrams, animations, pictures) and give it words, and check the live site with a bundled script. |
| `/cmux-control` | Manual | Deterministic playbook for controlling and introspecting cmux terminal tabs and the Claude Code sessions inside them — enumerate tabs, inject text/commands, read a tab's output, launch/drive a session, inspect Claude internals (turn-state, session id, transcript), and the always-on externally-streamable session pattern. |
| `/cmux-browse` | Manual | Drive a real web browser via cmux's built-in snapshot-driven browser automation — navigate, read via accessibility snapshots, click/fill/select forms, attach files, log in via cookies/profile import, screenshot, and submit. Use instead of a permission-gated browser MCP for autonomous form-fill work (job applications, ATS portals, dashboards). |
| `/google-script-deploy` | Called by other skills, or manual | Deploy an HTML file as a Google Apps Script web app with a stable URL — handles clasp install, auth, project creation, and in-place redeploys. Per-directory config in `clasp-projects.json`; no global state. |
| `/security-snapshot` | Manual (monthly or on demand) | Full security pipeline — AWS Inspector V2 + GitHub security alerts → cross-source correlation → self-contained HTML dashboard with trend history. Each run also writes a movement report: what moved since the last snapshot, the drivers behind it, and the remediation levers that would remove the most findings. Org/profile/region configured per-workspace in `scripts/config.local.json` (gitignored; overlays the committed template; first run prompts). Dated snapshots for delta tracking. |
| `/coordinated-integration-testing` | Automatic (core principle, not user-invocable) | Enforces coordinated integration testing on any system change — identify tool/hook/service dependencies before building, check what's actively running before testing, require all 4 test levels (unit/component/integration/system), and document results before declaring a change ready. |
| `/run-until-done` | Manual | Autonomous multi-step task loop — ASSESS/PLAN/EXECUTE/VERIFY/CHECK-COMPLETION each iteration, no mid-loop check-ins, state checkpointed to `<workspace>/memory/loop-state.md` so a compaction can resume, results dropped to `<workspace>/inbox/`. |
| `/second-opinion` | Manual | Dual-model review — runs a plan/architecture/security/strategy/code question past a second, independent model CLI (e.g. Codex) and synthesizes agreements, disagreements, and a recommended action. Requires a second-model CLI installed and authenticated separately from Claude. |

### Skill Chains

```text
/hello ──> /mcp-doctor (session mode)
/bye ──> /lessons ──> /skills-manager
/setup-cognee ──> /mcp-doctor
/setup-playwright-mcp ──> /mcp-doctor
/setup-aws-mcp ──> /mcp-doctor --deep (deep: server can't load until restart)
/contribute ──> /sanitizer (blocks staging on any finding)
/pull-contributions ──> /sanitizer --check (blocks pull on any finding)
/scribe ──> /sanitizer (blocks on findings in generated docs)
/code-auditor ──> built-in diff reviewer ──> /sanitizer (before a report leaves)
/sanitizer (manual, on any file/dir/glob)
```

Each skill works independently too. Use `/lessons "always use type hints"` or `/mcp-doctor` anytime.

## Agents

Specialist subagents in `.claude/agents/` (deployed + synced like skills):

| Agent | Purpose |
|-------|---------|
| `research-expert` | Parallel web-research specialist behind `/research` — gathers corroborated evidence from multiple independent sources and writes a self-contained report to keep the caller's context window small. |
| `memnyx-guardian` | Read-only guardian of Memnyx's spirit. Reviews open PRs (full code review + philosophy alignment + skill-table parity) and returns a clear, reasoned merge recommendation with staged review comments — it never posts or merges; a human approves. Run on request or on a recurring schedule. |

## Contributing Back to Memnyx

Lessons learned in individual projects can flow back to improve the shared Memnyx framework — without leaking project-specific details.

### Flow

```text
Project A                          Memnyx repo
─────────                          ───────────
/lessons "discovery"
  → .claude/memory/lessons-learned.md
/contribute
  → generalizes lesson
  → strips project details
  → writes to <workspace>/contributions/
                                   /pull-contributions <workspace>/contributions/
                                     → reads contributions
                                     → flags any leaked details
                                     → applies with user approval
                                     → marks as integrated
```

### How it works

1. **In your project**: Run `/contribute` (or `/contribute "the lesson"`) to generalize a lesson. Claude strips project names, paths, and domain terms, then writes a contribution file to `<workspace>/contributions/`.

2. **In the Memnyx repo**: Run `/pull-contributions /path/to/your/project` to review and integrate. Each contribution is shown individually for approval. No changes are made without explicit confirmation.

3. **Privacy by design**: The `/contribute` skill rewrites lessons to be project-agnostic before saving. The `/pull-contributions` skill flags any remaining project-specific details. Project-specific knowledge never leaves the project automatically.

## Memory Architecture

Three scopes keep knowledge organised by ownership:

| Scope | Location | Purpose |
|-------|----------|---------|
| Personal | `<workspace>/me/` | Identity, team roster, brag log, growth notes |
| Project | `<code root>/.claude/memory/` + `<notes root>/` | Process knowledge, domain context, working state |
| Contributions | `<workspace>/contributions/` | Generalised lessons staged for Memnyx |

### Personal workspace (`<workspace>/me/`)

Bootstrapped by `/setup-workspace init`, built up organically by `/bye`. Not in any git repo — personal to the engineer. `<workspace>` is wherever the user installed Memnyx (e.g., `~/workspace/`).

```text
<workspace>/me/
├── identity.md          # Role, domains, skills, timezone, platform IDs
├── team.md              # Direct reports and their platform IDs (leadership roles)
├── brag-log.md          # Accomplishments across all projects (append-only)
└── growth.md            # Improvement areas, self-assessment notes
```

### Project layout

Every project has two roots:

- **Notes root:** always `<workspace>/projects/<slug>`. Working state and skill outputs go here.
- **Code root:** holds the project's `CLAUDE.md`, `.claude/` and the code. Committed knowledge lives here.

They are the same folder for a project made in `projects/<slug>`; the notes are then gitignored. With `add-project <slug> --repo <path>`, the code root is the repo that the link `projects/<slug>/src` leads to, and the repo holds no notes. A `projects/<slug>` that is itself a link to a repo keeps working: both roots are that repo. `/setup-workspace migrate-project <slug>` moves such a project to the layout with `src`; that is optional, see [MIGRATION.md](MIGRATION.md#two-layouts-for-a-project-with-a-repo-elsewhere).

```text
<notes root>/
├── workstreams/           # Per-topic working context (gitignored)
├── sessions/active/       # Active session markers (gitignored)
├── sessions/              # Closed session narratives (gitignored)
├── collected/             # Raw collection outputs from skills (gitignored)
├── artifacts/             # Synthesised skill outputs (gitignored)
├── contributions/         # Staged Memnyx contributions (gitignored)
└── src                    # Link to the repo, only with --repo

<code root>/.claude/
├── memory/
│   ├── MEMORY.md              # Stable patterns, key decisions (always loaded)
│   ├── lessons-learned.md     # Raw lessons inbox (always loaded)
│   └── project-context.md     # Domain knowledge (always loaded)
├── docs/
│   ├── architecture.md        # Project architecture (on-demand)
│   └── conventions.md         # Code style and patterns (on-demand)
└── settings.json
```

**Markdown** is the primary store — always available, fast, deterministic.
**The semantic backend** (cognee or Wikibase, whichever you set up) is the optional enrichment layer — semantic search across accumulated knowledge. Skills degrade gracefully if none is configured. See `.claude/docs/memory-systems.md` to choose.

### Tracking a project's notes in git

The workspace's `.gitignore` ignores all of `projects/`. To track the notes of one project made with `--repo` in the workspace's own git repository, add this at the end of that file, with your slug for `<slug>`:

```gitignore
!/projects/
/projects/*

!/projects/<slug>/
!/projects/<slug>/**/
/projects/<slug>/src
/projects/<slug>/artifacts/sanitizer/
/projects/<slug>/artifacts/code-auditor/
/projects/<slug>/artifacts/content-campaign/
/projects/<slug>/artifacts/security-snapshot/
```

- Git cannot re-include anything below an ignored folder. So the first two lines open `projects/` and ignore each project in it instead. Every other project stays ignored.
- The `**/` line is needed because rules such as `artifacts/` match at any depth.
- `src` has no slash at the end: a rule with a slash does not match a link.
- The last four folders hold reports that can quote secrets or unpublished text. Keep them ignored.
- Git then tracks everything else in the notes folder too, such as session files and the hazards file of `/scribe` in `artifacts/scribe/`. These may hold private text. To ignore a folder, add a line for it like the last four.
- For another project, repeat only the lines after the empty line.

### How memory loads

Claude Code reads memory in two passes at session start:

1. **CLAUDE.md ancestor walk.** Every `CLAUDE.md` from cwd up to the filesystem root is loaded in full. `@<path>` imports inside any of those files expand recursively (up to 5 hops).

2. **Auto-memory.** The harness's own MEMORY.md at `~/.claude/projects/<slug>/memory/MEMORY.md` is loaded as text (first 200 lines or 25 KB, whichever is smaller). Topic files referenced inside it are NOT auto-loaded — Claude reads them on demand when relevant. See [Anthropic's memory docs](https://code.claude.com/docs/en/memory) for the full mechanism.

Workspace and project memory follow the same pattern as the harness: the workspace `CLAUDE.md` `@`-includes `<workspace>/.claude/memory/MEMORY.md`; each project's `CLAUDE.md` does the same at project scope. The index loads at session start; topic files referenced inside (`feedback_*.md`, `convention_*.md`, etc.) are read on demand. Engineers entering a project repo directly — without setting up the workspace — still get the project's curated memory index loaded automatically via the project's `CLAUDE.md` `@`-include.

Memnyx never redirects, wraps, or overrides the harness auto-memory. Two parallel layers: the harness carries per-user notes the harness writes; workspace and project memory carry curated patterns written by `/bye`. See [Optional: Auto-Memory System](#optional-auto-memory-system) below for the auto-memory layer's curation discipline and the `setup-auto-memory` skill that wires it in.

### Surviving context compaction

Claude Code can replace the earlier part of a conversation with a summary at any time. Two things keep work from being lost when it does:

- **A habit** (in `agent-guardrails.md`): decisions, open questions and anything waiting on someone go into the workstream ledger in the turn they arise, so the files, not the conversation, carry the session.
- **Hooks**, wired into `.claude/settings.json` by `/setup-workspace init` and `sync` (scripts in `.claude/hooks/memnyx/`): before compaction, they tell the summary what to keep and list this session's marker and ledger; after it, they save the summary under `<workspace>/artifacts/compaction-safeguard/log/` for review; on resume, they point the agent back at the marker and ledger. `/hello` records Claude Code's session id in the marker so the hooks can pick this session's marker out of several active ones. A status-line gauge shows how full the context is, installed only if no settings scope (workspace, local, or the user's `settings.json` in `$CLAUDE_CONFIG_DIR`, default `~/.claude`) has a status line already. Hook commands use `$CLAUDE_PROJECT_DIR`, so a committed `settings.json` works on every machine.
- **Limit:** Claude Code loads the workspace's `settings.json` only when it starts at the workspace root itself. A session started in a subfolder or in a project's own clone has no hooks, gauge or compaction log, unless the hooks are passed in with `--settings`. The habit still applies.

### Team & leadership features

For engineering managers, directors, and VPs — driven by `<workspace>/me/identity.md` (role) and `<workspace>/me/team.md` (direct reports):

- **`/collect-team-activity`** — collects a team member's daily activity from Slack (public and private channels the caller can see), Jira, Confluence, GitHub
- **`/one-on-one-prep`** — synthesizes collected activity into a structured 1:1 meeting agenda
- **`/collect-my-activity`** — works for any role, collects your own activity across all sources

## Optional: Auto-Memory System

For how the auto-memory layer loads alongside workspace and project memory, see [How memory loads](#how-memory-loads) above. This section covers the curation discipline and the `setup-auto-memory` skill that wires the opt-in package in.

Memnyx also ships an opt-in **auto-memory** package at `auto-memory/`. It complements the project-scope memory above with a user-scope, typed-atomic-file system that lives under `~/.claude/projects/<slug>/memory/` — the directory Claude Code's harness already manages per project.

The two layers serve different purposes: project memory holds curated repo knowledge shared with collaborators; auto-memory holds personal preferences and behavioral feedback that follow the user across projects.

To wire it in, run `/setup-auto-memory` from any project. It is gated, idempotent, and never touches the project-scope memory.

See `auto-memory/README.md` for the full description.

## Customization

### Which files to edit

| File | Purpose |
|------|---------|
| `CLAUDE.md` | Project name, description, conventions — Claude reads this every session |
| `.claude/docs/architecture.md` | Your project's architecture and structure |
| `.claude/docs/conventions.md` | Code style, patterns, and standards |
| `.claude/memory/project-context.md` | Domain-specific knowledge |
| `<workspace>/me/identity.md` | Your role, preferences, writing style (personal, not per-project) |

### Adding a new skill

1. Create `.claude/skills/your-skill/SKILL.md`
2. Follow the SKILL.md format (see existing skills for examples)
3. Add it to the skills table in `CLAUDE.md`

### Modifying memory structure

The memory files are plain markdown. Add new files or sections as needed. Update `/hello` and `/bye` skills if you add files they should read/write.

## License

Licensed under the [Apache License, Version 2.0](LICENSE). Redistributions must retain the [NOTICE](NOTICE) file.

A practical note for anyone running Memnyx inside an organization: the `/sanitizer` gate on upstream contributions is not just a privacy control — anything merged into this repo is licensed to all downstream users irrevocably. Scrub org-specific content before it crosses that boundary; removal after the fact deletes the file, not the grant.
