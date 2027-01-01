# Campaign operations

## Record and run

Take the notes root from the session marker, not the current directory: `<workspace>` if its `project_slug` is `workspace`, else `<workspace>/projects/<project_slug>`. A scheduled run has no marker; it uses the full path of the record given in its job. Keep one private campaign folder at `<notes root>/artifacts/content-campaign/<campaign>/`, created with `0700` permissions; use a simple readable record there.

In every run, before the first write to a file in that folder, ask git whether the file is ignored. The folder must exist; ask from inside it, with the bare file name:

```bash
LC_ALL=C env -u GIT_DIR -u GIT_WORK_TREE -u GIT_INDEX_FILE -u GIT_CEILING_DIRECTORIES git -C <folder> check-ignore -q -- <file name>
```

- Exit 0: ignored. Write.
- Exit 128 and a message that starts with `fatal: not a git repository (or any`: no repository holds the folder. Write.
- Anything else: store nothing. Exit 1 means not ignored, or already tracked; any other result means git could not tell.

Keep the command as it is. A git hook sets the first three variables, and they point git at another repository. The fourth can keep git from finding the repository that holds the folder. `--no-index` hides a tracked file, and `-v` changes the exit code.

When you may not write, stop before storing anything and settle it with the user. Name the folder and the fix: add the line `artifacts/content-campaign/` at the end of `<notes root>/.gitignore`, and stop tracking a file that is already tracked (`git -C <folder> rm --cached -- <file name>`). Then ask git again. A scheduled run cannot settle it: it stores nothing, publishes nothing, because the limits below depend on the record, and reports the folder and the fix.

Do not store credentials. Keep enough state for a later run to resume without relying on chat memory:

- Campaign: purpose, audience, product/content link, scope and authorization, posting mode, voice, rollout and update preferences, owner and time zone; `max_posts_per_run`, `max_posts_per_day`, per-community cooldown and same-link limit.
- Access: service, account identity, read/post/mail capabilities, last verification and unresolved challenge. Never record the secret.
- Places: URL, why relevant, evidence of similar advertising or problem questions, rules and source/date, eligibility, restrictions, and status: research, eligible, history-limited, held or excluded.
- Posts: planned text and format, place and rule basis, stage, planned/actual time, account, exact approval and its scope or withdrawal, published URL, visibility and last check, moderator feedback and next action. Record uncertain observations as uncertain.
- Replies and notifications: link/context, proposed response, confirmation and sent outcome, user action needed, notification handling and status. Track the last check and avoid repeating a sent action.
- Schedule: job ID, cadence or one-time date, time zone, entry point and full path of the campaign record, delivery target, last/next run, verification, pause/cancel and missed-run recovery.

Start with at most 1 post per run, 3 posts per day, a 7-day cooldown per community, and the same link in at most 3 distinct communities in any rolling 7-day period. The user may set different limits; record them before applying them, and follow any stricter platform or community rules. Count posts across runs and schedules, using the campaign time zone for the day. An uncertain publish counts until its outcome is established. At the first warning, removal or moderator message, stop the whole rollout, record the evidence and tell the user; investigate and amend the approach before resuming.

On every scheduled or one-time run, read the record and user's latest directions. Check access, outstanding posts and replies, moderation and relevant mail; update the record and report actionable changes and failures. Scheduled runs only check and report unless the user selected unattended mode and separately approved each exact post, destination and account. Even then, publish only within the recorded limits, after early results have been shared and amendments applied, and after rechecking rules, eligibility and approval. A pending reply remains unsent until the user confirms it. If a run fails or the machine was off, report the gap and catch up once access returns; don't silently mark missed checks successful. Check the existing record and actual post before retrying an uncertain publish so a timeout does not produce a duplicate.

## Scheduler selection

Inspect the agent's actual scheduler and its current documentation and capabilities. Choose a durable scheduled agent task with access to the campaign state, browser/connectors and a way to deliver updates; verify its permissions and account context. A local task requires the machine to be running or a documented catch-up mechanism. A cloud task needs its own authorized access to the state and connectors. For a one-time check use the same entry point with a one-time trigger, and verify its registered time and zone. For a recurring task, agree a useful cadence with the user; if unspecified, propose daily checks as a starting point and adjust to activity and their preferences.

If using cron, determine the installed agent's supported non-interactive command from its own help, configure its working directory, environment, state location and output delivery, and keep credentials in the secure store. Use a project-level allowlist for the minimum tools needed to check and report. Add only necessary posting tools for a campaign explicitly set to unattended; tool permission does not enforce the exact approvals or limits, which the agent must check. Never use `--dangerously-skip-permissions`. Confirm a manual run can read the right state, perform a harmless check and deliver its result, then register and inspect the cron entry. Cron alone cannot interpret a campaign or guarantee an agent is signed in. Do not claim a schedule works from the job registration alone; report registration, the manual test and an observed scheduled run separately. Offer the user the job ID and how to pause, change and cancel it. If the environment lacks a suitable durable runner, describe the limitation and set up what is available; make the difference clear.

## Example

A person wants to promote a note-taking tool. Search for similar tools' public promotions and conversations about organizing notes. A subreddit permits a relevant promotion today; another requires an established account. Record both sets of rules and draft a tailored post for each. In confirm-each mode show the first exact post, link, place and account and wait for approval before publishing; leave the second queued and tell the user why. In draft-only mode publish neither. Check the first post if published, report its reception and apply the user's changes before broadening. If a moderator removes it, record the evidence and stop the rollout while the issue is understood. If someone asks a question, draft the answer and wait for the user's confirmation before sending it. A scheduled check reads this record and reports what it observed; it publishes only in unattended mode with separate prior approval of that exact post.
