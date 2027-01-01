#!/usr/bin/env python3
"""Sync upstream-owned content from a v2 boilerplate source to a workspace.

Usage:
    sync.py --workspace <path> [--source <path>]                  # report only
    sync.py --workspace <path> [--source <path>] --apply-all      # apply every update + new file (incl. starter new)
    sync.py --workspace <path> [--source <path>] --apply <relpath>...   # apply specific files

Walks two surfaces:

  1. Upstream-owned content (`.claude/skills/**`, `.claude/agents/**`,
     `.claude/hooks/memnyx/**`, `.claude/docs/agent-guardrails.md`) — fully bucketed
     and acted on.
  2. Starter files (workspace-level + per-registered-project) — bucketed
     with the `update` bucket SUPPRESSED. Starters are user-evolved after
     init; sync only ever offers to deploy `new` ones, never to overwrite
     a workspace copy that has diverged from source.

A project's starters belong at its code root, the folder with its CLAUDE.md and
.claude/. That is projects/<slug> (which may itself be a link to a repo), or, when
projects/<slug> is a real folder with no CLAUDE.md and a link `src` to a repo
elsewhere, that repo; the plan then shows them as projects/<slug>/src/... A project
whose repo is missing is skipped: nothing is written for it, and the output says why
and how to repair it. That includes a folder with notes but no CLAUDE.md, .git or
.claude. The rest of the sync goes on, and a missing repo does not change the exit code. The same
holds for a project whose link `src` leads to a folder with no CLAUDE.md either, and for
a project's file or folder that cannot be read or written: it is named with the reason,
and everything else goes on.

The last line of the output names the projects where projects/<slug> is itself a link to a
repo, if there are any, and the command that moves one to the other layout. It is
information only.

Bucket meanings:
    unchanged    workspace matches source
    update       workspace differs from source (locally edited or upstream changed)
                   — only actionable for upstream-owned content; for starters,
                   surfaced as `divergent` and never applied
    new          source has the file, workspace doesn't
    local-only   workspace has the file, source doesn't (user-added)

Default mode prints the plan and exits. Apply modes copy source-version files
to the workspace for the named (or all) actionable paths. local-only files are
never touched — sync doesn't remove user-added content.

Source path defaults to the absolute path stored in `<workspace>/.claude/.source`
(written by `init.py`). Pass `--source` explicitly to override.

Does NOT touch user-evolved content directly: CLAUDE.md, MEMORY.md, lessons-learned.md,
identity, workstreams, sessions, settings.json, project-context.md, or other
.claude/docs/* templates. The starter walk does *report* divergence for files in
these categories, but never overwrites. One narrow exception: on --apply-all,
settings.json gets the Memnyx-owned compaction-safeguard hook entries added
(recognised by their exact command; duplicates of them removed) and a
statusLine only if no settings scope has one; nothing else in it is changed or
removed (see _hooks.py). It also gets the permission allow entries that are new
in this release, each listed in the plan first; retired entries are reported,
never removed (see _allow.py).
"""

from __future__ import annotations

import sys

if sys.version_info < (3, 10):
    sys.exit(
        f"Python 3.10+ required (detected {sys.version_info.major}.{sys.version_info.minor}). "
        "Install a newer Python via brew, uv, or pyenv."
    )

import argparse
import filecmp
import json
import os
import shutil
from pathlib import Path

from _starter_maps import PROJECT_STARTERS, WORKSPACE_STARTERS
from _common import (
    die, is_v2_boilerplate, resolve_workspace, BOILERPLATE_MARKER_REL,
    classify_source, fork_overlay_source, fork_include_block, render_template,
    LOCAL_OVERLAY_SEED_REL,
    layer_symlink_refusal, base_is_layered,
    CLAUDE_MD_MEMORY_INCLUDE,
    RepoMissingError, code_root,
)
from add_project import has_claude_md
import launcher  # launcher.write_memnyx_sh regenerates the mmn shell launcher on apply
import _hooks  # wires the compaction-safeguard hooks into settings.json
import _allow  # adds newly shipped permission entries to settings.json

