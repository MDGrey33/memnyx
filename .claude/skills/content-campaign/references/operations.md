# Campaign operations

## Record and run

Keep one private campaign folder in the user's chosen workspace. Use a simple readable document or the agent's existing task store; restrict access because it may contain account names, community links and conversations. Do not store credentials. Keep enough state for a later run to resume without relying on chat memory:

- Campaign: purpose, audience, product/content link, scope and authorization, voice, rollout and update preferences, owner and time zone.
- Access: service, account identity, read/post/mail capabilities, last verification and unresolved challenge. Never record the secret.
- Places: URL, why relevant, evidence of similar advertising or problem questions, rules and source/date, eligibility, restrictions, and status: research, eligible, building history, held or excluded.
- Posts: planned text and format, place and rule basis, stage, planned/actual time, account, published URL, visibility and last check, moderator feedback and next action. Record uncertain observations as uncertain.
- Replies and notifications: link/context, proposed response, confirmation and sent outcome, user action needed, notification handling and status. Track the last check and avoid repeating a sent action.
- Schedule: job ID, cadence or one-time date, time zone, entry point and campaign record, delivery target, last/next run, verification, pause/cancel and missed-run recovery.

On every scheduled or one-time run, read the record and user's latest directions. Check access, outstanding posts and replies, moderation and relevant mail; update the record, report actionable changes and any failures, and make the next authorized rollout step only after the early results have been shared and amendments applied. A pending reply remains unsent until the user confirms it. If a run fails or the machine was off, report the gap and catch up once access returns; don't silently mark missed checks successful. Check the existing record and actual post before retrying an uncertain publish so a timeout does not produce a duplicate.

## Scheduler selection

Inspect the agent's actual scheduler and its current documentation and capabilities. Choose a durable scheduled agent task with access to the campaign state, browser/connectors and a way to deliver updates; verify its permissions and account context. A local task requires the machine to be running or a documented catch-up mechanism. A cloud task needs its own authorized access to the state and connectors. For a one-time check use the same entry point with a one-time trigger, and verify its registered time and zone. For a recurring task, agree a useful cadence with the user; if unspecified, propose daily checks as a starting point and adjust to activity and their preferences.

If using cron, determine the installed agent's supported non-interactive command from its own help, configure its working directory, environment, state location and output delivery, and keep credentials in the secure store. Confirm a manual run can read the right state, perform a harmless check and deliver its result, then register and inspect the cron entry. Cron alone cannot interpret a campaign or guarantee an agent is signed in. Do not claim a schedule works from the job registration alone; report registration, the manual test and an observed scheduled run separately. Offer the user the job ID and how to pause, change and cancel it. If the environment lacks a suitable durable runner, describe the limitation and set up what is available; make the difference clear.

## Example

A person wants to promote a note-taking tool. Search for similar tools' public promotions and conversations about organizing notes. A subreddit permits a relevant promotion today; another requires an established account. Record both sets of rules and draft a tailored post for each. Publish the first within the agreed campaign scope, leave the second queued, and contribute useful non-promotional answers where appropriate. Check the first post, report its reception and apply the user's changes before broadening. If a moderator removes it, record the evidence and stop posting there while the rule is understood. If someone asks a question, draft the answer and wait for the user's confirmation before sending it. A scheduled check reads this same record, checks the post and relevant notifications, and reports what it actually observed.
