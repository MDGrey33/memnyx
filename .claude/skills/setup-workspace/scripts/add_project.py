#!/usr/bin/env python3
"""Scaffold a project under <workspace>/projects/<slug>/ and register it.

Usage:
    add_project.py <slug> [description] [--repo <path> | --plain] [--dry-run]

Workspace = cwd (per v2 design — sessions are workspace-rooted, so the script
is always invoked from the workspace root).

A project has two roots. The notes root is always projects/<slug>; the working
notes go there. The code root holds CLAUDE.md, .claude/ and the code. They are
the same folder, or the code root is a repo elsewhere:

    mkdir <workspace>/projects/<slug>                  # fresh project, all in one
    add_project.py <slug>

    add_project.py <slug> --repo /path/to/repo         # the repo lives elsewhere

    ln -s /path/to/repo <workspace>/projects/<slug>    # the whole project is a
    add_project.py <slug>                              # link; notes go in the repo

--repo makes projects/<slug> a real folder for the notes, with a link `src` in it
that leads to the repo. The repo gets the starter files and CLAUDE.md, but no notes
folders and no ignore rules. Later runs need no --repo, except on a computer where
the link is not there yet, or leads nowhere: --repo makes it again. If the link leads to
a folder without a CLAUDE.md, a run with neither option writes nothing and stops: --repo
says that the folder is the project's repo, --plain that it is not.

A project folder with a CLAUDE.md of its own is a plain project, wherever a link `src`
in it leads: nothing is written there, and --repo refuses such a folder.

When the repo is missing, the script writes nothing and says what to do. A folder
with notes but no CLAUDE.md, .git or .claude counts as notes whose repo is missing;
--plain says that it is a project of its own after all.

When a file or folder cannot be read or written, the script stops and names the path and
the reason. What it wrote before that stays.

Idempotent. Re-running is safe: existing files are preserved, missing pieces
are filled in. The /project-registry add call at the end is skipped when the
slug is already registered. With the repo elsewhere, everything is decided before
the first write.

Use --dry-run to preview without writing anything.
"""

from __future__ import annotations

import sys

if sys.version_info < (3, 10):
    sys.exit(
        f"Python 3.10+ required (detected {sys.version_info.major}.{sys.version_info.minor}). "
        "Install a newer Python via brew, uv, or pyenv."
    )

import argparse
import json
import os
import re
import shlex
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from _common import (  # noqa: E402
    CLAUDE_MD_MEMORY_INCLUDE,
    PROJECT_SRC_LINK,
    MissingRepo,
    RepoMissingError,
    code_root,
    is_within,
    link_target,
    own_project_markers,
)

SLUG_RE = re.compile(r"^[a-z][a-z0-9-]*$")
WORKSPACE_MARKER = ".claude/skills/setup-workspace"
PROJECT_TEMPLATE_REL = ".claude/skills/setup-workspace/templates/project-CLAUDE.md.tmpl"
STARTERS_DIR_REL = ".claude/skills/setup-workspace/templates/starters/project"
REGISTRY_PATH_REL = ".claude/projects-index.json"
REGISTRY_SCRIPT_REL = ".claude/skills/project-registry/scripts/registry.py"

# Dirs to create at the notes root
PROJECT_ROOT_DIRS = ["workstreams", "sessions/active", "artifacts"]

# Patterns appended to the project's .gitignore, unless its repo lives elsewhere
GITIGNORE_PATTERNS = [
    "workstreams/",
    "sessions/",
    "collected/",
    "artifacts/",
    "contributions/",
]
GITIGNORE_HEADER = "# Per-engineer working state — never commit"

# Starter files copied (only written if missing). Edit the files under
# templates/starters/project/ to change starter content. To add or remove a
# starter, edit `_starter_maps.PROJECT_STARTERS` so init, add_project, and
# sync stay aligned.
from _starter_maps import PROJECT_STARTERS as STARTER_MAP  # noqa: E402

# Module-level state set by main()
_WORKSPACE: Path | None = None
_DRY_RUN: bool = False


def workspace() -> Path:
    if _WORKSPACE is None:
        raise RuntimeError("workspace not initialised; call main() first")
    return _WORKSPACE


def is_dry_run() -> bool:
    return _DRY_RUN


def die(msg: str) -> None:
    print(f"error: {msg}", file=sys.stderr)
    sys.exit(1)


def find_workspace() -> Path:
    cwd = Path.cwd()
    if not (cwd / WORKSPACE_MARKER).is_dir():
        die(
            f"cwd ({cwd}) doesn't look like a v2 workspace "
            f"(missing {WORKSPACE_MARKER}/).\n"
            f"hint: cd to the workspace root, "
            f"or run /setup-workspace init first."
        )
    return cwd