SOURCE_REF_REL = ".claude/.source"
REGISTRY_REL = ".claude/projects-index.json"

SYNCED_DIRS = [".claude/skills", ".claude/agents", ".claude/hooks/memnyx"]
SYNCED_FILES = [".claude/docs/agent-guardrails.md"]

STARTERS_WORKSPACE_DIR_REL = ".claude/skills/setup-workspace/templates/starters/workspace"
STARTERS_PROJECT_DIR_REL = ".claude/skills/setup-workspace/templates/starters/project"

# Skipped during comparison (runtime artifacts, OS metadata).
SKIP_DIR_NAMES = {"__pycache__"}
SKIP_FILE_NAMES = {".DS_Store"}


def resolve_source(source_arg: str | None, workspace: Path) -> Path:
    if source_arg:
        p = Path(source_arg).expanduser().resolve()
    else:
        ref = workspace / SOURCE_REF_REL
        if not ref.is_file():
            die(
                f"no source path provided and {SOURCE_REF_REL} not found in workspace.\n"
                f"hint: pass --source <path>, or re-run init to record the source."
            )
        recorded = ref.read_text().strip()
        if not recorded:
            die(f"{ref} is empty. Pass --source <path> explicitly.")
        p = Path(recorded).expanduser().resolve()

    if not p.is_dir():
        die(f"source path is not a directory: {p}")
    if not is_v2_boilerplate(p):
        die(f"source at {p} is not a v2 boilerplate (missing {BOILERPLATE_MARKER_REL})")
    return p


def walk_synced(root: Path, rel_root: str) -> list[str]:
    """Walk root/rel_root, return sorted list of relative paths (from root). Skips runtime artifacts."""
    base = root / rel_root
    if not base.is_dir():
        return []
    result = []
    for p in base.rglob("*"):
        if not p.is_file():
            continue
        if any(part in SKIP_DIR_NAMES for part in p.relative_to(root).parts):
            continue
        if p.name in SKIP_FILE_NAMES:
            continue
        result.append(str(p.relative_to(root)))
    return sorted(result)


def build_plan(workspace: Path, source: Path) -> dict:
    """Return upstream-owned buckets keyed as {update, new, local_only, unchanged} (relative paths)."""
    source_paths: set[str] = set()
    workspace_paths: set[str] = set()

    for d in SYNCED_DIRS:
        source_paths.update(walk_synced(source, d))
        workspace_paths.update(walk_synced(workspace, d))
    for f in SYNCED_FILES:
        if (source / f).is_file():
            source_paths.add(f)
        if (workspace / f).is_file():
            workspace_paths.add(f)

    update, new, local_only, unchanged = [], [], [], []

    for rel in sorted(source_paths | workspace_paths):
        src = source / rel
        dst = workspace / rel
        in_src = src.is_file()
        in_dst = dst.is_file()
        if in_src and not in_dst:
            new.append(rel)
        elif in_dst and not in_src:
            local_only.append(rel)
        elif in_src and in_dst:
            if filecmp.cmp(src, dst, shallow=False):
                unchanged.append(rel)
            else:
                update.append(rel)

    return {"update": update, "new": new, "local_only": local_only, "unchanged": unchanged}


def registered_project_slugs(workspace: Path) -> list[str]:
    """Read the workspace registry. Empty list if missing/malformed."""
    registry = workspace / REGISTRY_REL
    if not registry.is_file():
        return []
    try:
        data = json.loads(registry.read_text())
    except (json.JSONDecodeError, OSError):
        return []
    return sorted((data.get("projects") or {}).keys())


