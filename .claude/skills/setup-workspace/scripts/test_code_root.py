"""Tests for where a project's repo is (_common.code_root).

Run with:
    uv run --with pytest pytest scripts/test_code_root.py -v

Real folders and real links. Three tests use monkeypatch, each only to change the
current folder: two about relative paths (a relative src link, a relative project path)
and the one that checks that nothing is written or printed, so that a file written by a
bare name is seen. A missing repo is told apart by the reason in the exception's
message. Rules 0, 1 and 5 all answer the project itself, so most rule 0 tests use a repo
that another rule would treat differently. Some plain layouts, such as a linked ordinary
repo, fit more than one rule: they check the answer, not which rule gave it.
"""

from __future__ import annotations

import contextlib
import os
import sys
from pathlib import Path

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS_DIR))

from _common import MissingRepo, RepoMissingError, code_root  # noqa: E402

# Spelled out rather than imported, so that dropping a name from the code fails here.
NOTES_DIRS = ["artifacts", "workstreams", "sessions", "collected", "contributions"]

# What the message says for each way a repo can be missing.
PROJECT_LINK_BROKEN = (
    "the project folder is a link that leads nowhere, or to a place that cannot be opened"
)
SRC_LINK_BROKEN = "its src link leads nowhere, or to a place that cannot be opened"
ONLY_NOTES = "it holds notes but no CLAUDE.md, and no src link to a repo elsewhere"
KINDS = {
    PROJECT_LINK_BROKEN: MissingRepo.PROJECT_LINK,
    SRC_LINK_BROKEN: MissingRepo.SRC_LINK,
    ONLY_NOTES: MissingRepo.NOTES_ONLY,
}


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """An empty projects/app folder."""
    p = tmp_path / "projects" / "app"
    p.mkdir(parents=True)
    return p


def make_repo(path: Path) -> Path:
    path.mkdir(parents=True)
    (path / "CLAUDE.md").write_text("# Repo\n", encoding="utf-8")
    return path


def link_project(tmp_path: Path, target: Path) -> Path:
    """projects/app as a link to `target`, which need not exist."""
    p = tmp_path / "projects" / "app"
    p.parent.mkdir()
    p.symlink_to(target)
    return p


def assert_missing(project: Path, reason: str) -> None:
    with pytest.raises(RepoMissingError) as caught:
        code_root(project)
    assert str(caught.value) == f"the repo of {project} is missing: {reason}"
    assert caught.value.kind is KINDS[reason]
    assert caught.value.project == project


def test_missing_repo_does_not_end_the_program():
    assert issubclass(RepoMissingError, Exception)
    assert not issubclass(RepoMissingError, SystemExit)


def test_missing_repo_is_not_an_ordinary_file_error():
    assert not issubclass(RepoMissingError, OSError)


# --- Rule 0: the project is itself a link. What the repo holds must not matter,
# so most repos here would get another answer from rules 2 to 4 -------------


def test_linked_project_ordinary_repo(tmp_path):
    project = link_project(tmp_path, make_repo(tmp_path / "repo"))
    assert code_root(project) == project


@pytest.mark.parametrize("name", NOTES_DIRS)
def test_linked_project_with_notes_and_no_claude_md(tmp_path, name):
    (tmp_path / "repo" / name).mkdir(parents=True)
    project = link_project(tmp_path, tmp_path / "repo")
    assert code_root(project) == project


def test_linked_project_with_src_folder(tmp_path):
    repo = make_repo(tmp_path / "repo")
    (repo / "src").mkdir()
    project = link_project(tmp_path, repo)
    assert code_root(project) == project


@pytest.mark.parametrize("absolute", [True, False])
def test_linked_project_with_src_link_to_its_own_folder(tmp_path, absolute):
    repo = make_repo(tmp_path / "repo")
    (repo / "lib").mkdir()
    (repo / "src").symlink_to(repo / "lib" if absolute else "lib")
    project = link_project(tmp_path, repo)
    assert code_root(project) == project


def test_linked_project_with_src_link_to_outside(tmp_path):
    repo = make_repo(tmp_path / "repo")
    (repo / "src").symlink_to(make_repo(tmp_path / "other"))
    project = link_project(tmp_path, repo)
    assert code_root(project) == project


def test_linked_project_with_dangling_src_link(tmp_path):
    repo = make_repo(tmp_path / "repo")
    (repo / "src").symlink_to(tmp_path / "gone")
    project = link_project(tmp_path, repo)
    assert code_root(project) == project


