#!/usr/bin/env python3
"""Shared helpers for the setup-workspace scripts (init.py, add_project.py,
migrate_project.py, sync.py, launcher.py).

Kept deliberately small: the marker-path constants, the error-exit helper, the
workspace/boilerplate detectors, a single workspace resolver whose strictness
is parameterised (init may target a workspace that does not exist yet; sync and
launcher require an already-initialised one), the rule for where a project's
repo is, with the advice to give when it is missing, and a clean environment for git.
"""

from __future__ import annotations

import enum
import functools
import os
import subprocess
import sys
from pathlib import Path

# Marker files that identify a workspace vs a boilerplate source clone.
WORKSPACE_MARKER_REL = ".claude/.workspace"
BOILERPLATE_MARKER_REL = ".claude/skills/setup-workspace/templates/workspace-CLAUDE.md.tmpl"

# The @-include that auto-loads a CLAUDE.md's MEMORY.md index at session
# start. Shared by add_project.py (detects/patches it in) and sync.py
# (detects it and surfaces an advisory) — keep as the single definition so
# the two scripts can't silently disagree about whether it's present.
CLAUDE_MD_MEMORY_INCLUDE = "@.claude/memory/MEMORY.md"


def die(msg: str) -> None:
    print(f"error: {msg}", file=sys.stderr)
    sys.exit(1)


def is_v2_workspace(p: Path) -> bool:
    return (p / WORKSPACE_MARKER_REL).is_file()


def is_v2_boilerplate(p: Path) -> bool:
    return (p / BOILERPLATE_MARKER_REL).is_file()


def resolve_workspace(workspace_arg: str, *, require_workspace: bool = True) -> Path:
    """Resolve a workspace path argument to an absolute Path.

    require_workspace=True  (sync, launcher): the path must be an existing,
        initialised workspace (has the .workspace marker).
    require_workspace=False (init): the workspace may not exist yet — init
        creates it — so only reject a path that exists but is not a directory.
    """
    p = Path(workspace_arg).expanduser().resolve()
    if not require_workspace:
        if p.exists() and not p.is_dir():
            die(f"workspace path is not a directory: {p}")
        return p
    if not p.is_dir():
        die(f"workspace path is not a directory: {p}")
    if not is_v2_workspace(p):
        die(f"{p} is not a v2 workspace (missing {WORKSPACE_MARKER_REL}). Run /setup-workspace init first.")
    return p


# --- Where a project's repo is ----------------------------------------------

# The link inside projects/<slug> that leads to a repo living elsewhere.
PROJECT_SRC_LINK = "src"

# Working-notes folders. A real project folder (not a link to a repo) that has any
# of these but no CLAUDE.md, .git or .claude holds only the notes; its repo lives
# elsewhere.
PROJECT_NOTES_DIRS = ("artifacts", "workstreams", "sessions", "collected", "contributions")

# What makes a folder a project of its own, so that it cannot be the notes folder
# of a repo elsewhere. (.git is a file in a worktree or submodule.)
OWN_PROJECT_MARKERS = ("CLAUDE.md", ".claude", ".git")


class MissingRepo(enum.Enum):
    """The ways a project's repo can be missing."""

    PROJECT_LINK = "project-link"  # projects/<slug> is itself a link that leads nowhere
    SRC_LINK = "src-link"  # no CLAUDE.md, and its src link leads nowhere
    NOTES_ONLY = "notes-only"  # notes, nothing of a project's own, no link to a repo