def project_code_roots(
    workspace: Path, problems: list[str]
) -> tuple[dict[str, Path], list[RepoMissingError], list[str]]:
    """The code root of each registered project by slug, an error for each project whose
    repo is missing, and a text for each project whose src link leads to a folder with no
    CLAUDE.md: that may not be its repo. A project with nothing at projects/<slug> is in
    none; that is surfaced by /project-registry, not here. Here and below, `problems`
    collects a line for each file or folder of a project that could not be read or written."""
    roots: dict[str, Path] = {}
    missing: list[RepoMissingError] = []
    unclear: list[str] = []
    for slug in registered_project_slugs(workspace):
        project_dir = workspace / "projects" / slug
        # A link that leads nowhere is not "nothing there": code_root reports it.
        if not os.path.islink(project_dir) and not os.path.isdir(project_dir):
            continue
        try:
            code = code_root(project_dir)
        except RepoMissingError as error:
            missing.append(error)
            continue
        except OSError as error:
            problems.append(f"{project_dir}: {error}")
            continue
        try:
            held_back = code != project_dir and not has_claude_md(code)
        except OSError:
            held_back = False  # cannot be opened: its files are named among the problems
        if held_back:
            unclear.append(
                f"{project_dir}: its src link leads outside the project, to "
                f"{os.path.realpath(code)}, and there is no CLAUDE.md there\n"
                f"    Run: /setup-workspace add-project {slug} (it writes nothing and says how to go on)"
            )
        else:
            roots[slug] = code
    return roots, missing, unclear


def _categorise(src: Path, dst: Path) -> str:
    in_src = src.is_file()
    in_dst = dst.is_file()
    if in_src and not in_dst:
        return "new"
    if in_dst and not in_src:
        return "local_only"
    if in_src and in_dst:
        return "unchanged" if filecmp.cmp(src, dst, shallow=False) else "divergent"
    return "missing"


def build_starter_plan(
    workspace: Path, source: Path, code_roots: dict[str, Path], problems: list[str]
) -> dict:
    """Walk starter files (workspace + each project in `code_roots`, at its code root).

    Returns {divergent, new, local_only, unchanged} lists of display paths
    (`<starter-class>/<dest-relpath>`, e.g. `workspace/.gitignore` or
    `projects/foo/.claude/memory/MEMORY.md`, or `projects/foo/src/.claude/...` when
    the repo is elsewhere) and the dicts `sources` and `dests` mapping each display
    path to its absolute source and destination Path. `divergent` mirrors
    the `update` bucket but is never actionable — starters are user-evolved.
    """
    divergent, new, local_only, unchanged = [], [], [], []
    sources: dict[str, Path] = {}
    dests: dict[str, Path] = {}

    starters_workspace = source / STARTERS_WORKSPACE_DIR_REL
    if starters_workspace.is_dir():
        for src_name, dst_relpath in WORKSPACE_STARTERS:
            src_path = starters_workspace / src_name
            dst_path = workspace / dst_relpath
            display = f"workspace/{dst_relpath}"
            sources[display] = src_path
            dests[display] = dst_path
            bucket = _categorise(src_path, dst_path)
            if bucket == "new":
                new.append(display)
            elif bucket == "divergent":
                divergent.append(display)
            elif bucket == "unchanged":
                unchanged.append(display)
            elif bucket == "local_only":
                local_only.append(display)
            # "missing" (neither side has it) is impossible here since WORKSPACE_STARTERS lists source files

    starters_project = source / STARTERS_PROJECT_DIR_REL
    if starters_project.is_dir():
        for slug, code in code_roots.items():
            project_dir = workspace / "projects" / slug
            for src_name, dst_relpath in PROJECT_STARTERS:
                src_path = starters_project / src_name
                dst_path = code / dst_relpath
                display = f"projects/{slug}/{dst_path.relative_to(project_dir)}"
                sources[display] = src_path
                dests[display] = dst_path
                try:
                    bucket = _categorise(src_path, dst_path)
                except OSError as error:
                    problems.append(f"{display}: {error}")
                    continue
                if bucket == "new":
                    new.append(display)
                elif bucket == "divergent":
                    divergent.append(display)
                elif bucket == "unchanged":
                    unchanged.append(display)
                elif bucket == "local_only":
                    local_only.append(display)

    return {
        "divergent": sorted(divergent),
        "new": sorted(new),
        "local_only": sorted(local_only),
        "unchanged": sorted(unchanged),
        "sources": sources,
        "dests": dests,
    }