def test_linked_project_with_looping_src_link(tmp_path):
    repo = make_repo(tmp_path / "repo")
    (repo / "src").symlink_to("src")
    project = link_project(tmp_path, repo)
    assert code_root(project) == project


def test_linked_project_with_spaces_in_paths(tmp_path):
    (tmp_path / "my repo" / "sessions").mkdir(parents=True)
    project = tmp_path / "my projects" / "my app"
    project.parent.mkdir()
    project.symlink_to(tmp_path / "my repo")
    assert code_root(project) == project


def test_linked_project_that_leads_nowhere_is_missing(tmp_path):
    assert_missing(link_project(tmp_path, tmp_path / "gone"), PROJECT_LINK_BROKEN)


def test_linked_project_that_links_to_itself_is_missing(tmp_path):
    assert_missing(link_project(tmp_path, Path("app")), PROJECT_LINK_BROKEN)


def test_linked_project_in_a_loop_through_another_link_is_missing(tmp_path):
    project = link_project(tmp_path, tmp_path / "other")
    (tmp_path / "other").symlink_to(project)
    assert_missing(project, PROJECT_LINK_BROKEN)


# --- Rule 1: a CLAUDE.md of its own, wherever src leads --------------------


@pytest.mark.parametrize("notes", [False, True])
@pytest.mark.parametrize("src", ["outside", "nowhere", "loop"])
def test_project_with_its_own_claude_md_is_the_code_root(tmp_path, project, src, notes):
    (project / "CLAUDE.md").write_text("# App\n", encoding="utf-8")
    if notes:
        (project / "sessions").mkdir()
    make_repo(tmp_path / "repo")
    target = {"outside": tmp_path / "repo", "nowhere": tmp_path / "gone", "loop": "src"}[src]
    (project / "src").symlink_to(target)
    assert code_root(project) == project


def test_claude_md_that_is_a_dead_link_does_not_count(tmp_path, project):
    (project / "CLAUDE.md").symlink_to(tmp_path / "no such file")
    (project / "src").symlink_to(make_repo(tmp_path / "repo"))
    assert code_root(project) == project / "src"


# --- Rule 2: src leads outside the project ---------------------------------


def test_src_link_to_outside_repo_is_the_code_root(tmp_path, project):
    (project / "src").symlink_to(make_repo(tmp_path / "repo"))
    assert code_root(project) == project / "src"


def test_src_link_to_outside_folder_without_claude_md(tmp_path, project):
    (tmp_path / "repo").mkdir()
    (project / "src").symlink_to(tmp_path / "repo")
    assert code_root(project) == project / "src"


def test_src_link_wins_over_notes_without_claude_md(tmp_path, project):
    (project / "sessions").mkdir()
    (project / "src").symlink_to(make_repo(tmp_path / "repo"))
    assert code_root(project) == project / "src"


def test_outside_is_judged_by_path_parts_not_text_prefix(project):
    make_repo(project.parent / "app-repo")
    (project / "src").symlink_to(project.parent / "app-repo")
    assert code_root(project) == project / "src"


def test_relative_src_link_counts_from_the_links_own_folder(
    tmp_path, project, monkeypatch
):
    make_repo(tmp_path / "repo")
    monkeypatch.chdir(tmp_path)
    (project / "src").symlink_to("../../repo")
    assert code_root(project) == project / "src"


def test_relative_project_path_stays_relative(tmp_path, project, monkeypatch):
    (project / "src").symlink_to(make_repo(tmp_path / "repo"))
    monkeypatch.chdir(tmp_path)
    assert code_root(Path("projects/app")) == Path("projects/app/src")


def test_paths_with_spaces(tmp_path):
    project = tmp_path / "my projects" / "my app"
    project.mkdir(parents=True)
    (project / "src").symlink_to(make_repo(tmp_path / "my repo"))
    assert code_root(project) == project / "src"


# --- Rule 3: src leads nowhere ---------------------------------------------


def test_dangling_src_link_is_missing(tmp_path, project):
    (project / "src").symlink_to(tmp_path / "gone")
    assert_missing(project, SRC_LINK_BROKEN)


def test_src_link_to_itself_is_missing(project):
    (project / "src").symlink_to("src")
    assert_missing(project, SRC_LINK_BROKEN)


def test_src_link_loop_through_another_link_is_missing(tmp_path, project):
    (project / "src").symlink_to(tmp_path / "other")
    (tmp_path / "other").symlink_to(project / "src")
    assert_missing(project, SRC_LINK_BROKEN)


# --- Rule 4: notes, no CLAUDE.md, no such link -----------------------------


