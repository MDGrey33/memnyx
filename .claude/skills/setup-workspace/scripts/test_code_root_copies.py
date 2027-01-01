"""One list of cases for the two copies of the rule that says where a project's repo is:
code_root in _common.py, and _mmn_code_root in templates/memnyx.sh.tmpl.

Run with:
    uv run --with pytest pytest scripts/test_code_root_copies.py -v

Every case runs through code_root and through `mmn` in each supported shell that is
installed, and both must give the answer written in the case. So a rule or a text that
is changed in one copy only fails here. A stand-in for `claude` records the folder it was
started in. The texts are written out in this file, so that the same wrong change in both
copies fails too. All paths have a space in them.
"""

from __future__ import annotations

import atexit
import functools
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS_DIR))

from _common import MissingRepo, RepoMissingError, code_root  # noqa: E402
from test_code_root import snapshot  # noqa: E402
from test_launcher import (  # noqa: E402, F401  (user_config is an autouse fixture)
    ALIAS_SHELLS,
    ALL_SHELLS,
    WRONG_FOLDER_ALIAS,
    launcher,
    run_sh,
    user_config,
)

# Plain `sh` is another of these shells, but in its strict mode.
SHELLS = [*ALL_SHELLS, "sh"]

DEAD_PROJECT = MissingRepo.PROJECT_LINK
DEAD_SRC = MissingRepo.SRC_LINK
NOTES = MissingRepo.NOTES_ONLY

APP = "projects/app"
SRC = "projects/app/src"
CLAUDE_MD = "projects/app/CLAUDE.md"
SESSIONS = "projects/app/sessions/"
REPO = "../my code/repo"  # seen from the workspace
FROM_PROJECTS = "../" + REPO  # the same place, seen from projects/
FROM_APP = "../../" + REPO  # and seen from projects/app/


@dataclass
class Case:
    """`make` is made in order, in the workspace: "x/" is a folder, "x" a file, and
    ("x", "target") a link, where BASE stands for the folder above the workspace.
    `answer` is the code root, or the way in which the repo is missing."""

    make: list
    answer: str | MissingRepo
    slug: str = "app"
    closed: str = ""  # a folder that nobody may open


ODD_NAMES = {
    "space": "a  b ",
    "backslash": r"a\nb\\c\t",
    "percent": "a%sb%d",
    "dollar": "a$HOME`x`$(x)",
    "star": "*",
    "quotes": "it's \"x\"",
    "dash": "-n",
}

