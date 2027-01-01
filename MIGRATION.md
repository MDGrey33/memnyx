# Migration Notes

`/setup-workspace sync` copies new and updated upstream files into your workspace,
but it **never deletes**. It can't safely auto-prune, because a file present in
your workspace but absent upstream is ambiguous — it might be a skill/agent you
added locally, or one that upstream removed or renamed. `sync` lists these under
`local-only` (`?`) and leaves them in place.

So when upstream **removes or renames** a skill, an existing workspace keeps the
old copy until you delete it by hand. This page records those removals/renames so
you know what is safe to delete after syncing.

## How to apply

After `/setup-workspace sync`, review the `local-only` list. Anything below that
still exists in your workspace can be removed:

```bash
# from your workspace root
rm -rf .claude/skills/<removed-or-old-skill-name>
```

## Removed / renamed skills

| Change | Action in an existing workspace |
|---|---|
| **Removed** `setup-nemoclaw` | `rm -rf .claude/skills/setup-nemoclaw` |
| **Renamed** `voice-setup` → `setup-voice` | `rm -rf .claude/skills/voice-setup` (the new `setup-voice` deploys on sync) |

`/setup-nemoclaw` was removed because it instructed users to run an install
script from a non-existent URL and carried environment-specific content unfit for
Memnyx. If you deployed it before, delete the leftover directory as
above.

## `mmn <slug>` says that the repo is missing

`mmn <slug>` used to start in any folder `projects/<slug>`. Now it stops if the folder holds
notes folders (such as `workstreams/`) but no `CLAUDE.md`, `.claude` or `.git`, and no link `src`
to a repo. `sync` skips such a project. From the workspace root, run one of these once:

- The project has a repo elsewhere: `/setup-workspace add-project <slug> --repo <path>`.
- It has none (you made the folder by hand, say): `/setup-workspace add-project <slug> --plain`.
  This adds `CLAUDE.md`, the starter files and a `.gitignore` that ignores the notes folders, and
  registers the project.

## Two layouts for a project with a repo elsewhere

| Layout | `projects/<slug>` | Where the notes are |
|---|---|---|
| Older | is itself a link to the repo; notes root and code root are both the repo | in the repo, ignored by its git |
| New, made by `add-project --repo` | is a real folder, the notes root, with a link `src` to the repo, the code root | in the workspace |

The older layout keeps working, and moving is optional. In the new one the notes
stay when you remove or re-clone the repo. The last line of `sync` names the
projects that are still in the older layout.

### Move one project

1. Close all other sessions on the project with `/bye`.
2. From the workspace root, run `/setup-workspace migrate-project <slug> --dry-run`.
   It writes nothing and lists what would move.
3. Run it again without `--dry-run`. It first makes a checked backup of the notes in
   `projects/.<slug>.backup-<date and time>`, then moves them.

The backup is as private as the notes. Delete it yourself when you no longer need it.

### Go back by hand

There is no command for this. Close all sessions on the project with `/bye`, then work from
the workspace root. `<repo>` is the full path that `readlink projects/<slug>/src` prints.

1. Add the notes folders to `<repo>/.gitignore`, or they become visible in the repo:
   `artifacts/`, `workstreams/`, `sessions/`, `collected/` and `contributions/`.
2. Run `diff -rq <backup> projects/<slug>` with the newest backup. It shows what is new since
   the move. The link `src` is always listed.
3. Check that `<repo>` has none of these folders. If it has one, stop: never move onto a
   folder that exists. Then move them from `projects/<slug>` to `<repo>`, not from the backup.
4. Remove the link: `rm projects/<slug>/src`, with no `/` at the end. Then remove the empty
   folder: `rmdir projects/<slug>`. If that refuses, move what is left to a safe place first.
   Only when the folder is gone, set the link: `ln -s <repo> projects/<slug>`.
5. Run `git status` in `<repo>` before any commit. If it lists notes, correct `.gitignore`.