@pytest.mark.parametrize("name", NOTES_DIRS)
def test_notes_folder_without_claude_md_or_src_is_missing(project, name):
    (project / name).mkdir()
    assert_missing(project, ONLY_NOTES)


@pytest.mark.parametrize("name", NOTES_DIRS)
@pytest.mark.parametrize("own", [".git folder", ".git file", ".claude folder"])
def test_notes_beside_a_git_or_claude_of_its_own_are_a_plain_project(project, own, name):
    (project / name).mkdir()
    path = project / own.split()[0]
    path.write_text("gitdir: x\n") if own == ".git file" else path.mkdir()
    assert code_root(project) == project


def test_wrapper_with_a_git_of_its_own_stays_a_wrapper(tmp_path):
    project = notes_project(tmp_path, src=make_repo(tmp_path / "repo"))
    (project / ".git").mkdir()
    assert code_root(project) == project / "src"


def test_src_link_to_a_file_goes_on_to_rule_4(tmp_path, project):
    (tmp_path / "file.txt").write_text("x", encoding="utf-8")
    (project / "src").symlink_to(tmp_path / "file.txt")
    (project / "sessions").mkdir()
    assert_missing(project, ONLY_NOTES)


def test_src_link_inside_the_project_goes_on_to_rule_4(project):
    (project / "sessions").mkdir()
    (project / "src").symlink_to("sessions")
    assert_missing(project, ONLY_NOTES)


# --- Rule 5: anything else is the project itself ---------------------------


def test_plain_project_with_notes(project):
    (project / "CLAUDE.md").write_text("# App\n", encoding="utf-8")
    for name in NOTES_DIRS:
        (project / name).mkdir()
    assert code_root(project) == project


def test_plain_project_with_ordinary_src_folder(project):
    (project / "CLAUDE.md").write_text("# App\n", encoding="utf-8")
    (project / "src").mkdir()
    assert code_root(project) == project


@pytest.mark.parametrize("absolute", [True, False])
def test_plain_project_with_src_link_to_its_own_folder(project, absolute):
    (project / "lib").mkdir()
    (project / "src").symlink_to(project / "lib" if absolute else "lib")
    assert code_root(project) == project


def test_own_src_link_when_a_parent_folder_is_a_link(tmp_path, project):
    """The project is not itself a link, so rule 0 does not apply; its own folder
    must still be recognised although the given path is not the real one."""
    (project / "lib").mkdir()
    (project / "src").symlink_to("lib")
    alias = tmp_path / "alias"
    alias.symlink_to(project.parent)
    assert code_root(alias / "app") == alias / "app"


def test_src_link_deep_inside_the_project(project):
    (project / "lib" / "deep").mkdir(parents=True)
    (project / "src").symlink_to("lib/deep")
    assert code_root(project) == project


def test_own_src_link_when_the_path_is_given_in_another_letter_case(project):
    (project / "lib").mkdir()
    (project / "src").symlink_to(project / "lib")
    given = project.parent / "App"
    if not given.exists():
        pytest.skip("this file system tells app and App apart")
    assert code_root(given) == given


def test_src_link_to_the_project_itself(project):
    (project / "src").symlink_to(".")
    assert code_root(project) == project


def test_src_link_to_a_file_goes_on_to_rule_5(tmp_path, project):
    (tmp_path / "file.txt").write_text("x", encoding="utf-8")
    (project / "src").symlink_to(tmp_path / "file.txt")
    assert code_root(project) == project


def test_empty_project_folder(project):
    assert code_root(project) == project


def test_file_named_like_a_notes_folder_is_not_one(project):
    (project / "sessions").write_text("x", encoding="utf-8")
    assert code_root(project) == project


def test_project_path_that_does_not_exist(tmp_path):
    assert code_root(tmp_path / "nope") == tmp_path / "nope"


# --- A place that exists and may not be opened -----------------------------


@pytest.mark.parametrize("linked", ["project", "src"])
def test_link_to_a_place_that_cannot_be_opened_is_missing(tmp_path, linked):
    closed = tmp_path / "closed"
    make_repo(closed / "repo")
    if linked == "project":
        project, reason = link_project(tmp_path, closed / "repo"), PROJECT_LINK_BROKEN
    else:
        project, reason = notes_project(tmp_path, src=closed / "repo"), SRC_LINK_BROKEN
    closed.chmod(0)
    try:
        if os.access(closed, os.X_OK):
            pytest.skip("this user may open every folder")
        assert_missing(project, reason)
    finally:
        closed.chmod(0o755)


# --- The advice ------------------------------------------------------------