CASES = {
    # 0. The project is itself a link. What the repo holds must not matter.
    "0-repo": Case([REPO + "/CLAUDE.md", (APP, FROM_PROJECTS)], APP),
    "0-notes-no-claude-md": Case([REPO + "/sessions/", (APP, FROM_PROJECTS)], APP),
    "0-dead-src": Case([REPO + "/", (REPO + "/src", "gone"), (APP, FROM_PROJECTS)], APP),
    "0-src-to-outside": Case(
        [REPO + "/", "../other/", (REPO + "/src", "BASE/other"), (APP, FROM_PROJECTS)], APP),
    "0-dead-absolute": Case([(APP, "BASE/gone/repo")], DEAD_PROJECT),
    "0-dead-relative": Case([(APP, "../../gone")], DEAD_PROJECT),
    "0-loop": Case([(APP, "app")], DEAD_PROJECT),
    "0-loop-of-two": Case([(APP, "other"), ("projects/other", "app")], DEAD_PROJECT),
    "0-place-is-closed": Case(
        ["../closed/repo/", (APP, "BASE/closed/repo")], DEAD_PROJECT, closed="../closed"),
    # 1. The project has a CLAUDE.md of its own. Where src leads must not matter.
    "1-plain": Case([CLAUDE_MD, SESSIONS], APP),
    "1-claude-md-is-a-link": Case([SESSIONS, "../md", (CLAUDE_MD, "BASE/md")], APP),
    "1-src-folder": Case([CLAUDE_MD, SESSIONS, SRC + "/"], APP),
    "1-src-inside": Case([CLAUDE_MD, APP + "/lib/", (SRC, "lib")], APP),
    "1-src-to-outside": Case([REPO + "/", CLAUDE_MD, (SRC, FROM_APP)], APP),
    "1-src-to-outside-and-notes": Case(
        [REPO + "/CLAUDE.md", CLAUDE_MD, SESSIONS, (SRC, "BASE/my code/repo")], APP),
    "1-src-to-folder-above": Case([CLAUDE_MD, (SRC, "..")], APP),
    "1-dead-src": Case([CLAUDE_MD, (SRC, "BASE/gone")], APP),
    "1-dead-src-and-notes": Case([CLAUDE_MD, SESSIONS, (SRC, "../../gone")], APP),
    "1-dead-src-and-all-markers": Case(
        [CLAUDE_MD, APP + "/.claude/", APP + "/.git/", (SRC, "BASE/gone")], APP),
    "1-src-loop": Case([CLAUDE_MD, (SRC, "src")], APP),
    "1-src-to-a-closed-place": Case(
        [CLAUDE_MD, "../closed/repo/", (SRC, "BASE/closed/repo")], APP, closed="../closed"),
    # 2. src leads to a folder outside the project.
    "2-absolute": Case([REPO + "/CLAUDE.md", SESSIONS, (SRC, "BASE/my code/repo")], SRC),
    "2-relative": Case([REPO + "/CLAUDE.md", SESSIONS, (SRC, FROM_APP)], SRC),
    "2-empty-repo": Case([REPO + "/", (SRC, FROM_APP)], SRC),
    "2-through-two-links": Case(
        [REPO + "/", ("projects/hop", FROM_PROJECTS), (SRC, "../hop")], SRC),
    "2-sibling-with-similar-name": Case(["projects/app-repo/", (SRC, "../app-repo")], SRC),
    "2-sibling-with-shorter-name": Case(["projects/ap/", (SRC, "../ap")], SRC),
    "2-folder-above": Case([(SRC, "..")], SRC),
    "2-top-folder": Case([(SRC, "/")], SRC),
    "2-linked-parent": Case(
        ["../elsewhere/app/", ("projects", "../elsewhere"), REPO + "/",
         (SRC, "BASE/my code/repo")], SRC),
    "2-git-of-its-own": Case([REPO + "/", SESSIONS, APP + "/.git/", (SRC, FROM_APP)], SRC),
    "2-claude-of-its-own": Case([REPO + "/", SESSIONS, APP + "/.claude/", (SRC, FROM_APP)], SRC),
    # 3. src leads nowhere.
    "3-absolute": Case([SESSIONS, (SRC, "BASE/gone")], DEAD_SRC),
    "3-relative": Case([SESSIONS, (SRC, "../../gone")], DEAD_SRC),
    "3-nothing-else": Case([APP + "/", (SRC, "BASE/gone")], DEAD_SRC),
    "3-loop": Case([(SRC, "src")], DEAD_SRC),
    "3-loop-of-two": Case([(SRC, "b"), (APP + "/b", "src")], DEAD_SRC),
    "3-place-is-closed": Case(
        ["../closed/repo/", (SRC, "BASE/closed/repo")], DEAD_SRC, closed="../closed"),
    # With something in the project folder that add-project --repo refuses.
    "3-dot-claude": Case([SESSIONS, APP + "/.claude/", (SRC, "BASE/gone")], DEAD_SRC),
    "3-git-folder": Case([APP + "/.git/", (SRC, "BASE/gone")], DEAD_SRC),
    "3-git-file": Case([SESSIONS, APP + "/.git", (SRC, "BASE/gone")], DEAD_SRC),
    "3-dead-claude-md": Case([(CLAUDE_MD, "gone"), (SRC, "BASE/gone")], DEAD_SRC),
    "3-all-markers": Case(
        [(CLAUDE_MD, "gone"), APP + "/.claude/", APP + "/.git/", (SRC, "BASE/gone")], DEAD_SRC),
    # 4. Notes, no CLAUDE.md, no link to a repo, no .git or .claude.
    **{f"4-{name}": Case([f"{APP}/{name}/"], NOTES)
       for name in ("artifacts", "workstreams", "sessions", "collected", "contributions")},
    "4-src-folder": Case([SESSIONS, SRC + "/"], NOTES),
    "4-src-file": Case([SESSIONS, SRC], NOTES),
    "4-src-to-a-file": Case([SESSIONS, "../file", (SRC, "BASE/file")], NOTES),
    "4-src-inside": Case([SESSIONS, (SRC, "sessions")], NOTES),
    "4-src-to-itself": Case([SESSIONS, (SRC, ".")], NOTES),
    "4-dead-claude-md": Case([SESSIONS, (CLAUDE_MD, "gone")], NOTES),
    # 5. Anything else.
    **{f"5-dot-claude-and-{name}": Case([f"{APP}/{name}/", APP + "/.claude/"], APP)
       for name in ("artifacts", "workstreams", "sessions", "collected", "contributions")},
    "5-git-folder-and-notes": Case([SESSIONS, APP + "/.git/"], APP),
    "5-git-file-and-notes": Case([SESSIONS, APP + "/.git"], APP),
    "5-dead-git-link-and-notes": Case([SESSIONS, (APP + "/.git", "gone")], APP),
    "5-dead-claude-md-git-and-notes": Case([SESSIONS, (CLAUDE_MD, "gone"), APP + "/.git/"], APP),
    "5-markers-notes-and-src-folder": Case(
        [SESSIONS, APP + "/.claude/", APP + "/.git/", SRC + "/"], APP),
    "5-git-notes-and-src-inside": Case([SESSIONS, APP + "/.git/", (SRC, "sessions")], APP),
    "5-git-notes-and-src-to-a-file": Case(
        [SESSIONS, APP + "/.git/", "../file", (SRC, "BASE/file")], APP),
    "5-empty": Case([APP + "/"], APP),
    "5-file-named-like-notes": Case([APP + "/sessions"], APP),
    "5-other-folders": Case([APP + "/notes/", APP + "/src-old/"], APP),
    "5-src-folder": Case([SRC + "/"], APP),
    "5-src-to-a-file": Case(["../file", (SRC, "BASE/file")], APP),
    "5-src-to-itself": Case([(SRC, ".")], APP),
    "5-src-to-itself-by-name": Case([(SRC, "../app")], APP),
    "5-src-inside": Case([APP + "/lib/", (SRC, "lib")], APP),
    "5-src-deep-inside": Case([APP + "/a b/c/d/", (SRC, "a b/c/d")], APP),
    "5-src-inside-through-a-link": Case(
        [APP + "/lib/", ("../hop", "my ws/projects/app/lib"), (SRC, "BASE/hop")],
        APP),
    "5-src-inside-linked-parent": Case(
        ["../elsewhere/app/lib/", ("projects", "../elsewhere"),
         (SRC, "BASE/elsewhere/app/lib")], APP),
    "5-src-inside-closed": Case(
        [APP + "/a/lib/", (SRC, "hop"), (APP + "/hop", "a/lib//")], APP,
        closed=APP + "/a/lib"),
    "5-src-inside-other-letter-case": Case([APP + "/lib/", (SRC, "../APP/lib")], APP),
    "5-asked-in-other-letter-case": Case(
        [APP + "/lib/", (SRC, "BASE/my ws/projects/app/lib")], "projects/APP",
        slug="APP"),
    # Odd characters in a link's target, both when it is there and when it is not.
    **{f"0-odd-{k}": Case([f"../{v}/x/", (APP, f"../../{v}/x")], APP)
       for k, v in ODD_NAMES.items()},
    **{f"0-dead-odd-{k}": Case([(APP, v)], DEAD_PROJECT) for k, v in ODD_NAMES.items()},
    **{f"2-odd-{k}": Case([f"projects/{v}/", SESSIONS, (SRC, f"../{v}")], SRC)
       for k, v in ODD_NAMES.items()},
    **{f"3-odd-{k}": Case([SESSIONS, (SRC, v)], DEAD_SRC) for k, v in ODD_NAMES.items()},
}