def validate_slug(slug: str) -> None:
    if not SLUG_RE.match(slug):
        die(f"invalid slug '{slug}': lowercase + hyphens only, must start with a letter")


def project_dir(slug: str) -> Path:
    return workspace() / "projects" / slug


def stop_if_half_moved(slug: str) -> None:
    """A killed migrate-project left these. New notes folders would be in the way of mending it."""
    for name in (f".{slug}.new", f".{slug}.old"):
        if os.path.lexists(workspace() / "projects" / name):
            die(
                f"a migrate-project run on '{slug}' was stopped, and left projects/{name}. "
                f"Run it again first; it mends this:\n  /setup-workspace migrate-project {slug}"
            )


def validate_project_dir_exists(slug: str) -> None:
    """A link that leads nowhere passes: code_root has a better message for it."""
    pdir = project_dir(slug)
    if not os.path.lexists(pdir):
        die(
            f"project directory does not exist: {pdir}\n"
            f"create it first:\n"
            f"  mkdir {pdir}                       # fresh project\n"
            f"or, for a repo that lives elsewhere, run this; it makes the folder itself:\n"
            f"  /setup-workspace add-project {slug} --repo /path/to/repo"
        )


@dataclass(frozen=True)
class Layout:
    """Where a project's two roots are."""

    notes: Path  # projects/<slug>
    code: Path  # the code root, by a path that works before the src link is made
    code_shown: Path  # the code root as the user will find it, under projects/<slug>

    @property
    def repo_elsewhere(self) -> bool:
        return self.code_shown != self.notes


@dataclass
class Plan:
    """What a run does, for the summary. With `at_once` each step is carried out as it is
    planned; without it the steps are kept, to be run when the plan is complete. A dry
    run carries out none."""

    at_once: bool
    created: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    patched: list[str] = field(default_factory=list)
    steps: list[Callable[[], None]] = field(default_factory=list)

    def add_step(self, step: Callable[[], None]) -> None:
        if is_dry_run():
            return
        if self.at_once:
            step()
        else:
            self.steps.append(step)

    def make_dir(self, path: Path) -> None:
        self.add_step(lambda: path.mkdir(parents=True, exist_ok=True))

    def write_file(self, path: Path, content: str) -> None:
        def write() -> None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)

        self.add_step(write)

    def make_link(self, link: Path, target: Path) -> None:
        def write() -> None:
            link.unlink(missing_ok=True)
            link.symlink_to(target)

        self.add_step(write)


def die_repo_missing(error: RepoMissingError) -> None:
    die(f"{error}\n{error.advice()}")


def has_claude_md(folder: Path) -> bool:
    """Path.exists() would also say no when the folder cannot be opened; this raises."""
    try:
        (folder / "CLAUDE.md").stat()
    except FileNotFoundError:
        return False
    return True


def die_src_unclear(slug: str, notes: Path, code: Path) -> None:
    """The src link may lead to the project's repo, or be a plain project's own link."""
    repo = os.path.realpath(code)
    add_project = f"/setup-workspace add-project {slug}"
    lines = [
        f"the {PROJECT_SRC_LINK} link of {notes} leads outside the project, to {repo}, "
        f"and there is no CLAUDE.md there",
        "add-project stopped; nothing was written.",
        f"If that is the project's repo, run: {add_project} --repo {shlex.quote(repo)}",
        # --repo refuses these
        *(f"Before that, move away what is now at {path}" for path in own_project_markers(notes)),
        f"If the project has no repo elsewhere, run: {add_project} --plain",
    ]
    die("\n".join(lines))


def find_layout(slug: str, *, plain: bool) -> Layout:
    """The layout of a project that is there already. Stops if its repo is missing, or if
    it is not clear whether its src link leads to its repo."""
    notes = project_dir(slug)
    validate_project_dir_exists(slug)
    try:
        code = code_root(notes)
    except RepoMissingError as error:
        if not (plain and error.kind is MissingRepo.NOTES_ONLY):
            die_repo_missing(error)
        code = notes
    if code != notes and not has_claude_md(code):
        if not plain:
            die_src_unclear(slug, notes, code)
        code = notes
    if plain and code != notes:
        die(
            f"{notes} is not a plain project: its {PROJECT_SRC_LINK} link leads to "
            f"a repo at {os.path.realpath(code)}"
        )
    return Layout(notes=notes, code=code, code_shown=code)


