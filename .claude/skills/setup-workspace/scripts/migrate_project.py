#!/usr/bin/env python3
"""Move one project from the older linked layout to the new one.

Usage:
    migrate_project.py <slug> [--dry-run]

Workspace = cwd, as for add_project.py.

    older layout    projects/<slug> is itself a link to the repo; the notes are in the repo
    new layout      projects/<slug> is a real folder with the notes (the notes root), and a
                    link `src` in it leads to the repo (the code root)

A lost note cannot be brought back, as the notes are usually in no git repository. So before
anything moves, the notes are copied to projects/.<slug>.backup-<date and time>, and the copy is
compared with them. The originals are what moves, each notes folder with one rename. No run
changes or deletes a finished backup; that is for the user. The names in projects/ tell how far
a move came: see STAGES.

A step that fails, or Ctrl-C, puts everything back. A run that finds what a killed run left
finishes the clean-up if the move was complete; else it puts everything back and starts
again. In any other state it moves nothing and says where each notes folder is.

Use --dry-run to make all checks and see the moves without writing anything.
"""

from __future__ import annotations

import argparse
import contextlib
import enum
import errno
import fcntl
import filecmp
import os
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import time
import unicodedata
from collections import Counter
from collections.abc import Collection, Iterator
from functools import partial
from pathlib import Path
from typing import NamedTuple

from _common import (
    PROJECT_NOTES_DIRS,
    PROJECT_SRC_LINK,
    RepoMissingError,
    code_root,
    die,
    git_env,
    link_target,
)
# This import also stops with a message where Python is too old.
from add_project import die_repo_missing, find_workspace, has_claude_md, validate_slug

DS_STORE = ".DS_Store"  # the Finder writes it into any folder it shows
PATHS_SHOWN = 5


# --- Where a project stands ------------------------------------------------


class Names(NamedTuple):
    """The three names in projects/ that a move uses."""

    project: Path  # <slug>
    new: Path  # .<slug>.new
    old: Path  # .<slug>.old


Stage = enum.Enum("Stage", "ABSENT OLDER HALFWAY COMPLETE FOLDER UNCLEAR")
STAGES = {  # by the kinds of <slug>, .<slug>.new and .<slug>.old; anything else is UNCLEAR
    ("none", "none", "none"): Stage.ABSENT,
    ("link", "none", "none"): Stage.OLDER,
    ("link", "folder", "none"): Stage.HALFWAY,  # stopped before the swap
    ("none", "folder", "link"): Stage.HALFWAY,  # stopped between the two renames of the swap
    ("folder", "none", "link"): Stage.COMPLETE,  # but for removing .<slug>.old
    ("folder", "none", "none"): Stage.FOLDER,  # the new layout, or never was a link
    ("file", "none", "none"): Stage.FOLDER,
}


def kind(path: Path) -> str:
    if os.path.islink(path):
        return "link"
    if os.path.isdir(path):
        return "folder"
    return "file" if os.path.lexists(path) else "none"


def stage_of(names: Names) -> Stage:
    stage = STAGES.get(tuple(map(kind, names)), Stage.UNCLEAR)
    if stage is Stage.COMPLETE:
        src = names.project / PROJECT_SRC_LINK
        if not (src.is_symlink() and os.path.realpath(src) == os.path.realpath(names.old)):
            return Stage.UNCLEAR
    return stage


def notes_in(*roots: Path) -> dict[str, Path]:
    """The notes folders in `roots`, links included. A file of that name is no notes folder."""
    paths = [root / name for name in PROJECT_NOTES_DIRS for root in roots]
    return {path.name: path for path in paths if kind(path) in ("folder", "link")}


