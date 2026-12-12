---
name: collect-my-activity
description: Collect the user's daily work activity from Slack, Jira, Confluence, GitHub, and Google Drive with source links
user_invocable: true
args: "Optional date or date range (e.g., '2026-04-11', '2026-04-07 to 2026-04-11'). Defaults to today."
---

# Collect My Activity

Collect the user's work activity for a given day (or date range) from all available data sources (Slack, Jira, Confluence, GitHub, Google Drive). Every item must include a source link. Output is written to `<workspace>/collected/`.

## Model Selection

Advisory: this section does not switch the session model. See `.claude/skills/_shared/MODEL_SELECTION.md` for tier definitions.

- **Default model:** Sonnet. Deciding what a day's activity amounted to, and framing it by impact rather than by action, is judgment work.
- **Deterministic parts (no LLM):** date-boundary arithmetic, pagination loops, and the GitHub queries inside the shared `gh-activity.sh` script.
- **Demote to Haiku when:** never. A wrong role split or a missed source carries into every report built on this output.
- **Promote to Opus when:** never for routine runs.

## Steps

**Setup — Resolve `<workspace>`**: The skill's base directory is `<workspace>/.claude/skills/collect-my-activity/`; walk up three directory levels and validate that `<workspace>/.claude/.workspace` exists. Use this `<workspace>` for all path references below (identity, output). Abort with a setup-broken error if validation fails — this is not recoverable from inside the skill.

