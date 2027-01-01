"""Tests for how sync.py treats the registered projects: where a project's starter files
go, which CLAUDE.md the memory hint looks at, and what happens when a repo is missing or
cannot be read or written.

Run with:
    uv run --with pytest pytest scripts/test_sync_projects.py -v

Runs the real init.py once, then the real sync.py as a subprocess, on a copy of this
repo's `.claude/` with HOME pointed at tmp. The workspace and the repos have a space in
their paths in every test. "Nothing was written" compares everything under a folder, with
contents, links and change times.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from test_code_root import rights, snapshot
from test_hooks import BASE_ENV, INIT_REL, SYNC_REL, build_source

# Spelled out rather than imported, so that a starter that is lost fails here.
STARTERS = [
    ".claude/docs/architecture.md",
    ".claude/docs/conventions.md",
    ".claude/memory/MEMORY.md",
    ".claude/memory/lessons-learned.md",
    ".claude/memory/project-context.md",
    ".claude/settings.json",
]
INCLUDE = "@.claude/memory/MEMORY.md"
NOWHERE = "leads nowhere, or to a place that cannot be opened"
MODES = [(), ("--apply-all",)]


def run_script(outer: Path, rel: str, *args: str) -> subprocess.CompletedProcess:
    # No __pycache__, so that tests can compare everything before and after.
    env = {**BASE_ENV, "HOME": str(outer / "home"), "PYTHONDONTWRITEBYTECODE": "1"}
    paths = ["--workspace", str(outer / "ws"), "--source", str(outer / "src")]
    return subprocess.run(
        [sys.executable, str(outer / "src" / rel), *paths, *args],
        capture_output=True, text=True, env=env,
    )


@pytest.fixture(scope="module")
def initialised(tmp_path_factory) -> Path:
    """A folder with a source, a home and a workspace fresh from init. Copied per test."""
    outer = tmp_path_factory.mktemp("sync") / "my work"
    (outer / "home").mkdir(parents=True)
    build_source(outer)
    result = run_script(outer, INIT_REL)
    assert result.returncode == 0, result.stderr
    return outer


@pytest.fixture
def ws(initialised, tmp_path) -> Path:
    shutil.copytree(initialised, tmp_path / "my work", symlinks=True)
    return tmp_path / "my work/ws"


def sync(ws: Path, *options: str) -> str:
    """Run it, expect success, return the output."""
    result = run_script(ws.parent, SYNC_REL, *options)
    assert (result.returncode, result.stderr) == (0, ""), result.stdout + result.stderr
    return result.stdout


def register(ws: Path, *slugs: str) -> None:
    index = ws / ".claude/projects-index.json"
    index.write_text(json.dumps({"schemaVersion": "1.0", "projects": {s: {} for s in slugs}}))


def make_repo(path: Path, claude_md: str = f"# Repo\n\n{INCLUDE}\n") -> Path:
    path.mkdir(parents=True)
    (path / "CLAUDE.md").write_text(claude_md)
    (path / "main.py").write_text("pass\n")
    return path


def make_notes(project: Path, src: Path | None = None) -> Path:
    (project / "sessions").mkdir(parents=True)
    (project / "sessions/note.md").write_text("note\n")
    if src is not None:
        (project / "src").symlink_to(src)
    return project


def files(root: Path) -> set[str]:
    """The files and links under `root`; links are not followed."""
    return {
        str(p.relative_to(root)) for p in root.rglob("*") if p.is_symlink() or not p.is_dir()
    }


def section(out: str, title: str) -> list[str]:
    """The lines of one `== title (n) ==` block of the plan."""
    head = re.search(rf"^== {re.escape(title)} \((\d+)\).*$", out, re.M)
    assert head, f"no section {title!r} in:\n{out}"
    lines = out[head.end():].lstrip("\n").split("\n\n")[0].splitlines() if int(head[1]) else []
    assert len(lines) == int(head[1])
    return lines


def applied(out: str) -> list[str]:
    """The project files among the applied ones."""
    return re.findall(r"^  \+ (projects/.*)$", out, re.M)


# --- The layout with the repo elsewhere ------------------------------------


@pytest.fixture
def split(ws, tmp_path) -> tuple[Path, Path]:
    """A registered project `app` in the new layout: its notes folder and its repo."""
    repo = make_repo(tmp_path / "my code/the repo")
    register(ws, "app")
    return make_notes(ws / "projects/app", repo), repo


def test_starters_land_in_the_repo_and_not_among_the_notes(ws, split):
    project, repo = split
    shown = [f"projects/app/src/{name}" for name in STARTERS]
    notes, old = snapshot(project), files(repo)

    assert section(sync(ws), "starter new") == [f"+ {name}" for name in shown]
    assert applied(sync(ws, "--apply-all")) == shown
    assert files(repo) == old | set(STARTERS)
    assert snapshot(project) == notes

    after = snapshot(repo)
    assert applied(sync(ws, "--apply-all")) == []
    assert snapshot(repo) == after


def test_one_starter_can_be_named_by_the_path_in_the_plan(ws, split):
    project, repo = split
    notes, old = snapshot(project), files(repo)
    sync(ws, "--apply", "projects/app/src/.claude/settings.json")
    assert files(repo) == old | {".claude/settings.json"}
    assert snapshot(project) == notes


def test_the_repos_own_starter_is_compared_and_kept(ws, split):
    project, repo = split
    (repo / ".claude").mkdir()
    (repo / ".claude/settings.json").write_text('{"mine": 1}\n')
    shown = "projects/app/src/.claude/settings.json"
    assert f"~ {shown}" in section(sync(ws), "starter divergent")
    before = snapshot(project), snapshot(repo)
    out = sync(ws, "--apply", shown)
    assert f"{shown} (starter divergent" in out
    assert (snapshot(project), snapshot(repo)) == before


def test_a_starter_that_is_a_link_in_the_repo_is_refused(ws, split, tmp_path):
    _, repo = split
    (repo / ".claude").mkdir()
    (repo / ".claude/settings.json").symlink_to(tmp_path / "elsewhere.json")
    out = sync(ws, "--apply-all")
    assert "projects/app/src/.claude/settings.json (refused: settings.json is a symlink" in out
    assert not (tmp_path / "elsewhere.json").exists()


@pytest.mark.parametrize("mode", MODES)
def test_hint_looks_at_the_repos_claude_md(ws, split, mode):
    project, repo = split
    assert "Hint:" not in sync(ws, *mode)
    (repo / "CLAUDE.md").write_text("# Repo, no include\n")
    out = sync(ws, *mode)
    assert "Hint:" in out
    assert f"  · {project / 'src/CLAUDE.md'}\n" in out
    assert str(project / "CLAUDE.md") not in out


# --- Plain projects and links of today's kind: as before -------------------


def plain(ws: Path, tmp_path: Path) -> Path:
    return make_repo(ws / "projects/app")


def plain_with_notes(ws: Path, tmp_path: Path) -> Path:
    make_notes(ws / "projects/app")
    (ws / "projects/app/CLAUDE.md").write_text(f"{INCLUDE}\n")
    return ws / "projects/app"


def notes_with_git(ws: Path, tmp_path: Path) -> Path:
    project = make_notes(ws / "projects/app")
    (project / ".git").write_text("gitdir: x\n")
    return project


def plain_with_src_folder(ws: Path, tmp_path: Path) -> Path:
    project = plain(ws, tmp_path)
    (project / "src").mkdir()
    (project / "src/app.py").write_text("pass\n")
    return project


def plain_with_own_src_link(ws: Path, tmp_path: Path) -> Path:
    project = plain(ws, tmp_path)
    (project / "lib").mkdir()
    (project / "src").symlink_to("lib")
    return project


def plain_with_outside_src(ws: Path, tmp_path: Path) -> Path:
    project = plain_with_notes(ws, tmp_path)
    (project / "src").symlink_to(make_repo(tmp_path / "other repo", "# No include\n"))
    return project


def plain_with_dead_src(ws: Path, tmp_path: Path) -> Path:
    project = plain_with_notes(ws, tmp_path)
    (project / "src").symlink_to(tmp_path / "gone")
    return project


def empty(ws: Path, tmp_path: Path) -> Path:
    (ws / "projects/app").mkdir(parents=True)
    return ws / "projects/app"


def linked(ws: Path, tmp_path: Path) -> Path:
    repo = make_repo(tmp_path / "my code/the repo")
    (ws / "projects").mkdir(exist_ok=True)
    (ws / "projects/app").symlink_to(repo)
    return repo


def linked_with_notes_only(ws: Path, tmp_path: Path) -> Path:
    repo = linked(ws, tmp_path)
    (repo / "CLAUDE.md").unlink()
    (repo / "sessions").mkdir()
    return repo


def linked_with_outside_src(ws: Path, tmp_path: Path) -> Path:
    repo = linked(ws, tmp_path)
    (repo / "src").symlink_to(make_repo(tmp_path / "other repo"))
    return repo


ONE_ROOT = [
    plain, plain_with_notes, notes_with_git, plain_with_src_folder, plain_with_own_src_link,
    plain_with_outside_src, plain_with_dead_src, empty, linked,
    linked_with_notes_only, linked_with_outside_src,
]


@pytest.mark.parametrize("layout", ONE_ROOT)
def test_one_root_gets_its_starters_as_before(ws, tmp_path, layout):
    root = layout(ws, tmp_path)
    register(ws, "app")
    shown = [f"projects/app/{name}" for name in STARTERS]
    old = files(root)
    before = snapshot(tmp_path)
    other = tmp_path / "other repo"  # where the src link of some layouts leads
    other_before = snapshot(other) if other.exists() else None

    out = sync(ws)
    assert section(out, "starter new") == [f"+ {name}" for name in shown]
    assert "repo missing" not in out and "Hint:" not in out
    assert snapshot(tmp_path) == before

    out = sync(ws, "--apply-all")
    assert applied(out) == shown
    assert "repo missing" not in out and "Hint:" not in out
    assert files(root) == old | set(STARTERS)
    if other_before:
        assert snapshot(other) == other_before
    assert not (tmp_path / "gone").exists()


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("layout", [
    plain, plain_with_src_folder, plain_with_own_src_link, plain_with_outside_src,
    plain_with_dead_src, linked,
])
def test_hint_for_one_root_as_before(ws, tmp_path, layout, mode):
    root = layout(ws, tmp_path)
    register(ws, "app")
    (root / "CLAUDE.md").write_text("# No include\n")
    out = sync(ws, *mode)
    assert f"  · {ws / 'projects/app/CLAUDE.md'}\n" in out
    assert "projects/app/src/CLAUDE.md" not in out


@pytest.mark.parametrize("mode", MODES)
def test_registered_project_without_a_folder_is_passed_over_in_silence(ws, tmp_path, mode):
    twin = tmp_path / "twin"
    shutil.copytree(ws.parent, twin, symlinks=True)
    register(ws, "ghost")
    register(twin / "ws")
    out = sync(ws, *mode)
    assert "ghost" not in out
    assert out == sync(twin / "ws", *mode).replace(str(twin), str(ws.parent))
    assert not (ws / "projects/ghost").exists()


# --- A missing repo --------------------------------------------------------


def dead_src(project: Path, gone: Path) -> None:
    make_notes(project, gone)
    (project / ".claude").mkdir()


def notes_only(project: Path, gone: Path) -> None:
    make_notes(project)


def dead_project_link(project: Path, gone: Path) -> None:
    project.symlink_to(gone)


def looping_project_link(project: Path, gone: Path) -> None:
    project.symlink_to(project.name)


ADD = "/setup-workspace add-project lost"
CLONE = f"Clone the repo and run: {ADD} --repo <path>"
REPAIR_LINK = "Put the repo back at that place, or point the link at the repo's new place."
# layout -> (the reason, the advice)
MISSING = {
    dead_src: (
        f"its src link {NOWHERE}",
        ["The src link points to {gone}", CLONE,
         "Before that, move away what is now at {project}/.claude",
         "If the project has no repo elsewhere, repair the src link or remove it"],
    ),
    notes_only: (
        "it holds notes but no CLAUDE.md, and no src link to a repo elsewhere",
        [CLONE, f"If the project has no repo elsewhere, run: {ADD} --plain"],
    ),
    dead_project_link: (
        f"the project folder is a link that {NOWHERE}",
        ["The link points to {gone}", REPAIR_LINK],
    ),
    looping_project_link: (
        f"the project folder is a link that {NOWHERE}",
        ["The link points to {project}", REPAIR_LINK],
    ),
}


@pytest.mark.parametrize("mode", [*MODES, ("--apply", "projects/zeta/src/.claude/settings.json")])
@pytest.mark.parametrize("layout", MISSING)
def test_missing_repo_between_two_good_projects(ws, tmp_path, layout, mode):
    alpha = make_repo(ws / "projects/alpha")
    zeta = make_repo(tmp_path / "my code/zeta")
    make_notes(ws / "projects/zeta", zeta)
    lost, gone = ws / "projects/lost", tmp_path / "my code/gone away"
    layout(lost, gone)
    register(ws, "alpha", "lost", "zeta")
    projects = snapshot(ws / "projects")
    everything = snapshot(tmp_path)

    out = sync(ws, *mode)

    reason, advice = MISSING[layout]
    advice = [line.format(gone=gone, project=lost) for line in advice]
    block = "\n".join(
        [f"! the repo of {lost} is missing: {reason}", *(f"    {line}" for line in advice), ""]
    )
    assert out.count(block) == 1
    assert "== repo missing (1)" in out
    # named nowhere else: no starter, no hint
    assert "lost" not in out.replace(block, "")
    if layout in (dead_project_link, looping_project_link):
        assert "--repo" not in out
    assert not os.path.lexists(gone)

    wanted_alpha = [f"projects/alpha/{name}" for name in STARTERS]
    wanted_zeta = [f"projects/zeta/src/{name}" for name in STARTERS]
    if not mode:
        assert section(out, "starter new") == [f"+ {n}" for n in wanted_alpha + wanted_zeta]
        assert snapshot(tmp_path) == everything
        return
    after = snapshot(ws / "projects")
    in_lost = [p for p in {*projects, *after} if p == lost or lost in p.parents]
    assert in_lost and all(projects.get(p) == after.get(p) for p in in_lost)
    if mode == ("--apply-all",):
        assert applied(out) == wanted_alpha + wanted_zeta
        assert files(alpha) == files(zeta) == {"CLAUDE.md", "main.py", *STARTERS}
    else:
        assert files(zeta) == {"CLAUDE.md", "main.py", ".claude/settings.json"}


@pytest.mark.parametrize("mode", MODES)
def test_repo_that_is_there_but_not_linked_is_untouched(ws, tmp_path, mode):
    """The repo has moved, so the src link leads nowhere."""
    repo = make_repo(tmp_path / "my code/moved", "# No include\n")
    project = make_notes(ws / "projects/lost", tmp_path / "my code/old place")
    register(ws, "lost")
    before = snapshot(project), snapshot(tmp_path / "my code")
    out = sync(ws, *mode)
    assert CLONE in out and str(repo) not in out
    assert (snapshot(project), snapshot(tmp_path / "my code")) == before


def test_naming_a_file_of_a_missing_project_writes_nothing(ws, tmp_path):
    project = make_notes(ws / "projects/lost")
    register(ws, "lost")
    before = snapshot(project)
    out = sync(ws, "--apply", "projects/lost/.claude/settings.json")
    assert "projects/lost/.claude/settings.json (not in any actionable bucket)" in out
    assert CLONE in out
    assert snapshot(project) == before


@pytest.mark.parametrize("mode", MODES)
def test_link_to_a_place_that_cannot_be_opened_is_a_missing_repo(ws, tmp_path, mode):
    closed = tmp_path / "closed"
    make_repo(closed / "repo")
    (ws / "projects").mkdir(exist_ok=True)
    (ws / "projects/lost").symlink_to(closed / "repo")
    register(ws, "lost")
    before = snapshot(closed)
    closed.chmod(0)
    try:
        if os.access(closed, os.X_OK):
            pytest.skip("this user may open every folder")
        out = sync(ws, *mode)
    finally:
        closed.chmod(0o755)
    assert f"The link points to {closed / 'repo'}\n" in out
    assert snapshot(closed) == before


@pytest.mark.parametrize("mode", [*MODES, ("--apply", "projects/lost/src/.claude/settings.json")])
def test_src_link_to_a_folder_without_claude_md_is_held_back(ws, tmp_path, mode):
    """It may be the project's repo or not, so nothing is written, as with add-project."""
    alpha = make_repo(ws / "projects/alpha")
    zeta = make_repo(tmp_path / "my code/zeta")
    make_notes(ws / "projects/zeta", zeta)
    outside = make_repo(tmp_path / "my code/outside")
    (outside / "CLAUDE.md").unlink()
    lost = make_notes(ws / "projects/lost", outside)
    register(ws, "alpha", "lost", "zeta")
    before = snapshot(lost), snapshot(outside)

    out = sync(ws, *mode)  # expects exit code 0

    assert "== src link unclear (1)" in out
    assert (
        f"! {lost}: its src link leads outside the project, to {os.path.realpath(outside)}, "
        f"and there is no CLAUDE.md there\n"
    ) in out
    assert f"{ADD} " in out
    assert (snapshot(lost), snapshot(outside)) == before
    good = [f"projects/alpha/{n}" for n in STARTERS] + [f"projects/zeta/src/{n}" for n in STARTERS]
    if not mode:
        assert section(out, "starter new") == [f"+ {name}" for name in good]
    elif mode == ("--apply-all",):
        assert applied(out) == good
        assert files(alpha) == files(zeta) == {"CLAUDE.md", "main.py", *STARTERS}