def where_now(names: Names) -> str:
    """Every place where a notes folder is now, one a line."""
    roots = [path for path in (names.project, names.new) if kind(path) == "folder"]
    links = [*names, *(root / PROJECT_SRC_LINK for root in roots)]
    roots += [Path(os.path.realpath(link)) for link in links if link.is_symlink()]
    places = [
        f"  {name}: {root / name}"
        for name in PROJECT_NOTES_DIRS
        for root in dict.fromkeys(roots)
        if os.path.lexists(root / name)
    ]
    return "\n".join(["Where each notes folder is now:", *(places or ["  none was found"])])


def raise_error(error: OSError) -> None:
    raise error


def entries(folder: Path) -> dict[str, tuple[int, str]]:
    """Everything below `folder` by its path there: the type, and the text of a link."""
    found = {}
    for parent, subfolders, files in os.walk(folder, onerror=raise_error):
        for path in (os.path.join(parent, name) for name in subfolders + files):
            kind_of_file = stat.S_IFMT(os.lstat(path).st_mode)
            text = os.readlink(path) if kind_of_file == stat.S_IFLNK else ""
            found[os.path.relpath(path, folder)] = (kind_of_file, text)
    return found


def shown(lines: list[str]) -> str:
    """The first few of them, one a line, and how many more there are."""
    more = [f"and {len(lines) - PATHS_SHOWN} more"] if len(lines) > PATHS_SHOWN else []
    return "".join(f"\n  {line}" for line in lines[:PATHS_SHOWN] + more)


# --- The backup ------------------------------------------------------------
#
# A copy is called .<slug>.unfinished-<date and time> until it is complete and compared. Only
# the run that made one removes it. What a killed run left is never read and never removed.


def copy_path(names: Names, what: str, stamp: str) -> Path:
    return names.project.with_name(f".{names.project.name}.{what}-{stamp}")


def copies(names: Names, what: str, stamp: str = "*") -> list[str]:
    """The copies on disk, the newest last. `what` is "backup", "unfinished" or "*"."""
    return sorted(map(str, names.project.parent.glob(copy_path(names, what, stamp).name)))


def backups_note(names: Names) -> str:
    backups = copies(names, "backup")
    return f"\nBackups of the notes, the newest last: {', '.join(backups)}" if backups else ""


def differences(folder: Path, copy: Path) -> list[str]:
    """The paths that are not the same in both. Reads all content: size and time can lie."""
    ours, theirs = entries(folder), entries(copy)
    return [
        str(folder / path)
        for path in sorted(ours.keys() | theirs.keys())
        if ours.get(path) != theirs.get(path)
        or (ours[path][0] == stat.S_IFREG
            and not filecmp.cmp(folder / path, copy / path, shallow=False))
    ]


def make_backup(names: Names, folders: dict[str, Path]) -> str:
    """Copy the notes folders and compare the copy with them. If that fails, stop."""
    while copies(names, "*", stamp := time.strftime("%Y%m%d-%H%M%S")):
        time.sleep(0.1)  # an earlier run used this second
    backup, unfinished = (copy_path(names, what, stamp) for what in ("backup", "unfinished"))
    os.mkdir(unfinished, 0o700)
    try:
        for name, folder in folders.items():
            shutil.copytree(folder, unfinished / name, symlinks=True)
        differing = [path for name, folder in folders.items()
                     for path in differences(folder, unfinished / name)]
        if differing:
            raise OSError(f"the copy is not the same as the notes:{shown(differing)}")
        rename(unfinished, backup)
    except BaseException as error:
        with signals_held():
            shutil.rmtree(unfinished, ignore_errors=True)
        if not isinstance(error, OSError):
            raise
        why = str(error)
        if isinstance(error, shutil.Error):  # it holds a list of (source, target, reason)
            why = shown([f"{source}: {reason}" for source, _, reason in error.args[0]])
        die(f"the backup failed, so the move was not started: {why}{backups_note(names)}")
    return str(backup)


# --- The way back ----------------------------------------------------------


class CannotPutBack(Exception):
    """The older layout cannot be put back; the message says what is in the way."""


