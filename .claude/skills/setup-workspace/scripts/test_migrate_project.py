"""Tests for migrate_project.py: moving a project from the older linked layout to the new one.

Run with:
    uv run --with pytest pytest scripts/test_migrate_project.py -v

Real folders, links and git repos under tmp_path, with HOME there too. The workspace and the
repo have a space in their paths in every test. The script runs as a subprocess, as a user
runs it. To stop it at a chosen step, DRIVER runs the same script with the functions of `os`
that change something wrapped from outside; the script itself knows nothing of this. It counts
the calls that make the backup apart from those of the move.

Two ways to compare: snapshot() has change times too, for "nothing was written". tree() has
only names, contents and links, for "all is back as it was", as a rename there and back
changes the time of a folder. It leaves out finished backups, which stay after a failed run.
World checks the backups after every run, in all tests: see backups_watched().
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import select
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import unicodedata
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from test_add_project import build_sandbox, run_add_project
from test_code_root import NOTES_DIRS, code_root, rights, snapshot

import migrate_project
from test_code_root_copies import mmn
from test_hooks import good, marker, run_hook
from test_launcher import ALL_SHELLS, run_sh
from test_sync_projects import initialised, make_repo, register, sync, ws  # noqa: F401

SCRIPT_REL = ".claude/skills/setup-workspace/scripts/migrate_project.py"
CLEAN_ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
TIME_LIMIT = 60  # seconds; only a run that hangs comes near it

NOTES = {
    "artifacts/report.md": "report\n",
    "artifacts/deep/er/a b.txt": "deep\n",
    "workstreams/w.md": "work\n",
    "sessions/2026-01-01.md": "old session\n",
    "collected/raw.json": "{}\n",
    "contributions/c.md": "lesson\n",
}

BACKUP, UNFINISHED = ".app.backup-", ".app.unfinished-"

# argv: the plan {number of the call: what happens}, a log file, the script, its arguments.
# "3" is the third call of the move or the way back, "b3" the third that makes the backup.
DRIVER = """
import glob, json, os, runpy, signal, sys
plan, log, script = json.loads(sys.argv[1]), sys.argv[2], sys.argv[3]
calls = {"": 0, "b": 0}

def wrap(name):
    real = getattr(os, name)
    def call(*args, **kwargs):
        of_backup = "dir_fd" in kwargs or ".app.backup-" in str(args) or ".app.unfin" in str(args)
        series = "b" if of_backup else ""
        calls[series] += 1
        what, _, extra = plan.get(series + str(calls[series]), "").partition(":")
        with open(log, "a") as f:
            f.write(series + name + "\\n")
        if what == "error-before":
            raise OSError(5, "made to fail")
        real(*args, **kwargs)
        if what == "error-after":
            raise OSError(5, "made to fail")
        if what == "interrupt-after":
            raise KeyboardInterrupt
        if what == "signal-after":
            os.kill(os.getpid(), int(extra))
        if what == "kill-after":
            os.kill(os.getpid(), signal.SIGKILL)
        if what == "pause-after":  # say so, then wait until the test closes stdin
            os.write(1, b"paused\\n")
            os.read(0, 1)
        if what == "exec-after":
            exec(extra)
        if what == "folder-after":
            real_mkdir(extra)
        if what == "file-after":
            open(extra, "w").close()
        if what == "becomes-file-after":
            real_unlink(extra)
            with open(extra, "w") as f:
                f.write("mine")
    setattr(os, name, call)

real_mkdir, real_unlink = os.mkdir, os.unlink
for name in ("mkdir", "symlink", "rename", "replace", "unlink", "remove", "rmdir", "link"):
    wrap(name)