def make(ws: Path, entries: list) -> None:
    for entry in entries:
        name, target = entry if isinstance(entry, tuple) else (entry, None)
        path = ws / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if target is not None:
            path.symlink_to(target.replace("BASE", str(ws.parent)))
        elif name.endswith("/"):
            path.mkdir(parents=True, exist_ok=True)
        else:
            path.write_text("x\n", encoding="utf-8")


@pytest.fixture
def ws(tmp_path) -> Path:
    path = tmp_path.resolve() / "my ws"
    path.mkdir()
    return path


@pytest.fixture
def close():
    """Takes the rights on a folder away, and gives them back after the test."""
    closed = []

    def _close(folder: Path) -> None:
        folder.chmod(0)
        closed.append(folder)
        if os.access(folder, os.X_OK):
            pytest.skip("this user may open every folder")

    yield _close
    for folder in closed:
        folder.chmod(0o755)


def set_up(case: Case, ws: Path, close) -> Path:
    """Build the case and return the project's path."""
    make(ws, case.make)
    launcher.write_memnyx_sh(ws, dry_run=False)
    if case.closed:
        close(ws / case.closed)
    if (case.slug == "APP" or "../APP/lib" in str(case.make)) and not (ws / "projects/APP").exists():
        pytest.skip("this file system tells app and APP apart")
    return ws / "projects" / case.slug


