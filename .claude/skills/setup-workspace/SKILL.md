---
name: setup-workspace
description: Initialise a workspace, register projects under it, move a linked project's notes out of its repo, or sync upstream changes. Single entry point for workspace lifecycle.
user_invocable: true
args: |
  Pick a mode based on user intent:
  - `init --workspace <path> [--source <path>] [--dry-run]` — first-time workspace setup. Run from inside the cloned boilerplate folder; pass `--workspace` to point at the target. `--source` defaults to cwd when cwd is a v2 boilerplate; pass it explicitly only when running from elsewhere. `--dry-run` previews what would be created/skipped without writing anything.
  - `add-project <slug> [description] [--repo <path> | --plain] [--dry-run]` — scaffold a project under `<workspace>/projects/<slug>/` and register it via `/project-registry add`. `--repo` is for a repo that lives elsewhere: the notes stay in the workspace. `--plain` says that the project has no repo elsewhere, although its folder has no `CLAUDE.md` and holds notes, or a link `src` to a folder without a `CLAUDE.md`. Run from the workspace root.
  - `migrate-project <slug> [--dry-run]` — optional: move a project from the older layout, where `projects/<slug>` is itself a link to a repo and the notes lie in that repo, to the layout that `add-project --repo` makes. Run from the workspace root, with `--dry-run` first.
  - `sync` — pull upstream skill/agent updates from source. Diff-detects local changes and asks before overwriting.
---

# /setup-workspace