class RepoMissingError(Exception):
    """A project's repo is not on this computer. The message names the project's path
    and says why; `kind` says the same for code, and `advice()` says what the user can
    do about it. Not an OSError, so that a handler for ordinary file errors does not
    swallow it. The launcher has a copy of these texts: see code_root()."""

    def __init__(self, message: str, *, project: Path, kind: MissingRepo) -> None:
        super().__init__(message)
        self.project = project
        self.kind = kind

    def advice(self) -> str:
        """How to repair it, one sentence a line, with no script's own prefix. The
        launcher is a shell script and needs its own copy, so keep these plain."""
        add_project = f"/setup-workspace add-project {self.project.name}"
        if self.kind is MissingRepo.PROJECT_LINK:
            # add-project refuses a project that is a link, so do not send anyone there.
            return (
                f"The link points to {link_target(self.project)}\n"
                f"Put the repo back at that place, or point the link at the repo's new place."
            )
        clone = f"Clone the repo and run: {add_project} --repo <path>"
        src = self.project / PROJECT_SRC_LINK
        # add-project refuses --repo while any of these is there.
        in_the_way = own_project_markers(self.project)
        if self.kind is MissingRepo.NOTES_ONLY and os.path.lexists(src):
            in_the_way.append(src)  # not a link to a repo, and --repo does not replace it
        move_away = [f"Before that, move away what is now at {path}" for path in in_the_way]
        if self.kind is MissingRepo.SRC_LINK:
            lines = [f"The {PROJECT_SRC_LINK} link points to {link_target(src)}", clone, *move_away]
            if in_the_way:  # it may be a plain project with a src link of its own
                lines.append(
                    f"If the project has no repo elsewhere, repair the {PROJECT_SRC_LINK} link "
                    f"or remove it"
                )
            return "\n".join(lines)
        lines = [clone, *move_away]
        lines.append(f"If the project has no repo elsewhere, run: {add_project} --plain")
        return "\n".join(lines)


def own_project_markers(project: Path) -> list[Path]:
    """What is in the folder of OWN_PROJECT_MARKERS, links that lead nowhere included."""
    return [project / name for name in OWN_PROJECT_MARKERS if os.path.lexists(project / name)]


def link_target(link: Path) -> str:
    """Where a link points, as an absolute path. The place need not exist."""
    return os.path.join(os.path.abspath(link.parent), os.readlink(link))


def is_within(path: str, folder: Path) -> bool:
    """Whether `path`, a real path, is `folder` or inside it. Compares the folders
    themselves, not their names: a file system may ignore letter case."""
    return any(os.path.samefile(p, folder) for p in (path, *Path(path).parents))


def code_root(project: Path) -> Path:
    """The folder holding a project's CLAUDE.md, .claude/ and code. `project` is the
    path of projects/<slug>. Raises RepoMissingError if the repo is missing, so that
    a missing repo cannot be used as a path by mistake. In this order:

    0. `project` is itself a link: `project`, whatever the repo behind it holds;
       missing if the link leads nowhere (dangling, or a loop).
    1. It has a CLAUDE.md of its own: `project`, wherever `src` leads. A notes folder
       never has one, as that is in the repo; a plain project may link `src` to a
       shared folder, where nothing may be written.
    2. `src` is a link to a folder outside the project: `project/src`.
    3. `src` is a link that leads nowhere (dangling, or a loop): missing.
    4. A notes folder is there, and no .git (a folder or a file) or .claude: missing
       (the `src` link was not made yet on this computer).
    5. Anything else, including a path that does not exist: `project` itself.

    A `src` link to a file, to the project itself or to a folder inside it falls
    through to 4 and 5. "Outside" compares real locations, since a folder above the
    project may be a link; the answer is still built from the argument. Only looks.
    Uses os.path because Path.resolve() raises on a link loop in some Python
    versions.

    The `mmn` launcher cannot call this, so _mmn_code_root in templates/memnyx.sh.tmpl
    is a copy of this rule and of the texts of RepoMissingError. Change both together;
    test_code_root_copies.py runs both on the same cases."""
    if os.path.islink(project):
        if not os.path.exists(project):
            raise RepoMissingError(
                f"the repo of {project} is missing: the project folder is a link that "
                f"leads nowhere, or to a place that cannot be opened",
                project=project,
                kind=MissingRepo.PROJECT_LINK,
            )
        return project
    if os.path.exists(project / "CLAUDE.md"):
        return project
    src = project / PROJECT_SRC_LINK
    if os.path.islink(src):
        if not os.path.exists(src):
            raise RepoMissingError(
                f"the repo of {project} is missing: its {PROJECT_SRC_LINK} link "
                f"leads nowhere, or to a place that cannot be opened",
                project=project,
                kind=MissingRepo.SRC_LINK,
            )
        if os.path.isdir(src) and not is_within(os.path.realpath(src), project):
            return src
    has_notes = any(os.path.isdir(project / name) for name in PROJECT_NOTES_DIRS)
    if has_notes and not any(os.path.lexists(project / name) for name in (".git", ".claude")):
        raise RepoMissingError(
            f"the repo of {project} is missing: it holds notes but no CLAUDE.md, "
            f"and no {PROJECT_SRC_LINK} link to a repo elsewhere",
            project=project,
            kind=MissingRepo.NOTES_ONLY,
        )
    return project