def layout_for_repo(slug: str, repo_arg: str) -> Layout:
    """The layout with the repo at `repo_arg`. Stops if the path or what is already at
    projects/<slug> does not allow it."""
    notes = project_dir(slug)
    if notes.is_symlink():
        try:
            code_root(notes)
        except RepoMissingError as error:
            die_repo_missing(error)
        die(
            f"{notes} is itself a link, to {link_target(notes)}\n"
            f"add-project stopped; nothing was written."
        )

    if not repo_arg:
        die("--repo is empty: give the path of the repo's folder")
    given = Path(os.path.expanduser(repo_arg))
    if not os.path.isdir(given):
        found = "it cannot be opened, or nothing was found there"
        if os.path.exists(given):
            found = "it is not a folder"
        die(f"--repo must be an existing folder, but {found}: {os.path.abspath(given)}")
    repo = Path(os.path.realpath(given))
    if os.path.samefile(repo, workspace()):
        die(f"--repo is the workspace itself: {repo}")

    if os.path.lexists(notes):
        if not notes.is_dir():
            die(f"{notes} is a file, not a folder")
        if os.path.samefile(repo, notes):
            die(f"--repo is the project folder itself: {repo}")
        if is_within(str(repo), notes):
            die(f"--repo is a folder inside the project folder {notes}: {repo}")
        own = [path.name for path in own_project_markers(notes)]
        if own:
            die(
                f"{notes} already holds a project of its own: found {', '.join(own)}\n"
                f"--repo needs a folder that holds only notes."
            )
    src = notes / PROJECT_SRC_LINK
    if os.path.lexists(src):
        if not src.is_symlink():
            kind = "folder" if src.is_dir() else "file"
            die(f"{src} exists and is a {kind}, not a link")
        if os.path.exists(src) and not os.path.samefile(src, repo):
            die(f"{src} is a link to another place: {link_target(src)}")
    return Layout(notes=notes, code=repo, code_shown=src)


def shown(path: Path) -> str:
    """A path as the summary names it: from the workspace down."""
    return str(path.relative_to(workspace()))


def link_repo(layout: Layout, plan: Plan) -> None:
    """Plan the project folder and its src link to layout.code."""
    if not layout.notes.exists():
        plan.make_dir(layout.notes)
        plan.created.append(f"{shown(layout.notes)}/")
    src = layout.code_shown
    if os.path.exists(src):  # layout_for_repo made sure that it leads to the repo
        plan.skipped.append(f"{shown(src)} (already links to {layout.code})")
        return
    entry = f"{shown(src)} -> {layout.code}"
    if src.is_symlink():
        entry += (
            f" (replaces a link that leads nowhere, or to a place that cannot be opened: "
            f"{link_target(src)})"
        )
    plan.make_link(src, layout.code)
    plan.created.append(entry)


def is_already_registered(slug: str) -> bool:
    p = workspace() / REGISTRY_PATH_REL
    if not p.exists():
        return False
    try:
        data = json.loads(p.read_text())
    except (json.JSONDecodeError, OSError):
        return False
    return slug in data.get("projects", {})


def create_dirs(layout: Layout, plan: Plan) -> None:
    dirs = [(layout.notes / d, layout.notes / d) for d in PROJECT_ROOT_DIRS]
    dirs.append((layout.code / ".claude/memory", layout.code_shown / ".claude/memory"))
    for path, path_shown in dirs:
        if path.exists():
            plan.skipped.append(f"{shown(path_shown)}/ (exists)")
        else:
            plan.make_dir(path)
            plan.created.append(f"{shown(path_shown)}/")


def read_text(path: Path) -> str:
    """The text of a file. A UnicodeDecodeError does not name the file; this error does."""
    try:
        return path.read_text()
    except UnicodeDecodeError as error:
        raise OSError(f"{path}: {error}") from error


def deploy_starters(layout: Layout, plan: Plan) -> None:
    starters_dir = workspace() / STARTERS_DIR_REL
    for src_name, dst_rel in STARTER_MAP:
        src = starters_dir / src_name
        if not src.is_file():
            die(
                f"starter missing at {src}\n"
                f"hint: re-run /setup-workspace init to redeploy."
            )
        dst = layout.code / dst_rel
        label = shown(layout.code_shown / dst_rel)
        if dst.exists():
            plan.skipped.append(f"{label} (exists)")
            continue
        plan.write_file(dst, src.read_text())
        plan.created.append(label)


MEMORY_SECTION_HEADING = "## Memory"
MEMORY_HEADING_RE = re.compile(r"(?m)^" + re.escape(MEMORY_SECTION_HEADING) + r"\s*$")