# --- A repo that is there but cannot be read or written --------------------

GOOD = [f"projects/alpha/{n}" for n in STARTERS] + [f"projects/zeta/src/{n}" for n in STARTERS]
PROBLEMS = "project files that could not be read or written"


@pytest.fixture(params=["split", "linked"])
def bad(ws, tmp_path, request) -> tuple[Path, str]:
    """Registers a project `bad` between two good ones, alpha and zeta. Returns the repo of
    `bad`, and its code root as sync shows it."""
    make_repo(ws / "projects/alpha")
    make_notes(ws / "projects/zeta", make_repo(tmp_path / "my code/zeta"))
    repo = make_repo(tmp_path / "my code/bad repo")
    register(ws, "alpha", "bad", "zeta")
    if request.param == "split":
        make_notes(ws / "projects/bad", repo)
        return repo, "projects/bad/src"
    (ws / "projects/bad").symlink_to(repo)
    return repo, "projects/bad"


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("rights_left", [0, 0o555], ids=["closed", "read-only"])
def test_repo_that_cannot_be_used_between_two_good_projects(ws, bad, rights_left, mode):
    repo, shown = bad
    for late in ("shell/memnyx.sh", "CLAUDE.local.md", ".claude/settings.json"):
        (ws / late).unlink(missing_ok=True)
    with rights(repo, rights_left):
        out = sync(ws, *mode)
    assert files(repo) == {"CLAUDE.md", "main.py"}
    if not mode:
        assert set(GOOD) <= {line[2:] for line in section(out, "starter new")}
        assert "CLAUDE.local.md — would seed" in out
        assert "-- settings.json permissions" in out
        return
    assert applied(out) == GOOD
    problems = "\n".join(section(out, PROBLEMS))
    for name in STARTERS:
        assert f"! {shown}/{name}: [Errno 13] Permission denied: '{ws / shown}/" in problems
    assert (ws / "shell/memnyx.sh").is_file()
    assert (ws / "CLAUDE.local.md").is_file()
    assert (ws / ".claude/settings.json").is_file()