def claude_md_missing_memory_include(
    workspace: Path, code_roots: dict[str, Path], problems: list[str]
) -> list[Path]:
    """Return CLAUDE.md paths (workspace + each project's code root) that do not
    reference `@.claude/memory/MEMORY.md`. Templates ship with this `@`-include so
    the MEMORY.md index auto-loads at session start; existing deployed CLAUDE.md
    files are user-evolved and never modified by sync — this surfaces drift as
    an advisory hint only.
    """
    missing: list[Path] = []
    candidates = [workspace / "CLAUDE.md"]
    candidates.extend(code / "CLAUDE.md" for code in code_roots.values())
    for cm in candidates:
        try:
            if cm.is_file() and CLAUDE_MD_MEMORY_INCLUDE not in cm.read_text(encoding="utf-8"):
                missing.append(cm)
        except (OSError, UnicodeDecodeError) as error:
            if cm != candidates[0]:  # the workspace's own is for reconcile_claude_layers
                problems.append(f"{cm.relative_to(workspace)}: {error}")
    return missing


def print_missing_repos(missing: list[RepoMissingError]) -> None:
    if not missing:
        return
    print()
    print(f"== repo missing ({len(missing)}) — project skipped, nothing written for it ==")
    for error in missing:
        print(f"! {error}")
        for line in error.advice().splitlines():
            print(f"    {line}")


def print_unclear(unclear: list[str]) -> None:
    if not unclear:
        return
    print()
    print(f"== src link unclear ({len(unclear)}) — project skipped, nothing written for it ==")
    for text in unclear:
        print(f"! {text}")


def print_problems(problems: list[str]) -> None:
    if not problems:
        return
    print()
    print(f"== project files that could not be read or written ({len(problems)}) ==")
    for problem in problems:
        print(f"! {problem}")


def print_older_layout(
    workspace: Path, code_roots: dict[str, Path], *, after_section: bool = False
) -> None:
    """The last line: the projects where projects/<slug> is itself a link to a repo. With
    `after_section`, a blank line keeps it apart from the section printed before it."""
    links = [slug for slug in code_roots if (workspace / "projects" / slug).is_symlink()]
    older = [slug for slug in links if os.path.isdir(workspace / "projects" / slug)]
    if older:
        if after_section:
            print()
        print(f"Optional: projects still in the older layout: {', '.join(older)}. "
              f"To move one, start with: /setup-workspace migrate-project <slug> --dry-run")


def print_claude_md_memory_advisory(missing: list[Path]) -> None:
    if not missing:
        return
    print()
    print("Hint: the following CLAUDE.md file(s) do not @-include their MEMORY.md.")
    print(f"Add a line `{CLAUDE_MD_MEMORY_INCLUDE}` to auto-load the memory index")
    print("at session start (template addition). Sync does not modify CLAUDE.md.")
    for cm in missing:
        print(f"  · {cm}")


def render_base_claude_md(source: Path, workspace: Path) -> str:
    c = render_template(source / BOILERPLATE_MARKER_REL, workspace)
    return c.replace("{{fork_overlay_include}}", fork_include_block(source))


def _safe_layer_write(dst: Path, content: str, label: str, actions: list[str]) -> None:
    """Write a layer file, refusing a symlinked destination — mirrors the symlink
    refusal apply_paths enforces, so sync never follows a link out of the workspace
    and clobbers an external target."""
    reason = layer_symlink_refusal(dst)
    if reason:
        actions.append(f"{label} — refused: {reason}")
        return
    dst.write_text(content, encoding="utf-8")
    actions.append(f"{label} — written")