def git_env() -> dict[str, str]:
    """The environment for asking git about a folder. Without the caller's GIT_ variables
    (GIT_DIR and others), which can make git answer for another repo. In English, as callers
    read the messages, and with no lock taken only to look."""
    env = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    return {**env, "LC_ALL": "C", "GIT_OPTIONAL_LOCKS": "0"}


# --- CLAUDE.md layering (base / fork overlay / local overlay) --------------
#
# A workspace's CLAUDE.md is layered: an upstream base, an optional fork overlay
# (CLAUDE.fork.md), and a native CLAUDE.local.md. Whether a source ships a fork
# overlay is decided by git provenance — the actual definition of a fork — not by
# a flag or by the overlay's contents (which may be temporarily empty).

# owner/repo of the canonical Memnyx upstream; a source whose origin is this is
# canonical, anything else is a fork.
CANONICAL_REPO = "mdgrey33/memnyx"

# A fork's REAL overlay content lives at the source REPO ROOT as CLAUDE.fork.md —
# outside the .claude/skills/ tree that `sync` overwrites wholesale, so fork content
# is never clobbered by a skill sync. This is the canonical, preferred source.
FORK_OVERLAY_FILE_REL = "CLAUDE.fork.md"

# The bundled stub template ships WITH the skill (identical in Memnyx and forks):
# Memnyx ships it empty. It is ONLY a bootstrap fallback — used to seed a workspace's
# CLAUDE.fork.md for a fork that has not yet authored its repo-root CLAUDE.fork.md.
# Once the fork adds that file, the repo-root file wins (see fork_overlay_source).
FORK_OVERLAY_TEMPLATE_REL = ".claude/skills/setup-workspace/templates/CLAUDE.fork.md.tmpl"

# Seed for the local overlay (CLAUDE.local.md). Managed by the layer logic —
# seeded if missing, never overwritten — NOT the generic starter walk, so seeding
# can be gated on the base being layered (avoids duplicating Conventions onto a
# not-yet-split monolith).
LOCAL_OVERLAY_SEED_REL = ".claude/skills/setup-workspace/templates/starters/workspace/CLAUDE.local.md"

# Injected into the base CLAUDE.md's "Layered overlays" section in place of the
# {{fork_overlay_include}} placeholder when a fork overlay is active; empty otherwise.
FORK_OVERLAY_INCLUDE_BLOCK = (
    "- **`CLAUDE.fork.md`** — fork-specific additions, owned by the boilerplate fork; "
    "overwritten from source on sync.\n\n@CLAUDE.fork.md\n"
)

# Marks a base CLAUDE.md as layered (vs a legacy monolith). Both init and sync gate
# overlay seeding on its presence, so it lives here, shared by one definition.
LAYERED_OVERLAYS_MARKER = "## Layered overlays"


def render_template(path: Path, workspace: Path) -> str:
    """Substitute the workspace placeholders in a template's text. One renderer
    shared by init and sync, so the base/fork/local files render identically."""
    return (
        path.read_text(encoding="utf-8")
        .replace("{{workspace_name}}", workspace.name)
        .replace("{{workspace_path}}", str(workspace))
    )