@pytest.mark.parametrize("name", ["CLAUDE.md", ".claude/settings.json"])
def test_unreadable_file_does_not_keep_the_missing_starters_out(ws, bad, name):
    repo, shown = bad
    sync(ws, "--apply", f"{shown}/.claude/settings.json")
    with rights(repo / name, 0):
        plan = sync(ws)
        out = sync(ws, "--apply-all")
    problem = [f"! {shown}/{name}: [Errno 13] Permission denied: '{ws / shown / name}'"]
    assert section(plan, PROBLEMS) == section(out, PROBLEMS) == problem
    assert [f for f in applied(out) if f not in GOOD] == [f"{shown}/{n}" for n in STARTERS[:-1]]


def test_claude_md_that_is_not_utf_8_is_named_and_the_starters_land(ws, bad):
    repo, shown = bad
    (repo / "CLAUDE.md").write_bytes(b"# Caf\xe9\n")
    for mode in MODES:
        out = sync(ws, *mode)
        (problem,) = section(out, PROBLEMS)
        assert problem.startswith(f"! {shown}/CLAUDE.md: 'utf-8' codec can't decode")
    assert files(repo) == {"CLAUDE.md", "main.py", *STARTERS}


def test_starter_that_is_a_link_to_itself_is_refused(ws, bad):
    repo, shown = bad
    (repo / ".claude").mkdir()
    (repo / ".claude/settings.json").symlink_to("settings.json")
    assert f"{shown}/.claude/settings.json (refused: " in sync(ws, "--apply-all")