def extract_template_section(template_text: str, heading: str) -> str | None:
    """Extract one section from the project-CLAUDE.md template: the line
    matching `heading` up to (not including) the next Markdown heading line
    of any level. Returns None if `heading` isn't found. Kept generic (not
    hardcoded to Memory) so it stays correct if the template is reordered."""
    lines = template_text.splitlines()
    start = next((i for i, line in enumerate(lines) if line.strip() == heading), None)
    if start is None:
        return None
    end = next(
        (i for i in range(start + 1, len(lines)) if re.match(r"^#{1,6}\s", lines[i])),
        len(lines),
    )
    return "\n".join(lines[start:end]).rstrip("\n") + "\n"


def generate_claude_md(slug: str, description: str, layout: Layout, plan: Plan) -> None:
    """Generate a fresh CLAUDE.md from the template, or — if one already exists —
    leave it untouched (already wired / has its own unrelated Memory heading)
    or surgically patch in just the template's Memory section."""
    template = workspace() / PROJECT_TEMPLATE_REL
    dst = layout.code / "CLAUDE.md"
    label = shown(layout.code_shown / "CLAUDE.md")
    if not template.is_file():
        die(f"template missing at {template}\nhint: re-run /setup-workspace init to redeploy.")
    template_text = template.read_text()

    if dst.exists():
        existing = read_text(dst)
        if CLAUDE_MD_MEMORY_INCLUDE in existing:
            plan.skipped.append(f"{label} (exists, Memory section present)")
            return
        if MEMORY_HEADING_RE.search(existing):
            # A '## Memory' heading already exists but isn't the Memnyx
            # include — could be the project's own, unrelated convention.
            # Appending our block would produce two same-named, conflicting
            # headings, so leave it alone and let a human reconcile it.
            plan.skipped.append(
                f"{label} (exists, has its own '## Memory' section — "
                f"add `{CLAUDE_MD_MEMORY_INCLUDE}` to it by hand if that's intended)"
            )
            return
        # Pre-existing CLAUDE.md (typical when symlinking to a real repo that
        # already has its own) predates or hand-wrote the Memory convention.
        # Never regenerate/overwrite a real file — surgically append just the
        # Memory section so the project still gets the MEMORY.md auto-load.
        memory_section = extract_template_section(template_text, MEMORY_SECTION_HEADING)
        if memory_section is None:
            die(
                f"template at {template} is missing a '{MEMORY_SECTION_HEADING}' heading\n"
                f"hint: re-run /setup-workspace init to redeploy the template."
            )
        plan.write_file(dst, existing.rstrip("\n") + "\n\n" + memory_section)
        plan.patched.append(
            f"{label} (merged in Memory section — pre-existing file preserved)"
        )
        return

    content = template_text.replace("{{project_name}}", slug)
    content = content.replace("{{description}}", description or "")
    plan.write_file(dst, content)
    plan.created.append(label)


def update_gitignore(layout: Layout, plan: Plan) -> None:
    """Keep the working notes out of the repo they are in. With the repo elsewhere they
    are in no repo, so there is nothing to ignore."""
    if layout.repo_elsewhere:
        return
    gi = layout.notes / ".gitignore"
    label = shown(gi)

    if not gi.exists():
        plan.write_file(gi, "\n".join([GITIGNORE_HEADER, *GITIGNORE_PATTERNS]) + "\n")
        plan.created.append(label)
        return

    existing_lines = read_text(gi).splitlines()
    existing_set = {line.strip() for line in existing_lines}
    missing = [p for p in GITIGNORE_PATTERNS if p not in existing_set]
    if not missing:
        plan.skipped.append(f"{label} (all patterns present)")
        return
    addition = "\n".join(["", GITIGNORE_HEADER, *missing]) + "\n"
    if existing_lines and existing_lines[-1].strip() != "":
        addition = "\n" + addition

    def append() -> None:
        with gi.open("a") as f:
            f.write(addition)

    plan.add_step(append)
    n = len(missing)
    plan.created.append(f"{label} (appended {n} pattern{'s' if n != 1 else ''})")


def register(slug: str, description: str, plan: Plan) -> None:
    if is_already_registered(slug):
        plan.skipped.append(f"registry entry '{slug}' (already registered)")
        return
    entry = f"registry entry '{slug}'"
    if is_dry_run():
        entry += " (would call /project-registry add)"
        if plan.at_once:  # the script is looked for only when its turn comes
            plan.created.append(entry)
            return
    script = workspace() / REGISTRY_SCRIPT_REL
    if not script.is_file():
        die(f"registry script missing at {script}\nhint: re-run /setup-workspace init to redeploy.")
    cmd = ["python3", str(script), "add", slug]
    if description:
        cmd.append(description)

    def add() -> None:
        result = subprocess.run(cmd, cwd=str(workspace()), capture_output=True, text=True)
        if result.returncode != 0:
            msg = result.stderr.strip() or result.stdout.strip() or "registry add failed (no output)"
            die(f"registry add failed:\n{msg}")

    plan.add_step(add)
    plan.created.append(entry)