def rename(source: Path, target: Path) -> None:
    """os.rename silently replaces an empty folder, a link or a file; this never does."""
    if os.path.lexists(target):
        raise FileExistsError(errno.EEXIST, "already there", str(source), None, str(target))
    os.rename(source, target)


def way_back(names: Names) -> tuple[Path, Path]:
    """The repo that the notes go back to, and the folder they are in now. Raises
    CannotPutBack if something is in the way. Only looks."""
    stage = stage_of(names)
    if stage not in (Stage.HALFWAY, Stage.COMPLETE, Stage.FOLDER):
        raise CannotPutBack(
            f"cannot tell where an earlier run stopped: {names.project}, {names.new} and "
            f"{names.old} are not as any step of a move leaves them"
        )
    holder = names.new if stage is Stage.HALFWAY else names.project
    src = holder / PROJECT_SRC_LINK
    link = next((path for path in (names.project, names.old, src) if path.is_symlink()), None)
    if link is None:
        raise CannotPutBack(f"{holder} has no link {PROJECT_SRC_LINK} to a repo")
    repo = Path(os.path.realpath(link))
    if not repo.is_dir():
        raise CannotPutBack(f"{link} leads to {repo}, and there is no folder there")
    if src.is_symlink() and os.path.realpath(src) != str(repo):
        raise CannotPutBack(f"{link} and {src} lead to different places")
    ours = {*PROJECT_NOTES_DIRS, DS_STORE, *([PROJECT_SRC_LINK] if src.is_symlink() else [])}
    others = [str(holder / name) for name in sorted(os.listdir(holder)) if name not in ours]
    if others:
        raise CannotPutBack(f"these are not part of a move: {', '.join(others)}")
    twice = [
        f"{holder / name} and {repo / name}"
        for name in PROJECT_NOTES_DIRS
        if os.path.lexists(holder / name) and os.path.lexists(repo / name)
    ]
    if twice:
        raise CannotPutBack(f"both exist, and neither may replace the other: {'; '.join(twice)}")
    return repo, holder


def put_back(names: Names, link_text: str = "") -> None:
    """Put the older layout back, from any point a move can stop at. Looks at the disk only, so
    it can be stopped and called again. `link_text` is what the link projects/<slug> held. Only
    a move that fails in its last step needs it: the link can be gone by then."""
    if stage_of(names) is Stage.OLDER:
        return
    repo, holder = way_back(names)
    if holder == names.project:
        if not os.path.lexists(names.old):
            os.symlink(link_text, names.old)
        rename(names.project, names.new)
    if not os.path.lexists(names.project):
        rename(names.old, names.project)
    for name in PROJECT_NOTES_DIRS:
        if os.path.lexists(names.new / name):
            rename(names.new / name, repo / name)
    for name in (PROJECT_SRC_LINK, DS_STORE):
        if os.path.lexists(names.new / name):
            os.unlink(names.new / name)
    os.rmdir(names.new)


def die_stuck(names: Names, message: str) -> None:
    die(f"{message}\nNothing more was moved. {where_now(names)}{backups_note(names)}")


# --- The move --------------------------------------------------------------


@contextlib.contextmanager
def signals_held() -> Iterator[list[str]]:
    """Ctrl-C and the like wait until the step at work is done; the list gets their names. A
    signal that the caller ignores (nohup) stays ignored."""
    received: list[str] = []
    before = {
        number: signal.signal(number, lambda n, _: received.append(signal.Signals(n).name))
        for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
        if signal.getsignal(number) is not signal.SIG_IGN
    }
    try:
        yield received
    finally:
        for number, handler in before.items():
            signal.signal(number, handler)


def remove_old(names: Names) -> None:
    if not names.old.is_symlink():
        raise OSError(f"{names.old} is not a link")
    os.unlink(names.old)