def reconcile_claude_layers(workspace: Path, source: Path, apply: bool) -> list[str]:
    """Reconcile the three CLAUDE.md layers — kept separate from the file-copy
    buckets because base/fork/local are generated from templates with substitution.

      base   CLAUDE.md        overwritten from the rendered base template
      fork   CLAUDE.fork.md   overwritten from the fork's repo-root CLAUDE.fork.md
                              (or the bootstrap stub) — forks only
      local  CLAUDE.local.md  seeded from its template if absent; never overwritten

    Two guards protect ALL three layers (touch nothing if either trips):
      * classification 'unknown' — the source's git origin can't be read, so we
        can't tell canonical from fork; never guess (a transient failure must not
        flip a canonical workspace into fork shape).
      * legacy monolith — the base lacks the '## Layered overlays' marker; hold
        every layer until the user runs the one-time split (else the local seed
        would duplicate the monolith's Conventions and a fork overlay would be
        written that nothing references).
    """
    actions: list[str] = []

    kind = classify_source(source)  # cached: one git lookup per process
    if kind == "unknown":
        actions.append("layers — SKIPPED: source git origin unreadable; cannot classify canonical-vs-fork, base/fork/local left untouched")
        return actions

    base_dst = workspace / "CLAUDE.md"
    if not base_dst.is_file():
        actions.append("CLAUDE.md — missing; run init (sync does not create the base)")
        return actions
    if not base_is_layered(base_dst):
        actions.append("CLAUDE.md — SKIPPED: legacy monolithic, unreadable, or non-UTF-8 base (no '## Layered overlays'); run the one-time split first. Fork overlay + local seed held until then.")
        return actions
    existing = base_dst.read_text(encoding="utf-8")

    # base
    rendered = render_base_claude_md(source, workspace)
    if existing == rendered:
        actions.append("CLAUDE.md — unchanged (base)")
    elif apply:
        _safe_layer_write(base_dst, rendered, "CLAUDE.md (base)", actions)
    else:
        actions.append("CLAUDE.md — would overwrite (base differs)")

    # fork overlay — sourced from the fork's repo-root CLAUDE.fork.md (or bootstrap stub)
    fork_dst = workspace / "CLAUDE.fork.md"
    fork_src = fork_overlay_source(source)
    if fork_src is not None:
        rendered_fork = render_template(fork_src, workspace)
        if fork_dst.is_file() and fork_dst.read_text(encoding="utf-8") == rendered_fork:
            actions.append("CLAUDE.fork.md — unchanged (fork overlay)")
        elif apply:
            _safe_layer_write(fork_dst, rendered_fork, "CLAUDE.fork.md (fork overlay)", actions)
        else:
            verb = "missing" if not fork_dst.is_file() else "differs"
            actions.append(f"CLAUDE.fork.md — would overwrite (fork overlay; {verb})")
    elif kind == "fork":
        actions.append("CLAUDE.fork.md — source is a fork but provides no overlay (no repo-root CLAUDE.fork.md or stub); base include suppressed")
    elif fork_dst.is_file():
        actions.append("CLAUDE.fork.md — ORPHANED: source is canonical and the base no longer references it; remove by hand if the source change was intended")

    # local overlay — seed if missing, never overwrite (single owner: this reconciler)
    local_dst = workspace / "CLAUDE.local.md"
    if local_dst.is_file():
        actions.append("CLAUDE.local.md — present; left untouched (user-owned)")
    else:
        seed = source / LOCAL_OVERLAY_SEED_REL
        if not seed.is_file():
            actions.append("CLAUDE.local.md — missing; no seed template in source")
        elif apply:
            _safe_layer_write(local_dst, render_template(seed, workspace), "CLAUDE.local.md (seeded)", actions)
        else:
            actions.append("CLAUDE.local.md — would seed (missing)")

    return actions