def missing_text(kind: MissingRepo, project: Path) -> str:
    """The whole text for a missing repo: the reason, then the advice."""
    start = f"the repo of {project} is missing: "
    add_project = f"/setup-workspace add-project {project.name}"
    if kind is DEAD_PROJECT:
        return (
            f"{start}the project folder is a link that leads nowhere, or to a place that cannot be opened\n"
            f"The link points to {os.path.join(project.parent, os.readlink(project))}\n"
            "Put the repo back at that place, or point the link at the repo's new place.\n"
        )
    src = project / "src"
    # What add-project --repo refuses, so it has to go first.
    move = "".join(f"Before that, move away what is now at {project / name}\n"
                   for name in ("CLAUDE.md", ".claude", ".git") if os.path.lexists(project / name))
    if kind is DEAD_SRC:
        own = "If the project has no repo elsewhere, repair the src link or remove it\n" if move else ""
        return (
            f"{start}its src link leads nowhere, or to a place that cannot be opened\n"
            f"The src link points to {os.path.join(project, os.readlink(src))}\n"
            f"Clone the repo and run: {add_project} --repo <path>\n{move}{own}"
        )
    if os.path.lexists(src):
        move += f"Before that, move away what is now at {src}\n"
    return (
        f"{start}it holds notes but no CLAUDE.md, and no src link to a repo elsewhere\n"
        f"Clone the repo and run: {add_project} --repo <path>\n{move}"
        f"If the project has no repo elsewhere, run: {add_project} --plain\n"
    )


@functools.cache
def fake_claude_dir() -> Path:
    """Made once for all tests: macOS checks a new program when it first runs, which
    takes most of a second."""
    folder = Path(tempfile.mkdtemp(prefix="memnyx-fake-claude-"))
    atexit.register(shutil.rmtree, folder, ignore_errors=True)
    exe = folder / "claude"
    exe.write_text('#!/bin/sh\npwd -P > "$MMN_TEST_RECORD"\n')
    exe.chmod(0o755)
    return folder


def mmn(shell: str, ws: Path, *args: str, setup: str = "", after: str = "",
        ) -> tuple[subprocess.CompletedProcess, str | None]:
    """Run mmn in a shell. Also returns the folder `claude` was started in, or None."""
    record = ws.parent / "started-in"
    script = (f'MMN_TEST_RECORD="{record}"; export MMN_TEST_RECORD\n{setup}\n'
              f'. "$1"; shift\nmmn "$@"\n{after}')
    r = run_sh(shell, script, str(ws / "shell/memnyx.sh"), *args, path_prefix=fake_claude_dir())
    return r, record.read_text()[:-1] if record.exists() else None


# --- Both copies, on the list ----------------------------------------------


@pytest.mark.parametrize("name", CASES)
def test_code_root(name, ws, close):
    case = CASES[name]
    project = set_up(case, ws, close)
    if isinstance(case.answer, str):
        assert code_root(project) == ws / case.answer
        return
    with pytest.raises(RepoMissingError) as caught:
        code_root(project)
    assert caught.value.kind is case.answer
    assert f"{caught.value}\n{caught.value.advice()}\n" == missing_text(case.answer, project)


@pytest.mark.parametrize("name", CASES)
@pytest.mark.parametrize("shell", SHELLS)
def test_shell_copy(shell, name, ws, close):
    case = CASES[name]
    project = set_up(case, ws, close)
    r, started_in = mmn(shell, ws, case.slug)
    if isinstance(case.answer, str):
        assert (r.returncode, r.stderr) == (0, "")
        assert os.path.samefile(started_in, ws / case.answer)
        if case.slug == "app":  # the shell may keep the letter case that was asked for
            assert started_in == os.path.realpath(ws / case.answer)
        assert f"cd   {started_in}\n" in r.stdout
    else:
        assert started_in is None
        assert (r.returncode, r.stdout) == (1, "")
        assert r.stderr == "mmn: " + missing_text(case.answer, project)