def move(names: Names, repo: Path, folders: Collection[str]) -> None:
    """Carry out the move. If a step fails or a signal comes, put everything back and stop."""
    steps = [
        partial(os.mkdir, names.new),
        partial(os.symlink, str(repo), names.new / PROJECT_SRC_LINK),
        *(partial(rename, repo / name, names.new / name) for name in folders),
        partial(rename, names.project, names.old),
        partial(rename, names.new, names.project),
        partial(remove_old, names),
    ]
    link_text = os.readlink(names.project)
    with signals_held() as received:
        try:
            for step in steps:
                step()
                if received:
                    raise KeyboardInterrupt(received[0])
        except BaseException as error:
            failed = f"the move failed: {error}"
            if isinstance(error, KeyboardInterrupt):
                failed = f"the move was interrupted ({error or 'Ctrl-C'})"
            try:
                put_back(names, link_text)
            except BaseException as second:
                die_stuck(names, f"{failed}\nPutting everything back failed too: {second!s}")
            die(
                f"{failed}\nEverything was put back: the project is in the older layout, as before."
                f"{backups_note(names)}"
            )


def recover(names: Names, stage: Stage) -> None:
    """Deal with what a killed run left behind."""
    with signals_held() as received:
        try:
            if stage is Stage.COMPLETE:
                remove_old(names)
            else:
                put_back(names)
        except (OSError, CannotPutBack) as error:
            die_stuck(names, f"an earlier run was stopped, and this could not be mended: {error}")
    if received:
        raise KeyboardInterrupt


# --- Reasons not to start --------------------------------------------------
#
# Each check gives the reasons it finds. `folders` has the notes folders by name, with the
# place where each is now: after a stopped run some may not be in the repo.


def check_repo(names: Names, repo: Path, folders: dict[str, Path]) -> list[str]:
    # Sessions of the workspace itself keep their notes there. They would find them gone and
    # start new ones, so that one set of notes would be in two places.
    if repo.samefile(names.project.parent.parent):
        return [f"{repo} is the workspace itself: its notes are not the project's"]
    if has_claude_md(repo):
        return []
    return [
        f"{repo} has no CLAUDE.md, so the other tools could not tell afterwards whether "
        f"{PROJECT_SRC_LINK} leads to the project's repo\n"
        f"Run this first: /setup-workspace add-project {names.project.name}"
    ]


def check_sessions(names: Names, repo: Path, folders: dict[str, Path]) -> list[str]:
    active = folders.get("sessions", repo / "sessions") / "active"
    if not active.is_dir():
        return []
    return [
        f"a session on this project is open: {active / name}\n"
        f"Close it with /bye, or remove the marker if the session is long gone."
        for name in sorted(os.listdir(active))
        if name.endswith(".md")
    ]


def tracked_files(repo: Path) -> list[str]:
    """All files that git tracks in the whole repository, as paths seen from `repo`. Empty if
    the folder is in no git repository. Raises OSError if git cannot answer."""
    try:
        result = subprocess.run(
            ["git", "-C", str(repo), "ls-files", "-z", "--", ":/"],
            env=git_env(), capture_output=True, timeout=120,
        )
    except subprocess.SubprocessError as error:
        raise OSError(str(error)) from error
    if result.returncode == 0:
        return [os.fsdecode(path) for path in result.stdout.split(b"\0") if path]
    lines = os.fsdecode(result.stderr).strip().splitlines() or ["git failed"]
    message = next((line for line in lines if line.startswith("fatal: ")), lines[-1])
    # git says the same of a damaged .git, and passes it over: then it is no answer.
    dot_git = next((p / ".git" for p in (repo, *repo.parents) if os.path.lexists(p / ".git")), None)
    if "not a git repository (or any" in message and dot_git is None:
        return []
    raise OSError(message + (f" (found {dot_git})" if dot_git else ""))


def notes_part(path: str) -> str | None:
    """The part of a path from tracked_files() up to the name of a notes folder, if that name
    stands right below a folder as deep in the repository as the project's, else None."""
    parts = path.split("/")
    end = 2 * parts.count("..")  # as many names down again as `..` up
    if end < len(parts) and parts[end].casefold() in PROJECT_NOTES_DIRS:
        return "/".join(parts[: end + 1])
    return None


