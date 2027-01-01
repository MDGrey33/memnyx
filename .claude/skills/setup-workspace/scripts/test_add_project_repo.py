"""Tests for add_project.py with the repo elsewhere (--repo), a missing repo, a repo that
cannot be read or written, and --plain.

Run with:
    uv run --with pytest pytest scripts/test_add_project_repo.py -v

Runs the script in a mock workspace, as test_add_project.py does. The workspace and the
repo have a space in their paths in every test. "Nothing was written" always compares
everything under tmp_path: the workspace with its registry, the repo, and what is beside
them, with contents, links and change times.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest
from test_add_project import (
    CODE_FILES,
    IGNORE_RULES,
    NOTES_FOLDERS,
    build_sandbox,
    run_add_project,
)
from test_code_root import code_root, rights, snapshot

NOWHERE = "leads nowhere, or to a place that cannot be opened"
ADVICE_REPO = "Clone the repo and run: /setup-workspace add-project app --repo <path>"
ADVICE_PLAIN = (
    "If the project has no repo elsewhere, run: /setup-workspace add-project app --plain"
)


@pytest.fixture
def ws(tmp_path) -> Path:
    """The workspace, without a projects/ folder."""
    outer = tmp_path / "my work"
    outer.mkdir()
    return build_sandbox(outer)


@pytest.fixture
def project(ws) -> Path:
    """Where the project goes. Not made yet."""
    return ws / "projects/app"


@pytest.fixture
def repo(tmp_path) -> Path:
    """A repo without a CLAUDE.md, but with ignore rules of its own."""
    path = tmp_path / "my code" / "the repo"
    path.mkdir(parents=True)
    (path / ".gitignore").write_text("*.log\n")
    (path / "main.py").write_text("pass\n")
    return path


def add(ws: Path, *options: str | Path) -> subprocess.CompletedProcess:
    return run_add_project(ws, "app", "", *map(str, options))


def ok(ws: Path, *options: str | Path) -> str:
    """Run it, expect success, return the output."""
    result = add(ws, *options)
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    return result.stdout


def stops(tmp_path: Path, ws: Path, *options: str | Path) -> str:
    """Run it, really and dry; expect the same error both times and nothing written.
    Return the message."""
    before = snapshot(tmp_path)
    result = add(ws, *options)
    assert result.returncode != 0, result.stdout
    assert result.stdout == ""
    assert "Traceback" not in result.stderr
    dry = add(ws, *options, "--dry-run")
    assert (dry.returncode, dry.stdout, dry.stderr) == (
        result.returncode, result.stdout, result.stderr,
    )
    assert snapshot(tmp_path) == before
    return result.stderr


def names(root: Path) -> list[str]:
    """Everything under `root`, links not followed."""
    return sorted(str(p.relative_to(root)) for p in root.rglob("*"))


def registered(ws: Path) -> list[str]:
    return list(json.loads((ws / ".claude/projects-index.json").read_text())["projects"])


def make_notes(project: Path, *, claude_md: str = "", src: Path | None = None) -> Path:
    (project / "sessions").mkdir(parents=True)
    (project / "sessions/note.md").write_text("note\n")
    if claude_md:
        (project / "CLAUDE.md").write_text(claude_md)
    if src is not None:
        (project / "src").symlink_to(src)
    return project


CODE_FOLDERS = [".claude", ".claude/docs", ".claude/memory"]


# --- Setting up with --repo ------------------------------------------------


@pytest.mark.parametrize("folder_exists", [False, True])
def test_repo_sets_up_both_roots(ws, project, repo, folder_exists):
    if folder_exists:
        project.mkdir(parents=True)
    out = ok(ws, "--repo", repo)

    assert not project.is_symlink()
    assert os.readlink(project / "src") == str(repo)
    # the notes folders and the link, no .gitignore; the repo gets no notes folders
    assert names(project) == sorted([*NOTES_FOLDERS, "src"])
    assert names(repo) == sorted([*CODE_FILES, *CODE_FOLDERS, ".gitignore", "main.py"])
    assert (repo / ".gitignore").read_text() == "*.log\n"
    assert (repo / "CLAUDE.md").read_text().startswith("# app\n")
    assert registered(ws) == ["app"]
    assert f"  + projects/app/src -> {repo}\n" in out
    assert f"Customise {project}/src/CLAUDE.md " in out
    assert f"Project:   {project}\nRepo:      {repo}\n" in out


def test_repo_without_ignore_rules_gets_none(ws, repo):
    (repo / ".gitignore").unlink()
    ok(ws, "--repo", repo)
    assert not (repo / ".gitignore").exists()


def test_description_is_used(ws, repo):
    result = run_add_project(ws, "app", "all about it", "--repo", str(repo))
    assert result.returncode == 0, result.stderr
    assert "all about it" in (repo / "CLAUDE.md").read_text()
    index = json.loads((ws / ".claude/projects-index.json").read_text())
    assert index["projects"]["app"]["description"] == "all about it"


def test_existing_files_in_the_repo_are_kept(ws, repo):
    (repo / "CLAUDE.md").write_text("# Mine\n\nText.\n")
    (repo / ".claude/memory").mkdir(parents=True)
    (repo / ".claude/settings.json").write_text('{"mine": 1}\n')
    (repo / ".claude/memory/MEMORY.md").write_text("my memory\n")
    out = ok(ws, "--repo", repo)
    text = (repo / "CLAUDE.md").read_text()
    assert text.startswith("# Mine\n\nText.\n\n## Memory\n")
    assert text.count("@.claude/memory/MEMORY.md") == 1
    assert (repo / ".claude/settings.json").read_text() == '{"mine": 1}\n'
    assert (repo / ".claude/memory/MEMORY.md").read_text() == "my memory\n"
    assert "  ~ projects/app/src/CLAUDE.md (merged in Memory section" in out
    assert "  · projects/app/src/.claude/settings.json (exists)" in out


@pytest.mark.parametrize("claude_md", ["# Mine\n\n@.claude/memory/MEMORY.md\n", "# Mine\n\n## Memory\nRAM\n"])
def test_repo_claude_md_that_needs_nothing_is_untouched(ws, repo, claude_md):
    (repo / "CLAUDE.md").write_text(claude_md)
    ok(ws, "--repo", repo)
    assert (repo / "CLAUDE.md").read_text() == claude_md


# --- Running it again ------------------------------------------------------


@pytest.mark.parametrize("own_claude_md", [False, True])
@pytest.mark.parametrize("again_with_repo", [False, True])
def test_second_run_changes_nothing(tmp_path, ws, repo, own_claude_md, again_with_repo):
    if own_claude_md:
        (repo / "CLAUDE.md").write_text("# Mine\n")
    ok(ws, "--repo", repo)
    before = snapshot(tmp_path)
    out = ok(ws, *(["--repo", repo] if again_with_repo else []))
    assert snapshot(tmp_path) == before
    assert "Created" not in out and "Patched" not in out


def test_same_repo_through_another_link_text_changes_nothing(tmp_path, ws, project, repo):
    project.mkdir(parents=True)
    (project / "src").symlink_to(os.path.relpath(repo, project))
    ok(ws, "--repo", repo)
    before = snapshot(tmp_path)
    ok(ws, "--repo", repo)
    assert snapshot(tmp_path) == before
    assert os.readlink(project / "src") == os.path.relpath(repo, project)


def test_later_run_without_repo_fills_in_by_the_same_rules(ws, project, repo):
    ok(ws, "--repo", repo)
    (repo / ".claude/settings.json").unlink()
    (project / "artifacts").rmdir()
    out = ok(ws)
    assert names(project) == sorted([*NOTES_FOLDERS, "src"])
    assert names(repo) == sorted([*CODE_FILES, *CODE_FOLDERS, ".gitignore", "main.py"])
    assert (repo / ".gitignore").read_text() == "*.log\n"
    assert f"Customise {project}/src/CLAUDE.md " in out
    assert f"Project:   {project}\nRepo:      {repo}\n" in out


def test_second_computer_gets_the_link(ws, project, repo):
    make_notes(project)
    ok(ws, "--repo", repo)
    assert os.readlink(project / "src") == str(repo)
    assert (project / "sessions/note.md").read_text() == "note\n"
    assert names(project) == sorted([*NOTES_FOLDERS, "sessions/note.md", "src"])


@pytest.mark.parametrize("dry_run", [False, True])
def test_dead_src_link_is_replaced_and_reported(tmp_path, ws, project, repo, dry_run):
    make_notes(project)
    (project / "src").symlink_to(tmp_path / "old place")
    before = snapshot(tmp_path)
    out = ok(ws, "--repo", repo, *(["--dry-run"] if dry_run else []))
    assert (
        f"  + projects/app/src -> {repo} (replaces a link that {NOWHERE}: {tmp_path / 'old place'})"
    ) in out
    if dry_run:
        assert snapshot(tmp_path) == before
    else:
        assert os.readlink(project / "src") == str(repo)


# --- How the path may be written -------------------------------------------


def test_relative_path_counts_from_the_workspace(ws, project, repo):
    ok(ws, "--repo", os.path.relpath(repo, ws))
    assert os.readlink(project / "src") == str(repo)


def test_path_from_the_home_folder(ws, project, repo, monkeypatch):
    monkeypatch.setenv("HOME", str(repo.parent))
    ok(ws, "--repo", f"~/{repo.name}")
    assert os.readlink(project / "src") == str(repo)


def test_path_through_a_link(tmp_path, ws, project, repo):
    (tmp_path / "alias").symlink_to(repo.parent)
    ok(ws, "--repo", tmp_path / "alias" / repo.name)
    assert os.readlink(project / "src") == str(repo)


def test_repo_that_contains_the_workspace(tmp_path, ws, project):
    ok(ws, "--repo", tmp_path)
    assert os.readlink(project / "src") == str(tmp_path)
    assert (tmp_path / "CLAUDE.md").is_file()
    before = snapshot(tmp_path)
    ok(ws)
    assert snapshot(tmp_path) == before


# --- What --repo refuses ---------------------------------------------------


def test_empty_repo_is_refused(tmp_path, ws):
    assert "--repo is empty" in stops(tmp_path, ws, "--repo", "")


def test_repo_that_does_not_exist_is_refused(tmp_path, ws):
    message = stops(tmp_path, ws, "--repo", tmp_path / "gone")
    assert f"nothing was found there: {tmp_path / 'gone'}" in message


def test_repo_that_is_a_file_is_refused(tmp_path, ws, repo):
    message = stops(tmp_path, ws, "--repo", repo / "main.py")
    assert f"it is not a folder: {repo / 'main.py'}" in message


@pytest.mark.parametrize("form", ["path", "link", "letter case"])
def test_workspace_as_repo_is_refused(tmp_path, ws, form):
    given = ws
    if form == "link":
        given = tmp_path / "alias"
        given.symlink_to(ws)
    elif form == "letter case":
        given = ws.parent / ws.name.upper()
        if not given.exists():
            pytest.skip("this file system tells letter case apart")
    # links are followed; the letter case stays as it was typed
    named = given if form == "letter case" else ws
    assert f"is the workspace itself: {named}\n" in stops(tmp_path, ws, "--repo", given)


def test_project_folder_as_repo_is_refused(tmp_path, ws, project):
    project.mkdir(parents=True)
    message = stops(tmp_path, ws, "--repo", project)
    assert f"is the project folder itself: {project}" in message


@pytest.mark.parametrize("through_link", [False, True])
def test_folder_inside_the_project_as_repo_is_refused(tmp_path, ws, project, through_link):
    inner = project / "sessions/deep"
    inner.mkdir(parents=True)
    given = inner
    if through_link:
        given = tmp_path / "alias"
        given.symlink_to(inner)
    message = stops(tmp_path, ws, "--repo", given)
    assert f"is a folder inside the project folder {project}: {inner}" in message


def test_project_that_is_a_live_link_is_refused(tmp_path, ws, project, repo):
    project.parent.mkdir()
    project.symlink_to(repo)
    message = stops(tmp_path, ws, "--repo", repo)
    # what was found and that it stopped; not what would have to be there instead
    assert message == (
        f"error: {project} is itself a link, to {repo}\n"
        "add-project stopped; nothing was written.\n"
    )


def test_project_that_is_a_file_is_refused(tmp_path, ws, project, repo):
    project.parent.mkdir()
    project.write_text("x")
    assert f"{project} is a file" in stops(tmp_path, ws, "--repo", repo)


@pytest.mark.parametrize("kind", ["folder", "file"])
def test_src_that_is_not_a_link_is_refused(tmp_path, ws, project, repo, kind):
    src = make_notes(project) / "src"
    src.mkdir() if kind == "folder" else src.write_text("x")
    message = stops(tmp_path, ws, "--repo", repo)
    assert f"{src} exists and is a {kind}, not a link" in message


@pytest.mark.parametrize("target", ["other repo", "own folder", "file"])
def test_src_link_to_another_place_is_refused(tmp_path, ws, project, repo, target):
    make_notes(project)
    place = {
        "other repo": tmp_path / "other",
        "own folder": project / "sessions",
        "file": repo / "main.py",
    }[target]
    if target == "other repo":
        place.mkdir()
    (project / "src").symlink_to(place)
    message = stops(tmp_path, ws, "--repo", repo)
    assert f"{project / 'src'} is a link to another place: {place}\n" in message


@pytest.mark.parametrize("found", ["CLAUDE.md", ".claude", ".git", ".git file"])
def test_project_of_its_own_is_refused(tmp_path, ws, project, repo, found):
    make_notes(project)
    name = found.split(" ")[0]
    if found in ("CLAUDE.md", ".git file"):
        (project / name).write_text("x\n")
    else:
        (project / name).mkdir()
    message = stops(tmp_path, ws, "--repo", repo)
    assert f"{project} already holds a project of its own: found {name}\n" in message


@pytest.mark.parametrize("src", ["the repo", "other folder", "nowhere"])
def test_project_with_its_own_claude_md_is_refused_wherever_src_leads(
    tmp_path, ws, project, repo, src
):
    (tmp_path / "other").mkdir()
    place = {"the repo": repo, "other folder": tmp_path / "other", "nowhere": tmp_path / "gone"}
    make_notes(project, claude_md="# Mine\n", src=place[src])
    message = stops(tmp_path, ws, "--repo", repo)
    assert f"{project} already holds a project of its own: found CLAUDE.md\n" in message


# --- The repo is missing ---------------------------------------------------


def test_notes_without_repo_stop_with_both_ways_out(tmp_path, ws, project):
    make_notes(project)
    assert stops(tmp_path, ws) == (
        f"error: the repo of {project} is missing: it holds notes but no CLAUDE.md, "
        f"and no src link to a repo elsewhere\n{ADVICE_REPO}\n{ADVICE_PLAIN}\n"
    )


@pytest.mark.parametrize("options", [[], ["--plain"]])
def test_dead_src_link_stops(tmp_path, ws, project, options):
    make_notes(project)
    (project / "src").symlink_to(tmp_path / "gone")
    assert stops(tmp_path, ws, *options) == (
        f"error: the repo of {project} is missing: its src link {NOWHERE}\n"
        f"The src link points to {tmp_path / 'gone'}\n{ADVICE_REPO}\n"
    )


@pytest.mark.parametrize("options", [[], ["--plain"], ["--repo", "REPO"], ["--repo", "/no/such"]])
def test_dead_project_link_stops(tmp_path, ws, project, repo, options):
    project.parent.mkdir()
    project.symlink_to(tmp_path / "gone")
    options = [repo if o == "REPO" else o for o in options]
    message = stops(tmp_path, ws, *options)
    assert message == (
        f"error: the repo of {project} is missing: the project folder is a link that {NOWHERE}\n"
        f"The link points to {tmp_path / 'gone'}\n"
        "Put the repo back at that place, or point the link at the repo's new place.\n"
    )
    assert "--repo" not in message


def make_marked(tmp_path: Path, project: Path, found: list[str], src: str) -> None:
    """Notes, with something in the folder that --repo refuses."""
    make_notes(project)
    for name in found:
        if name == "dead CLAUDE.md":
            (project / "CLAUDE.md").symlink_to(tmp_path / "no such file")
        else:
            (project / name).mkdir()
    if src == "dead link":
        (project / "src").symlink_to(tmp_path / "gone")
    elif src == "folder":
        (project / "src").mkdir()


@pytest.mark.parametrize("found,src", [
    ([".claude"], "dead link"),
    ([".git"], "dead link"),
    (["dead CLAUDE.md"], "dead link"),
    (["dead CLAUDE.md", ".claude", ".git"], "dead link"),
    (["dead CLAUDE.md"], "none"),
    (["dead CLAUDE.md"], "folder"),
])
def test_following_the_advice_links_the_repo(tmp_path, ws, project, repo, found, src):
    make_marked(tmp_path, project, found, src)
    message = stops(tmp_path, ws)
    assert ADVICE_REPO in message
    away = tmp_path / "moved away"
    away.mkdir()
    for line in message.splitlines():
        if line.startswith("Before that, move away what is now at "):
            place = Path(line.removeprefix("Before that, move away what is now at "))
            place.rename(away / place.name)
    ok(ws, "--repo", repo)
    assert os.readlink(project / "src") == str(repo)
    assert names(project) == sorted([*NOTES_FOLDERS, "sessions/note.md", "src"])


@pytest.mark.parametrize("options", [[], ["--plain"]])
def test_new_plain_project_with_a_dead_src_link_of_its_own(tmp_path, ws, project, options):
    """The advice for a project without a repo elsewhere works too."""
    (project / ".git").mkdir(parents=True)
    (project / "src").symlink_to(tmp_path / "gone")
    message = stops(tmp_path, ws, *options)
    assert "If the project has no repo elsewhere, repair the src link or remove it\n" in message
    (project / "src").unlink()
    ok(ws, *options)
    assert (project / "CLAUDE.md").is_file()
    assert (project / ".claude/settings.json").is_file()


# --- --plain ---------------------------------------------------------------


def test_plain_sets_up_a_folder_with_notes(tmp_path, ws, project):
    make_notes(project)
    ok(ws, "--plain")
    assert (project / ".gitignore").read_text() == IGNORE_RULES
    assert names(project) == sorted(
        [*CODE_FILES, *CODE_FOLDERS, *NOTES_FOLDERS, ".gitignore", "sessions/note.md"]
    )
    assert registered(ws) == ["app"]
    before = snapshot(tmp_path)
    ok(ws)  # from now on it is plain without saying so
    assert snapshot(tmp_path) == before


def test_plain_with_repo_is_an_error(tmp_path, ws, repo):
    message = stops(tmp_path, ws, "--plain", "--repo", repo)
    assert "argument --repo: not allowed with argument --plain" in message


@pytest.mark.parametrize("options", [[], ["--plain"]])
def test_folder_that_does_not_exist_stops(tmp_path, ws, project, options):
    message = stops(tmp_path, ws, *options)
    assert f"project directory does not exist: {project}\n" in message


def test_plain_on_a_project_with_its_repo_elsewhere_stops(tmp_path, ws, project, repo):
    ok(ws, "--repo", repo)
    message = stops(tmp_path, ws, "--plain")
    assert f"{project} is not a plain project: its src link leads to a repo at {repo}\n" in message


@pytest.mark.parametrize("linked", [False, True])
def test_plain_has_no_effect_on_a_plain_or_linked_project(tmp_path, ws, project, repo, linked):
    project.parent.mkdir()
    project.symlink_to(repo) if linked else project.mkdir()
    ok(ws)
    before = snapshot(tmp_path)
    ok(ws, "--plain")
    assert snapshot(tmp_path) == before


# --- src leads outside, and there is no CLAUDE.md on either side -----------


def leads_outside(project: Path, repo: Path) -> str:
    return (
        f"error: the src link of {project} leads outside the project, to {repo}, "
        "and there is no CLAUDE.md there\n"
        "add-project stopped; nothing was written.\n"
        "If that is the project's repo, run: "
        f"/setup-workspace add-project app --repo '{repo}'\n"
    )


@pytest.mark.parametrize("notes", [False, True])
@pytest.mark.parametrize("dead_claude_md", [False, True])
def test_src_to_a_folder_without_claude_md_stops(
    tmp_path, ws, project, repo, notes, dead_claude_md
):
    project.mkdir(parents=True)
    if notes:
        (project / "sessions").mkdir()
    if dead_claude_md:
        (repo / "CLAUDE.md").symlink_to(tmp_path / "gone")
    (project / "src").symlink_to(os.path.relpath(repo, project))
    assert stops(tmp_path, ws) == leads_outside(project, repo) + ADVICE_PLAIN + "\n"


def test_src_to_a_folder_without_claude_md_then_repo(ws, project, repo):
    make_notes(project, src=repo)
    ok(ws, "--repo", repo)
    assert names(project) == sorted([*NOTES_FOLDERS, "sessions/note.md", "src"])
    assert names(repo) == sorted([*CODE_FILES, *CODE_FOLDERS, ".gitignore", "main.py"])
    ok(ws)  # the repo has a CLAUDE.md now


def test_src_to_a_folder_without_claude_md_says_what_is_in_the_way_of_repo(
    tmp_path, ws, project, repo
):
    make_notes(project, src=repo)
    (project / ".git").write_text("gitdir: x\n")
    assert stops(tmp_path, ws) == (
        f"{leads_outside(project, repo)}"
        f"Before that, move away what is now at {project / '.git'}\n{ADVICE_PLAIN}\n"
    )
    (project / ".git").unlink()
    ok(ws, "--repo", repo)


@pytest.mark.parametrize("git", [False, True])
def test_src_to_a_folder_without_claude_md_then_plain(tmp_path, ws, project, repo, git):
    make_notes(project, src=repo)
    if git:
        (project / ".git").mkdir()
    before = snapshot(repo.parent)
    ok(ws, "--plain")
    assert snapshot(repo.parent) == before
    assert names(project) == sorted(
        [*CODE_FILES, *CODE_FOLDERS, *NOTES_FOLDERS, ".gitignore", "sessions/note.md", "src"]
        + [".git"] * git
    )
    assert (project / ".gitignore").read_text() == IGNORE_RULES
    assert registered(ws) == ["app"]
    assert code_root(project) == project
    everything = snapshot(tmp_path)
    ok(ws)
    assert snapshot(tmp_path) == everything


# --- Plain and linked projects with a src of their own ---------------------


@pytest.mark.parametrize("src", ["folder", "link"])
def test_plain_project_with_its_own_src_is_set_up_as_plain(ws, project, src):
    (project / "lib").mkdir(parents=True)
    (project / "src").mkdir() if src == "folder" else (project / "src").symlink_to("lib")
    (project / "CLAUDE.md").write_text("# App\n")
    ok(ws)
    assert names(project) == sorted(
        [*CODE_FILES, *CODE_FOLDERS, *NOTES_FOLDERS, ".gitignore", "lib", "src"]
    )
    assert (project / ".gitignore").read_text() == IGNORE_RULES


@pytest.mark.parametrize("options", [[], ["--plain"]])
@pytest.mark.parametrize("src", ["outside", "nowhere"])
def test_plain_project_writes_nothing_where_its_src_leads(
    tmp_path, ws, project, repo, src, options
):
    gone = tmp_path / "gone"
    make_notes(project, claude_md="# Mine\n", src=repo if src == "outside" else gone)
    before = snapshot(repo.parent)
    out = ok(ws, *options)
    assert snapshot(repo.parent) == before
    assert not gone.exists()
    assert names(project) == sorted(
        [*CODE_FILES, *CODE_FOLDERS, *NOTES_FOLDERS, ".gitignore", "sessions/note.md", "src"]
    )
    assert (project / "CLAUDE.md").read_text().startswith("# Mine\n\n## Memory\n")
    assert (project / ".gitignore").read_text() == IGNORE_RULES
    assert "Repo:" not in out and "projects/app/src" not in out


def test_linked_repo_with_notes_and_no_claude_md_is_set_up_as_before(ws, project, repo):
    make_notes(repo)
    project.parent.mkdir()
    project.symlink_to(repo)
    ok(ws)
    assert (repo / "CLAUDE.md").is_file()
    assert (repo / ".gitignore").read_text() == "*.log\n\n\n" + IGNORE_RULES


# --- The dry run -----------------------------------------------------------


def summary_items(out: str) -> list[str]:
    return [
        line.removesuffix(" (would call /project-registry add)")
        for line in out.splitlines()
        if line.startswith(("  + ", "  ~ ", "  · "))
    ]


@pytest.mark.parametrize("case", ["repo", "repo with files", "second computer", "plain"])
def test_dry_run_writes_nothing_and_shows_what_the_real_run_does(
    tmp_path, ws, project, repo, case
):
    options = ["--plain"] if case == "plain" else ["--repo", repo]
    if case in ("second computer", "plain"):
        make_notes(project)
    if case == "repo with files":
        (repo / "CLAUDE.md").write_text("# Mine\n")
        (repo / ".claude").mkdir()
        (repo / ".claude/settings.json").write_text("{}\n")
    before = snapshot(tmp_path)
    dry = ok(ws, *options, "--dry-run")
    assert snapshot(tmp_path) == before
    if case != "plain":
        assert f"  + projects/app/src -> {repo}" in dry.splitlines()
    if case == "repo with files":
        assert "  ~ projects/app/src/CLAUDE.md (merged" in dry
        assert "  · projects/app/src/.claude/settings.json (exists)" in dry
    assert summary_items(ok(ws, *options)) == summary_items(dry)


# --- No command that moves a project ---------------------------------------


def test_no_output_suggests_moving_a_project(tmp_path, ws, project, repo):
    """There is no such command yet."""
    outputs = [add(ws, "--help"), add(ws), add(ws, "--repo", repo), add(ws, "--plain")]
    (project / "src").unlink()
    outputs += [add(ws), add(ws, "--plain"), add(ws, "--repo", repo)]
    project.rename(project.with_name("old"))
    project.symlink_to(repo)
    outputs += [add(ws), add(ws, "--repo", repo)]
    project.unlink()
    project.symlink_to(tmp_path / "gone")
    outputs += [add(ws), add(ws, "--repo", repo)]
    for result in outputs:
        text = (result.stdout + result.stderr).lower()
        assert text
        for word in ("migrat", "convert", "new layout", "upgrade", "move the project"):
            assert word not in text


def test_help_names_both_options(ws):
    text = ok(ws, "--help")
    assert "--repo PATH" in text
    assert "--plain" in text


# --- The repo is there but cannot be read or written -----------------------


def set_up(project: Path, repo: Path, how: str) -> tuple[Path, list[str | Path]]:
    """Make the project folder. Returns the code root and the options for the run."""
    if how == "--repo":
        return repo, ["--repo", repo]
    if how == "src link":
        return make_notes(project, src=repo) / "src", []
    project.parent.mkdir()
    if how == "linked":
        project.symlink_to(repo)
    else:
        repo.rename(project)
    return project, []


def stops_cleanly(ws: Path, *options: str | Path) -> str:
    """Run it, expect one message that promises nothing about a second run. Return it."""
    result = add(ws, *options)
    assert result.returncode == 1
    assert result.stderr.startswith("error: ") and result.stderr.count("\n") == 1
    assert "again" not in result.stderr
    return result.stderr


@pytest.mark.parametrize("how", ["--repo", "src link", "linked", "plain"])
@pytest.mark.parametrize("rights_left", [0, 0o555], ids=["closed", "read-only"])
def test_repo_that_cannot_be_used_stops_with_the_path_and_the_reason(
    ws, project, repo, rights_left, how
):
    if how == "src link":  # without it the run stops for that reason
        (repo / "CLAUDE.md").write_text("# Mine\n")
    code, options = set_up(project, repo, how)
    before = names(code)
    with rights(code, rights_left):
        message = stops_cleanly(ws, *options)
    assert f"Permission denied: '{code}/" in message
    assert names(code) == before
    assert not (ws / ".claude/projects-index.json").exists() or registered(ws) == []


def test_repo_in_a_closed_folder_is_not_just_called_absent(ws, repo):
    with rights(repo.parent, 0):
        message = stops_cleanly(ws, "--repo", repo)
    assert f"it cannot be opened, or nothing was found there: {repo}" in message


@pytest.mark.parametrize("how", ["--repo", "src link", "linked", "plain"])
def test_claude_md_that_is_not_utf_8_stops_with_the_path_and_the_reason(ws, project, repo, how):
    (repo / "CLAUDE.md").write_bytes(b"# Caf\xe9\n")
    code, options = set_up(project, repo, how)
    message = stops_cleanly(ws, *options)
    assert f"{code / 'CLAUDE.md'}: 'utf-8' codec can't decode" in message
    assert (code / "CLAUDE.md").read_bytes() == b"# Caf\xe9\n"


def test_ignore_rules_that_are_not_utf_8_stop_with_the_path_and_the_reason(ws, project, repo):
    (repo / ".gitignore").write_bytes(b"caf\xe9\n")
    set_up(project, repo, "linked")
    assert f"{project / '.gitignore'}: 'utf-8' codec can't decode" in stops_cleanly(ws)