def test_each_copy_points_at_the_other():
    assert "_mmn_code_root in templates/memnyx.sh.tmpl" in code_root.__doc__
    template = launcher.TEMPLATE.read_text(encoding="utf-8")
    comment = template.split("\n_mmn_code_root() (")[0].rsplit("\n\n", 1)[1]
    assert "code_root()" in comment and "scripts/_common.py" in comment


def test_the_guardrails_give_the_same_rule_for_notes():
    text = (SCRIPTS_DIR.parents[2] / "docs/agent-guardrails.md").read_text(encoding="utf-8")
    rule = text.split("(4) ")[1].split("; (5)")[0]
    assert rule.endswith(": missing")
    for name in ("contributions/", ".git", ".claude"):
        assert f"`{name}`" in rule


# --- What only the launcher does -------------------------------------------


@pytest.mark.parametrize("shell", SHELLS)
def test_nothing_starts_in_the_folder_a_plain_projects_src_leads_to(shell, ws):
    make(ws, [REPO + "/CLAUDE.md", REPO + "/.claude/settings.json", CLAUDE_MD, SESSIONS,
              (SRC, FROM_APP)])
    launcher.write_memnyx_sh(ws, dry_run=False)
    before = snapshot(ws / REPO)
    r, started_in = mmn(shell, ws, "app")
    assert (r.returncode, r.stderr) == (0, "")
    assert started_in == str(ws / APP)
    assert str(ws.parent / "my code") not in r.stdout
    assert snapshot(ws / REPO) == before


@pytest.mark.parametrize("target", ["BASE/gone", "../../gone", "app"])
@pytest.mark.parametrize("shell", SHELLS)
def test_dead_project_link_does_not_name_add_project(shell, target, ws):
    make(ws, [(APP, target)])
    launcher.write_memnyx_sh(ws, dry_run=False)
    r, started_in = mmn(shell, ws, "app")
    assert started_in is None and r.returncode == 1
    assert "The link points to " in r.stderr
    assert "--repo" not in r.stderr and "add-project" not in r.stderr


NOT_REGISTERED = "mmn: '{}' is not a registered project under {}/projects/\n"


@pytest.mark.parametrize("slug", ["nope", "a-file", "..", "app/src"])
@pytest.mark.parametrize("shell", SHELLS)
def test_unknown_slug_is_refused(shell, slug, ws):
    make(ws, ["projects/a-file", REPO + "/", (SRC, FROM_APP)])
    launcher.write_memnyx_sh(ws, dry_run=False)
    r, started_in = mmn(shell, ws, slug)
    assert started_in is None
    assert (r.returncode, r.stdout, r.stderr) == (1, "", NOT_REGISTERED.format(slug, ws))


@pytest.mark.parametrize("kind", ["plain", "linked", "src"])
@pytest.mark.parametrize("shell", SHELLS)
def test_code_root_that_cannot_be_opened(shell, kind, ws, close):
    make(ws, {"plain": [CLAUDE_MD], "linked": [REPO + "/", (APP, FROM_PROJECTS)],
              "src": [REPO + "/", (SRC, "BASE/my code/repo")]}[kind])
    launcher.write_memnyx_sh(ws, dry_run=False)
    close(ws / APP if kind == "plain" else ws / REPO)
    r, started_in = mmn(shell, ws, "app")
    assert started_in is None
    assert (r.returncode, r.stdout) == (1, "")
    if kind == "src":
        assert r.stderr == (f"mmn: the repo of {ws / APP} is there but cannot be opened: "
                            f"{ws.parent / 'my code/repo'}\n")
    else:
        assert r.stderr == NOT_REGISTERED.format("app", ws)


@pytest.mark.parametrize("shell", ALIAS_SHELLS)
def test_src_repo_with_an_aliased_cd(shell, ws):
    make(ws, [REPO + "/", (SRC, FROM_APP)])
    launcher.write_memnyx_sh(ws, dry_run=False)
    r, started_in = mmn(shell, ws, "app", setup=WRONG_FOLDER_ALIAS[shell])
    assert r.returncode == 0, r.stderr
    assert started_in == str(ws.parent / "my code/repo")


