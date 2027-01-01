"""Regression tests for add_project.py: the CLAUDE.md generate/patch behavior, and
what a plain project and a project linked as a whole get (files and ignore rules).
The options --repo and --plain are tested in test_add_project_repo.py.

Run with:
    uv run --with pytest pytest scripts/test_add_project.py -v

Builds a minimal mock workspace under tmp_path (template + starters + registry
script) and invokes add_project.py as a subprocess, mirroring real usage —
avoids fighting the script's module-level globals set by main().
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from test_code_root import snapshot

SETUP_WORKSPACE_DIR = Path(__file__).resolve().parent.parent
WORKSPACE_ROOT = SETUP_WORKSPACE_DIR.parent.parent.parent  # <workspace>/


def build_sandbox(tmp_path: Path) -> Path:
    """Assemble a minimal mock workspace with everything add_project.py needs."""
    ws = tmp_path / "ws"
    sw_scripts = ws / ".claude/skills/setup-workspace/scripts"
    sw_templates = ws / ".claude/skills/setup-workspace/templates"
    registry_scripts = ws / ".claude/skills/project-registry/scripts"
    sw_scripts.mkdir(parents=True)
    (sw_templates / "starters/project").mkdir(parents=True)
    registry_scripts.mkdir(parents=True)

    for name in ("add_project.py", "_starter_maps.py", "_common.py"):
        shutil.copy(SETUP_WORKSPACE_DIR / "scripts" / name, sw_scripts / name)
    shutil.copy(
        SETUP_WORKSPACE_DIR / "templates/project-CLAUDE.md.tmpl",
        sw_templates / "project-CLAUDE.md.tmpl",
    )
    for src in (SETUP_WORKSPACE_DIR / "templates/starters/project").iterdir():
        shutil.copy(src, sw_templates / "starters/project" / src.name)
    shutil.copy(
        WORKSPACE_ROOT / ".claude/skills/project-registry/scripts/registry.py",
        registry_scripts / "registry.py",
    )
    (ws / ".claude/projects-index.json").write_text(
        json.dumps({"schemaVersion": "1.0", "projects": {}})
    )
    return ws


def run_add_project(
    ws: Path, slug: str, description: str = "", *options: str, dry_run: bool = False
) -> subprocess.CompletedProcess:
    args = [sys.executable, str(ws / ".claude/skills/setup-workspace/scripts/add_project.py"), slug]
    if description:
        args.append(description)
    if dry_run:
        args.append("--dry-run")
    args.extend(options)
    # No __pycache__, so that tests can compare the whole workspace before and after.
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    return subprocess.run(args, cwd=str(ws), capture_output=True, text=True, env=env)


def test_fresh_project_generates_full_template(tmp_path):
    ws = build_sandbox(tmp_path)
    (ws / "projects/fresh").mkdir(parents=True)
    result = run_add_project(ws, "fresh", "a brand new project")
    assert result.returncode == 0, result.stderr

    claude_md = (ws / "projects/fresh/CLAUDE.md").read_text()
    assert "@.claude/memory/MEMORY.md" in claude_md
    assert "# fresh" in claude_md
    assert "a brand new project" in claude_md


def test_preexisting_claude_md_gets_memory_section_appended(tmp_path):
    ws = build_sandbox(tmp_path)
    pdir = ws / "projects/harness-like"
    pdir.mkdir(parents=True)
    original = "# Some Real Repo\n\nCustom hand-authored content that must be preserved verbatim.\n"
    (pdir / "CLAUDE.md").write_text(original)

    result = run_add_project(ws, "harness-like")
    assert result.returncode == 0, result.stderr

    patched = (pdir / "CLAUDE.md").read_text()
    assert patched.startswith(original.rstrip("\n"))
    assert "@.claude/memory/MEMORY.md" in patched
    assert patched.count("## Memory") == 1
    assert "Patched (1)" in result.stdout


def test_appended_memory_section_has_no_placeholder(tmp_path):
    """The section is appended to an existing CLAUDE.md as it is, with nothing filled in."""
    ws = build_sandbox(tmp_path)
    pdir = ws / "projects/harness-like"
    pdir.mkdir(parents=True)
    (pdir / "CLAUDE.md").write_text("# Some Real Repo\n")

    result = run_add_project(ws, "harness-like", "a description")
    assert result.returncode == 0, result.stderr
    section = (pdir / "CLAUDE.md").read_text().split("## Memory", 1)[1]
    assert "{{" not in section
    assert "<slug>" not in section and "<workspace>" not in section


def test_project_template_names_notes_paths_in_full(tmp_path):
    """The file may be in a repo elsewhere, where a relative path would lead into the repo."""
    ws = build_sandbox(tmp_path)
    (ws / "projects/fresh").mkdir(parents=True)
    assert run_add_project(ws, "fresh").returncode == 0

    claude_md = (ws / "projects/fresh/CLAUDE.md").read_text()
    assert "<workspace>/projects/<slug>/artifacts/" in claude_md
    assert "`artifacts/<" not in claude_md


def test_registry_hint_for_a_missing_folder_names_repo(tmp_path):
    ws = build_sandbox(tmp_path)
    script = ws / ".claude/skills/project-registry/scripts/registry.py"
    result = subprocess.run(
        [sys.executable, str(script), "add", "absent"], cwd=ws, capture_output=True, text=True
    )
    assert result.returncode == 1
    assert "project directory does not exist" in result.stderr
    assert "/setup-workspace add-project absent --repo" in result.stderr
    assert "ln -s" not in result.stderr


def test_preexisting_claude_md_with_include_is_left_untouched(tmp_path):
    ws = build_sandbox(tmp_path)
    pdir = ws / "projects/already-wired"
    pdir.mkdir(parents=True)
    original = "# Already Wired\n\n## Memory\n\n@.claude/memory/MEMORY.md\n"
    (pdir / "CLAUDE.md").write_text(original)

    result = run_add_project(ws, "already-wired")
    assert result.returncode == 0, result.stderr
    assert (pdir / "CLAUDE.md").read_text() == original
    assert "Skipped" in result.stdout


def test_preexisting_unrelated_memory_heading_is_not_duplicated(tmp_path):
    ws = build_sandbox(tmp_path)
    pdir = ws / "projects/own-memory"
    pdir.mkdir(parents=True)
    original = (
        "# Service X\n\n## Memory\n"
        "This service keeps an in-process LRU cache; see cache.py for eviction rules.\n"
    )
    (pdir / "CLAUDE.md").write_text(original)

    result = run_add_project(ws, "own-memory")
    assert result.returncode == 0, result.stderr

    unchanged = (pdir / "CLAUDE.md").read_text()
    assert unchanged == original, "a pre-existing unrelated '## Memory' heading must never be duplicated"
    assert unchanged.count("## Memory") == 1
    assert "@.claude/memory/MEMORY.md" not in unchanged
    assert "has its own '## Memory' section" in result.stdout


def test_rerun_is_idempotent_no_duplicate_section(tmp_path):
    ws = build_sandbox(tmp_path)
    pdir = ws / "projects/harness-like"
    pdir.mkdir(parents=True)
    (pdir / "CLAUDE.md").write_text("# Some Real Repo\n\nContent.\n")

    run_add_project(ws, "harness-like")
    first = (pdir / "CLAUDE.md").read_text()
    before = snapshot(tmp_path)
    result = run_add_project(ws, "harness-like")
    assert snapshot(tmp_path) == before
    second = (pdir / "CLAUDE.md").read_text()

    assert first == second
    assert second.count("## Memory") == 1
    assert second.count("@.claude/memory/MEMORY.md") == 1
    assert "Skipped" in result.stdout


def test_preexisting_file_with_no_trailing_newline_merges_cleanly(tmp_path):
    ws = build_sandbox(tmp_path)
    pdir = ws / "projects/no-trailing-nl"
    pdir.mkdir(parents=True)
    (pdir / "CLAUDE.md").write_text("# No Trailing Newline\n\nSome content, no final newline.")

    result = run_add_project(ws, "no-trailing-nl")
    assert result.returncode == 0, result.stderr

    merged = (pdir / "CLAUDE.md").read_text()
    assert "final newline.\n\n## Memory" in merged
    assert "final newline.## Memory" not in merged


def test_dry_run_writes_nothing(tmp_path):
    ws = build_sandbox(tmp_path)
    pdir = ws / "projects/harness-like"
    pdir.mkdir(parents=True)
    original = "# Some Real Repo\n\nContent.\n"
    (pdir / "CLAUDE.md").write_text(original)

    before = snapshot(tmp_path)
    result = run_add_project(ws, "harness-like", dry_run=True)
    assert result.returncode == 0, result.stderr
    assert snapshot(tmp_path) == before
    assert (pdir / "CLAUDE.md").read_text() == original
    assert "Would patch" in result.stdout
    assert not (ws / ".claude/projects-index.json").read_text().count('"harness-like"')


# --- What a plain project and a project linked as a whole get --------------

IGNORE_RULES = (
    "# Per-engineer working state — never commit\n"
    "workstreams/\nsessions/\ncollected/\nartifacts/\ncontributions/\n"
)
CODE_FILES = [
    ".claude/docs/architecture.md",
    ".claude/docs/conventions.md",
    ".claude/memory/MEMORY.md",
    ".claude/memory/lessons-learned.md",
    ".claude/memory/project-context.md",
    ".claude/settings.json",
    "CLAUDE.md",
]
NOTES_FOLDERS = ["artifacts", "sessions", "sessions/active", "workstreams"]


@pytest.fixture(params=["plain", "linked"])
def ws_and_root(request, tmp_path) -> tuple[Path, Path]:
    """A workspace with an empty project `app`, and the folder that holds it: the
    project folder itself, or the repo that projects/app is a link to."""
    ws = build_sandbox(tmp_path)
    project = ws / "projects/app"
    if request.param == "plain":
        project.mkdir(parents=True)
        return ws, project
    repo = tmp_path / "repo"
    repo.mkdir()
    project.parent.mkdir()
    project.symlink_to(repo)
    return ws, repo


def test_plain_and_linked_projects_get_these_files(ws_and_root):
    ws, root = ws_and_root
    result = run_add_project(ws, "app", "about it")
    assert result.returncode == 0, result.stderr
    found = {str(p.relative_to(root)): p for p in root.rglob("*")}
    assert sorted(n for n, p in found.items() if p.is_file()) == sorted([*CODE_FILES, ".gitignore"])
    assert sorted(n for n, p in found.items() if p.is_dir()) == sorted(
        [".claude", ".claude/docs", ".claude/memory", *NOTES_FOLDERS]
    )
    assert "app" in json.loads((ws / ".claude/projects-index.json").read_text())["projects"]
    assert f"Customise {ws}/projects/app/CLAUDE.md " in result.stdout
    assert "Repo:" not in result.stdout


# Layouts from before --repo: what is in projects/app ("x/" is a folder), and the options.
# The link src, where there is one, leads to a folder outside.
OLDER_LAYOUTS = {
    "empty": ([], []),
    "git folder and notes": ([".git/", "sessions/"], []),
    "git file and notes": ([".git", "workstreams/"], []),
    "claude folder and notes": ([".claude/", "artifacts/"], []),
    "claude md, notes and src": (["CLAUDE.md", "sessions/", "src"], []),
    "src": (["src"], ["--plain"]),
    "git, notes and src": ([".git/", "sessions/", "src"], ["--plain"]),
}


@pytest.mark.parametrize("layout", OLDER_LAYOUTS)
def test_older_layouts_get_the_same_files_as_before(tmp_path, layout):
    make, options = OLDER_LAYOUTS[layout]
    ws = build_sandbox(tmp_path)
    project, outside = ws / "projects/app", tmp_path / "outside"
    project.mkdir(parents=True)
    outside.mkdir()
    for name in make:
        if name == "src":
            (project / name).symlink_to(outside)
        elif name.endswith("/"):
            (project / name).mkdir()
        else:
            (project / name).write_text("x\n")
    result = run_add_project(ws, "app", "", *options)
    assert result.returncode == 0, result.stderr
    found = {str(p.relative_to(project)) for p in project.rglob("*")}
    assert found == {
        *CODE_FILES, ".gitignore", ".claude", ".claude/docs", ".claude/memory", *NOTES_FOLDERS,
        *(name.rstrip("/") for name in make),
    }
    assert (project / ".gitignore").read_text() == IGNORE_RULES
    assert list(outside.iterdir()) == []
    assert "app" in json.loads((ws / ".claude/projects-index.json").read_text())["projects"]


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (None, IGNORE_RULES),
        ("*.log\n", "*.log\n\n\n" + IGNORE_RULES),
        ("*.log", "*.log\n\n" + IGNORE_RULES),
        (
            "sessions/\n  artifacts/  \n\n",
            "sessions/\n  artifacts/  \n\n\n"
            "# Per-engineer working state — never commit\n"
            "workstreams/\ncollected/\ncontributions/\n",
        ),
        (IGNORE_RULES, IGNORE_RULES),
    ],
    ids=["none", "other rules", "no final newline", "some there", "all there"],
)
def test_plain_and_linked_projects_get_these_ignore_rules(tmp_path, ws_and_root, before, after):
    ws, root = ws_and_root
    if before is not None:
        (root / ".gitignore").write_text(before)
    snapshots = []
    for _ in range(2):
        result = run_add_project(ws, "app")
        assert result.returncode == 0, result.stderr
        assert (root / ".gitignore").read_text() == after
        snapshots.append(snapshot(tmp_path))
    assert snapshots[0] == snapshots[1]  # the second run changes nothing


# --- When a plain or linked project stops ----------------------------------

REGISTRY_SCRIPT = ".claude/skills/project-registry/scripts/registry.py"
STARTERS = ".claude/skills/setup-workspace/templates/starters/project"


@pytest.mark.parametrize("obstacle", ["registry script missing", "read-only", "file in the way"])
def test_dry_run_does_not_stop_at_what_only_a_real_run_meets(ws_and_root, obstacle):
    ws, root = ws_and_root
    if obstacle == "registry script missing":
        (ws / REGISTRY_SCRIPT).unlink()
    elif obstacle == "file in the way":
        (root / ".claude").write_text("x")
    else:
        root.chmod(0o555)
    try:
        result = run_add_project(ws, "app", dry_run=True)
    finally:
        root.chmod(0o755)
    assert result.returncode == 0, result.stderr
    assert "registry entry 'app' (would call /project-registry add)" in result.stdout


def test_missing_registry_script_stops_after_the_files_are_written(ws_and_root):
    ws, root = ws_and_root
    (ws / REGISTRY_SCRIPT).unlink()
    result = run_add_project(ws, "app")
    assert result.returncode == 1
    assert "registry script missing" in result.stderr
    assert all((root / name).is_file() for name in [*CODE_FILES, ".gitignore"])


def test_missing_starter_stops_after_the_folders_are_made(ws_and_root):
    ws, root = ws_and_root
    for starter in (ws / STARTERS).iterdir():
        starter.unlink()
    result = run_add_project(ws, "app")
    assert result.returncode == 1
    assert "starter missing" in result.stderr
    assert sorted(str(p.relative_to(root)) for p in root.rglob("*")) == sorted(
        [".claude", ".claude/memory", *NOTES_FOLDERS]
    )