Owns workspace lifecycle: `init` (first-time setup), `add-project` (register a project), `migrate-project` (move a linked project's notes out of its repo), and `sync` (update from source).

## Model Selection

See `.claude/skills/_shared/MODEL_SELECTION.md` (in your workspace) for full policy.

- **Default model:** Sonnet — the sync plan review and the one-time legacy-`CLAUDE.md` split are judgment work
- **Deterministic parts:** init, add-project, migrate-project, sync planning and apply, launcher generation — scripts, not LLM calls
- **Promote to Opus when:** never — no decision here is architectural
- **Demote to Haiku when:** running `init` or `add-project` with confirmed paths — the scripts do the work and the agent only relays the summary

## Workspace conventions

- **Sibling layout.** The boilerplate source clone and the workspace live at sibling paths — for example, `~/src/memnyx/` and `~/workspace/`. Source must NOT live inside the workspace, and the workspace must NOT live inside the source. `init` refuses if the layout is wrong.
- **Init runs once from the source clone.** After init, the user works from the workspace; the source clone stays around for `/setup-workspace sync` (upstream updates).
- **Workspace = `cwd` for `add-project`, `migrate-project`, `sync`, and ongoing work.**
- Per v2 design principles: skills, agents, identity, brag log, MCP server configs, and the project registry all live in the workspace.

## `init --workspace <path> [--source <path>]`

First-time workspace setup.

### Why init runs from the source clone

Before init, the workspace's `.claude/skills/` is empty — `/setup-workspace` doesn't exist there yet. So init is invoked from a Claude session started inside the cloned boilerplate, where the skill is already present. Init then deploys the skill (and everything else) into the target workspace. After init, the user starts fresh sessions from the workspace.

### Invocation

```
cd ~/src/memnyx          # or wherever you cloned it
claude
/setup-workspace init --workspace ~/workspace
```

`--source` defaults to cwd. Pass `--source <path>` only when running from somewhere other than the source clone.

A v2 boilerplate is identified by the marker file `.claude/skills/setup-workspace/templates/workspace-CLAUDE.md.tmpl`. `init` refuses if cwd is not a v2 boilerplate and `--source` is not provided.

### Prerequisites

- The boilerplate cloned to a folder OUTSIDE the intended workspace (e.g., `~/src/memnyx/`).
- The target workspace folder need not exist — init creates it (missing parents included).
- Confirm workspace and source paths with the user before invoking the script (the agent reads the values from script output and asks).

### Dry run

Pass `--dry-run` to preview what init would do without writing anything. The script prints the same created/skipped summary, prefixed with `[DRY RUN]`. Useful when the user wants to verify the plan before committing. The agent should default to running `--dry-run` first when paths haven't been confirmed, then re-run without it.

### Behavior

The init action is **idempotent**. Re-running is safe:
- Skills, agents, the hook scripts in `.claude/hooks/memnyx/` (a folder Memnyx owns; your own scripts elsewhere in `.claude/hooks/` are never touched), and `agent-guardrails.md` are **overwritten** from source (always fresh — these are upstream-owned).
- Other docs (`architecture.md`, `conventions.md`, `cognee-usage.md`, etc.) are deployed only if missing in the workspace (templates, evolved by the user after init).
- `CLAUDE.md` (base) is generated from the template only if missing; `CLAUDE.fork.md` (fork overlay) is deployed only if missing and only when the source is a fork; `CLAUDE.local.md` (native local overlay) is seeded only if missing. `MEMORY.md`, `lessons-learned.md`, `project-context.md`, `me/*.md`, `.gitignore`, `settings.json` are likewise deployed only if missing — never overwritten.
- **Fork overlay source of truth.** A fork's `CLAUDE.fork.md` content is authored at the **fork's repo root** (`<source>/CLAUDE.fork.md`) — deliberately outside `.claude/skills/`, which sync overwrites wholesale, so fork content is never clobbered by a skill sync. The bundled `templates/CLAUDE.fork.md.tmpl` is only a **bootstrap stub**: init/sync render the repo-root file when it exists and fall back to the stub only for a fork that has not authored one yet (`fork_overlay_source` resolves this precedence, shared by init, sync, and the base `@`-include so they never disagree).
- **Compaction safeguard.** `settings.json` gets three Memnyx-owned hook entries that run `.claude/hooks/memnyx/compaction.sh` (before compaction, after it, and on resume). The commands use `$CLAUDE_PROJECT_DIR`, never a machine path, so a committed `settings.json` works on every machine. An entry is Memnyx's only if its command is exactly one Memnyx generates; a wrapper around the script is the user's and is left alone. Duplicates of Memnyx's own entries, or ones under the wrong matcher, are removed. The context-gauge `statusLine` is added only if no scope sets one (`settings.json`, `settings.local.json`, and the user's `settings.json` in `$CLAUDE_CONFIG_DIR`, default `~/.claude`). Nothing else in `settings.json` is changed or removed, and the file is written (atomically, non-ASCII kept) only when an entry is added or removed. A malformed or symlinked `settings.json` is skipped and reported; a `compaction.sh` also wired in `settings.local.json` is reported, not edited, since both copies would fire. Shared with sync (`scripts/_hooks.py`).
- **Permissions.** Skills come to depend on new allow entries, and a sub-agent cannot answer a permission prompt. So init and sync add an allow entry to `settings.json` only when it is new in this release: shipped in the source's `.claude/settings.json` but not in the record of every entry offered at an earlier init or sync (`.claude/.memnyx-allow-shipped.json`). The record only grows, so a sync from an older source clone forgets nothing, and an entry the user removed stays removed. A record that exists but cannot be read stops the step, with a message; it is never taken for no record. A retired entry leaves the record, so a release that ships it again offers it again. A workspace with no record yet treats every missing shipped entry as new this once, and the plan says so. Every entry to be added is listed in the plan and again on apply. Nothing is ever removed: entries Memnyx has retired are listed with the reason in the source's `.claude/settings.retired.json`, and when one is found in `settings.json` or `settings.local.json`, sync prints it with the reason and asks the user to check nothing of theirs relies on it before deleting it by hand. Same skip rules and writer as the hooks (`scripts/_allow.py`). Whoever removes an entry from the shipped `settings.json` adds it, with a reason, to `settings.retired.json`.
- `<workspace>/shell/memnyx.sh` (the `mmn` launcher) is a **derived, per-machine artifact** — overwritten on every init and sync, and kept out of git (it can hold this machine's absolute workspace path). The starter `.gitignore` ignores it for newly created workspaces only: `.gitignore` is deployed only if missing, and nothing untracks a file a workspace already commits, so an existing workspace untracks it itself (`git rm --cached shell/memnyx.sh`) and runs `sync`. The user's shell profile is edited only with explicit consent, and only via an idempotent managed block (a one-time `.memnyx-backup` of the profile is saved before the first edit).

### Steps

1. **Resolve workspace and source.** `--workspace` is required; `--source` defaults to cwd when cwd is a v2 boilerplate. The script validates the sibling layout (refuses if source and workspace overlap) and prints both paths — confirm with the user before proceeding.
2. **Create scaffolding** (idempotent):
   - At workspace root: `workstreams/`, `sessions/active/`, `artifacts/`, `me/`.
   - Under `.claude/`: `memory/`, `skills/`, `agents/`, `docs/`.
3. **Deploy from source:**
   - `<source>/.claude/skills/*` → `<workspace>/.claude/skills/` (overwrite).
   - `<source>/.claude/agents/*` → `<workspace>/.claude/agents/` (overwrite, if source has agents).
   - `<source>/.claude/docs/agent-guardrails.md` → `<workspace>/.claude/docs/agent-guardrails.md` (overwrite).
   - Other `<source>/.claude/docs/*` → `<workspace>/.claude/docs/` (deploy only if missing — these are templates).
4. **Generate the layered `<workspace>/CLAUDE.md`** (skip if exists): render `templates/workspace-CLAUDE.md.tmpl`, substituting `{{fork_overlay_include}}` with an `@CLAUDE.fork.md` include when the source is a fork that provides an overlay (git-provenance check), else nothing. Then deploy `CLAUDE.fork.md` from the fork's overlay source — repo-root `<source>/CLAUDE.fork.md` preferred, bootstrap stub as fallback (forks only; skip if exists) — and seed `CLAUDE.local.md` (skip if exists). `CLAUDE.local.md` loads natively alongside `CLAUDE.md`, so it is never `@`-included. **Two guards on the overlays:** if an existing `CLAUDE.md` is a legacy monolith (lacks the `## Layered overlays` marker) — or is unreadable / not valid UTF-8 — both overlays are **held** (skipped with a reason) until the user runs the one-time split, so init never orphans a fork overlay the base does not include nor duplicates Conventions into the local seed. And any layer destination that is a **symlink is refused** before writing (it could redirect the write outside the workspace) — remove the symlink and re-run. The same two guards apply on `sync --apply-all`.
5. **Deploy starter files** (skip if exists):
   - `<workspace>/.claude/memory/MEMORY.md` — empty header.
   - `<workspace>/.claude/memory/lessons-learned.md` — empty header.
   - `<workspace>/.claude/memory/project-context.md` — workspace-level domain context template (user fills in).
   - `<workspace>/me/identity.md` — placeholder profile (user fills in).
   - `<workspace>/me/brag-log.md` — empty header.
   - `<workspace>/me/growth.md` — empty header.
   - `<workspace>/.gitignore` — gitignores per-engineer working state.
6. **Settings.json:** copy from source only if `<workspace>/.claude/settings.json` is missing. If exists, skip with a note suggesting `/setup-workspace sync` for future updates. Either way, then wire the compaction-safeguard hooks into it and add the permission entries new in this release (see *Behavior*).
7. **Print summary:** what was created, what was skipped, and suggested next steps (`/setup-workspace add-project`, `/setup-cognee`).
8. **Offer to wire the shell launcher (consent-gated).** `init.py` has already written `<workspace>/shell/memnyx.sh` (the `mmn` command — see *Shell launcher* below); that file is safe and unconditional. The only thing left is **editing the user's shell profile so it sources that file** — which `init.py` deliberately does NOT do. Show the user the detected profile and the managed `source` block, ask for explicit consent, and only then run `launcher.py --wire-profile`. If they decline, the block is theirs to add by hand. Offer this; never wire a profile silently.

### Implementation

The init action is delegated to `scripts/init.py`:

```
python3 .claude/skills/setup-workspace/scripts/init.py --workspace <path> [--source <path>] [--dry-run]
```

When run from cwd = source clone (the recommended flow), the relative path above works. From elsewhere, use the absolute path to the script in the source. `init.py` writes `<workspace>/shell/memnyx.sh` itself (step 8) — so the launcher always exists after init, no separate write step needed.

Only the profile wiring is a separate, consent-gated call (step 8). After the user consents:

```
python3 .claude/skills/setup-workspace/scripts/launcher.py --workspace <path> --wire-profile [--profile <path>] [--shell <name>]
```

`--profile` overrides shell-based detection — use it when the user's setup differs (e.g. macOS login bash that reads `~/.bash_profile`, not `~/.bashrc`). Run with `--dry-run` first to preview the exact profile edit.

## `add-project <slug> [description] [--repo <path> | --plain]`

Scaffold a project under `<workspace>/projects/<slug>/` and register it via `/project-registry add`.

A project has a notes root and a code root, as defined in `<workspace>/.claude/docs/agent-guardrails.md`. The notes root is always `<workspace>/projects/<slug>`. The code root holds `CLAUDE.md`, `.claude/` and the code. It is the same folder, or, with `--repo`, the repo that the link `projects/<slug>/src` leads to.

### Inputs

- `<slug>` — required. Lowercase + hyphens; must start with a letter. Same shape as `/project-registry add`.
- `<description>` — optional one-line. Stored on the registry entry and substituted into the project's `CLAUDE.md`.
- `--repo <path>` — the project's repo, when it lives elsewhere. Makes `projects/<slug>` a real folder for the notes, with a link `src` to the repo. The repo gets the starter files and `CLAUDE.md`, but no notes folders and no ignore rules. Later runs need no `--repo`, except on a computer where the link is not there yet or leads nowhere: `--repo` makes it again. If the link leads to a folder without a `CLAUDE.md`, a run with neither option writes nothing, says where the link leads and offers both. Refused when `projects/<slug>` is itself a link or already holds a project of its own (`CLAUDE.md`, `.claude` or `.git`).
- `--plain` — the project has no repo elsewhere, although `projects/<slug>` has no `CLAUDE.md` and holds notes, or a link `src` to a folder without a `CLAUDE.md`. Nothing is written where `src` leads. Cannot be combined with `--repo`.

### Prerequisites

- `cwd = workspace`. The user is at the workspace root.
- **Fresh project, all in one folder:** the user creates the folder first.
  ```
  mkdir <workspace>/projects/<slug>
  /setup-workspace add-project <slug>
  ```
- **The project has a repo:** the user clones it outside the workspace. `add-project` creates `projects/<slug>` and the link.
  ```
  /setup-workspace add-project <slug> --repo /path/to/repo
  ```
  Recommend this over cloning a repo directly into `projects/<slug>`. The notes then stay out of the repo, and removing the clone does not remove them.
- **`projects/<slug>` is itself a link to a repo, made earlier:** this keeps working, without `--repo`. To move the notes out of the repo, use `migrate-project`; that is optional. Both roots are that repo, so the notes are in the repo, ignored by git. If the link was deleted, make it again with `ln -s <repo> <workspace>/projects/<slug>`, not with `--repo`, which would leave the old notes behind in the repo.

### When the repo is missing

The repo counts as missing when the link to it leads nowhere, or when `projects/<slug>` holds notes but no `CLAUDE.md`, `.git` or `.claude`, and no link to a repo (a second computer, for example). A folder with a `CLAUDE.md` of its own is always a plain project.

When the repo is missing, `add-project` writes nothing and prints why and how to repair it: usually clone the repo and run `add-project <slug> --repo <path>`, or use `--plain` if there is no repo elsewhere. Pass those lines on to the user as printed. `sync` skips such a project, says so, and goes on with the rest. `mmn <slug>` refuses to start.

### Dry run

Pass `--dry-run` to preview what would be created/skipped/patched without writing anything. Particularly useful with an existing repo: confirms whether its `CLAUDE.md` would be preserved as-is or surgically patched, and, when the notes are in the repo, which gitignore patterns would be appended.

### Behavior

The action is **idempotent**. Re-running is safe:
- Existing starter files (`MEMORY.md`, `lessons-learned.md`, `project-context.md`, `settings.json`) are preserved — never overwritten.
- A pre-existing `CLAUDE.md` (typical for an existing repo that already has its own) is never regenerated or overwritten. If it already has the `@.claude/memory/MEMORY.md` include, it's left untouched. If not, the `## Memory` section is surgically appended from the template — the rest of the file is preserved verbatim. Re-running is safe: the include-marker check means the section is never appended twice.
- `.gitignore` is created fresh if missing, or appended in-place with only the patterns it lacks (line-by-line check). With the repo elsewhere it is not touched: the notes are not in the repo.
- `/project-registry add` is skipped when the slug is already registered.

### Steps

1. **Pre-flight checks:**
   - cwd looks like a v2 workspace (has `.claude/skills/setup-workspace/`).
   - slug matches `^[a-z][a-z0-9-]*$`.
   - `<workspace>/projects/<slug>/` exists, or `--repo` names an existing folder.
   - The repo is not missing (without `--repo` or `--plain`).
   - Without `--repo` or `--plain`: a `src` link does not lead to a folder without a `CLAUDE.md`.
2. **Create directories** (skip if exists): `workstreams/`, `sessions/active/`, `artifacts/` in the notes root, `.claude/memory/` in the code root. With `--repo`, first the project folder and its `src` link.
3. **Write starter files** in the code root (skip if exists):
   - `.claude/memory/MEMORY.md` — empty header.
   - `.claude/memory/lessons-learned.md` — empty header.
   - `.claude/memory/project-context.md` — project-level domain context template (user fills in: business domain, users, constraints, what "done" looks like).
   - `.claude/settings.json` — empty `{}`. Project-level allowlists evolve here as the project's needs surface; user-specific layers go into `settings.local.json` (gitignored).
4. **Generate or patch `CLAUDE.md`** in the code root from `templates/project-CLAUDE.md.tmpl` with `{{project_name}}` and `{{description}}` substituted.
   - No existing file → generate the full template.
   - Existing file, already has `@.claude/memory/MEMORY.md` → skip, untouched.
   - Existing file, missing the include → surgically append just the template's `## Memory` section (extracted up to its next heading) to the end of the file. Everything already in the file is preserved verbatim.
5. **Update `.gitignore`** in the project folder, unless the repo is elsewhere: append `workstreams/`, `sessions/`, `collected/`, `artifacts/`, `contributions/`. Idempotent — line-by-line check; only missing patterns are added.
6. **Register via `/project-registry add`** — the registry receives `<slug> [description]`. Skipped when the slug is already registered.
7. **Print summary:** what was created, what was patched, what was skipped.

### Why `collected/` and `contributions/` aren't scaffolded

These dirs are created by their owning skills on first use (mirrors the `init` pattern at the workspace level). Pre-creating empty dirs pollutes `git status` until something actually lands in them; deferring keeps the project clean until the dir is actually needed.

### Implementation

The add-project action is delegated to `scripts/add_project.py`:

```
python3 .claude/skills/setup-workspace/scripts/add_project.py <slug> [description] [--repo <path> | --plain] [--dry-run]
```

The script handles validation, idempotent scaffolding, template substitution, and the registry call. Output goes to stdout in human-readable form.

## `migrate-project <slug> [--dry-run]`

Move one project from the older linked layout to the new one. This is optional: the older layout keeps working.

- **Older layout:** `projects/<slug>` is itself a link to a repo. The notes lie in that repo, ignored by its git.
- **New layout:** `projects/<slug>` is a real folder, the notes root. A link `src` in it leads to the repo, the code root.

### When to use

- The user wants the notes out of the repo, so that removing or re-cloning the repo does not remove them.
- Not for a project that was made with `add-project --repo`: it is in the new layout already, and the command says so.
- Never run it on your own initiative. The user decides, one project at a time.

### Steps

1. Ask the user to close all other sessions on the project. A session that is open without a marker cannot be detected. If this session is bound to the project, close it with `/bye` first, and run the command from a session that is not.
2. Run with `--dry-run`. It makes all checks, writes nothing and prints where the backup would be and each move with both full paths. Show the user the list.
3. When the user agrees, run it without `--dry-run`. It makes the backup, moves the notes and prints the same list as done.
4. Tell the user where the backup is, and pass on the printed `diff -rq` command that compares it with the notes.
5. Pass on what it says to do next: start sessions with `mmn <slug>` or from the workspace; and if the repo's `CLAUDE.md` says that the notes are at the project root, correct that line in the repo.

### What it does

It moves `artifacts/`, `workstreams/`, `sessions/`, `collected/` and `contributions/`, those that exist, with one rename each. The originals are what moves; before that, they are copied to a backup. Nothing else in the repo changes (not `.gitignore`, not `CLAUDE.md`), nor does the registry.

While it works, `projects/` holds `.<slug>.new` and then `.<slug>.old`. Do not touch them by hand:

- If a step fails or the user presses Ctrl-C, everything is put back, and the command says what failed.
- If a run was killed, run the same command again. Until then `add-project <slug>` refuses. It finishes the clean-up if everything had been moved. Else it puts everything back and starts again. It says which it did.
- If putting back fails too, or `projects/` is in a state that the command does not know, it moves nothing more and lists where each notes folder is now. Show the user that list, and let the user decide. Never delete, overwrite or merge a notes folder to get past this: a lost note cannot be brought back.

### The backup

After all checks and before the first move, the command copies the notes folders to `projects/.<slug>.backup-<date and time>` and compares the content of the copy with the notes. If the copy fails or differs, nothing is moved. A project without notes folders gets no backup.

- The backup is as private as the notes. Never commit, share or upload it.
- The user deletes it, when they no longer need it. No command changes or deletes a finished backup. Do not delete one on your own initiative. Each run that gets as far as moving makes a new one, so there can be several.
- There is no option to go back. The user does that by hand, with the steps under "Go back by hand" in `MIGRATION.md`, in the source clone (its path is in `.claude/.source`). The backup lacks notes written after the move, so the notes folders themselves go back, not the backup.
- The `diff -rq` command reports the link `src` as the only difference until the notes change. It follows links, so it also reports a link in the notes that leads nowhere.
- `projects/.<slug>.unfinished-<date and time>` is a copy that a stopped run left, usually a killed one. It is no backup, and later runs do not use or remove it. The next complete run names it, so that the user can delete it.

### What it refuses

It lists all reasons that apply in one run, and changes nothing. Pass them on as printed. It stops when:

- `projects/<slug>` is not there or is not a link, or the link leads nowhere or to something that is not a folder.
- The repo has no `CLAUDE.md`. Run `add-project <slug>` first.
- There is a marker in the project's `sessions/active/`. It looks again after the backup, just before the move, and also stops if a notes folder was made meanwhile. Close that session with `/bye`, or remove the marker if the session is long gone. No option skips this. Ask the user before removing a marker.
- The repo's git tracks a file in a notes folder, also if git spells a part of the path in another letter case or Unicode form than the disk. Stop tracking the files first, on a branch (the message has the `git rm -r --cached` command; add an ignore rule); they stay on disk. Then stay on that branch until the notes have moved: switching branches or pulling in the repo before that can delete or overwrite them, as git treats them as its own on one side and as ignored on the other. The command never runs these git commands itself.
- Git cannot say whether it tracks such files. A repo folder that is in no git repository is fine.
- A notes folder is itself a link, or holds a relative link that leads out of it, which would break.
- A notes folder holds a named pipe, a socket or a device: it cannot be copied for the backup.
- The repo, or a notes folder in it, is on another disk than the workspace's `projects/`.
- Another entry in `projects/` leads to the same repo: its notes would disappear.
- The repo is the workspace itself: sessions of the workspace keep their notes there, and would no longer find them.
- Another `migrate-project` is running in this workspace.

An absolute link does not stop it. After the move it lists each link in the notes and in `projects/` that worked before and no longer does: pass the list on, for the user to correct. It does not look for links elsewhere that lead into the notes, such as one in the repo's `docs/`.

### Implementation

```
python3 .claude/skills/setup-workspace/scripts/migrate_project.py <slug> [--dry-run]
```

## `sync`

Update upstream-owned content in the workspace from the source clone, and surface any new starter files (memory entries, identity templates, etc.) that have been added to Memnyx since init. Conservative — detects local changes and asks for consent before overwriting.

### When to use

After the user pulls upstream changes into the source clone (e.g., `cd ~/src/memnyx && git pull`) and wants those changes reflected in the workspace.

### Inputs

- `--workspace <path>` — required. The target workspace.
- `--source <path>` — optional. Defaults to the path stored in `<workspace>/.claude/.source` by `init`. Pass explicitly only if the source clone has moved or if `.source` is missing.

### Behavior

Walks three surfaces and reports them in separate sections:

1. **Upstream-owned content** — `.claude/skills/**`, `.claude/agents/**`, `.claude/hooks/memnyx/**`, `.claude/docs/agent-guardrails.md`. Bucketed as `unchanged`, `update`, `new`, `local-only`. `update` and `new` are actionable; `local-only` is never touched.
2. **Starter files** — `templates/starters/workspace/**` mapped to workspace paths plus, for each registered project, `templates/starters/project/**` mapped to paths in the project's code root. A project whose repo is missing, or whose `src` link leads to a folder without a `CLAUDE.md`, is skipped and reported. Bucketed the same way but the `update` bucket is **suppressed** — it surfaces as `divergent` (informational only). Starters are user-evolved after init; sync never offers to overwrite a workspace copy that has diverged.
3. **CLAUDE.md layers** (reconciled only on `--apply-all`) — the base `CLAUDE.md` is regenerated from its template and the `CLAUDE.fork.md` overlay from the fork's overlay source (repo-root `<source>/CLAUDE.fork.md` preferred, bootstrap stub as fallback); both are upstream-/fork-owned. `CLAUDE.local.md` is seeded only if missing and never overwritten (user-owned). Two guards hold all three layers: if the source's git origin can't be classified (canonical vs fork), or the base is a legacy monolith lacking the `## Layered overlays` marker, the layers are left untouched.
4. **Compaction-safeguard hooks in `settings.json`** (applied only on `--apply-all`; the report lists the planned changes) — the same narrow wiring as init: Memnyx-owned hook entries added and their duplicates removed, `statusLine` only if no scope has one, nothing else touched. This is how a workspace set up before the safeguard gets it.
5. **Permissions in `settings.json`** (applied only on `--apply-all`; the report lists every entry it would add) — allow entries new in this release are added, retired ones found in the workspace are reported with the reason and never removed (see *Behavior*).

The output ends with one line that names the registered projects still in the older layout, where `projects/<slug>` is itself a link to a repo, and the `migrate-project` command. With no such project there is no line. It is information only: pass it on, and leave the decision to the user.

Only `new` starters are actionable. When a starter `feedback_*.md` lands under `.claude/memory/`, sync emits a hint reminding the user that the matching index line in `MEMORY.md` was not added automatically (because the user's `MEMORY.md` is itself a starter that's diverged).

Reconciles the `CLAUDE.md` layers as above (base + fork overlay regenerated; `CLAUDE.local.md` seeded-if-missing, never overwritten), refusing any layer whose destination is a symlink. Does NOT touch workstreams, sessions, `settings.json` (beyond the hook entries in item 4), other `docs/*` templates, or the contents of `CLAUDE.local.md`. The starter walk reports divergence for memory/identity files but never overwrites.

#### Migrating a pre-layered workspace (the one-time split)

A workspace created before the layered-`CLAUDE.md` feature has a monolithic base — no `## Layered overlays` marker — so the guard holds all three layers and sync reports `CLAUDE.md — SKIPPED: legacy monolithic ... run the one-time split first`. The guard only refuses; performing the split is the agent's job, because judging which content is the engineer's own (vs template boilerplate) is judgment, not a script. When you hit that skip message, walk the engineer through it:

1. **Back up** the current `CLAUDE.md` first — the base is about to be overwritten from the template, so an un-migrated edit would be lost.
2. **Move genuinely-custom content into `CLAUDE.local.md`** — anything the engineer added beyond the standard template (the filled `## Conventions` block, personal notes). Stub/empty template sections carry over nothing — fast-path them. `CLAUDE.local.md` is user-owned and sync never overwrites it, so this is the durable home.
3. **Confirm the plan with the engineer**, then run `sync --apply-all`: with custom content parked in local, the base regenerates cleanly (marker now present), `CLAUDE.fork.md` deploys from the fork's overlay source, and `CLAUDE.local.md` is left untouched.

Note the ordering for a workspace whose deployed `setup-workspace` scripts predate this feature: the first `sync` updates the scripts themselves (the running old process can't use the new layer logic mid-run), so the split + layer reconciliation take effect on the **next** `sync --apply-all`.

### Steps

1. **Pre-flight:** confirm cwd is the workspace (`.claude/.workspace` present). Resolve source via `--source` or `.claude/.source`.
2. **Run the planner:** `python3 .claude/skills/setup-workspace/scripts/sync.py --workspace <path> [--source <path>]`. The script prints a structured plan with file paths grouped by category, with separate sections for upstream-owned content and starters.
3. **Show the user the plan.** For non-empty `update`, `new`, and `starter new` sections, ask:
   - Apply all (`--apply-all`)?
   - Apply specific files (collect a list of relative paths or starter display paths)?
   - Show a diff for any file before deciding (use `diff` on the actual source/workspace paths)?
   - Skip entirely?

   If the permissions section lists entries to add, show each one to the user before `--apply-all`: an allow entry lets something run without a prompt. Show any "you may want to remove" notice too, with its reason; removing is the user's call, done by hand.
4. **Apply chosen changes:** re-run `sync.py` with `--apply-all` or `--apply <relpath>...`. The script copies source-version files to the workspace and prints what was applied. If a `feedback_*.md` starter landed, also surface the hint so the user can manually add the index line to their `MEMORY.md`.
5. **Print summary:** what was applied, what was kept, what remains as `local-only` or starter `divergent` (so the user knows their custom additions are preserved).
6. **Shell launcher.** `sync.py` regenerates `<workspace>/shell/memnyx.sh` from the (possibly updated) template automatically on every apply — a derived artifact, no separate step. When that changed the file, tell the user that terminals already open keep the old `mmn` (a shell reads the file only when it starts) until they open a new one or source their profile; name the profile file. Only if the profile's managed block is missing (or the user asks) do you offer `launcher.py --wire-profile` (consent-gated, exactly as in init). Never edit the profile without consent.

### Implementation

```
python3 .claude/skills/setup-workspace/scripts/sync.py --workspace <path> [--source <path>] [--apply <relpath>...] [--apply-all]
```

Default mode (no `--apply` flags) prints the plan only; apply mode also regenerates `shell/memnyx.sh` (it imports `launcher.write_memnyx_sh`).

## Shell launcher (`mmn`)

`init` and `sync` write `<workspace>/shell/memnyx.sh` and — with explicit consent — wire it into the user's shell profile via an idempotent managed block. It defines one command, `mmn`, for engineers who prefer launching from a project clone over the workspace root:

- `mmn` — launch Claude in the current folder with `--add-dir <workspace>`, so the workspace's skills load.
- `mmn <slug>` — cd to the **real path of the code root** of project `<slug>`, then launch. That is the repo behind `projects/<slug>/src`, or `projects/<slug>` itself (resolved, if it is a link to a repo). The project's own `.mcp.json`/settings load; an unrecognised slug is refused, not guessed. So is a project whose repo is missing, with the way to repair it.

Before launching, `mmn` prints a banner showing the directory it will `cd` into and the exact command it runs (the `CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD=1 claude --add-dir …` line) — no hidden behaviour. Colour is used only on a TTY.

**Compaction-safeguard hooks.** Claude Code loads the workspace's `settings.json`, where the hooks are wired, only when it starts at the workspace root itself, not in a subfolder and not in a project's clone (observed on Claude Code 2.1.330). So when `mmn` launches anywhere else and `.claude/hooks/memnyx/compaction.sh` exists, it adds the same three hooks with `--settings`. Hooks given that way are added to the folder's own hooks, not swapped in for them. Their commands name `$MEMNYX_WORKSPACE` rather than a path, so nothing machine-specific is passed. The context gauge (`.claude/hooks/memnyx/statusline.sh`) comes along in the same `--settings`, but only when no status line is set in the user's settings (`$CLAUDE_CONFIG_DIR`, default `~/.claude`) or the folder's own `settings.json` / `settings.local.json`: a status line is one setting, and one given with `--settings` would replace theirs (the same "set only if none" rule `init` and `sync` follow). The check is a plain text match for `"statusLine"`, so it can only err towards no gauge. At the workspace root it adds nothing, so the hooks never fire twice. The banner says when the hooks and the gauge were added, and which file's status line was kept.

This is the *supported secondary launch flow* in `docs/v2-design-principles.md`: `/hello` binds such a session by matching the real path of cwd to the roots of the registered projects. `memnyx.sh` is POSIX-safe (sh, dash, ksh, bash, zsh), derived and per machine — never hand-edit it, never commit it; change `templates/memnyx.sh.tmpl` instead (tests: `scripts/test_launcher.py`). It exports `MEMNYX_WORKSPACE` as the folder the file actually sits in — bash, zsh and ksh93 can tell where a sourced file lives, and the folder counts only if it holds `.claude/.workspace` — so a copied or moved workspace, or a launcher pulled in from another machine's checkout, finds its own folder instead of the path baked in at generation. A symlink to the file counts as wherever the link sits. dash, mksh and pdksh cannot tell, so they use the baked path. This only helps once the file is sourced: the profile's managed block holds the absolute path of `memnyx.sh`, so after moving a workspace re-run the wiring (`launcher.py --wire-profile`), or the shell skips the file and `mmn` is not found. For a workspace shared through git the file is not shared (it is ignored): each machine regenerates it with `/setup-workspace sync`. If the workspace folder is gone, `mmn <slug>` refuses and names the folder (`/setup-workspace sync` regenerates the file), while plain `mmn` and flag forms warn and still launch in the current folder. The launcher also scopes `CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD=1` to the command, so the workspace `CLAUDE.md` loads via `--add-dir` without affecting other `claude` invocations.

## Important rules

- **Idempotent.** Re-running any action is safe.
- **Never overwrite user content.** MEMORY.md, lessons-learned.md, identity, brag log, growth, gitignore, settings.json, and `CLAUDE.local.md` — once present, stay as the user has them. The exceptions are in `settings.json`: the compaction-safeguard entries, which init and sync add (and de-duplicate), and allow entries new in this release, which they add; nothing else in the file is changed, and nothing in it is removed except duplicates of Memnyx's own hook entries. The base `CLAUDE.md` and the `CLAUDE.fork.md` overlay are upstream-/fork-owned (regenerated by sync from the base template and the fork's repo-root `CLAUDE.fork.md` respectively); workspace-specific instructions belong in `CLAUDE.local.md`, which sync never overwrites. Never hand-edit the workspace's `CLAUDE.fork.md` — sync overwrites it from the fork's source; edit the fork's repo-root `CLAUDE.fork.md` instead.
- **Init overwrites upstream-owned content; sync asks.** Skills, agents, hook scripts, agent-guardrails.md are Memnyx's contract — `init` overwrites them unconditionally (first-time setup, no local edits to protect). `sync` is conservative: detects local edits and asks the user before overwriting (workspace has evolved since init).
- **Refuse, don't guess.** If the source can't be uniquely identified, fail with a clear hint rather than picking arbitrarily.
- **No project scaffolding here.** That's `/setup-workspace add-project`'s job, not `init`'s.