def check_git(names: Names, repo: Path, folders: dict[str, Path]) -> list[str]:
    # Git compares spellings, but one folder can have several: in another letter case or
    # Unicode form, in any part of its path. So git lists all it tracks, as in
    # `../App/artifacts/x.md`, and the disk says which of those folders are the project's.
    try:
        tracked = tracked_files(repo)
    except OSError as error:
        return [f"git cannot say whether it tracks files in the notes folders of {repo}: {error}"]
    counts = Counter(filter(None, map(notes_part, tracked)))
    for folder in list(counts):
        found, usual = repo / folder, repo / os.path.basename(folder).casefold()
        same = os.path.exists(found.parent) and found.parent.samefile(repo)
        # Where neither is on disk, the disk cannot tell, and the two count as one.
        same = same and kind(found) == kind(usual)
        if same and os.path.exists(found):
            same = found.samefile(usual)
        if not same or kind(found) == "file":  # a file is no notes folder either, and it stays
            del counts[folder]
    if not counts:
        return []
    listed = ", ".join(f"{folder} ({n} file{'s' * (n != 1)})" for folder, n in counts.items())
    # On macOS git changes what is typed to the composed form, and then misses any other.
    composed = all(unicodedata.is_normalized("NFC", folder) for folder in counts)
    git = "git" if composed else "git -c core.precomposeunicode=false"
    return [
        f"git tracks files in notes folders of {repo}: {listed}\n"
        f"Stop tracking them in the repo first, on a branch, and add an ignore rule for each "
        f"folder. The files stay on disk. Run this in {repo}:\n"
        f"  {git} rm -r --cached {shlex.join(counts)}\n"
        f"Then commit, stay on that branch, and run this command again. Until the notes have "
        f"moved, do not switch branches or pull there: git could then delete or overwrite them."
    ]


def leads_out(link: str, folder: str) -> bool:
    """Whether a relative link in `folder` leaves it on its way, so that it would break when the
    folder moves. Goes part by part, as `..` after a link is not the folder the link is in."""
    here, parts = os.path.dirname(link), [os.path.basename(link)]
    links_left = 40  # as many as a system follows; a loop is as broken after the move
    while parts and links_left:
        part = parts.pop(0)
        if part in ("", "."):
            continue
        if part == ".." and here == folder:
            return True
        path = os.path.dirname(here) if part == ".." else os.path.join(here, part)
        if not os.path.islink(path):
            here = path
            continue
        text = os.readlink(path)
        if os.path.isabs(text):
            return False  # an absolute path: see links_that_work
        parts = text.split("/") + parts
        links_left -= 1
    return False


def check_contents(names: Names, repo: Path, folders: dict[str, Path]) -> list[str]:
    reasons = []
    for folder in folders.values():
        if folder.is_symlink():
            reasons.append(f"{folder} is itself a link, to {link_target(folder)}")
            continue
        out, special = [], []
        for name, (kind_of_file, text) in sorted(entries(folder).items()):
            path = os.path.join(folder, name)
            if kind_of_file == stat.S_IFLNK and leads_out(path, str(folder)):
                out.append(f"{path} -> {text}")
            elif kind_of_file not in (stat.S_IFREG, stat.S_IFDIR, stat.S_IFLNK):
                special.append(path)
        if out:
            reasons.append(f"a relative link that leads out of {folder} would break:{shown(out)}")
        if special:
            reasons.append(
                f"a named pipe, socket or device cannot be copied for the backup; remove it or "
                f"move it away:{shown(special)}"
            )
    return reasons


def device(path: Path) -> int:
    return path.stat().st_dev