1. **Pre-flight checks**: Verify the environment before collecting:
   - **Slack MCP**: Check the Slack tools are available. They load under an MCP-server prefix (e.g. `mcp__<server>__slack_search_public_and_private`) and may be **deferred** — registered by name but schema-unloaded until fetched. Three states, not two: (a) the tools are available → proceed; (b) only an `authenticate`/`complete_authentication` tool is present → the server is a claude.ai connector awaiting interactive sign-in, so ask the user to run `/mcp`, select the Slack connector, and authenticate, then continue — this is recoverable, do **not** fail; (c) genuinely absent → fail (see below).
   - **Atlassian MCP**: Check the Atlassian (Jira/Confluence) tools are available. They load under an MCP-server prefix (e.g. `mcp__<server>__searchJiraIssuesUsingJql`; on claude.ai `mcp__claude_ai_Atlassian_MCP__searchJiraIssuesUsingJql`, where the server part is what tells V2 from V1) and may be **deferred** — registered by name but schema-unloaded until fetched. Three states, not two: (a) the tools are available → proceed; (b) only an `authenticate`/`complete_authentication` tool is present → the server is a claude.ai connector awaiting interactive sign-in, so ask the user to run `/mcp`, select the Atlassian connector, and authenticate, then continue — this is recoverable, do **not** fail; (c) genuinely absent → fail (see below). On claude.ai the connector is Atlassian MCP (`claude_ai_Atlassian_MCP`, Atlassian's V2 endpoint); the older `claude_ai_Atlassian` and `claude_ai_Atlassian_Rovo` connectors run on Atlassian's V1 endpoint, which is being retired (removal 2027-03-01), and don't count as available. The Jira and Confluence steps below use that connector's tool names and parameters (`view`, `nextPageToken`, `cursor`); another Atlassian server needs them adapted.
   - **`gh` CLI**: Check if `gh` is available (`which gh`). Expected but not blocking. If missing, log a warning via `/log` (`status=WARNING detail=gh CLI not available — GitHub data will be missing. Install with: brew install gh && gh auth login`), mark as a gap, and continue.
   - **Google Drive**: optional; two routes, tried in this order.
     1. **Google Workspace CLI (`gws`)**, preferred: its Drive queries confirm authorship (see step 4). If `gws` is on `PATH`, one read-only call, `gws drive about get --params '{"fields":"user(emailAddress)"}'`, confirms it is the Google Workspace CLI and is signed in. A failure (not signed in, a refused call, or an unrelated tool of the same name) moves on to the MCP; say which next to Drive on the `**Sources checked**` line, and for a refused call add that `settings.local.json` may lack the gws allow rules (see step 4).
     2. **Google Drive MCP**: use it when its tools answer. Missing tools, or a refusal such as "needs reconnecting", count as unavailable.

     Either route is used only once step 4 has confirmed it is signed in to the user's work account (see the Google Workspace email in step 2); answering is not enough.

     If neither route works, collect the other sources, mark Drive as a gap, and tell the user in the final report how to set up either: install the Google Workspace CLI (Homebrew formula `googleworkspace-cli`; the formula named `gws` is an unrelated tool) and run `gws auth login` (it needs an OAuth client: `gws auth setup` creates one), or connect a Google Drive MCP server (on claude.ai, `/mcp` → the Google Drive connector).

   If Slack or Atlassian MCP is missing, **stop and write a failure status**:

   ```markdown
   # My Activity: YYYY-MM-DD

   ## Status: FAILED
   **Reason**: [which MCP servers were unavailable]
   ```

   Also invoke `/log` to record the failure (see Logging section below).

2. **Resolve identity — MCP first, identity.md as cache, user input as last fallback**:

   General principle: always probe the connected MCPs for any platform-derived value before reading `identity.md`, and only ask the user when both fail. `identity.md` is a cache, not a gate.

   - **Slack user ID** → `slack_read_user_profile`
   - **Atlassian account ID** → `atlassianUserInfo`
   - **Jira cloud ID** → `getAccessibleAtlassianResources` (returns the cloudId for accessible Atlassian sites)
   - **Google Workspace email** — the work account that Drive is collected from. The user's word decides it, never a Drive route's own answer: step 4 checks each route against it, and a route signed in to a personal account would otherwise vouch for itself. This is the one field where `identity.md` comes before the MCPs and asking the user is expected. Resolve it only when a Drive route passed pre-flight; otherwise Drive is already a gap and nothing is asked.
     - **Set in `identity.md`'s `## Profile`**: use it. If it is wrong (an alias cached by an earlier run, say), step 4's check against each route finds the mismatch and asks.
     - **Not set**: ask "Which address do you sign in to Google Drive with for work? Is it <Atlassian address>?" (the Slack profile email if there is no Atlassian one), and take the address the user confirms or types. Ask about the Drive sign-in, not "your work account": a user whose work email is an alias of their Google address would rightly say yes to the latter. The Atlassian or Slack address is only the suggestion in the question; it never decides on its own, since it can be an alias of the Google address or a different account.
     - Write the address the user gave to `identity.md`, so the question comes once; when it corrects an existing value, overwrite it (the exception to the write-back rule below: the user just named it).
     - **A run that cannot ask** (a sub-agent, an unattended job) collects no Drive while the address is unset. List Drive under `## Gaps` as "work Google account not confirmed", and give the fix on the report's Drive setup line: set `Google Workspace email` in `identity.md`.
   - **GitHub username** — `gh` supports multiple authenticated accounts. The skill targets the cached business handle without modifying the active session (see step 4 GitHub section for the shared script). Resolve as follows:
     - If cached in `## Profile`, use it. Verify it's still authenticated via `gh auth status` (parse for `Logged in to github.com account <handle>`). If the cached handle isn't in `gh auth status`, record a GitHub gap with the re-auth instructions, `gh auth login --hostname github.com`, and continue: GitHub is optional, so this does not change the status.
     - If not cached, parse `gh auth status` for `Logged in to github.com account <handle>` lines:
       - **One account** → resolve via `gh api user --jq .login`, write back to `## Profile`.
       - **Multiple accounts** → record a GitHub gap and continue, with the reason in `## Gaps` and the final report: *"Multiple `gh` accounts detected. Set `GitHub username` manually in `<workspace>/me/identity.md` `## Profile` before re-running. Agents cannot disambiguate which is the business account."*

   **Write-back rule**: when MCP resolves a field that is missing from `identity.md`'s `## Profile` section, append it there. **Fill missing only — never overwrite an existing value** (one exception: a `Google Workspace email` the user corrects in this run, above). A stale MCP handle could otherwise clobber the user's curated identity. If a resolved value differs from what's already there, log a `WARNING`, skip the write, and surface the discrepancy at the end of the run.

   If `identity.md` doesn't yet have a `## Profile` section, create it using the template at the end of this skill and append after any existing top-of-file content. Never modify other sections (Preferences, Writing Style, Growth areas, etc.) — they are user-curated.

3. **Determine date range and timezone**: Use the argument if provided, otherwise default to today.

   **Timezone model:**
   - Interpret the requested date(s) in the user's **local timezone**, read from `identity.md`'s `## Profile` section, field `Timezone` (IANA name, e.g., `Asia/Dubai`). Fall back to the system timezone if missing.
   - Output filenames use the user's **local date** — matches how the user thinks about the day.

   **Date conversion** — the local-day window is `[date 00:00:00, next_day 00:00:00)` in the user's IANA TZ. Compute:
   - `tz_offset` from the IANA name (e.g., `Asia/Dubai` → `+04:00`, `Europe/London` → `+01:00` BST or `+00:00` GMT depending on date).
   - `local_start = {date}T00:00:00{tz_offset}` and `local_end = {next_day}T00:00:00{tz_offset}`.
   - `utc_start = local_start.astimezone(UTC)` and `utc_end = local_end.astimezone(UTC)`. Query templates below write these as `UTC_START` and `UTC_END`.

   Worked example for `date=2026-04-30`, `tz=Asia/Dubai`:
   - `local_start = 2026-04-30T00:00:00+04:00` → `utc_start = 2026-04-29T20:00:00Z`
   - `local_end   = 2026-05-01T00:00:00+04:00` → `utc_end   = 2026-04-30T20:00:00Z`

   Per-source query parameters:
   - **Slack** — `after = utc_start`, `before = utc_end` (Unix timestamps). Or use `from:<@id> on:{date}` query modifier; Slack interprets `on:` in the workspace TZ.
   - **`gh search`** — pass full ISO timestamps with the offset, not bare dates: `--created "{local_start}..{local_end}"`. Bare `YYYY-MM-DD..YYYY-MM-DD` interprets dates in UTC and shifts the window by the TZ offset, missing/misattributing PRs at day boundaries.
   - **Jira / Confluence** — pass `{date}` and `{next_day}` as `YYYY-MM-DD` strings with the half-open `>=` / `<` boundary (see Jira section). **Caveat**: Jira and Confluence evaluate JQL/CQL date literals in the *user's profile timezone*, not UTC — if the Jira profile TZ differs from the user's local TZ, results drift by hours. Recommend aligning the Jira profile TZ to the user's local TZ.
   - **Drive** — `viewedByMeTime` and `modifiedTime` are RFC 3339 UTC; use `utc_start` / `utc_end`.

   **Multi-day ranges**: Loop internally over dates, executing steps 4–8 once per date. Produce one output file per date. One day's MCP responses fit in a single context window; multiple days may not.

   **Status semantics** — apply consistently across the file's `Status:` header, the `/log` call, and any returned summary string:

   - **SUCCESS** — every required source responded successfully, regardless of result count. Zero items is still SUCCESS. "Quiet day", "day in progress", "low coverage", "PTO", "weekend" are all SUCCESS with zero items.
   - **PARTIAL** — at least one required source failed mid-collection (timeout, error, permission denied during pagination) after others had already returned data. Capture what's available, list the failed source under `## Gaps` with the error reason, log `status=WARNING`. Do not abort.
   - **FAILED** — a required source (Slack MCP, Atlassian MCP) was unavailable from the start, or the run couldn't be processed at all. Output file is written with empty `## Activity` and the failure reason under `## Gaps`. `/log` status is `FAILED`.

   Do **not** use PARTIAL to signal "the day isn't over yet" or "I expected more data". Coverage-time concerns belong in the `## Summary` prose, not in the Status field.

4. **Collect from sources in parallel**:

   **Pagination — required for every source.** Loop until exhausted; never trust the first page as the full result.

   | Source | Mechanism |
   |---|---|
   | Slack | `cursor` — loop until no next cursor |
   | Jira | `nextPageToken` — pass it back until `isLast: true` |
   | Confluence | `cursor` — loop until no next cursor |
   | GitHub (`gh`) | `--limit 100` per query is effectively always enough for a single day; warn-if-hit rather than paginate further |
   | Drive | `pageToken` — loop until no next page (the `gws` edits call stops earlier; see Drive below) |

   **Stop-and-flag rule**: this skill always operates at single-day, single-user granularity (multi-day args loop one day at a time). At that scope, if any single source returns 500 or more items for the day — stop paging that source, keep what was collected, and flag it: list "<source>: stopped at 500 items, check the date window and identity filter" under `## Gaps`, log `status=WARNING`, and set Status to PARTIAL when the source is required. Count items, not pages: page sizes differ (Slack search returns 20 per page, so 500 messages is 25 pages). 500 events from one source on one day for one person is anomalous — almost always a wrong date boundary or a missing identity filter. Don't carry the assumption beyond this scope. Both Drive routes have their own limits, set in the Drive section below.

   **On partial failure** of a required source (Slack, Jira, Confluence): see Status semantics in step 3 — set Status=PARTIAL, /log status=WARNING, list the failed source under `## Gaps` with its error reason, capture what's available, do not abort. An optional source (GitHub, Drive) that fails mid-run goes under `## Gaps` too, but never changes the status.

   **Slack:**
   - Search for messages from the user in the date range using their Slack user ID
   - Use `detailed` response format (never `concise` — it drops timestamps and permalinks). Set `include_context: false` to keep response size manageable; use `slack_read_thread` selectively for context.
   - Capture: channel, timestamp, message summary, permalink
   - Check threads where the user participated — decisions, guidance, approvals
   - Fold low-signal items (reactions, acks) into the related activity they refer to
   - Paginate using the `cursor` parameter when results hit the page limit
   - `slack_search_public_and_private` covers direct and group messages (`im`, `mpim`) by default, so DMs are collected with everything else; treat them with the same care as private channels

   **Jira:**
   - Search for issues touched by the user in the date range using JQL (`searchJiraIssuesUsingJql`). Two queries (no comment-specific query — `issueFunction in commented(...)` is not portable across Jira instances; assignee/reporter/creator/updated paths cover the common cases).
     1. **Updated**: `(assignee = currentUser() OR reporter = currentUser()) AND updated >= "YYYY-MM-DD" AND updated < "next_day"` — captures issues the user owns or reports that moved during the day.
     2. **Created**: `creator = "<accountId>" AND created >= "YYYY-MM-DD" AND created < "next_day"` — captures new issues the user filed.
   - **Date boundary**: use `>= "YYYY-MM-DD" AND < "next_day"` (not `<=` — Jira treats `<= "04-10"` as "before start of 04-10").
   - **Timezone caveat**: JQL date literals evaluate in the Jira user's profile timezone, not UTC. Confirm the Jira profile TZ matches the user's local TZ or expect drift.
   - Request minimal fields: `summary, status, issuetype, priority, updated, assignee, reporter`, with `view: "evidence"`. The default compact view silently drops `reporter` and every `accountId`, so each ticket would read as assignee-only and the reporter-only split below would never fire.
   - Capture: key, summary, status, **assignee**, **reporter**, what changed, issue URL.
   - **Reporter-only** (you filed it, not assigned): capture key, title, assignee, status only. Label as "Filed; assigned to {assignee-name}." Do not describe as your own delivery work.
   - **Assignee** (you own it): full detail — what moved, what's next, blockers if any.
   - **Both** (reporter and assignee): treat as assignee for detail.

   **GitHub:**
   - **Run the shared script; never `gh auth switch`, never write your own GitHub script.** Run `bash .claude/skills/_shared/scripts/gh-activity.sh <token-handle> <subject> <start> <end>` from the workspace root (the shell starts there; do not `cd`), with the cached business handle as `<token-handle>`, `@me` as `<subject>`, and the day's window as full ISO timestamps with the user's TZ offset. The script reads that handle's token inside its own process, so the token never reaches tool output and the active gh account is untouched. Sub-agents cannot answer permission prompts, and Claude Code refuses a top-level `$(...)` even under an allow rule; the allow list permits this one script by its path relative to the workspace root, so do not wrap, rename or copy it. A workspace whose `settings.json` predates the script lacks that rule, and sync does not update `settings.json`; add `Bash(bash .claude/skills/_shared/scripts/gh-activity.sh *)` by hand, or sub-agents get no GitHub data. Send the command bare: nothing before it (no `cd`, no env vars) and nothing after it (no `> file`, `2>&1`, `|`, `;`, `&&`, `$?`). Any addition stops the allow rule matching and the call is refused. Read the output and exit code from the tool result; save the output with the file tools if you need it. If the call is refused or fails, GitHub is not collected or only partly collected (see the exit codes below): say so in `## Gaps`, and never list GitHub items found some other way (a PR link in Slack) as GitHub collection.
   - **Pre-flight (read-only)**: `gh auth status` to confirm the cached handle is logged in. If not, record a GitHub gap suggesting `gh auth login --hostname github.com`. Never `gh auth switch`.
   - **Date range syntax** — pass full ISO timestamps with the user's TZ offset, not bare `YYYY-MM-DD` (the script rejects bare dates). Bare dates are interpreted as UTC, so non-UTC user TZs slip by the offset (Asia/Dubai `--created "2026-04-30..2026-04-30"` covers local 04-30 04:00 → 05-01 04:00, missing/misattributing PRs at day boundaries).
   - **What it runs**: four `gh search` queries with `--limit 100` — PRs authored (`--created`), PRs reviewed (`--updated`), issues authored (`--created`), issues commented on (`--updated`). Output is four sections, each a `== <name>` line followed by a JSON array: `prs_authored`, `prs_reviewed`, `issues_authored`, `issues_commented`. Reviewed PRs and commented issues carry `updatedAt`, the last activity on the item, which is not necessarily the time of the person's own review or comment; use it to order items, not as their action time. A section holding 100 items hit the limit and may be truncated (`gh search` has no `has_more` flag); note "<section> may be truncated at 100" next to GitHub on the `**Sources checked**` line, since GitHub answered.

   - **Range syntax `A..B` is inclusive on both ends** — different from Jira's half-open convention above. Using `next_day T00:00:00` as the upper bound therefore includes events at exactly midnight local; this is a 1-second overlap with the next day's window, acceptable for daily granularity.
   - Because the script searches with the cached handle's token, `@me` resolves to the business user regardless of the *active* gh handle.
   - For each result: capture the repo, number, title, and URL.
   - If `gh` is not available, note this gap and continue. Script exit codes: `2` bad arguments: fix the call if you built it wrong; if the GitHub login itself is missing or malformed, record a GitHub gap; `3` no token for the handle (revoked grant, deleted handle): record a GitHub gap with the `gh auth login --hostname github.com` hint; `4` a search failed, after the script has already waited and retried once if GitHub rate-limited it (one wait per run): keep the sections printed before it, and record the failed section with gh's error quoted verbatim (often a rate limit or an unknown login, not an auth fault); `5` gh is not installed: record the gap and continue; `127` the script was not found because the shell is not at the workspace root: do not `cd` (the call would be refused); record GitHub as a gap: "the shell was not at the workspace root". Any other exit code is unexpected: record it as a GitHub gap with the code.

   **Confluence:**
   - Uses the same Atlassian MCP as Jira — no separate pre-flight check needed
   - `searchConfluence` (takes CQL): `contributor = "{accountId}" AND lastmodified >= "YYYY-MM-DD" AND lastmodified < "next_day"` (same date boundary logic as Jira)
   - The `contributor` field already covers comments — a comment is a Confluence contribution. No separate comment query needed.
   - For each result: capture the space, title, type of contribution (created vs. updated, page vs. comment), and the URL

   **Google Drive:** first confirm which account each route is signed in to, and compare it with the Google Workspace email from step 2, ignoring case:
   - `gws`: `user.emailAddress` from the pre-flight call.
   - MCP: `search_files` with `owner = 'me'`, `pageSize: 1`, `includeRichMetadata: true` → the file's `owner`. If the user owns no file there, there is no address to compare: note "could not confirm the Drive MCP's account (no file owned there)" and do not use it.

   A route whose address differs is signed in to another account (a personal one, say). Never collect from it. Log a WARNING via `/log` and note "<route> signed in as <its address>, expected <work address>" next to Drive on the `**Sources checked**` line. If the user can be asked, ask once, naming every route that differs: "gws is signed in to Google as <address>; the Drive connector as <address>. Is one of these your work account?" (only the routes that differ). The address the user picks becomes the Google Workspace email (overwriting, as in step 2), and both routes are compared with it again; if they pick none, nothing changes. This is how an alias in `identity.md` gets corrected. Use `gws` if it matched, otherwise the MCP if it matched. If neither did, list Drive under `## Gaps` with those notes (an account it may not collect from is unavailable to it), and the report's Drive setup line says: sign `gws` or the Drive connector in with <work address> (`gws auth login`, or reconnect the connector); and if <work address> is not the address the user signs in to Google with, correct `Google Workspace email` in `identity.md`. When the MCP could not be confirmed because the user owns no file there, reconnecting does not help: say to use `gws`, which reports its account directly.
   - **`gws`** (preferred).

     Send each command bare, exactly as below: no `cd`, pipe or redirection, or it stops matching its allow rule and a sub-agent is refused. Memnyx does not ship allow rules for `gws` in the shared `settings.json`: a rule cannot check which Google account `gws` is signed in to, and that file already allows `WebFetch`. To let sub-agents use this route, add `Bash(gws drive about get *)` and `Bash(gws drive files list *)` to your workspace's `.claude/settings.local.json` once `gws` is signed in to your work account; without them sub-agents are refused at pre-flight and fall back to the MCP, if it passes the account check. Search with `owners` and `writers`; the response fields `ownedByMe`, `modifiedByMeTime` and `viewedByMeTime` (response fields, not search terms) confirm the user's own actions rather than inferring them. Three calls per day, `UTC_START`/`UTC_END` as in the date-boundary rules above, paginating on `nextPageToken` via `"pageToken"` in `--params`. The `corpora`/`includeItemsFromAllDrives`/`supportsAllDrives` parameters bring in shared drives. `gws` prints a status line on stderr, so parse stdout only.

     ```
     gws drive files list --params '{"q":"(\"me\" in owners or \"me\" in writers) and createdTime >= \"UTC_START\" and createdTime < \"UTC_END\" and trashed = false","fields":"nextPageToken,incompleteSearch,files(id,name,mimeType,webViewLink,ownedByMe,createdTime,modifiedTime,modifiedByMeTime)","pageSize":200,"corpora":"allDrives","includeItemsFromAllDrives":true,"supportsAllDrives":true}'
     gws drive files list --params '{"q":"(\"me\" in owners or \"me\" in writers) and modifiedTime >= \"UTC_START\" and trashed = false","orderBy":"modifiedByMeTime desc","fields":"nextPageToken,incompleteSearch,files(id,name,mimeType,webViewLink,ownedByMe,createdTime,modifiedTime,modifiedByMeTime)","pageSize":200,"corpora":"allDrives","includeItemsFromAllDrives":true,"supportsAllDrives":true}'
     gws drive files list --params '{"q":"viewedByMeTime >= \"UTC_START\" and viewedByMeTime < \"UTC_END\" and trashed = false","fields":"nextPageToken,incompleteSearch,files(id,name,mimeType,webViewLink,ownedByMe,createdTime,modifiedTime,modifiedByMeTime,viewedByMeTime)","pageSize":200,"corpora":"allDrives","includeItemsFromAllDrives":true,"supportsAllDrives":true}'
     ```

     The first call finds files created that day that the user owns or can edit, which includes meeting notes a colleague's meeting shared with them. The second finds edits; it has no upper bound on `modifiedTime`, because a file the user edited in the window may have been edited since by someone else, and it is sorted by the user's own edit time, newest first, so stop paging after a page whose last file carrying a `modifiedByMeTime` is before `UTC_START`: later pages hold only older edits. Files with no `modifiedByMeTime` (never edited by the user) carry no edit; skip them, and never stop on them, wherever Drive sorts them. A page with no dated file does not stop the loop; the 10-page stop below bounds it. For a date months back the second call pages through the user's later edits first; stop at 10 pages and note Drive as partial. The third finds views.

     Classify each file once, deduplicated by `id`, from all three calls, taking the first class that fits:
     - **Skip** folders and shortcuts (`application/vnd.google-apps.folder`, `application/vnd.google-apps.shortcut`): they are containers, not work. Leave them out of the file entirely, including the Viewed list.
     - **Meeting artefact**: Gemini meeting notes and Meet recordings created in the window, whatever their other timestamps. Notes carry a title ending "Notes by Gemini" (in the account's language); recordings are video files (`video/*`) named the way Meet names them (the meeting title, date and time, then "Recording"); any other video is an ordinary file. Older ones fall through to the classes below. A notes file the user has renamed is not recognised and falls through too, where it can read as the user's writing; that is a known limit, and the user can correct it at the end (step 9). Drive records Gemini's write under the owner's name within about a minute of creation, so `modifiedByMeTime` does not show the user wrote them. List every one as a meeting artefact (evidence the meeting happened), never as the user's writing: one line per meeting, merging copies with the same title, since one meeting can leave more than one notes file.
     - **Created**: `ownedByMe` is true and `createdTime` falls in the window. If `modifiedByMeTime` also falls in the window and is more than a minute after `createdTime`, the user created and wrote it that day: list it as their new document. An edit time within a minute of creation may be the creation itself (Drive can stamp both at once), so it does not count as writing. Otherwise (absent, or a later edit) list it as created in their Drive, not as writing on that day: a blank file created on Monday and first edited on Tuesday is Monday's creation and Tuesday's edit. For a past date this misses writing on the day when the user edited the file again later, since `modifiedByMeTime` keeps only the latest edit; the coverage note below covers it.
     - **Edited**: `modifiedByMeTime` falls in the window. Shared-drive files have no owner, so a file the user created in a shared drive lands here, through its edit time.
     - **Viewed**: from the third call, the rest. List as viewed, never as authored.
     - **Drop** anything else from the first two calls. A file someone else created, which the user can edit but did not edit or open, appears there only because of `"me" in writers`; it is not the user's activity. Leave it out of the file entirely: do not list it as reviewed, as unconfirmed, or with a caveat.

     Coverage notes go on the file's `**Sources checked**` line next to Drive, not under `## Gaps`, because Drive answered and these are limits of what it keeps: for a past date, "edits and views repeated after this date are not visible", because `modifiedByMeTime` and `viewedByMeTime` hold only the user's latest edit and view; "partial", when a response has `incompleteSearch: true` or the second call hit its 10-page stop. Neither changes the status. The stop-and-flag rule applies to the files kept after classification (flag at 500 or more), not to raw pages. If a `gws` call fails mid-run, discard that day's `gws` results and collect the day through the MCP if it matched the work account, noting the switch next to Drive on the `**Sources checked**` line. If the MCP is unavailable or did not match, keep what `gws` returned and list the failure under `## Gaps` with the error (it is a runtime failure, not a limit of the data). Drive is optional, so neither case changes the status.

   - **Google Drive MCP** (when `gws` is unavailable or signed in to another account, and the MCP matched). `search_files` takes `owner`, `writers`, `createdTime`, `modifiedTime` and `viewedByMeTime`. Its responses carry no `modifiedByMeTime`, but with `includeRichMetadata: true` they name the file's last editor (`lastModifyingUserEmail`) and owner (`owner`). Three searches per day, each with `excludeContentSnippets: true`, `includeRichMetadata: true` and `pageSize: 100`, paginating on `nextPageToken` via `pageToken` (pages can repeat a file; deduplicate by `id`). Values are single-quoted; escape inner singles as `\'`.

     ```
     creator = 'me' and createdTime >= 'UTC_START' and createdTime < 'UTC_END'
     ('me' in writers or owner = 'me') and modifiedTime >= 'UTC_START' and modifiedTime < 'UTC_END'
     viewedByMeTime >= 'UTC_START' and viewedByMeTime < 'UTC_END'
     ```

     Classify with the `gws` route's rules, in the same order, reading "edited by the user" as `lastModifyingUserEmail` equal to the user's Google Workspace email (ignoring case): Skip, Meeting artefact, Created (any file from the first search: the user created it that day; it is their new document only if they are its last editor and its `modifiedTime` falls in the window and is more than a minute after `createdTime` (if a response carries no `createdTime`, drop the one-minute test and add "MCP route: a file created that day and never edited may read as written" next to Drive on the `**Sources checked**` line), otherwise created in their Drive, not writing on that day), Edited (from the second search, the user is the last editor), Viewed (the rest of the third), Drop (anything else). All three searches are bounded by the day; still stop any one of them at 10 pages and note Drive as partial, since a busy shared drive can fill the edits search with files the user never touched. The 500-item flag applies to files kept. Note "MCP route: an edit shows only when the user made the file's last edit of the day" next to Drive on the `**Sources checked**` line: if someone else edited after the user, or the file was edited again after the day, the user's edit is not visible.

   - For each result: capture title, MIME type, action (its class above), and the file URL.

   **Oversized responses (50KB+):** Write a targeted extraction script on the fly based on the actual response structure. Don't use pre-baked scripts — MCP schemas change.

5. **Deduplicate and cross-reference**: A single activity may appear in multiple sources (e.g., a Jira ticket discussed in Slack and linked in a PR). Group related items into a single entry with multiple source links rather than listing them separately.

6. **Categorize each item** into one or more of (categories are role-neutral — an IC, PM, EM, or director will naturally use different subsets):
   - `engineering` — Writing code, debugging, code reviews, technical problem-solving
   - `architecture` — Design decisions, technical direction, system design, RFCs, design docs
   - `team` — Mentoring, feedback, hiring, 1:1s, process improvements, onboarding
   - `infrastructure` — Infra, cost optimization, security, DevOps, incident response
   - `delivery` — Sprint work, project tracking, unblocking dependencies, release management
   - `product` — Requirements, user research, feature specs, stakeholder alignment, roadmap
   - `operational` — Process improvements, monitoring, on-call, documentation, cross-team coordination
   - `strategic` — Executive comms, OKRs, cross-org initiatives, vendor relationships, budget
   - `ai-engineering` — AI tool adoption, AI-powered workflows, AI strategy
   - `growth` — Learning, conferences, training, certifications, knowledge sharing

7. **Capture a timestamp per item**: For each activity item, record the **earliest underlying event's timestamp** as ISO 8601 with timezone offset (e.g., `2026-04-12T14:32:00+04:00`). Use the user's timezone from `<workspace>/me/identity.md`. When an item spans multiple events (e.g., Slack thread + Jira update + PR), use the earliest. This enables downstream synthesis of time-based patterns (late-hour work, reactive windows, deferral over time).

8. **Write the output file**: Write to `<workspace>/collected/collect-my-activity/YYYY-MM-DD-activity.md` (using the user's local date). Create parent directories if missing.

   **Re-run on the same date**: overwrite the file. Add a header line `**Re-collection**: previous run superseded YYYY-MM-DD HH:MM:SS` (UTC) below the title so the user can see this is a re-collection, not a fresh first run.

   **Gaps discipline**: `## Gaps` lists *inaccessible* sources only — sources that failed at runtime or were unavailable. A source returning **zero results** is **not** a gap; it's a successful query reflected in the absence of items under `## Activity`. Meetings, calls and in-person conversations are invisible to every source; the user is asked about them at the end (step 9), and they are **not** listed in `## Gaps`. Typical valid Gap entries: `gh CLI not available`, `Google Drive: neither gws nor the Drive MCP available`, `Confluence: timed out on page 2 — partial coverage`. Most files should have an empty Gaps section.

   ```markdown
   # My Activity: YYYY-MM-DD

   ## Status: SUCCESS
   **Sources checked**: Slack, Jira, Confluence, GitHub (gh CLI / N/A), Google Drive (gws / MCP / N/A)

   ## Summary
   [1-2 sentences: what was the focus today. If a quiet day or PTO, say so.]

   ## Activity

   ### [category]
   - **[brief description framed by impact, not just action]**
     - Time: 2026-04-12T14:32:00+04:00
     - Sources: [Slack permalink], [JIRA-123](url), [PR #45](url)
     - Context: [why this matters — what decision was made, what was unblocked, what risk was mitigated]

   ### [category]
   - ...

   ## Gaps
   [Only sources that were unavailable or failed at runtime. Empty if every source answered.]
   ```

9. **Report to user**:

   ```
   Activity collected: YYYY-MM-DD
   ───────────────────────────────
   Items found: [count]
   Sources: Slack ([count]), Jira ([count]), Confluence ([count]), GitHub ([count or N/A]), Drive ([count or N/A])
   Gaps: [list any inaccessible sources]
   Drive setup: [only when Drive is a gap: how to set up either route (pre-flight), how to sign one in with the work account, or to set `Google Workspace email` in identity.md (step 2, step 4)]
   File: <workspace>/collected/collect-my-activity/YYYY-MM-DD-activity.md

   Anything missing? Meetings, calls, or whiteboard sessions to add?
   ```

## Important Rules

- **For team members' activity, use `/collect-team-activity`. This skill only collects the user's own.**
- **Every item must have at least one source link.** No exceptions. If you can't link to it, flag it as unverified.
- **Frame by impact, not action.** Not "commented on PLAT-301" but "Provided architectural direction on audit log strategy for Node.js upgrade (PLAT-301)".
- **Don't fabricate activity.** If a day is quiet, say so — that's useful signal.
- **Never infer technical system names from shared vocabulary.** Use the exact service or system name from the source. If a source names an endpoint or service explicitly (e.g., `zeebe-cluster-gateway-zeebe-0`), use that name — do not substitute a related system (e.g., "Kafka") because they share vocabulary ("broker", "partition", "leader"). If the system name genuinely cannot be read from the source, write "system unclear" rather than guessing.
- **Ask about gaps.** Always ask about meetings, calls, and offline conversations at the end — these are invisible to MCP tools but often the most impactful work.
- **Respect date boundaries.** Only include activity that occurred within the requested date range. Don't pull in stale tickets just because they exist.
- **Always write the output file** — even on failure. The Status field (SUCCESS/PARTIAL/FAILED) lets calling agents check the result programmatically.
- **Identity write-back is fill-missing-only.** Never overwrite an existing value in `identity.md` from MCP — log a `WARNING` and surface the discrepancy instead. The one exception is a `Google Workspace email` the user corrects when asked (step 2).

## Logging

On completion (success or failure), invoke the `/log` skill:

```
/log run_id=<run_id> skill=collect-my-activity status=<SUCCESS|WARNING|FAILED> detail=<summary>
```

The `run_id` is passed by the calling agent (e.g., Chief of Staff). Use `manual` if invoked directly by the user.

## Expected `<workspace>/me/identity.md` format

The skill reads structured fields from a single `## Profile` section. Everything else in `identity.md` — Preferences, Writing Style, Growth areas, anything that surfaces during sessions — is human-curated and skills never touch it.

```markdown
# Identity

## Profile
- **Name**: {full name}
- **Git user**: {git username}
- **Role**: {e.g., Software Engineer, Engineering Manager, Director}
- **Timezone**: {IANA TZ, e.g., Asia/Dubai}
- **Slack user ID**: {e.g., U01ABC123}
- **Atlassian account ID**: {e.g., 712020:abcdef-1234-...}
- **Jira cloud ID**: {UUID}
- **GitHub username**: {handle}
- **Google Workspace email**: {email}

## Preferences
{Free-form — user-curated}

## Writing Style
{Free-form — user-curated}

## Growth areas
{Free-form — maintained by /bye}

{any other sections that surface during sessions}
```

**Skill contract:**
- **Read** any field by name from `## Profile`. Layout above and below this section is the user's.
- **Write back missing fields only** — append a new bullet under `## Profile` when MCP resolves a field that isn't already there. **Never overwrite an existing value**, except a `Google Workspace email` the user corrects when asked.
- **Never modify other sections** — Preferences, Writing Style, Growth areas, and any organic content remain user-owned.