def layer_symlink_refusal(dst: Path) -> str | None:
    """The refusal reason if dst is a symlink, else None. A layer write must never
    follow a symlink out of the workspace and clobber an external target; callers
    consult this BEFORE any existence check or write, because Path.exists() is False
    for a dangling symlink. realpath, as Path.resolve() raises on a link loop in some
    Python versions. Returns the bare reason — init and sync wrap it in their
    own skipped/actions phrasing — so the is_symlink rule lives in one place."""
    if dst.is_symlink():
        return f"{dst.name} is a symlink to {os.path.realpath(dst)}; remove the symlink and re-run"
    return None


def base_is_layered(dst: Path) -> bool | None:
    """Whether the base CLAUDE.md at dst carries LAYERED_OVERLAYS_MARKER. None when
    that can't be determined — dst is absent, not a regular file, or unreadable /
    non-UTF-8 — so a legacy non-UTF-8 base never crashes a caller; the caller
    decides how to treat the unknown. One definition of 'is the base layered?',
    shared by init's overlay gate and sync's layer reconciliation."""
    if not dst.is_file():
        return None
    try:
        return LAYERED_OVERLAYS_MARKER in dst.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _normalize_repo(url: str) -> str:
    """Reduce a git remote URL to a lowercase `owner/repo`, ignoring protocol,
    host, and a trailing `.git` (handles both https and scp-style ssh URLs)."""
    u = url.strip()
    if u.endswith(".git"):
        u = u[:-4]
    u = u.replace(":", "/")  # git@github.com:owner/repo -> .../owner/repo
    parts = [p for p in u.split("/") if p]
    return "/".join(parts[-2:]).lower() if len(parts) >= 2 else u.lower()


@functools.lru_cache(maxsize=None)
def classify_source(source: Path) -> str:
    """'canonical' if the source's git `origin` is the canonical Memnyx repo,
    'fork' if it resolves to any other repo, or 'unknown' if the origin can't be
    read (not a git clone, git unavailable, lookup times out). Cached — the origin
    is invariant for the process. Callers MUST NOT coerce 'unknown' into a layer
    mutation: an unreadable origin on a canonical workspace must not silently flip
    it to fork shape (see reconcile_claude_layers)."""
    try:
        result = subprocess.run(
            ["git", "-C", str(source), "remote", "get-url", "origin"],
            capture_output=True, text=True, timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    if result.returncode != 0:
        return "unknown"
    return "canonical" if _normalize_repo(result.stdout) == CANONICAL_REPO else "fork"


def source_is_fork(source: Path) -> bool:
    """True only when the source is provably a fork. 'unknown' is not a fork — at
    init that means no overlay is deployed (safe default on a fresh workspace)."""
    return classify_source(source) == "fork"


def fork_overlay_source(source: Path) -> Path | None:
    """The file a fork's CLAUDE.fork.md is rendered from, or None if the source is
    not a fork or provides no overlay. Precedence: the fork's repo-root CLAUDE.fork.md
    (its real, sync-safe content home) wins; the bundled stub template is only a
    bootstrap fallback for a fork that has not authored one yet. One resolver, so
    init, sync, and the base `@`-include all agree on the source (a base that
    `@`-includes CLAUDE.fork.md while the overlay write finds nothing is the dangling
    -include bug this unification prevents)."""
    if not source_is_fork(source):
        return None
    repo_root = source / FORK_OVERLAY_FILE_REL
    if repo_root.is_file():
        return repo_root
    stub = source / FORK_OVERLAY_TEMPLATE_REL
    if stub.is_file():
        return stub
    return None


def fork_overlay_active(source: Path) -> bool:
    """Whether the source provides a fork overlay — a fork AND some overlay source
    (repo-root CLAUDE.fork.md or the bootstrap stub). Gates the base's
    `@CLAUDE.fork.md` include so it is never added for a file that will not be
    written."""
    return fork_overlay_source(source) is not None


def fork_include_block(source: Path) -> str:
    return FORK_OVERLAY_INCLUDE_BLOCK if fork_overlay_active(source) else ""