def check_disks(names: Names, repo: Path, folders: dict[str, Path]) -> list[str]:
    projects = names.project.parent
    return [
        f"{path} and {projects} are on different disks: the notes cannot be moved with a rename"
        for path in (repo, *(f for f in folders.values() if not f.is_symlink()))
        if device(path) != device(projects)
    ]


def check_other_projects(names: Names, repo: Path, folders: dict[str, Path]) -> list[str]:
    return [
        f"{other} leads to the same repo: its notes would disappear from there"
        for other in sorted(names.project.parent.iterdir())
        if other not in names and os.path.exists(other) and other.samefile(repo)
    ]


CHECKS = (check_repo, check_sessions, check_git, check_contents, check_disks, check_other_projects)


def reasons_to_stop(names: Names, repo: Path, folders: dict[str, Path]) -> list[str]:
    reasons = []
    for check in CHECKS:
        try:
            reasons += check(names, repo, folders)
        except OSError as error:
            reasons.append(f"a file or folder could not be read: {error}")
    return reasons


# --- The command -----------------------------------------------------------


def print_moves(
    names: Names, repo: Path, folders: Collection[str], moved: str, linked: str
) -> None:
    print(f"{moved} ({len(folders)}):")
    for name in folders:
        print(f"  {repo / name} -> {names.project / name}")
    print(f"{linked}:\n  {names.project / PROJECT_SRC_LINK} -> {repo}")


def links_that_work(names: Names, folders: dict[str, Path]) -> set[Path]:
    """The links in the notes and in projects/ that lead somewhere now, by their place after the
    move. Compared before and after it: which absolute links break is easier seen than foretold."""
    places = {path: path for path in names.project.parent.iterdir() if path not in names}
    for name, folder in folders.items():
        places |= {names.project / name / path: folder / path for path in entries(folder)}
    return {after for after, now in places.items() if now.is_symlink() and os.path.exists(now)}


def print_broken_links(broken: set[Path]) -> None:
    if broken:
        print("\nThese links worked before the move and no longer do. Correct them by hand:")
        for link in sorted(broken):
            print(f"  {link} -> {os.readlink(link)}")


def print_backup(names: Names, backup: str) -> None:
    if not backup:
        return
    print(
        f"\nBackup of the notes from before the move:\n  {backup}\n"
        f"It is as private as the notes. No command deletes it: do that yourself when you no "
        f"longer need it.\nTo compare it with the notes:\n"
        f"  {shlex.join(['diff', '-rq', backup, str(names.project)])}\n"
        f"Until the notes change, the only difference is the link {PROJECT_SRC_LINK}."
    )


def print_next_steps(names: Names, repo: Path) -> None:
    print(
        f"\nNext steps:\n"
        f"  - Start sessions with `mmn {names.project.name}`, or from the workspace "
        f"({names.project.parent.parent}).\n"
        f"  - If {repo / 'CLAUDE.md'} says that the notes are at the project root, correct "
        f"that line in the repo. They are now in {names.project}."
    )
    for unfinished in copies(names, "unfinished"):
        print(f"  - Delete {unfinished}. A stopped run left it, and it is no backup.")


def stop_if_not_a_link(names: Names) -> None:
    """For a project that is a real folder or a file: ends the run, whatever it is."""
    done = f"{names.project} is already in the new layout. There is nothing to do."
    try:
        moved = code_root(names.project) != names.project
    except RepoMissingError as error:
        moved = (names.project / PROJECT_SRC_LINK).is_symlink()
        done += f"\nBut {error}\n{error.advice()}"
    if not moved:
        die(f"{names.project} is not a link to a repo, so there is nothing to move out of a repo")
    print(done)
    sys.exit(0)