# Settings of the user's own shell that change how a script behaves.
CD_THAT_PRINTS = 'cd() { command cd "$@" && echo NOISE && echo NOISE >&2; }'
SHELL_SETTINGS = [
    *[pytest.param(s, line, id=f"{s}-{name}") for s in SHELLS for name, line in {
        "strict": "set -eu",
        "noglob": "set -f",
        "ifs": "IFS=/m",
        "cdpath": "CDPATH=/:/tmp; export CDPATH",
        "cd-prints": CD_THAT_PRINTS.replace("command", "builtin") if s == "zsh" else CD_THAT_PRINTS,
    }.items()],
    *[pytest.param(s, "setopt sh_word_split glob_subst nomatch auto_pushd", id="zsh-options")
      for s in SHELLS if s == "zsh"],
]


@pytest.mark.parametrize("shell,setup", SHELL_SETTINGS)
def test_settings_of_the_users_shell(shell, setup, ws):
    make(ws, [REPO + "/", (SRC, FROM_APP), "projects/own/lib/", ("projects/own/src", "lib"),
              "projects/plain/CLAUDE.md", ("projects/plain/src", "* gone"),
              ("projects/dead", "* gone"), "projects/notes/sessions/",
              "projects/marked/.claude/", "projects/marked/.git/",
              ("projects/marked/src", "* gone")])
    launcher.write_memnyx_sh(ws, dry_run=False)
    for slug, folder in (("app", ws / REPO), ("own", ws / "projects/own"),
                         ("plain", ws / "projects/plain")):
        r, started_in = mmn(shell, ws, slug, setup=setup)
        assert r.returncode == 0, r.stderr
        assert started_in == os.path.realpath(folder)
        (ws.parent / "started-in").unlink()
    for slug, text in (("dead", "mmn: " + missing_text(DEAD_PROJECT, ws / "projects/dead")),
                       ("marked", "mmn: " + missing_text(DEAD_SRC, ws / "projects/marked")),
                       ("notes", "mmn: " + missing_text(NOTES, ws / "projects/notes")),
                       ("nope", NOT_REGISTERED.format("nope", ws))):
        r, started_in = mmn(shell, ws, slug, setup=setup)
        assert (r.returncode, r.stderr, started_in) == (1, text, None)


@pytest.mark.parametrize("shell", SHELLS)
def test_flags_after_the_slug_and_the_repos_status_line(shell, ws, tmp_path):
    """The settings that count are those of the repo, not of the notes folder."""
    make(ws, [REPO + "/.claude/", (SRC, FROM_APP), ".claude/hooks/memnyx/compaction.sh",
              ".claude/hooks/memnyx/statusline.sh"])
    settings = ws.parent / "my code/repo/.claude/settings.json"
    settings.write_text('{"statusLine": {}}', encoding="utf-8")
    launcher.write_memnyx_sh(ws, dry_run=False)
    r, _ = mmn(shell, ws, "app", "--model", "haiku")
    assert r.returncode == 0, r.stderr
    assert f"kept the status line set in {settings}\n" in r.stdout
    assert "<compaction hooks> --model haiku\n" in r.stdout


# Names that mmn left behind before it knew about the src link, and the shells' own.
KNOWN_NAMES = {"_mmn_" + n for n in (
    "ws dir tgt hd dm rs where dest wsp hooks gauge kept f what".split())}
SHELL_NAMES = {"_", "OLDPWD", "PWD", "PIPESTATUS", "BASH_LINENO", "LINENO", "RANDOM",
               "SECONDS", "_AST_FEATURES"}


@pytest.mark.parametrize("slug", ["app", "dead", "dead-src", "notes", "own", "nope"])
@pytest.mark.parametrize("shell", SHELLS)
def test_mmn_leaves_no_new_variables_behind(shell, slug, ws):
    make(ws, [REPO + "/", (SRC, FROM_APP), ("projects/dead", "gone"),
              "projects/dead-src/", ("projects/dead-src/src", "gone"),
              "projects/notes/sessions/", "projects/own/lib/", ("projects/own/src", "lib")])
    launcher.write_memnyx_sh(ws, dry_run=False)
    r, _ = mmn(shell, ws, slug, setup="set", after="echo AFTER-MMN; set")
    before, after = r.stdout.split("\nAFTER-MMN\n")
    names = [set(re.findall(r"^(\w+)=", text, re.M)) for text in (before, after)]
    assert "_mmn_dir" in names[1]  # so the list is read at all
    assert names[1] - names[0] - SHELL_NAMES - {"MEMNYX_WORKSPACE"} <= KNOWN_NAMES