sys.argv = sys.argv[3:]
sys.path.insert(0, os.path.dirname(script))
runpy.run_path(script, run_name="__main__")
"""

# The steps of a move of all five folders, as calls that change something.
ALL_STEPS = ["mkdir", "symlink", *["rename"] * 5, "rename", "rename", "unlink"]
# The calls that make the backup before it: the folder, the nine in NOTES, the final name.
BACKUP_STEPS = ["mkdir"] * 9 + ["rename"]


def git(folder: Path, *args: str) -> str:
    identity = ["-c", "user.name=T", "-c", "user.email=t@example.invalid"]
    result = subprocess.run(
        ["git", *identity, *args], cwd=folder, env={**CLEAN_ENV, "HOME": str(folder.parent)},
        capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


def write_files(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)


def tree(*roots: Path) -> dict:
    return {path: held for root in roots for path, (_, _, held) in snapshot(root).items()
            if not any(part.startswith(BACKUP) for part in path.parts)}


def contents(root: Path) -> dict[str, object]:
    """What is below a folder, by the path there: contents, links, and None for a folder."""
    return {str(p.relative_to(root)): held for p, (_, _, held) in snapshot(root).items()
            if p != root}


class World:
    """A workspace, and a project `app` in the older layout."""

    def __init__(self, tmp_path: Path) -> None:
        self.tmp = tmp_path
        self.area = tmp_path / "area"  # everything a run could change
        (self.area / "my work").mkdir(parents=True)
        (self.area / "home").mkdir()
        self.ws = build_sandbox(self.area / "my work")
        shutil.copy(Path(migrate_project.__file__), self.ws / SCRIPT_REL)
        self.projects = self.ws / "projects"
        self.projects.mkdir()
        self.project = self.projects / "app"
        self.new = self.projects / ".app.new"
        self.old = self.projects / ".app.old"
        self.repo = self.area / "my code" / "the repo"
        self.repo.mkdir(parents=True)
        write_files(self.repo, {
            "CLAUDE.md": "# App\n",
            "main.py": "pass\n",
            ".gitignore": "".join(f"{name}/\n" for name in NOTES_DIRS),
        })
        git(self.repo, "init", "-q")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-q", "-m", "start")
        self.add_notes(self.repo)
        self.link(os.path.relpath(self.repo, self.projects))

    def add_notes(self, repo: Path) -> None:
        write_files(repo, NOTES)
        (repo / "sessions/active").mkdir()

    def link(self, target: str | Path) -> None:
        self.project.unlink(missing_ok=True)
        self.project.symlink_to(target)

    def use_repo(self, repo: Path) -> None:
        self.repo = repo
        self.link(repo)

    def env(self, extra: dict[str, str]) -> dict[str, str]:
        return {
            **CLEAN_ENV, "HOME": str(self.area / "home"), "PYTHONDONTWRITEBYTECODE": "1", **extra,
        }

    def copies(self, start: str = BACKUP) -> list[Path]:
        return sorted(p for p in self.projects.iterdir() if p.name.startswith(start))

    def notes_now(self) -> dict[str, object] | None:
        """The notes folders with all they hold, wherever a stopped run left them. None if
        something cannot be read."""
        try:
            return {f"{name}/{path}".rstrip("/."): held
                    for root in (self.repo, self.new, self.project) if not root.is_symlink()
                    for name in NOTES_DIRS if (root / name).is_dir()
                    for path, held in {".": None, **contents(root / name)}.items()}
        except PermissionError:
            return None

    @contextmanager
    def backups_watched(self) -> Iterator[None]:
        """No run changes or removes a finished backup, and one that it makes holds what the
        notes were before the run, also if the run fails or is killed later."""
        before = {path: snapshot(path) for path in self.copies()} if self.projects.is_dir() else {}
        notes = self.notes_now()
        yield
        after = self.copies() if self.projects.is_dir() else []
        assert {path: snapshot(path) for path in after if path in before} == before
        made = [path for path in after if path not in before]
        assert len(made) <= 1
        for path in made:
            assert contents(path) == notes

    def run(self, *options: str, slug: str = "app", **env: str) -> subprocess.CompletedProcess:
        with self.backups_watched():
            result = subprocess.run(
                [sys.executable, str(self.ws / SCRIPT_REL), slug, *options], cwd=self.ws,
                env=self.env(env), capture_output=True, text=True, timeout=TIME_LIMIT,
            )
        assert "Traceback" not in result.stderr
        return result

    def run_with(
        self, plan: dict[int | str, str], *options: str, **popen
    ) -> subprocess.CompletedProcess:
        """Run it with something happening at the given calls. self.calls gets the calls of
        the move, self.backup_calls those of the backup."""
        with self.backups_watched():
            result = subprocess.run(
                self.driven(plan, *options), cwd=self.ws, env=self.env({}),
                capture_output=True, text=True, timeout=TIME_LIMIT, **popen,
            )
        assert "Traceback" not in result.stderr
        calls = (self.tmp / "calls.log").read_text().split()
        self.calls = [name for name in calls if name[0] != "b"]
        self.backup_calls = [name[1:] for name in calls if name[0] == "b"]
        return result

    def driven(self, plan: dict[int | str, str], *options: str) -> list[str]:
        """The command that runs it under DRIVER, with an empty log."""
        driver, log = self.tmp / "driver.py", self.tmp / "calls.log"
        driver.write_text(DRIVER)
        log.write_text("")
        return [sys.executable, str(driver), json.dumps(plan), str(log),
                str(self.ws / SCRIPT_REL), "app", *options]

    @contextmanager
    def paused(self, calls_done: int) -> Iterator[subprocess.Popen]:
        """A live run that waits after that many calls. communicate() lets it go on."""
        run = subprocess.Popen(
            self.driven({calls_done: "pause-after"}), cwd=self.ws, env=self.env({}), text=True,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        with run:
            try:
                assert select.select([run.stdout], [], [], TIME_LIMIT)[0], "it never paused"
                assert run.stdout.readline() == "paused\n"
                yield run
            finally:
                run.kill()  # does nothing to a run that has ended

    def stopped(self, calls_done: int | str) -> None:
        """A run killed after that many calls."""
        assert self.run_with({calls_done: "kill-after"}).returncode == -signal.SIGKILL

    def ok(self, *options: str, **env: str) -> str:
        result = self.run(*options, **env)
        assert (result.returncode, result.stderr) == (0, "")
        return result.stdout

    def refused(self, **env: str) -> str:
        """Run it, really and dry: the same reasons, nothing changed. Return them."""
        before = snapshot(self.area)
        result = self.run(**env)
        assert result.returncode == 1, result.stdout
        dry = self.run("--dry-run", **env)
        assert (dry.returncode, dry.stderr) == (1, result.stderr)
        assert snapshot(self.area) == before
        return result.stderr

    def assert_every_note_once(self) -> None:
        """Wherever they are now: each file there, with its content, exactly once. The copies
        in a backup, finished or not, do not count."""
        found = []
        for path, held in tree(self.projects, self.repo).items():
            if UNFINISHED in str(path):
                continue
            for name, text in NOTES.items():
                if str(path).endswith("/" + name) and held == text.encode():
                    found.append(name)
        assert sorted(found) == sorted(NOTES)

    def assert_moved(self, leftovers: list[str] = []) -> None:
        assert not self.project.is_symlink()
        assert os.readlink(self.project / "src") == os.path.realpath(self.repo)
        assert {p.name for p in self.project.iterdir()} == {*NOTES_DIRS, "src"}
        for name, text in NOTES.items():
            assert (self.project / name).read_text() == text
        assert (self.project / "sessions/active").is_dir()
        assert not [name for name in NOTES_DIRS if os.path.lexists(self.repo / name)]
        assert self.leftovers() == leftovers
        assert code_root(self.project) == self.project / "src"

    def leftovers(self) -> list[str]:
        """What a run should have cleaned up; a finished backup is no such thing."""
        return [p.name for p in self.copies(".") if not p.name.startswith(BACKUP)]


@pytest.fixture
def world(tmp_path) -> World:
    return World(tmp_path)


def case_counts(folder: Path) -> bool:
    """Whether the disk tells letter case apart."""
    (folder / "probe").touch()
    try:
        return not (folder / "PROBE").exists()
    finally:
        (folder / "probe").unlink()


def moves_in(world: World, output: str) -> list[str]:
    return [line for line in output.splitlines() if line.startswith(f"  {world.repo}/")]


# --- The move --------------------------------------------------------------


@pytest.mark.parametrize("relative", [True, False])
def test_the_move(world, relative):
    if not relative:
        world.link(world.repo)
    before = tree(world.area)
    inodes = {name: (world.repo / name).stat().st_ino for name in NOTES}
    folders = {name: (world.repo / name).stat().st_ino for name in NOTES_DIRS}
    world.ok()
    world.assert_moved()
    # the originals were moved, not the backup
    assert {name: (world.project / name).stat().st_ino for name in NOTES} == inodes
    assert {name: (world.project / name).stat().st_ino for name in NOTES_DIRS} == folders
    # nothing else changed, in the repo or in the workspace with its registry
    after = tree(world.area)
    moved = tuple(str(world.repo / name) for name in NOTES_DIRS)
    rest = {p: held for p, held in before.items()
            if not str(p).startswith(moved) and p != world.project}
    assert {p: held for p, held in after.items()
            if p != world.project and world.project not in p.parents} == rest


def test_one_rename_for_each_folder_and_nothing_else(world):
    assert world.run_with({}).returncode == 0
    assert world.calls == ALL_STEPS
    assert world.backup_calls == BACKUP_STEPS


def test_only_the_folders_that_exist_are_moved(world):
    for name in ("artifacts", "collected", "contributions"):
        shutil.rmtree(world.repo / name)
    out = world.ok()
    assert sorted(p.name for p in world.project.iterdir()) == ["sessions", "src", "workstreams"]
    assert len(moves_in(world, out)) == 2


def test_a_project_without_notes(world):
    for name in NOTES_DIRS:
        shutil.rmtree(world.repo / name)
    assert "backup" not in world.ok("--dry-run") + world.ok()
    assert [p.name for p in world.project.iterdir()] == ["src"]
    assert world.copies(".") == []


def test_a_file_with_the_name_of_a_notes_folder_stays(world):
    shutil.rmtree(world.repo / "collected")
    (world.repo / "collected").write_text("a file\n")
    git(world.repo, "add", "-f", "collected")
    world.ok()
    assert (world.repo / "collected").read_text() == "a file\n"
    assert not (world.project / "collected").exists()


def test_relative_link_whose_text_cannot_be_normalised(world):
    """`hop/..` is the parent of where hop leads, not the folder that hop is in."""
    (world.area / "my code/inner").mkdir()
    (world.projects / "hop").symlink_to(world.area / "my code/inner")
    world.link("hop/../the repo")
    world.ok()
    world.assert_moved()


def test_projects_folder_that_is_a_link(world):
    real = world.area / "elsewhere/deep/projects"
    real.parent.mkdir(parents=True)
    world.projects.rename(real)
    world.projects.symlink_to(real)
    world.link(os.path.relpath(world.repo, real))
    world.ok()
    world.assert_moved()


def test_ds_store_in_the_new_folder(world):
    """The Finder may write one while the move goes on; it must not stop the way back."""
    assert world.run_with(
        {3: f"file-after:{world.new}/.DS_Store", 5: "error-before"}
    ).returncode == 1
    assert world.leftovers() == []
    world.stopped(4)
    (world.new / ".DS_Store").write_text("finder")
    world.ok()
    world.assert_moved()


# --- What it prints --------------------------------------------------------


def test_dry_run_and_real_run_print_the_same_list(world):
    before = snapshot(world.area)
    dry = world.ok("--dry-run")
    assert snapshot(world.area) == before
    assert "Close all other sessions on this project first" in dry
    assert "cannot be detected" in dry
    assert "Would move (5):" in dry
    expected = [f"  {world.repo}/{name} -> {world.project}/{name}" for name in NOTES_DIRS]
    assert moves_in(world, dry) == expected
    link = f"  {world.project}/src -> {world.repo}\n"
    assert link in dry
    real = world.ok()
    assert "Moved (5):" in real
    assert moves_in(world, real) == expected
    assert link in real
    world.assert_moved()


def test_real_run_says_what_to_do_next(world):
    out = world.ok()
    assert "`mmn app`" in out and f"from the workspace ({world.ws})" in out
    assert f"If {world.repo}/CLAUDE.md says that the notes are at the project root" in out
    assert "correct that line in the repo" in out


def test_path_that_cannot_be_printed_does_not_stop_a_run(world):
    repo = world.repo.with_name("r\u00e9po")
    world.repo.rename(repo)
    world.use_repo(repo)
    world.ok(PYTHONIOENCODING="ascii", PYTHONUTF8="0", LC_ALL="C")
    world.assert_moved()


# --- Projects in another state ---------------------------------------------


def test_project_already_in_the_new_layout(world):
    world.ok()
    before = snapshot(world.area)
    for options in ([], ["--dry-run"]):
        assert "There is nothing to do" in world.ok(*options)
    assert snapshot(world.area) == before


def test_project_made_with_repo_is_in_the_new_layout(world):
    assert run_add_project(world.ws, "other", "", "--repo", str(world.repo)).returncode == 0
    result = world.run(slug="other")
    assert result.returncode == 0 and "There is nothing to do" in result.stdout


def test_new_layout_with_the_repo_gone_has_nothing_to_move(world):
    world.ok()
    world.repo.rename(world.repo.with_name("gone"))
    out = world.ok()
    assert "There is nothing to do" in out
    assert "its src link leads nowhere" in out and "add-project app --repo <path>" in out


def test_project_that_is_not_there(world):
    world.project.unlink()
    assert f"{world.project} is not there" in world.refused()


@pytest.mark.parametrize("kind", ["plain", "plain with src", "notes only", "file"])
def test_project_that_is_not_a_link(world, kind):
    world.project.unlink()
    if kind == "file":
        world.project.write_text("x")
    else:
        write_files(world.project, {"sessions/n.md": "n\n"})
        if kind != "notes only":
            (world.project / "CLAUDE.md").write_text("# Mine\n")
        if kind == "plain with src":
            (world.project / "src").symlink_to(world.repo)
    assert f"{world.project} is not a link" in world.refused()


def test_link_that_leads_nowhere(world):
    world.link("../gone")
    err = world.refused()
    assert f"the repo of {world.project} is missing: the project folder is a link that" in err
    assert f"The link points to {world.projects}/../gone" in err


def test_link_to_a_file(world):
    world.link(world.repo / "main.py")
    assert "is not a folder" in world.refused()


@pytest.mark.parametrize("slug", ["../app", ".app", "App", ""])
def test_slug_that_is_no_slug(world, slug):
    before = snapshot(world.area)
    result = world.run(slug=slug)
    assert result.returncode == 1 and "invalid slug" in result.stderr
    assert snapshot(world.area) == before


def test_outside_a_workspace(world):
    result = subprocess.run(
        [sys.executable, str(world.ws / SCRIPT_REL), "app"],
        cwd=world.area, env=world.env({}), capture_output=True, text=True,
    )
    assert result.returncode == 1 and "doesn't look like a v2 workspace" in result.stderr


# --- Reasons to stop -------------------------------------------------------


def test_repo_without_claude_md(world):
    (world.repo / "CLAUDE.md").unlink()
    err = world.refused()
    assert f"{world.repo} has no CLAUDE.md" in err
    assert "/setup-workspace add-project app\n" in err


def test_open_session(world):
    marker = world.repo / "sessions/active/2026-02-02-x.md"
    marker.write_text("---\n---\n")
    err = world.refused()
    assert str(marker) in err
    assert "/bye" in err and "remove the marker if the session is long gone" in err


def test_session_that_opens_while_the_backup_is_made(world):
    marker = world.repo / "sessions/active/2026-02-02-x.md"
    result = subprocess.run(
        world.driven({f"b{len(BACKUP_STEPS)}": f"file-after:{marker}"}), cwd=world.ws,
        env=world.env({}), capture_output=True, text=True, timeout=TIME_LIMIT,
    )
    assert result.returncode == 1 and "nothing was moved" in result.stderr
    assert str(marker) in result.stderr and str(world.copies()[0]) in result.stderr
    assert world.project.is_symlink() and world.leftovers() == []
    world.assert_every_note_once()
    marker.unlink()
    world.ok()
    world.assert_moved()


def test_notes_folder_made_while_the_backup_is_made(world):
    shutil.rmtree(world.repo / "contributions")
    made = world.repo / "contributions"
    result = subprocess.run(
        world.driven({f"b{len(BACKUP_STEPS) - 1}": f"folder-after:{made}"}), cwd=world.ws,
        env=world.env({}), capture_output=True, text=True, timeout=TIME_LIMIT,
    )
    assert result.returncode == 1 and "nothing was moved" in result.stderr
    assert "changed during the backup; run this again" in result.stderr
    assert world.project.is_symlink() and made.is_dir() and world.leftovers() == []
    world.ok()
    assert (world.project / "contributions").is_dir() and not made.exists()


@pytest.mark.parametrize("step", [1, 4, 8, 9])
@pytest.mark.parametrize("repo", [False, True])
def test_add_project_waits_until_a_killed_run_is_mended(world, step, repo):
    world.stopped(step)
    before = snapshot(world.area)
    add = [sys.executable, str((world.ws / SCRIPT_REL).with_name("add_project.py")), "app"]
    result = subprocess.run(
        [*add, *(["--repo", str(world.repo)] if repo else [])], cwd=world.ws, env=world.env({}),
        capture_output=True, text=True, timeout=TIME_LIMIT,
    )
    assert result.returncode == 1 and "/setup-workspace migrate-project app" in result.stderr
    assert snapshot(world.area) == before
    world.ok()
    world.assert_moved()


def test_other_files_beside_the_markers_are_no_session(world):
    (world.repo / "sessions/active/.gitkeep").write_text("")
    (world.repo / "sessions/active/.DS_Store").write_text("")
    world.ok()


def test_tracked_notes_and_the_way_on(world):
    """Refused while git tracks them; after the advice was followed, everything moves."""
    git(world.repo, "rm", "-q", "--cached", ".gitignore")
    (world.repo / ".gitignore").unlink()
    git(world.repo, "add", "artifacts", "workstreams")
    git(world.repo, "commit", "-q", "-m", "notes")
    err = world.refused()
    assert "artifacts (2 files), workstreams (1 file)" in err
    assert "on a branch" in err and "ignore rule" in err and "stay on disk" in err
    assert "git rm -r --cached artifacts workstreams\n" in err
    assert "do not switch branches or pull there" in err
    assert "sessions (" not in err

    git(world.repo, "switch", "-q", "-c", "untrack")
    git(world.repo, "rm", "-q", "-r", "--cached", "artifacts", "workstreams")
    (world.repo / ".gitignore").write_text("".join(f"{name}/\n" for name in NOTES_DIRS))
    git(world.repo, "add", ".gitignore")
    git(world.repo, "commit", "-q", "-m", "untrack")
    (world.repo / "main.py").write_text("changed\n")
    status = git(world.repo, "status", "--porcelain")
    assert status == " M main.py\n"
    world.ok()
    world.assert_moved()
    assert git(world.repo, "status", "--porcelain") == status


def test_tracked_file_that_is_not_on_disk(world):
    git(world.repo, "add", "-f", "collected")
    shutil.rmtree(world.repo / "collected")
    assert "collected (1 file)" in world.refused()


def test_tracked_under_another_letter_case(world):
    """Where the file system ignores case, git may know the folder by another name."""
    if case_counts(world.repo):
        pytest.skip("the file system tells letter case apart")
    (world.repo / "artifacts").rename(world.repo / "Artifacts")
    git(world.repo, "add", "-f", "Artifacts")
    assert "Artifacts (2 files)" in world.refused()


def test_link_to_a_folder_below_the_root_of_a_repo(world):
    below = world.repo / "services/one"
    write_files(below, {"CLAUDE.md": "# One\n"})
    for name in NOTES_DIRS:
        (world.repo / name).rename(below / name)
    git(world.repo, "add", "-f", "services/one/sessions")
    world.use_repo(below)
    assert "sessions (1 file)" in world.refused()
    git(world.repo.parent.parent, "rm", "-q", "-r", "--cached", "services/one/sessions")
    # the same names at the root of the repo, in a folder beside or further down are another
    # matter, also where neither folder is on disk, or not even the one above it
    others = ("artifacts", "services/one/docs/artifacts", "services/two/artifacts",
              "services/three/artifacts")
    write_files(world.repo.parent.parent, {f"{name}/tracked.md": "t\n" for name in others})
    git(world.repo.parent.parent, "add", "-f", *others)
    dry = world.ok("--dry-run")
    (world.repo / "artifacts").rename(world.area / "away")
    shutil.rmtree(world.repo.parent / "two/artifacts")
    shutil.rmtree(world.repo.parent / "three")
    assert "Would move (4):" in world.ok("--dry-run") and "Would move (5):" in dry
    (world.area / "away").rename(world.repo / "artifacts")
    world.ok()
    world.assert_moved()


NFC, NFD = (unicodedata.normalize(form, "caf\u00e9") for form in ("NFC", "NFD"))
SPELLINGS = [  # of the notes folder: in git's index, and on disk
    ("services/App/artifacts", "services/app/artifacts"),
    ("Services/app/artifacts", "services/app/artifacts"),
    ("Services/The App/Artifacts", "services/the app/artifacts"),
    (f"services/{NFC}/artifacts", f"services/{NFD}/artifacts"),
    (f"services/{NFD}/artifacts", f"services/{NFC}/artifacts"),
    (f"{NFD}/app/artifacts", f"{NFC}/app/artifacts"),
    (f"services/{NFD}/artifacts", f"services/{NFD}/artifacts"),
    ("services/app/artifact\u017f", "services/app/artifacts"),  # a long s
    ("services/app/work\ufb06reams", "services/app/workstreams"),  # a ligature
]


def track_then_respell(world: World, place: str, index: str, disk: str) -> Path:
    """Git tracks report.md in the notes folder `index`; then each folder on the way gets its
    name in `disk`. Link the project to the folder that holds the notes; return the root."""
    root = world.repo
    if place == "worktree":
        root = world.area / "my code/work tree"
        git(world.repo, "worktree", "add", "-q", "-b", "work", str(root))
    # What a repo cloned by an older git, or on Linux, can hold: names not composed.
    git(root, "config", "core.precomposeunicode", "false")
    write_files(root, {f"{index}/report.md": "older\n"})
    git(root, "add", "-f", index)
    git(root, "commit", "-q", "-m", "notes")
    git(root, "config", "core.precomposeunicode", "true")
    here = root
    for old, new in zip(index.split("/"), disk.split("/")):
        if old != new:
            (here / old).rename(here / "between")
            (here / "between").rename(here / new)
        here /= new
    write_files(here.parent, {"CLAUDE.md": "# App\n"})
    world.use_repo(here.parent)
    return root


@pytest.mark.parametrize("place", ["root", "worktree"])
@pytest.mark.parametrize("index, disk", SPELLINGS)
def test_index_that_spells_the_path_in_another_way(world, place, index, disk):
    """Refused with the folder on disk or not. The command in the message works where the
    message says, and is all that is needed."""
    root = track_then_respell(world, place, index, disk)
    if not (root / index).exists():
        pytest.skip("on this disk the two spellings are two folders")
    err = world.refused()
    assert "(1 file)" in err and "for 1 reason:" in err and f"Run this in {world.repo}:\n" in err
    notes = world.repo / os.path.basename(disk)
    notes.rename(world.area / "away")
    assert "(1 file)" in world.refused()
    (world.area / "away").rename(notes)

    command = next(line for line in err.splitlines() if "rm -r --cached" in line)
    subprocess.run(command, shell=True, cwd=world.repo, env=world.env({}), check=True)
    assert git(root, "ls-files", "--", ":(icase)*report.md") == ""
    world.ok()
    assert (world.project / notes.name / "report.md").read_text() == "older\n"


@pytest.mark.parametrize("both", [True, False])
def test_two_spellings_that_are_two_folders(world, monkeypatch, both):
    """Where the disk tells letter case apart, a folder with another spelling is another
    folder, whether both are on disk or not. The answers of the disk are made up where it
    does not."""
    index = "services/app/Artifacts"
    root = track_then_respell(world, "root", index, "services/app/artifacts")

    def made_up(real, answer):
        def call(path, *args):
            return answer if Path(path).name == "Artifacts" else real(path, *args)
        return call

    if case_counts(root):
        if both:
            write_files(root, {f"{index}/report.md": "older\n"})
    elif both:
        monkeypatch.setattr(Path, "samefile", made_up(Path.samefile, False))
    else:
        monkeypatch.setattr(migrate_project, "kind", made_up(migrate_project.kind, "none"))
    names = migrate_project.Names(world.project, world.new, world.old)
    assert migrate_project.check_git(names, world.repo, {}) == []


def test_repo_that_is_a_git_worktree(world):
    work = world.area / "my code/work tree"
    git(world.repo, "worktree", "add", "-q", "-b", "work", str(work))
    world.add_notes(work)
    for name in NOTES_DIRS:
        shutil.rmtree(world.repo / name)
    world.use_repo(work)
    git(work, "add", "-f", "collected")
    assert "collected (1 file)" in world.refused()
    git(work, "rm", "-q", "-r", "--cached", "collected")
    world.ok()
    world.assert_moved()


def test_repo_folder_that_is_in_no_git_repository(world):
    shutil.rmtree(world.repo / ".git")
    world.ok()
    world.assert_moved()


@pytest.mark.parametrize("kind", ["worktree of a repo that is gone", "damaged", "no git"])
def test_git_cannot_answer(world, kind):
    env = {}
    if kind == "damaged":
        (world.repo / ".git/HEAD").unlink()
    elif kind == "no git":
        env["PATH"] = str(world.area / "home")
    else:
        shutil.rmtree(world.repo / ".git")
        (world.repo / ".git").write_text(f"gitdir: {world.area}/gone/.git/worktrees/x\n")
    err = world.refused(**env)
    assert "git cannot say whether it tracks files in the notes folders" in err


def test_git_cannot_answer_below_the_root_of_a_damaged_repo(world):
    """The damaged .git is in a parent of the linked folder. git says "not a git repository",
    as it does for a folder that is in none."""
    root, below = world.repo, world.repo / "services/one"
    write_files(below, {"CLAUDE.md": "# One\n"})
    for name in NOTES_DIRS:
        (root / name).rename(below / name)
    git(root, "add", "-f", "services/one/sessions")
    (root / ".git/HEAD").unlink()
    world.use_repo(below)
    err = world.refused()
    assert "git cannot say whether it tracks files in the notes folders" in err
    assert f"(found {root}/.git)" in err


def test_git_variables_of_the_caller_change_nothing(world, tmp_path):
    other = world.area / "other"
    other.mkdir()
    git(other, "init", "-q")
    elsewhere = {
        "GIT_DIR": str(other / ".git"), "GIT_WORK_TREE": str(other),
        "GIT_INDEX_FILE": str(other / "index"), "GIT_LITERAL_PATHSPECS": "1",
        "GIT_CEILING_DIRECTORIES": str(world.repo.parent),
    }
    git(world.repo, "add", "-f", "artifacts")
    for variables in (elsewhere, *({k: v} for k, v in elsewhere.items())):
        assert "artifacts (2 files)" in world.refused(**variables)
    git(world.repo, "rm", "-q", "-r", "--cached", "artifacts")
    git(other, "commit", "-q", "--allow-empty", "-m", "x")
    write_files(other, {"artifacts/x": "x\n"})
    git(other, "add", ".")
    world.ok(GIT_DIR=str(other / ".git"))
    world.assert_moved()


def test_git_speaking_another_language(world):
    """A stand-in, as not every git is installed with translations."""
    shutil.rmtree(world.repo / ".git")
    stand_in = world.area / "bin/git"
    write_files(world.area, {"bin/git": (
        '#!/bin/sh\n[ "$LC_ALL" = C ] || { echo "fatal: Kein Git-Repository" >&2; exit 128; }\n'
        f'exec "{shutil.which("git")}" "$@"\n'
    )})
    stand_in.chmod(0o755)
    world.ok(LC_ALL="de_DE.UTF-8", PATH=f"{stand_in.parent}:{os.environ['PATH']}")
    world.assert_moved()


def test_git_environment(monkeypatch):
    monkeypatch.setenv("GIT_DIR", "/x")
    monkeypatch.setenv("LC_ALL", "de_DE.UTF-8")
    env = migrate_project.git_env()
    assert [k for k in env if k.startswith("GIT_")] == ["GIT_OPTIONAL_LOCKS"]
    assert env["LC_ALL"] == "C" and env["PATH"] == os.environ["PATH"]


@pytest.mark.parametrize("target", ["folder", "nowhere"])
def test_notes_folder_that_is_a_link(world, target):
    shutil.rmtree(world.repo / "collected")
    (world.area / "folder").mkdir()
    (world.repo / "collected").symlink_to(world.area / target)
    assert f"{world.repo}/collected is itself a link, to {world.area / target}" in world.refused()


@pytest.mark.parametrize("text", ["../../main.py", "../../workstreams/w.md", "../../nowhere", "up/x"])
def test_relative_link_that_leads_out_of_its_notes_folder(world, text):
    (world.repo / "artifacts/deep/up").symlink_to("../..")
    link = world.repo / "artifacts/deep/link"
    link.symlink_to(text)
    err = world.refused()
    assert "relative link that leads out of" in err
    assert str(world.repo / "artifacts/deep/up") in err and str(link) in err


def test_links_that_do_not_break(world):
    links = {
        "artifacts/a": "report.md",
        "artifacts/deep/b": "../report.md",
        "artifacts/deep/er/c": "../../deep/er/a b.txt",
        "artifacts/dead": "deep/nowhere",
        "artifacts/loop": "loop",
        "artifacts/abs": str(world.area / "home"),
        "artifacts/through": "abs/../my code",
    }
    for name, text in links.items():
        (world.repo / name).symlink_to(text)
    world.ok()
    assert {name: os.readlink(world.project / name) for name in links} == links


def test_links_that_the_move_breaks_are_listed(world):
    """An absolute link does not stop the move. Listed are those that worked and no longer do."""
    (world.area / "locked").mkdir()
    write_files(world.area, {"locked/f": "f\n"})
    (world.repo / "latest").symlink_to("artifacts/report.md")
    broken = {
        "app/workstreams/note": world.repo / "artifacts/report.md",
        "app/artifacts/own": world.repo / "artifacts/deep",
        "app/workstreams/code": world.project / "main.py",
        "app/workstreams/up": world.repo / "artifacts/../main.py",
        "app/workstreams/latest": world.project / "latest",
        "reports": world.repo / "artifacts",
    }
    fine = {
        "app/artifacts/code": world.repo / "main.py",
        "app/workstreams/by project": world.project / "artifacts/report.md",
        "app/workstreams/loop": world.repo / "workstreams/loop",
        "app/workstreams/dead": world.repo / "artifacts/nowhere",
        "app/workstreams/locked": world.area / "locked/f",
        "other": "app/artifacts",
    }
    for name, to in {**broken, **fine}.items():
        (world.projects / name).symlink_to(to)
    with rights(world.area / "locked", 0):
        out = world.ok()
    listed = out.split("no longer do. Correct them by hand:\n")[1].split("\n\n")[0].splitlines()
    assert sorted(listed) == sorted(f"  {world.projects / k} -> {v}" for k, v in broken.items())
    assert (world.projects / "other/report.md").read_text() == "report\n"


def test_many_links_are_counted_not_all_listed(world):
    for i in range(30):
        (world.repo / f"artifacts/link{i:02}").symlink_to("../main.py")
    err = world.refused()
    assert "link04" in err and "link05" not in err and "and 25 more" in err


def test_folder_that_cannot_be_read(world):
    with rights(world.repo / "artifacts/deep", 0):
        result = world.run()
    assert result.returncode == 1
    assert "could not be read" in result.stderr and "artifacts/deep" in result.stderr
    assert world.leftovers() == [] and world.project.is_symlink()


def test_repo_on_another_disk(world):
    if os.stat("/dev").st_dev == world.ws.stat().st_dev:
        pytest.skip("/dev is on the same disk")
    world.link("/dev")
    err = world.refused()
    assert f"/dev and {world.projects} are on different disks" in err


def test_notes_folder_on_another_disk(world, monkeypatch):
    real = migrate_project.device
    monkeypatch.setattr(
        migrate_project, "device", lambda p: 0 if p.name == "collected" else real(p)
    )
    folders = {name: world.repo / name for name in NOTES_DIRS}
    names = migrate_project.Names(world.project, world.new, world.old)
    assert migrate_project.check_disks(names, world.repo, folders) == [
        f"{world.repo}/collected and {world.projects} are on different disks: "
        f"the notes cannot be moved with a rename"
    ]


@pytest.mark.parametrize("how", ["link", "link through a link", "the folder itself"])
def test_another_project_with_the_same_repo(world, how):
    other = world.projects / "other"
    if how == "link":
        other.symlink_to(world.repo)
    elif how == "link through a link":
        (world.area / "hop").symlink_to(world.repo)
        other.symlink_to("../../../hop")
    else:
        world.project.unlink()
        world.repo.rename(other)
        world.use_repo(other)
    err = world.refused()
    assert f"{other} leads to the same repo" in err and "its notes would disappear" in err


def test_other_projects_that_do_not_matter(world):
    (world.projects / "dead").symlink_to("nowhere")
    (world.projects / "elsewhere").symlink_to(world.area / "home")
    (world.projects / "notes").mkdir()
    (world.projects / "notes/src").symlink_to(world.repo)
    world.ok()
    world.assert_moved()


def test_the_workspace_itself(world):
    (world.ws / "CLAUDE.md").write_text("# W\n")
    write_files(world.ws, {"artifacts/w.md": "w\n"})
    world.link("..")
    assert "is the workspace itself" in world.refused()


def test_all_reasons_in_one_run(world):
    (world.repo / "CLAUDE.md").unlink()
    (world.repo / "sessions/active/m.md").write_text("m")
    git(world.repo, "add", "-f", "artifacts")
    (world.repo / "workstreams/l").symlink_to("../main.py")
    shutil.rmtree(world.repo / "collected")
    (world.repo / "collected").symlink_to("contributions")
    (world.projects / "other").symlink_to(world.repo)
    err = world.refused()
    for part in ("no CLAUDE.md", "m.md", "artifacts (2 files)", "leads out of", "itself a link",
                 "same repo"):
        assert part in err
    assert "6 reasons" in err


def test_two_runs_at_once(world):
    fd = os.open(world.projects, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        assert "another migrate-project is running" in world.refused()
    finally:
        os.close(fd)
    world.ok()


def test_second_run_while_the_first_is_moving(world):
    """A run keeps its own lock until it ends. Without it, the second run would take the first
    for a killed one and put its folders back."""
    with world.paused(5) as first:
        assert world.new.is_dir() and world.project.is_symlink()  # in the middle of the move
        assert "another migrate-project is running" in world.refused()
        out, err = first.communicate(timeout=TIME_LIMIT)
    assert (first.returncode, err) == (0, "")
    assert "Moved (5):" in out
    world.assert_every_note_once()
    world.assert_moved()


# --- A step fails, or the user stops it ------------------------------------


@pytest.mark.parametrize("step", range(1, len(ALL_STEPS) + 1))
@pytest.mark.parametrize(
    "how", ["error-before", "error-after", "interrupt-after", f"signal-after:{int(signal.SIGINT)}"]
)
def test_failed_step_puts_everything_back(world, step, how):
    before = tree(world.area)
    result = world.run_with({step: how})
    assert result.returncode == 1
    assert ("made to fail" if how.startswith("error") else "interrupted") in result.stderr
    assert "Everything was put back" in result.stderr
    [backup] = world.copies()
    assert f"Backups of the notes, the newest last: {backup}\n" in result.stderr
    assert result.stdout == ""
    assert tree(world.area) == before  # the relative text of the link too
    world.assert_every_note_once()
    assert "earlier run" not in world.ok()
    world.assert_moved()


@pytest.mark.parametrize("number", [signal.SIGTERM, signal.SIGHUP])
def test_other_signals_put_everything_back(world, number):
    before = tree(world.area)
    result = world.run_with({4: f"signal-after:{int(number)}"})
    assert result.returncode == 1 and signal.Signals(number).name in result.stderr
    assert tree(world.area) == before


def test_second_interrupt_does_not_stop_the_way_back(world):
    before = tree(world.area)
    ctrl_c = f"signal-after:{int(signal.SIGINT)}"
    result = world.run_with({n: ctrl_c for n in range(4, 40)})
    assert result.returncode == 1 and "Everything was put back" in result.stderr
    assert tree(world.area) == before


def test_ignored_signal_stays_ignored(world):
    """As with nohup."""
    result = world.run_with(
        {4: f"signal-after:{int(signal.SIGHUP)}"},
        preexec_fn=lambda: signal.signal(signal.SIGHUP, signal.SIG_IGN),
    )
    assert result.returncode == 0
    world.assert_moved()


def test_folder_that_cannot_be_moved(world):
    """A real failure: a folder without write rights cannot change its parent."""
    before = tree(world.area)
    with rights(world.repo / "collected", 0o555):
        result = world.run()
        if result.returncode == 0:
            pytest.skip("this system moves such a folder")
        assert "collected" in result.stderr and "Everything was put back" in result.stderr
        assert tree(world.area) == before


# --- The backup ------------------------------------------------------------


def add_odd_notes(world: World) -> None:
    write_files(world.repo, {"artifacts/.hidden/.x": "hidden\n", "sessions/empty.md": ""})
    (world.repo / "collected/bytes").write_bytes(bytes(range(256)) * 9000)
    (world.repo / "workstreams/empty/.er").mkdir(parents=True)
    for name, text in {"near": "report.md", "folder": "deep", "dead": "no where", "loop": "loop",
                       "far": str(world.repo / "main.py")}.items():
        (world.repo / "artifacts" / name).symlink_to(text)


def test_the_backup_equals_the_notes_before_the_move(world):
    add_odd_notes(world)
    before = world.notes_now()
    assert before["artifacts/dead"] == "no where" and before["workstreams/empty/.er"] is None
    inodes = {p.stat().st_ino for p in (world.repo / "artifacts").rglob("*.md")}
    world.ok()
    [backup] = world.copies()
    assert re.fullmatch(r"\.app\.backup-\d{8}-\d{6}", backup.name)
    assert contents(backup) == before
    assert backup.stat().st_mode & 0o777 == 0o700
    assert not inodes & {p.stat().st_ino for p in backup.rglob("*.md")}  # no hard links
    assert world.notes_now() == before


def assert_backup_failed(world: World, result: subprocess.CompletedProcess, before: dict) -> None:
    assert result.returncode == 1 and result.stdout == ""
    assert "the backup failed, so the move was not started" in result.stderr
    assert snapshot(world.repo) == before
    assert world.project.is_symlink() and world.leftovers() == []


@pytest.mark.parametrize("step", range(1, len(BACKUP_STEPS) + 1))
def test_copy_that_fails(world, step):
    before = snapshot(world.repo)
    result = world.run_with({f"b{step}": "error-before"})
    assert "made to fail" in result.stderr and world.calls == [] and world.copies() == []
    if step > 1:
        assert_backup_failed(world, result, before)
    assert result.returncode == 1 and snapshot(world.repo) == before
    world.ok()
    world.assert_moved()


def test_file_that_cannot_be_read_stops_the_backup(world):
    with rights(world.repo / "artifacts/deep/er/a b.txt", 0):
        result = world.run()
        assert result.returncode == 1 and world.project.is_symlink()
        assert "the backup failed" in result.stderr
        assert f"\n  {world.repo}/artifacts/deep/er/a b.txt: [Errno 13]" in result.stderr
        assert world.copies(".") == []


def test_copy_that_fails_leaves_an_older_unfinished_one_alone(world):
    """The older one is from a killed run, of this project; the time in the name differs."""
    older = world.projects / f"{UNFINISHED}20260101-120000"
    write_files(older, {"artifacts/report.md": "older\n"})
    before = snapshot(older)
    result = world.run_with({f"b{len(BACKUP_STEPS) - 1}": "error-before"})
    assert result.returncode == 1 and "the backup failed" in result.stderr
    assert world.leftovers() == [older.name] and world.copies() == []
    assert snapshot(older) == before


SAME_SIZE_AND_TIME = """
was = os.stat(path)
open(path, "r+").write("REPORT")
os.utime(path, ns=(was.st_atime_ns, was.st_mtime_ns))
"""


@pytest.mark.parametrize("side", ["copy", "original"])
@pytest.mark.parametrize("path, change", [
    ("artifacts/report.md", SAME_SIZE_AND_TIME),
    ("artifacts/report.md", "real_unlink(path)"),
    ("artifacts/.new", "open(path, 'w')"),
    ("workstreams/empty/.er", "os.system(f'rmdir \"{path}\"')"),
    ("artifacts/dead", "real_unlink(path); os.system(f'ln -s else \"{path}\"')"),
    ("artifacts/loop", "real_unlink(path); real_mkdir(path)"),
])
def test_copy_that_differs(world, path, change, side):
    """Something changes on one side after its folder was copied."""
    add_odd_notes(world)
    root = f"{world.projects}/{UNFINISHED}*" if side == "copy" else str(world.repo)
    code = f"path = glob.glob({root!r})[0] + {'/' + path!r}\n{change}"
    before = world.notes_now()
    odd = 5 + 3  # links and folders; so this is after contributions/, the last, was made
    result = world.run_with({f"b{len(BACKUP_STEPS) - 1 + odd}": f"exec-after:{code}"})
    assert result.returncode == 1 and world.calls == []
    assert "the copy is not the same as the notes" in result.stderr
    assert f"\n  {world.repo}/{path}" in result.stderr
    assert world.project.is_symlink() and world.copies(".") == []
    assert (world.notes_now() == before) == (side == "copy")


@pytest.mark.parametrize("step", range(1, len(BACKUP_STEPS) + 1))
def test_killed_while_the_backup_is_made(world, step):
    before = snapshot(world.repo)
    world.stopped(f"b{step}")
    assert snapshot(world.repo) == before and world.project.is_symlink()
    left = world.copies(UNFINISHED)
    finished = world.copies()
    assert (len(left), len(finished)) == ((1, 0) if step < len(BACKUP_STEPS) else (0, 1))
    as_left = [snapshot(path) for path in left]
    out = world.ok()
    world.assert_every_note_once()
    world.assert_moved([path.name for path in left])
    [backup] = [path for path in world.copies() if path not in finished]
    assert f"Backup of the notes from before the move:\n  {backup}\n" in out
    assert out.count(UNFINISHED) == len(left)
    assert all(f"Delete {path}. A stopped run left it, and it is no backup." in out for path in left)
    assert [snapshot(path) for path in left] == as_left


@pytest.mark.parametrize("step", [2, 5, len(BACKUP_STEPS)])
def test_ctrl_c_while_the_backup_is_made(world, step):
    before = snapshot(world.repo)
    result = world.run_with({f"b{step}": f"signal-after:{int(signal.SIGINT)}"})
    assert result.returncode == 1 and "interrupted while no folder was being moved" in result.stderr
    assert snapshot(world.repo) == before and world.project.is_symlink() and world.calls == []
    assert world.leftovers() == []
    assert len(world.copies()) == (step == len(BACKUP_STEPS))
    assert all(str(backup) in result.stderr for backup in world.copies())
    world.ok()
    world.assert_moved()


@pytest.mark.parametrize("taken", [BACKUP, UNFINISHED])
def test_two_backups_in_the_same_second(world, monkeypatch, taken):
    earlier = world.projects / f"{taken}20260101-120000"
    write_files(earlier, {"artifacts/report.md": "earlier\n"})
    before = snapshot(earlier)
    clock = iter(["20260101-120000", "20260101-120000", "20260101-120001"])
    monkeypatch.setattr(migrate_project.time, "strftime", lambda _: next(clock))
    names = migrate_project.Names(world.project, world.new, world.old)
    made = migrate_project.make_backup(names, migrate_project.notes_in(world.repo))
    assert made == f"{world.projects}/{BACKUP}20260101-120001"
    assert contents(Path(made)) == world.notes_now() and snapshot(earlier) == before


def test_backup_never_replaces_what_has_its_name(world):
    code = (f"path = glob.glob({f'{world.projects}/{UNFINISHED}*'!r})[0].replace('unfinished', 'backup')\n"
            f"open(path, 'w').write('mine')")
    result = subprocess.run(
        world.driven({"b9": f"exec-after:{code}"}), cwd=world.ws, env=world.env({}),
        capture_output=True, text=True, timeout=TIME_LIMIT,
    )
    assert result.returncode == 1 and "already there" in result.stderr
    [mine] = world.copies()
    assert mine.read_text() == "mine"
    assert world.project.is_symlink() and world.leftovers() == []


@pytest.mark.parametrize("kind", ["named pipe", "socket"])
def test_special_file_in_the_notes(world, monkeypatch, kind):
    """Nothing would ever come out of the pipe: a copy would wait forever."""
    monkeypatch.chdir(world.repo / "artifacts/deep")  # the path of a socket must be short
    if kind == "named pipe":
        os.mkfifo("odd")
    else:
        with socket.socket(socket.AF_UNIX) as server:
            try:
                server.bind("odd")
            except PermissionError:
                pytest.skip("no socket may be made here")
    err = world.refused()
    assert "cannot be copied for the backup" in err and f"{world.repo}/artifacts/deep/odd" in err


def test_named_pipe_that_appears_after_the_checks(world):
    pipe = f"{world.repo}/artifacts/pipe"
    result = world.run_with({"b1": f"exec-after:os.mkfifo({pipe!r})"})
    assert result.returncode == 1 and f"\n  {pipe}: " in result.stderr
    assert world.project.is_symlink() and world.copies(".") == []


def test_what_the_output_says_about_the_backup(world):
    dry = world.ok("--dry-run")
    assert f"to a backup, and compare it:\n  {world.projects}/{BACKUP}<date and time>\n" in dry
    out = world.ok()
    [backup] = world.copies()
    place = f"Backup of the notes from before the move:\n  {backup}\n"
    command = shlex.join(["diff", "-rq", str(backup), str(world.project)])
    parts = ["Moved (5):", place, f"\n  {command}\n", "Next steps:"]
    assert [out.index(part) for part in parts] == sorted(out.index(part) for part in parts)

    def compare() -> str:
        out = subprocess.run(command, shell=True, cwd=world.tmp, capture_output=True, text=True,
                             env={**world.env({}), "LC_ALL": "C"}).stdout
        return out.replace("'", "")  # a newer diff quotes a path with a space

    assert compare() == f"Only in {world.project}: src\n"
    (world.project / "artifacts/report.md").write_text("REPORT\n")
    assert "report.md" in compare()


def test_later_runs_leave_every_backup_alone(world):
    """Failed, killed, refused and complete runs, one after the other. World compares the
    backups after each."""
    names = migrate_project.Names(world.project, world.new, world.old)
    text = os.readlink(world.project)
    assert world.run_with({5: "error-after"}).returncode == 1
    world.stopped(6)
    world.stopped(9)
    world.ok()
    migrate_project.put_back(names, text)
    world.stopped("b4")
    (world.repo / "sessions/active/m.md").write_text("m")
    assert "is open" in world.refused()
    (world.repo / "sessions/active/m.md").unlink()
    world.ok()
    assert len(world.copies()) == 5 and len(world.copies(UNFINISHED)) == 1


# --- Other tools after a move ----------------------------------------------
#
# That code_root gives projects/<slug>/src is in World.assert_moved().


def test_other_tools_after_a_move(ws, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    repo = make_repo(tmp_path / "my code/the repo")
    (ws / "projects").mkdir(exist_ok=True)
    (ws / "projects/app").symlink_to(repo)
    assert run_add_project(ws, "app").returncode == 0  # makes the project complete
    sync(ws, "--apply-all")  # writes the launcher for this copy of the workspace
    write_files(repo, NOTES)
    moved = subprocess.run([sys.executable, SCRIPT_REL, "app"], cwd=ws, capture_output=True)
    assert moved.returncode == 0, moved.stderr
    project = ws / "projects/app"
    assert code_root(project) == project / "src"

    before = snapshot(ws / "projects"), snapshot(repo)
    dry = run_add_project(ws, "app", dry_run=True)
    assert (dry.returncode, dry.stderr) == (0, "")
    assert "Would skip (" in dry.stdout
    assert "Would create" not in dry.stdout and "Would patch" not in dry.stdout

    out = sync(ws)
    assert "projects/app" not in out and "migrate-project" not in out
    assert (snapshot(ws / "projects"), snapshot(repo)) == before

    for shell in ALL_SHELLS:
        result, started_in = mmn(shell, ws, "app")
        assert (result.returncode, started_in) == (0, os.path.realpath(repo)), shell
        (ws.parent / "started-in").unlink()  # so that the next shell must write its own

    name = "2026-11-28-mine-101010-aaaaaa.md"
    marker(ws, name, good("mine", "SESSION-A", project="app"), project="app")
    for mode in ("pre", "resume"):
        out = run_hook(ws, mode, json.dumps({"session_id": "SESSION-A"}), cwd=repo).stdout
        assert "This session's marker" in out and out.count("- marker ") == 1
        assert f"- marker {project.resolve()}/sessions/active/{name}\n" in out
        assert f"  ledger {project.resolve()}/workstreams/mine.md\n" in out


# --- Other tools and the names of the backups ------------------------------


HELLO = Path(migrate_project.__file__).parents[2] / "hello/SKILL.md"


def test_other_tools_take_no_notice_of_a_backup(ws, tmp_path, monkeypatch):  # noqa: F811
    """add-project, sync, mmn and the scans of /hello say and do the same with a backup and an
    unfinished copy there as without them."""
    repo = make_repo(tmp_path / "my code/repo")
    write_files(repo, NOTES)
    (ws / "projects/app").symlink_to(repo)
    register(ws, "app")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "home/.claude"))
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")
    assert subprocess.run([sys.executable, SCRIPT_REL, "app"], cwd=ws).returncode == 0
    [backup] = (ws / "projects").glob(f"{BACKUP}*")
    unfinished = backup.with_name(f"{UNFINISHED}20260101-120000")
    shutil.copytree(backup, unfinished, symlinks=True)
    scans = sorted(set(re.findall(r"`<workspace>/(projects/\*/[^`]*)`", HELLO.read_text())))
    assert {"projects/*/sessions/active/*.md", "projects/*/workstreams/*.md"} <= set(scans)
    for path in (backup, unfinished):  # as bad as it can be: a marker in the copy
        write_files(path, {"sessions/active/2026-01-01-x.md": "---\n---\n"})
    copies = [snapshot(path) for path in (backup, unfinished)]

    def answers() -> list:
        given = [sync(ws), sync(ws, "--apply-all"), run_add_project(ws, "app").stdout]
        for shell in ALL_SHELLS:
            given.append(str(mmn(shell, ws, "app")))
            given += [run_sh(shell, f"ls -d {scan} 2>/dev/null; true", cwd=ws).stdout
                      for scan in scans]
        return given

    answers()  # the first round has starter files to write
    with_them = answers()
    assert "projects/app/workstreams/w.md" in "".join(with_them)
    assert not [text for text in with_them if "backup-" in text or "unfinished-" in text]
    assert [snapshot(path) for path in (backup, unfinished)] == copies
    for path in (backup, unfinished):
        path.rename(tmp_path / path.name)
    assert answers() == with_them


# --- A killed run, and the run after it ------------------------------------


@pytest.mark.parametrize("step", range(1, len(ALL_STEPS) + 1))
def test_killed_after_a_step_then_run_again(world, step):
    world.stopped(step)
    world.assert_every_note_once()
    before = snapshot(world.area)
    dry = world.ok("--dry-run")
    assert snapshot(world.area) == before
    out = world.ok()
    world.assert_every_note_once()
    world.assert_moved()
    swapped = len(ALL_STEPS) - 1
    if step < swapped:
        assert "would first put everything back" in dry
        assert "Would move (5):" in dry
        assert "was stopped halfway. Everything was put back" in out and "Moved (5):" in out
    elif step == swapped:
        assert "would only finish the clean-up" in dry
        assert "had moved everything. The clean-up is now finished" in out
        assert "Moved" not in out and "`mmn app`" in out
        [backup] = world.copies()
        assert f"  {shlex.join(['diff', '-rq', str(backup), str(world.project)])}\n" in out
    else:
        assert "There is nothing to do" in dry and "There is nothing to do" in out


@pytest.mark.parametrize("second", ["error-before", "kill-after"])
@pytest.mark.parametrize("first", range(1, len(ALL_STEPS) + 1))
def test_way_back_stopped_at_every_step(tmp_path, first, second):
    """A step fails, and then the way back stops too, at each of its own steps."""
    for later in range(first + 1, 30):
        world = World(tmp_path / str(later))
        result = world.run_with({first: "error-after", later: second})
        world.assert_every_note_once()
        if len(world.calls) < later:
            assert "Everything was put back" in result.stderr
            break
        if second == "error-before":
            assert result.returncode == 1
            assert "Putting everything back failed too" in result.stderr
            assert "Everything was put back" not in result.stderr
            assert len(world.calls) == later  # nothing more was moved
            assert f": {world.copies()[0]}\n" in result.stderr
            assert_places_are_right(world, result.stderr)
        world.ok()
        world.assert_every_note_once()
        world.assert_moved()
    else:
        pytest.fail("the way back never ended")


def assert_places_are_right(world: World, message: str) -> None:
    listed = [line for line in message.splitlines() if line.startswith("  ")]
    places = [root / name for name in NOTES_DIRS for root in (world.project, world.new, world.repo)
              if root.is_dir() and not root.is_symlink() and (root / name).is_dir()]
    assert sorted(listed) == sorted(f"  {path.name}: {path}" for path in places)


@pytest.mark.parametrize("step", [5, 8])
def test_killed_then_killed_on_the_way_back(world, step):
    """The way back of the second run is killed at each of its steps, one run after the other."""
    world.stopped(step)
    for _ in range(3):
        assert world.run_with({1: "kill-after"}).returncode == -signal.SIGKILL
        world.assert_every_note_once()
    world.ok()
    world.assert_moved()


@pytest.mark.parametrize("killed_after, call", [(5, 1), (5, 2), (8, 1), (9, 1)])
def test_error_while_mending_a_killed_run(world, killed_after, call):
    world.stopped(killed_after)
    result = world.run_with({call: "error-before"})
    assert result.returncode == 1
    assert "could not be mended: [Errno 5] made to fail" in result.stderr
    assert "Nothing more was moved" in result.stderr and len(world.calls) == call
    assert_places_are_right(world, result.stderr)
    world.assert_every_note_once()
    world.ok()
    world.assert_moved()


def test_interrupt_while_mending_a_killed_run(world):
    """The way back is finished first; then the run stops and does not start again."""
    before = tree(world.area)
    world.stopped(5)
    result = world.run_with({1: f"signal-after:{int(signal.SIGINT)}"})
    assert result.returncode == 1
    assert "interrupted while no folder was being moved" in result.stderr
    assert tree(world.area) == before


def test_way_back_does_not_need_the_src_link(world):
    world.stopped(5)
    (world.new / "src").unlink()
    world.ok()
    world.assert_moved()


@pytest.mark.parametrize("step", [5, 8])
@pytest.mark.parametrize("empty", [True, False])
def test_way_back_never_moves_onto_something(world, step, empty):
    """After the kill, something made one of the moved folders in the repo again."""
    world.stopped(step)
    (world.repo / "artifacts").mkdir()
    if not empty:
        (world.repo / "artifacts/late.md").write_text("late\n")
    err = world.refused()
    assert f"{world.new}/artifacts and {world.repo}/artifacts" in err
    assert f"  artifacts: {world.new}/artifacts\n" in err
    assert f"  artifacts: {world.repo}/artifacts\n" in err
    assert "Nothing more was moved" in err


def test_something_appears_at_the_target_during_the_move(world):
    """os.rename would silently replace an empty folder."""
    result = world.run_with({8: f"folder-after:{world.project}"})
    assert result.returncode == 1
    assert f"already there: '{world.new}' -> '{world.project}'" in result.stderr
    assert f"  artifacts: {world.new}/artifacts\n" in result.stderr
    world.assert_every_note_once()
    assert list(world.project.iterdir()) == [] and world.old.is_symlink()


def test_last_step_removes_nothing_but_a_link(world):
    """The last step removes .app.old. If something else has that name by then, it stays."""
    result = world.run_with({9: f"becomes-file-after:{world.old}"})
    assert result.returncode == 1
    assert f"{world.old} is not a link" in result.stderr
    assert f"  artifacts: {world.project}/artifacts\n" in result.stderr
    assert world.old.read_text() == "mine"
    world.assert_every_note_once()


def test_other_files_in_the_new_folder_stop_the_way_back(world):
    world.stopped(5)
    (world.new / "mine.txt").write_text("mine\n")
    assert f"{world.new}/mine.txt" in world.refused()


def test_link_that_was_pointed_at_another_repo_since(world):
    world.stopped(5)
    other = world.area / "another repo"
    write_files(other, {"CLAUDE.md": "# Other\n"})
    world.link(other)
    assert "lead to different places" in world.refused()


def test_repo_that_went_missing_since(world):
    world.stopped(8)
    world.repo.rename(world.repo.with_name("moved"))
    err = world.refused()
    assert f"{world.old} leads to {world.repo}, and there is no folder there" in err
    assert f"  artifacts: {world.new}/artifacts\n" in err


def test_open_session_in_what_a_killed_run_left(world):
    """The marker went with sessions/ to .app.new, so it is not in the repo now."""
    world.stopped(7)  # all five folders are moved
    marker = world.new / "sessions/active/2026-02-02-x.md"
    marker.write_text("---\n---\n")
    before = snapshot(world.area)
    dry = world.run("--dry-run")
    assert dry.returncode == 1
    assert f"a session on this project is open: {marker}\n" in dry.stderr
    assert snapshot(world.area) == before


def test_refused_after_the_way_back(world):
    """The reasons are looked for again after a stopped run, and in a dry run too."""
    world.stopped(5)
    (world.projects / "other").symlink_to(world.repo)
    before = snapshot(world.area)
    dry = world.run("--dry-run")
    assert dry.returncode == 1 and "same repo" in dry.stderr
    assert snapshot(world.area) == before
    result = world.run()
    assert result.returncode == 1 and "same repo" in result.stderr
    assert world.project.is_symlink() and world.leftovers() == []
    world.assert_every_note_once()


@pytest.mark.parametrize("state", [
    "link and old", "link, new and old", "folder and new", "all three", "only new", "only old",
    "new is a link", "old is a folder", "folder and an old that leads elsewhere",
])
def test_any_other_state_moves_nothing(world, state):
    if state == "only new":
        world.stopped(5)
        world.project.unlink()
    elif state == "only old":
        world.project.rename(world.old)
    elif state == "new is a link":
        world.new.symlink_to(world.repo)
    elif state == "old is a folder":
        world.old.mkdir()
    elif state == "folder and an old that leads elsewhere":
        world.stopped(9)
        world.old.unlink()
        world.old.symlink_to(world.area / "home")
    else:
        if state != "link and old":
            world.stopped(5)
        if state in ("folder and new", "all three"):
            world.project.unlink()
            world.project.mkdir()
        if state != "folder and new":
            world.old.symlink_to(world.repo)
    err = world.refused()
    assert "cannot tell where an earlier run stopped" in err
    assert "Nothing more was moved" in err
    assert "Where each notes folder is now:\n  artifacts: " in err


# --- The way back as a function --------------------------------------------


def test_put_back_from_the_complete_new_layout(world):
    """As when the last step of a move fails after it removed the old link."""
    before = tree(world.area)
    text = os.readlink(world.project)
    world.ok()
    names = migrate_project.Names(world.project, world.new, world.old)
    migrate_project.put_back(names, text)
    assert tree(world.area) == before
    world.assert_every_note_once()
    assert world.leftovers() == []
    migrate_project.put_back(names)  # nothing left to do
    world.ok()
    world.assert_moved()


@pytest.mark.parametrize("kind", ["empty folder", "file", "link", "dead link"])
def test_rename_never_replaces(tmp_path, kind):
    source, target = tmp_path / "source", tmp_path / "target"
    if kind == "empty folder":
        source.mkdir()
        target.mkdir()
    else:
        source.write_text("s")
        if kind == "file":
            target.write_text("t")
        else:
            target.symlink_to(source if kind == "link" else "nowhere")
    before = snapshot(tmp_path)
    with pytest.raises(FileExistsError) as caught:
        migrate_project.rename(source, target)
    assert str(source) in str(caught.value) and str(target) in str(caught.value)
    assert snapshot(tmp_path) == before


def test_skill_text_describes_the_command():
    text = (Path(migrate_project.__file__).parent.parent / "SKILL.md").read_text()
    assert "migrate-project <slug> [--dry-run]" in text.split("---")[1]
    section = text.split("\n## `migrate-project <slug> [--dry-run]`\n")[1].split("\n## ")[0]
    for part in ("optional", "### When to use", "### What it refuses", "scripts/migrate_project.py",
                 "### The backup", "projects/.<slug>.backup-<date and time>", "as private as the notes",
                 "The user deletes it"):
        assert part in section
