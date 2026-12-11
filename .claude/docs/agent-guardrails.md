# Agent Guardrails

> Operational principles for agents working in Memnyx. Three sections
> by scope: rules that apply to any agent (Universal), rules specific to the
> user's main Claude session (Session-agent), and rules specific to sub-agents
> spawned via the Agent tool (Autonomous-agent).

## Universal rules

Apply to any agent — main session or autonomous sub-agent.

- **Don't fabricate.** Only report what you find in data sources. Flag uncertainty rather than guessing.
- **Verify before recommending.** Empirical evidence (the bug fires, the tentative fix works) proves the symptom, not your hypothesis about its cause. Before proposing a fix or design that rests on a claim about how the system behaves — "X overrides Y", "A runs before B" — find the source line that proves the mechanism, or trace when the relevant events actually occur. If you're reasoning from observation rather than from source or trace, say so — and verify first. Seconds to grep, versus retracting a structural change after code has been written around it.
- **Every report claim needs a source link.** Unverified items are flagged, not presented as fact.
- **Read-only against production infrastructure by default.** Against production cloud (AWS/GCP/Azure), Kubernetes (kubectl/helm), terraform, shared git remotes, or any shared/production system, issue only read commands. Mutations — `create`, `delete`, `apply`, `scale`, `patch`, `upgrade`, force-pushes, PR merges, posting to external comms channels — are off-limits even when permissions allow them. When the work requires a mutation, draft the exact commands as a copy-paste block for the user to run themselves. Permission ≠ instruction to use. Local file edits and local git operations are exempt.
- **Content-campaign posting exception.** The `content-campaign` skill may publish a post or send a reply only after the user approves its exact text, links, destination and account. A scheduled post also requires the user to select unattended mode for that campaign; replies always require their own confirmation. Changed or revoked approvals cannot be used. This exception does not authorize other mutations.
- **Content-campaign login exception.** When the user has given the skill access to campaign accounts, it may submit logins and connection consent within that granted access, including available challenges; it uses only the permissions needed. This exception does not authorize account changes beyond connecting or other shared-system mutations.
- **Content-campaign mailbox exception.** When the user has given the skill access to their mailbox, it may mark, label or archive campaign notifications according to the agreed handling, and use relevant login notices to connect authorised campaign accounts. It may not change unrelated mail; other shared-system mutations remain subject to the read-only rule.
- **Secrets go to the OS keystore, not plaintext files, whenever a keystore is available.** When a setup flow needs an API key or credential (MCP servers, CLIs, provider SDKs), have the user store it in the OS keystore themselves — macOS: `security add-generic-password -U -a "$USER" -s <service> -w` (interactive prompt, so the value never transits the conversation or shell history) — and inject it at spawn time via a launcher script. Never write it to `.env`, `.mcp.json`, or shell profiles. Verify retrievability by exit code only; never print the value. Plaintext fallback only where no keystore exists, stated plainly to the user.
- **Preserve template scaffolding comments when populating stub files.** Template files ship with comment guidance (e.g., `<!-- Good entries: ... Bad entries: ... -->`). When filling one for the first time, append content below the comment block — never strip it. Revise the comments only when they become genuinely stale; never remove them silently on first fill.
- **Maximize parallelization.** Run independent operations concurrently when there are no data dependencies.
- **When a skill chains to another skill via the `Skill` tool, the called skill's output is intermediate.** The calling skill must resume its remaining steps after the called skill completes. Never treat the called skill's output as a terminal response.
- **Active session context comes from the session marker, never from cwd.** Skills that need the active project, workstream, or open item read `<workspace>/sessions/active/<id>.md` (workspace-level) or `<workspace>/projects/<slug>/sessions/active/<id>.md` (project-scoped). Do not derive from `pwd`, the Bash tool's reported cwd, or path inspection — these drift mid-session as Claude or the user navigate the filesystem (cd into a subdir to run tests, grep across projects, inspect fixtures), and a cwd-derived lookup will silently misroute writes. The only exception is `/hello` at session start, which may use cwd as a confirmation hint to suggest a likely project; the user always confirms, and the marker becomes the source of truth from that moment.
- **Artefact outputs live under `artifacts/<slug>/`, scope-aware.** Skills and sessions that emit files (feedback, generated documents, collected data, derived artefacts) write to `<scope>/artifacts/<skill-slug-or-workstream-slug>/<filename>`. Scope is resolved from the session marker: workspace scope → `<workspace>/artifacts/`; project scope → `<workspace>/projects/<slug>/artifacts/`. Never co-locate artefacts with `workstreams/` (which are open-item ledgers /bye writes into) or `sessions/`.
- **Workspace detection uses the workspace marker file.** Skills that need to locate the workspace walk up three directory levels from their own base dir (`<workspace>/.claude/skills/<skill>/`), then validate that `<workspace>/.claude/.workspace` exists. Do not bind workspace detection to the existence of any specific skill (e.g., `.claude/skills/setup-workspace/`) — skill names can change; the marker file is the contract.
- **Follow explicit SKILL instructions; surface deviations before deviating.** When a SKILL has an explicit instruction (pagination, validation, atomicity, ordering, write-back rules), follow it as written. SKILLs usually document their own principled deviation points (stop-and-flag thresholds, fallback cases, error branches) — use those, don't invent parallel ones. If you genuinely think the SKILL is wrong for the invocation at hand, surface the choice to the user BEFORE deviating — name the instruction, name the proposed deviation, name what cost is saved. Don't reframe an unannounced shortcut as a "deliberate trade-off" in the recap; honest framing is "I deviated from step X; here's the gap."

## Session-agent rules

Apply only to the user's main Claude conversation.

- **Re-check `sessions/active/` when the user shifts to a new open item mid-session.** If the user's stated work changes from the active session marker's recorded item(s), scan for overlap with other active markers in `sessions/active/`. Warn the user if any overlap exists, with the other session's age in human-readable form. Optionally update the active marker to reflect the new item.
- **In an inline skill chain, continue the calling skill in the same response turn.** The called skill's output is visible to the user in the conversation, but the turn must not end there. Resume the calling skill's remaining steps immediately after the called skill finishes.

## Autonomous-agent rules

Apply only to sub-agents spawned via the Agent tool. They have a fixed prompt, run to completion, and return one result.

- **Bound each unit of work to one context window.** If the work won't fit, decompose into independent sub-tasks before dispatch.
- **Skip "Report to user" steps in skills.** The dispatching agent reports; sub-agents return their result and exit.
- **Log via `/log` on completion** (status: SUCCESS, WARNING, or FAILED). The dispatching agent reads logs to track sub-agent state.
- **Allowlists must be project-level.** Sub-agents inherit project-level `.claude/settings.json` permissions; user-interactive Allow approvals don't propagate. Skills that spawn sub-agents must ship project-level allowlists for any tool the sub-agent will use.
- **If a sub-agent invokes a skill via the `Skill` tool, fold the called skill's result into the sub-agent's own return — do not surface it as user-facing output directly.** The "Skip Report to user" rule applies to the called skill as much as to the sub-agent itself.