def print_plan(workspace: Path, source: Path, plan: dict, starter_plan: dict) -> None:
    print()
    print("=== sync plan ===")
    print(f"workspace: {workspace}")
    print(f"source:    {source}")
    print()
    print("-- upstream-owned (skills, agents, hooks, agent-guardrails) --")
    print(f"== update ({len(plan['update'])}) ==")
    for rel in plan["update"]:
        print(f"M {rel}")
    print()
    print(f"== new ({len(plan['new'])}) ==")
    for rel in plan["new"]:
        print(f"+ {rel}")
    print()
    print(f"== local-only ({len(plan['local_only'])}) ==")
    for rel in plan["local_only"]:
        print(f"? {rel}")
    if plan["local_only"]:
        print("  (present in your workspace but not upstream — either something you")
        print("   added locally, OR a skill/agent upstream removed or renamed. sync never")
        print("   deletes; if it's an upstream removal, delete it by hand. See MIGRATION.md.)")
    print()
    print(f"== unchanged ({len(plan['unchanged'])} files match source) ==")
    print()
    print("-- starters (workspace + registered projects; divergent never applied) --")
    print(f"== starter new ({len(starter_plan['new'])}) ==")
    for rel in starter_plan["new"]:
        print(f"+ {rel}")
    print()
    print(f"== starter divergent ({len(starter_plan['divergent'])}) — informational; never applied ==")
    for rel in starter_plan["divergent"]:
        print(f"~ {rel}")
    print()
    print(f"== starter local-only ({len(starter_plan['local_only'])}) ==")
    for rel in starter_plan["local_only"]:
        print(f"? {rel}")
    print()
    print(f"== starter unchanged ({len(starter_plan['unchanged'])} files match source) ==")
    print()


def _is_feedback_starter(display: str) -> bool:
    """True if the starter destination is a `feedback_*.md` under a `.claude/memory/` dir."""
    return display.rsplit("/", 1)[-1].startswith("feedback_") and "/.claude/memory/" in f"/{display}"