def advice(project: Path) -> str:
    with pytest.raises(RepoMissingError) as caught:
        code_root(project)
    return caught.value.advice()


@pytest.mark.parametrize("target", ["/no/such place/repo", "../gone"])
def test_advice_for_a_dead_project_link(tmp_path, target):
    project = link_project(tmp_path, Path(target))
    assert advice(project) == (
        f"The link points to {os.path.join(project.parent, target)}\n"
        "Put the repo back at that place, or point the link at the repo's new place."
    )


def test_advice_for_a_dead_src_link(tmp_path, project):
    (project / "src").symlink_to(tmp_path / "gone")
    assert advice(project) == (
        f"The src link points to {tmp_path / 'gone'}\n"
        "Clone the repo and run: /setup-workspace add-project app --repo <path>"
    )


def test_advice_for_notes_without_src(tmp_path):
    assert advice(notes_project(tmp_path)) == (
        "Clone the repo and run: /setup-workspace add-project app --repo <path>\n"
        "If the project has no repo elsewhere, run: /setup-workspace add-project app --plain"
    )


def test_advice_for_notes_with_a_src_that_is_not_a_link_to_a_repo(tmp_path):
    project = notes_project(tmp_path)
    (project / "src").mkdir()
    assert f"Before that, move away what is now at {project / 'src'}\n" in advice(project)


# --- It only looks ---------------------------------------------------------


@contextlib.contextmanager
def rights(path: Path, mode: int):
    """Change the rights on `path`, and give the old ones back at the end."""
    if os.geteuid() == 0:
        pytest.skip("rights do not bind root")
    old = path.stat().st_mode & 0o777
    path.chmod(mode)
    try:
        yield
    finally:
        path.chmod(old)


def snapshot(root: Path) -> dict:
    """Every path under `root`, with its kind, change time and link target or contents."""
    seen = {}
    for path in [root, *sorted(root.rglob("*"))]:
        info = path.lstat()
        if path.is_symlink():
            held = os.readlink(path)
        else:
            held = path.read_bytes() if path.is_file() else None
        seen[path] = (info.st_mode, info.st_mtime_ns, held)
    return seen


def notes_project(tmp_path: Path, *, src: str | Path | None = None) -> Path:
    """projects/app with a notes file and, if `src` is given, a src link to it."""
    p = tmp_path / "projects" / "app"
    (p / "sessions").mkdir(parents=True)
    (p / "sessions" / "note.md").write_text("note\n", encoding="utf-8")
    if src is not None:
        (p / "src").symlink_to(src)
    return p


def plain_project(tmp_path: Path, *, src: Path | None = None) -> Path:
    p = notes_project(tmp_path, src=src)
    (p / "CLAUDE.md").write_text("# App\n", encoding="utf-8")
    return p


# rule and layout -> (builds it and returns the project, the answer relative to the
# project or the reason the repo is missing)
LAYOUTS = {
    "0-linked": (lambda t: link_project(t, make_repo(t / "repo")), Path()),
    "0-dangling": (lambda t: link_project(t, t / "gone"), PROJECT_LINK_BROKEN),
    "0-loop": (lambda t: link_project(t, Path("app")), PROJECT_LINK_BROKEN),
    "1-plain": (plain_project, Path()),
    "1-src-outside": (lambda t: plain_project(t, src=make_repo(t / "repo")), Path()),
    "1-src-dangling": (lambda t: plain_project(t, src=t / "gone"), Path()),
    "2-src": (lambda t: notes_project(t, src=make_repo(t / "repo")), Path("src")),
    "3-dangling": (lambda t: notes_project(t, src=t / "gone"), SRC_LINK_BROKEN),
    "3-loop": (lambda t: notes_project(t, src="src"), SRC_LINK_BROKEN),
    "4-notes": (notes_project, ONLY_NOTES),
    "4-own-src": (lambda t: notes_project(t, src="sessions"), ONLY_NOTES),
    "5-no-such-path": (lambda t: t / "projects" / "app", Path()),
}


@pytest.mark.parametrize("layout", LAYOUTS)
def test_writes_and_prints_nothing(tmp_path, monkeypatch, capfd, layout):
    build, expected = LAYOUTS[layout]
    project = build(tmp_path)
    monkeypatch.chdir(tmp_path)  # so that a file written by a bare name is seen too
    before = snapshot(tmp_path)
    if isinstance(expected, Path):
        assert code_root(project) == project / expected
    else:
        assert_missing(project, expected)
    assert snapshot(tmp_path) == before
    assert capfd.readouterr() == ("", "")