def test_trouble_in_the_workspace_itself_is_not_a_projects(ws):
    (ws / "CLAUDE.md").write_bytes(b"# Caf\xe9\n")
    assert PROBLEMS not in sync(ws)
    (ws / "me/team.md").unlink()
    with rights(ws / "me", 0o555):
        result = run_script(ws.parent, SYNC_REL, "--apply-all")
    assert result.returncode != 0
    assert "me/team.md" in result.stderr


# --- The line about the older layout ---------------------------------------

OLDER_LINE = (
    "Optional: projects still in the older layout: {}. "
    "To move one, start with: /setup-workspace migrate-project <slug> --dry-run"
)
# Runs sync.py with the line left out.
WITHOUT_LINE = """
import sys
sys.argv = sys.argv[1:]
sys.path.insert(0, sys.argv[0].rpartition("/")[0])
import sync
sync.print_older_layout = lambda *_, **__: None
sync.main()
"""


def many_projects(ws: Path, tmp_path: Path) -> None:
    """Registers a project of each kind. Only `web` and `app` are in the older layout."""
    projects = ws / "projects"
    projects.mkdir(exist_ok=True)
    make_notes(make_repo(tmp_path / "my code/web"))
    (projects / "web").symlink_to(tmp_path / "my code/web")
    make_repo(tmp_path / "my code/app", "# No include\n")
    (projects / "app").symlink_to(os.path.relpath(tmp_path / "my code/app", projects))
    make_notes(projects / "moved", make_repo(tmp_path / "my code/moved"))
    make_repo(projects / "plain")
    make_notes(make_repo(projects / "plain-src"), tmp_path / "my code/web")
    make_notes(projects / "notes-only")
    make_notes(projects / "dead-src", tmp_path / "gone")
    (projects / "dead").symlink_to(tmp_path / "gone")
    (projects / "loop").symlink_to("loop")
    (projects / "file").symlink_to(tmp_path / "my code/web/main.py")
    register(ws, "web", "moved", "plain", "plain-src", "notes-only", "dead-src", "dead", "loop",
             "ghost", "app")
    # What a move or a backup leaves, and a link that is no registered project.
    (projects / ".moved.old").symlink_to(tmp_path / "my code/moved")
    make_notes(projects / ".app.new", tmp_path / "my code/app")
    make_notes(projects / ".moved.backup-20260101-120000")
    make_notes(projects / ".app.unfinished-20260101-120000")
    (projects / "shared").symlink_to(tmp_path / "my code")