def migrate(names: Names, *, dry_run: bool) -> None:
    stage = stage_of(names)
    if stage is Stage.ABSENT:
        die(f"{names.project} is not there")
    if stage is Stage.FOLDER:
        stop_if_not_a_link(names)

    if stage is Stage.COMPLETE:
        repo = Path(os.path.realpath(names.old))
        if dry_run:
            print(
                f"An earlier run had moved everything. A real run would only finish the "
                f"clean-up: remove the link {names.old}"
            )
            return
        recover(names, stage)
        print("An earlier run had moved everything. The clean-up is now finished.")
        print_backup(names, next(reversed(copies(names, "backup")), ""))
        print_next_steps(names, repo)
        return

    if stage is Stage.OLDER:
        try:
            code_root(names.project)
        except RepoMissingError as error:
            die_repo_missing(error)
        repo = holder = Path(os.path.realpath(names.project))
        if not repo.is_dir():
            die(f"{names.project} leads to {repo}, which is not a folder")
    else:
        try:
            repo, holder = way_back(names)
        except (OSError, CannotPutBack) as error:
            die_stuck(names, str(error))
        if dry_run:
            print("An earlier run was stopped halfway. A real run would first put everything back:")
            for name, path in notes_in(holder).items():
                print(f"  {path} -> {repo / name}")
            print("Then it would start again.\n")
        else:
            recover(names, stage)
            print("An earlier run was stopped halfway. Everything was put back; starting again.\n")

    folders = notes_in(repo, holder)
    reasons = reasons_to_stop(names, repo, folders)
    if reasons:
        listed = "\n".join("- " + reason.replace("\n", "\n  ") for reason in reasons)
        count = f"{len(reasons)} reason{'s' * (len(reasons) != 1)}"
        die(f"the move was not started, for {count}:\n{listed}")

    if dry_run:
        print("=== DRY RUN: nothing is written ===")
        print(
            "Close all other sessions on this project first. A session that is open without a "
            "marker cannot be detected.\n"
        )
        if folders:
            place = copy_path(names, "backup", "<date and time>")
            print(f"Would first copy the notes to a backup, and compare it:\n  {place}")
        print_moves(names, repo, folders, "Would move", "Would link")
        print("\nRe-run without --dry-run to apply.")
        return
    backup = make_backup(names, folders) if folders else ""
    # The copy can take long enough for a session to start meanwhile, or to make a folder.
    meanwhile = check_sessions(names, repo, folders)
    if notes_in(repo, holder) != folders:
        meanwhile.append(f"the notes folders in {repo} changed during the backup; run this again")
    if meanwhile:
        die("\n".join(["nothing was moved:", *meanwhile]) + backups_note(names))
    working = links_that_work(names, folders)
    move(names, repo, folders)
    print_moves(names, repo, folders, "Moved", "Linked")
    moved = {name: names.project / name for name in folders}
    print_broken_links(working - links_that_work(names, moved))
    print_backup(names, backup)
    print_next_steps(names, repo)


def lock(projects: Path) -> None:
    """Keep a second run out: it would take the first one for a killed run. Writes nothing,
    and the system lets go when this process ends."""
    if not projects.is_dir():
        return
    try:
        fcntl.flock(os.open(projects, os.O_RDONLY), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        die(f"another migrate-project is running in {projects}; wait until it is done")


def main() -> None:
    parser = argparse.ArgumentParser(description="Move one project to the new layout.")
    parser.add_argument("slug", help="The project: projects/<slug> is a link to its repo.")
    parser.add_argument("--dry-run", action="store_true", help="Check and list, write nothing.")
    args = parser.parse_args()
    sys.stdout.reconfigure(errors="backslashreplace")  # a path must not end a run halfway
    projects = find_workspace() / "projects"
    validate_slug(args.slug)
    names = Names(*(projects / name for name in (args.slug, f".{args.slug}.new", f".{args.slug}.old")))
    try:
        lock(projects)
        migrate(names, dry_run=args.dry_run)
    except KeyboardInterrupt:
        die(
            f"interrupted while no folder was being moved. To see where it stands, use --dry-run."
            f"{backups_note(names)}"
        )
    except OSError as error:
        die(f"stopped while no folder was being moved: {error}{backups_note(names)}")


if __name__ == "__main__":
    main()