def make_plan(slug: str, description: str, layout: Layout, *, link: bool) -> Plan:
    """Go through all parts of a project. With the repo elsewhere this writes nothing: the
    plan holds the steps. Otherwise it writes as it goes. `link` says to see to the src
    link."""
    plan = Plan(at_once=not layout.repo_elsewhere)
    if link:
        link_repo(layout, plan)
    create_dirs(layout, plan)
    deploy_starters(layout, plan)
    generate_claude_md(slug, description, layout, plan)
    update_gitignore(layout, plan)
    register(slug, description, plan)
    return plan


def print_summary(slug: str, layout: Layout, plan: Plan) -> None:
    print()
    if is_dry_run():
        print("=== /setup-workspace add-project [DRY RUN] ===")
        print("(no files written; this is a preview)")
    else:
        print("=== /setup-workspace add-project complete ===")
    print(f"Project: {layout.notes}")
    print()
    if plan.created:
        verb = "Would create" if is_dry_run() else "Created"
        print(f"{verb} ({len(plan.created)}):")
        for item in plan.created:
            print(f"  + {item}")
    if plan.patched:
        verb = "Would patch" if is_dry_run() else "Patched"
        print(f"\n{verb} ({len(plan.patched)}):")
        for item in plan.patched:
            print(f"  ~ {item}")
    if plan.skipped:
        verb = "Would skip" if is_dry_run() else "Skipped"
        print(f"\n{verb} ({len(plan.skipped)}):")
        for item in plan.skipped:
            print(f"  · {item}")
    print()
    if is_dry_run():
        print("Re-run without --dry-run to apply.")
    else:
        print("Next steps:")
        print(
            f"  - Customise {layout.code_shown}/CLAUDE.md "
            "(slug + description substituted; rest is template)."
        )
        print(f"  - Start working on it: refer to '{slug}' from this workspace.")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Scaffold a project under <workspace>/projects/<slug>/ and register it.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("slug", help="Project slug (lowercase + hyphens, must start with a letter).")
    parser.add_argument(
        "description",
        nargs="?",
        default="",
        help="Optional one-line description.",
    )
    where = parser.add_mutually_exclusive_group()
    where.add_argument(
        "--repo",
        metavar="PATH",
        help=(
            "The project's repo, when it lives elsewhere. Makes projects/<slug> a folder for "
            "the notes, with a link 'src' to the repo. Also makes the link again when it is "
            "missing or leads nowhere."
        ),
    )
    where.add_argument(
        "--plain",
        action="store_true",
        help=(
            "The project has no repo elsewhere, although projects/<slug> has no CLAUDE.md and "
            "holds notes, or a link 'src' to a folder without a CLAUDE.md."
        ),
    )
    parser.add_argument("--dry-run", action="store_true", help="Preview without writing anything.")
    return parser.parse_args()


def main() -> None:
    global _WORKSPACE, _DRY_RUN
    args = parse_args()
    _DRY_RUN = args.dry_run
    _WORKSPACE = find_workspace()

    validate_slug(args.slug)
    stop_if_half_moved(args.slug)
    try:
        if args.repo is None:
            layout = find_layout(args.slug, plain=args.plain)
        else:
            layout = layout_for_repo(args.slug, args.repo)
        plan = None
        if layout.repo_elsewhere:
            plan = make_plan(args.slug, args.description, layout, link=args.repo is not None)
    except (OSError, UnicodeDecodeError) as error:
        die(f"nothing was written, because a file or folder could not be read: {error}")

    if _DRY_RUN:
        print("=== DRY RUN — nothing will be written ===\n")
    print(f"Workspace: {_WORKSPACE}")
    print(f"Slug:      {args.slug}")
    print(f"Project:   {layout.notes}")
    if layout.repo_elsewhere:
        print(f"Repo:      {os.path.realpath(layout.code)}")
    print()

    try:
        if plan is None:
            plan = make_plan(args.slug, args.description, layout, link=False)
        for step in plan.steps:
            step()
    except (OSError, UnicodeDecodeError) as error:
        die(
            f"add-project stopped before it was done, because a file or folder could not be "
            f"read or written: {error}"
        )
    print_summary(args.slug, layout, plan)


if __name__ == "__main__":
    main()