def apply_paths(
    workspace: Path,
    source: Path,
    plan: dict,
    starter_plan: dict,
    paths: list[str],
    problems: list[str],
) -> tuple[list[str], list[str], list[str]]:
    """Copy named paths from source to workspace.

    `paths` may mix upstream-owned relpaths (e.g. `.claude/skills/foo/SKILL.md`)
    and starter display paths (e.g. `workspace/.claude/memory/feedback_foo.md`).

    Returns (applied, skipped_with_reason, feedback_hints) — feedback_hints names
    any feedback starter files that landed in workspace memory, so the caller can
    surface a "consider updating MEMORY.md" nudge.
    """
    synced_eligible = set(plan["update"]) | set(plan["new"])
    starter_eligible = set(starter_plan["new"])
    applied: list[str] = []
    skipped: list[str] = []
    feedback_hints: list[str] = []

    for path in paths:
        if path in synced_eligible:
            src = source / path
            dst = workspace / path
            reason = layer_symlink_refusal(dst)
            if reason:
                skipped.append(f"{path} (refused: {reason})")
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            applied.append(path)
        elif path in starter_eligible:
            src = starter_plan["sources"][path]
            dst = starter_plan["dests"][path]
            try:
                reason = layer_symlink_refusal(dst)
                if reason:
                    skipped.append(f"{path} (refused: {reason})")
                    continue
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
            except OSError as error:
                if not path.startswith("projects/"):
                    raise
                problems.append(f"{path}: {error}")
                continue
            applied.append(path)
            if _is_feedback_starter(path):
                feedback_hints.append(path)
        elif path in starter_plan["divergent"]:
            skipped.append(f"{path} (starter divergent — never auto-applied; edit by hand if needed)")
        else:
            skipped.append(f"{path} (not in any actionable bucket)")

    return applied, skipped, feedback_hints


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description=(
            "Sync upstream-owned content from boilerplate source to workspace.\n"
            "Also adds starter files that are new, for the workspace and for each registered\n"
            "project: in projects/<slug>, or in the repo its `src` link leads to. A project\n"
            "whose repo is missing, or whose `src` link leads to a folder without a CLAUDE.md, is\n"
            "skipped and named in the output, and so is a file of a project that cannot be read\n"
            "or written."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--workspace", required=True, help="Workspace path.")
    p.add_argument("--source", help="Boilerplate source path. Defaults to <workspace>/.claude/.source.")
    p.add_argument("--apply", nargs="+", metavar="RELPATH", help="Apply these update/new paths.")
    p.add_argument("--apply-all", action="store_true", help="Apply every update + new path.")
    return p.parse_args()


def main() -> None:
    args = parse_args()
    if args.apply and args.apply_all:
        die("--apply and --apply-all are mutually exclusive.")

    workspace = resolve_workspace(args.workspace)
    source = resolve_source(args.source, workspace)
    plan = build_plan(workspace, source)
    problems: list[str] = []
    code_roots, missing_repos, unclear = project_code_roots(workspace, problems)
    starter_plan = build_starter_plan(workspace, source, code_roots, problems)

    if not args.apply and not args.apply_all:
        print_plan(workspace, source, plan, starter_plan)
        print("-- CLAUDE layers (base/fork generated from templates; local seeded-if-missing) --")
        print("   (reconciled only on --apply-all, not on selective --apply)")
        for action in reconcile_claude_layers(workspace, source, apply=False):
            print(f"  {action}")
        print()
        print("-- settings.json hooks (compaction safeguard; applied only on --apply-all) --")
        for action in _hooks.wire_settings(workspace, apply=False):
            print(f"  {action}")
        print()
        print("-- settings.json permissions (new in this release; applied only on --apply-all) --")
        for action in _allow.sync_allow(workspace, source, apply=False) or ["nothing to add"]:
            print(f"  {action}")
        print()
        missing_includes = claude_md_missing_memory_include(workspace, code_roots, problems)
        print_missing_repos(missing_repos)
        print_unclear(unclear)
        print_problems(problems)
        print_claude_md_memory_advisory(missing_includes)
        after_section = bool(missing_repos or unclear or problems or missing_includes)
        print_older_layout(workspace, code_roots, after_section=after_section)
        return

    if args.apply_all:
        targets = plan["update"] + plan["new"] + starter_plan["new"]
    else:
        targets = args.apply
    applied, skipped, feedback_hints = apply_paths(
        workspace, source, plan, starter_plan, targets, problems
    )

    # Regenerate the derived mmn launcher from the (possibly just-updated) template.
    # Derived artifact — always overwritten; profile wiring stays consent-gated (skill step 6).
    launcher.write_memnyx_sh(workspace, dry_run=False)
    applied.append("shell/memnyx.sh (mmn launcher, regenerated)")

    layer_actions = reconcile_claude_layers(workspace, source, apply=True) if args.apply_all else []
    hook_actions = _hooks.wire_settings(workspace, apply=True) if args.apply_all else []
    allow_actions = _allow.sync_allow(workspace, source, apply=True) if args.apply_all else []
    # --apply-all may have restored the @MEMORY include while rewriting the base, so
    # recompute the advisory off post-apply state, not the pre-apply snapshot above.
    missing_includes = claude_md_missing_memory_include(workspace, code_roots, problems)

    print()
    print("=== sync apply ===")
    print(f"workspace: {workspace}")
    print(f"source:    {source}")
    print()
    print(f"Applied ({len(applied)}):")
    for rel in applied:
        print(f"  + {rel}")
    if layer_actions:
        print()
        print("CLAUDE layers:")
        for action in layer_actions:
            print(f"  {action}")
    if hook_actions:
        print()
        print("settings.json hooks:")
        for action in hook_actions:
            print(f"  {action}")
    if allow_actions:
        print()
        print("settings.json permissions:")
        for action in allow_actions:
            print(f"  {action}")
    if skipped:
        print()
        print(f"Skipped ({len(skipped)}):")
        for note in skipped:
            print(f"  · {note}")
    print_missing_repos(missing_repos)
    print_unclear(unclear)
    print_problems(problems)
    if feedback_hints:
        print()
        print("Hint: the following feedback starter file(s) landed but your MEMORY.md")
        print("was not modified (starters are user-owned post-init). To add the index")
        print("line, copy the matching bullet from the boilerplate's MEMORY.md:")
        for display in feedback_hints:
            print(f"  · {display}")
    print_claude_md_memory_advisory(missing_includes)
    print()
    print_older_layout(workspace, code_roots)


if __name__ == "__main__":
    main()