@pytest.mark.parametrize("mode", [*MODES, ("--apply", "projects/web/.claude/settings.json")])
def test_last_line_names_the_projects_in_the_older_layout(ws, tmp_path, mode):
    """And nothing else differs from a sync without the line: output, exit code, files."""
    many_projects(ws, tmp_path)
    outer = ws.parent
    shutil.copytree(outer, tmp_path / "as it was", symlinks=True)

    def held() -> dict:
        return {path: what for root in (outer, tmp_path / "my code")
                for path, (_, _, what) in snapshot(root).items()}

    code_before = tmp_path / "code as it was"
    shutil.copytree(tmp_path / "my code", code_before, symlinks=True)
    with_line = run_script(outer, SYNC_REL, *mode)
    files_with = held()

    for now, was in ((outer, tmp_path / "as it was"), (tmp_path / "my code", code_before)):
        shutil.rmtree(now)
        was.rename(now)
    without = subprocess.run(
        [sys.executable, "-c", WITHOUT_LINE, str(outer / "src" / SYNC_REL),
         "--workspace", str(ws), "--source", str(outer / "src"), *mode],
        capture_output=True, text=True,
        env={**BASE_ENV, "HOME": str(outer / "home"), "PYTHONDONTWRITEBYTECODE": "1"},
    )
    assert "repo missing" in without.stdout and "Hint:" in without.stdout
    # a blank line keeps it apart, if there is none yet
    gap = "" if without.stdout.endswith("\n\n") else "\n"
    assert with_line.stdout == without.stdout + gap + OLDER_LINE.format("app, web") + "\n"
    assert (with_line.returncode, with_line.stderr) == (without.returncode, without.stderr) == (0, "")
    assert files_with == held()


def test_last_line_after_a_plan_with_nothing_to_report(ws, tmp_path):
    linked(ws, tmp_path)
    register(ws, "app")
    assert sync(ws).endswith("\n\n" + OLDER_LINE.format("app") + "\n")
    assert not sync(ws).endswith("\n\n\n" + OLDER_LINE.format("app") + "\n")


@pytest.mark.parametrize("mode", MODES)
def test_no_line_without_a_project_in_the_older_layout(ws, tmp_path, mode):
    many_projects(ws, tmp_path)
    register(ws, "moved", "plain", "plain-src", "notes-only", "dead-src", "dead", "loop",
             "file", "ghost")
    out = sync(ws, *mode)
    assert "migrate-project" not in out and "older layout" not in out
