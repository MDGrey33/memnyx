"""Bring a workspace's permission allow list up to date with the one Memnyx ships.

Shared by init.py and sync.py. Skills come to depend on new allow entries (a
sub-agent cannot answer a permission prompt, so a missing entry means a refused
call), but settings.json is user-owned and sync never copies over it. This
module makes three narrow moves, and no others:

1. It adds an entry only when it is new in this release: in the source's
   `.claude/settings.json` but not in the record of every entry offered at an
   earlier init or sync (`.claude/.memnyx-allow-shipped.json`, which only grows,
   so a sync from an older source clone forgets nothing). An entry Memnyx
   offered before and the user has since removed stays removed. A record that
   exists but cannot be read stops the step; it is never taken for "no record".
2. Every entry it adds is printed, in the plan as well as on apply: an allow
   entry lets something run without asking, so none is added unseen.
3. It never removes anything. Entries Memnyx has retired are listed in the
   source's `.claude/settings.retired.json`, each with the reason; when one is
   found in the workspace, it is reported with that reason and the user decides.

A workspace with no record yet (set up before this module) has nothing to
compare against, so its first run treats every shipped entry it lacks as new,
and says so. From then on the record holds what was offered.
"""

from __future__ import annotations

import json
from pathlib import Path

from _hooks import LOCAL_SETTINGS_REL, SETTINGS_REL, _write_atomic, read_settings

RECORD_REL = ".claude/.memnyx-allow-shipped.json"
SOURCE_SETTINGS_REL = ".claude/settings.json"
RETIRED_REL = ".claude/settings.retired.json"


def _allow_of(data: object) -> list | None:
    """The permissions.allow list of a settings object; [] when absent, None when malformed."""
    if not isinstance(data, dict):
        return None
    perms = data.get("permissions", {})
    if not isinstance(perms, dict):
        return None
    allow = perms.get("allow", [])
    if not isinstance(allow, list):
        return None
    return allow


def _read_json(path: Path) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def shipped_allow(source: Path) -> list[str] | None:
    allow = _allow_of(_read_json(source / SOURCE_SETTINGS_REL))
    if allow is None:
        return None
    return [e for e in allow if isinstance(e, str)]


def retired_entries(source: Path) -> list[tuple[str, str]]:
    """(entry, reason) pairs from the source's retired list; [] when it is missing or malformed."""
    data = _read_json(source / RETIRED_REL)
    groups = data.get("allow") if isinstance(data, dict) else None
    out: list[tuple[str, str]] = []
    for group in groups if isinstance(groups, list) else []:
        if not isinstance(group, dict):
            continue
        reason = group.get("reason")
        entries = group.get("entries")
        if not isinstance(reason, str) or not isinstance(entries, list):
            continue
        out.extend((e, reason) for e in entries if isinstance(e, str))
    return out


def _read_record(workspace: Path) -> tuple[list[str] | None, bool]:
    """(entries, readable). A missing record is (None, True); one that exists but
    cannot be read is (None, False), and the caller then touches nothing."""
    path = workspace / RECORD_REL
    if not path.exists():
        return None, True
    data = _read_json(path)
    allow = data.get("allow") if isinstance(data, dict) else None
    if not isinstance(allow, list) or not all(isinstance(e, str) for e in allow):
        return None, False
    return allow, True


def _retired_found(workspace: Path, source: Path, shipped: list[str]) -> list[str]:
    """One notice per (file, reason) for retired entries still present. Never edits."""
    retired = [(e, r) for e, r in retired_entries(source) if e not in shipped]
    notices = []
    for rel in (SETTINGS_REL, LOCAL_SETTINGS_REL):
        if (workspace / rel).is_symlink():
            continue  # not this workspace's file to report on
        allow = _allow_of(_read_json(workspace / rel)) or []
        by_reason: dict[str, list[str]] = {}
        for entry, reason in retired:
            if entry in allow:
                by_reason.setdefault(reason, []).append(entry)
        for reason, entries in by_reason.items():
            listed = "\n".join(f"      {e}" for e in entries)
            notices.append(
                f"you may want to remove from {rel}:\n{listed}\n"
                f"    Why: {reason}\n"
                "    Check that nothing of your own still relies on these first; "
                "sync never removes permissions."
            )
    return notices


def sync_allow(workspace: Path, source: Path, apply: bool) -> list[str]:
    """Plan (apply=False) or make (apply=True) the allow-list changes.

    Returns one human-readable line per action or notice. settings.json is
    written only when an entry is added; the record whenever it gains an entry.
    Never raises on a malformed file.
    """
    shipped = shipped_allow(source)
    if shipped is None:
        return [f"skipped permissions: the source has no readable {SOURCE_SETTINGS_REL} allow list"]
    # Reported whatever happens below: it only reads, and settings.local.json can
    # hold a retired entry even when settings.json cannot be edited.
    retired_notices = _retired_found(workspace, source, shipped)

    path = workspace / SETTINGS_REL
    data, problem = read_settings(path, "add the permissions by hand")
    if problem:
        return [problem] + retired_notices
    allow = _allow_of(data)
    if allow is None:
        return [f"skipped {SETTINGS_REL}: `permissions.allow` is not a list; nothing changed"] + retired_notices

    record, readable = _read_record(workspace)
    if not readable:
        return [f"skipped permissions: {RECORD_REL} is not readable; nothing changed. "
                "Fix or delete it (deleting it means every shipped permission you lack "
                "counts as new on the next run)"] + retired_notices
    new = [e for e in dict.fromkeys(shipped) if record is None or e not in record]
    to_add = [e for e in new if e not in allow]

    actions = [f"added permission: {e}" for e in to_add]
    if record is None and to_add:
        actions.append(
            f"note: no {RECORD_REL} yet, so every shipped permission missing from "
            f"{SETTINGS_REL} counts as new this once. If you removed one of them on "
            "purpose, remove it again after applying; later syncs will not add it back."
        )

    if apply:
        if to_add:
            perms = data.setdefault("permissions", {})
            perms["allow"] = allow + to_add
            _write_atomic(path, data)
        # The record only grows: a sync from an older source must not forget an
        # entry a newer one offered, or the next sync would add a removed entry back.
        # A retired entry leaves the record, so a release that ships it again offers it again.
        retired = {e for e, _ in retired_entries(source)} - set(shipped)
        offered = [e for e in dict.fromkeys((record or []) + shipped) if e not in retired]
        if offered != record:
            _write_atomic(workspace / RECORD_REL, {
                "_comment": "Written by /setup-workspace: every allow entry Memnyx has "
                            "offered this workspace. Sync adds only entries not in this list.",
                "allow": offered,
            })

    actions.extend(retired_notices)
    return actions
