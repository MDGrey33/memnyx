"""Tests for bringing the workspace allow list up to date (_allow.py).

Run with:
    uv run --with pytest pytest scripts/test_allow.py -v

Unit tests drive `_allow.sync_allow` against a tmp source and a tmp workspace,
each holding only the settings the test writes. The integration tests run the
real init.py and sync.py as subprocesses on a copy of this repo's `.claude/`,
with HOME pointed at tmp. No test reads or writes the developer's real files.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS_DIR))
import _allow  # noqa: E402
from test_hooks import INIT_REL, SYNC_REL, build_source, run  # noqa: E402

A, B, C = "Bash(tool-a:*)", "Bash(tool-b:*)", "Bash(tool-c:*)"
OLD = "Bash(old-tool:*)"
WHY = "Nothing calls old-tool any more."


def make_source(tmp_path: Path, allow: list[str], retired: list[dict] | None = None) -> Path:
    src = tmp_path / "src"
    (src / ".claude").mkdir(parents=True, exist_ok=True)
    (src / ".claude/settings.json").write_text(json.dumps({"permissions": {"allow": allow}}))
    if retired is not None:
        (src / ".claude/settings.retired.json").write_text(json.dumps({"allow": retired}))
    return src


def make_ws(tmp_path: Path, settings: dict | str | None, record: list[str] | None = None,
            local: dict | None = None) -> Path:
    ws = tmp_path / "ws"
    (ws / ".claude").mkdir(parents=True, exist_ok=True)
    if settings is not None:
        text = settings if isinstance(settings, str) else json.dumps(settings)
        (ws / ".claude/settings.json").write_text(text, encoding="utf-8")
    if record is not None:
        (ws / _allow.RECORD_REL).write_text(json.dumps({"allow": record}))
    if local is not None:
        (ws / ".claude/settings.local.json").write_text(json.dumps(local))
    return ws


def allow_of(ws: Path) -> list[str]:
    return json.loads((ws / ".claude/settings.json").read_text())["permissions"]["allow"]


def record_of(ws: Path) -> list[str]:
    return json.loads((ws / _allow.RECORD_REL).read_text())["allow"]


# --- unit ----------------------------------------------------------------------

def test_plan_lists_each_entry_and_writes_nothing(tmp_path):
    src = make_source(tmp_path, [A, B])
    ws = make_ws(tmp_path, {"permissions": {"allow": [A]}})
    before = (ws / ".claude/settings.json").read_bytes()
    actions = _allow.sync_allow(ws, src, apply=False)
    assert f"added permission: {B}" in actions
    assert f"added permission: {A}" not in actions
    assert (ws / ".claude/settings.json").read_bytes() == before
    assert not (ws / _allow.RECORD_REL).exists()


def test_first_run_without_a_record_says_so(tmp_path):
    src = make_source(tmp_path, [A, B])
    ws = make_ws(tmp_path, {"permissions": {"allow": [A]}})
    actions = _allow.sync_allow(ws, src, apply=False)
    assert any(a.startswith("note: no ") for a in actions)


def test_apply_appends_after_the_users_entries_and_records(tmp_path):
    src = make_source(tmp_path, [A, B])
    ws = make_ws(tmp_path, {"permissions": {"allow": ["Bash(mine:*)", A]}, "model": "x"})
    _allow.sync_allow(ws, src, apply=True)
    assert allow_of(ws) == ["Bash(mine:*)", A, B]
    assert json.loads((ws / ".claude/settings.json").read_text())["model"] == "x"
    assert record_of(ws) == [A, B]


def test_an_entry_the_user_removed_is_not_added_back(tmp_path):
    src = make_source(tmp_path, [A, B])
    ws = make_ws(tmp_path, {"permissions": {"allow": [A]}}, record=[A, B])
    before = (ws / ".claude/settings.json").read_bytes()
    assert _allow.sync_allow(ws, src, apply=True) == []
    assert (ws / ".claude/settings.json").read_bytes() == before


def test_removal_after_apply_sticks_on_the_next_run(tmp_path):
    src = make_source(tmp_path, [A, B])
    ws = make_ws(tmp_path, {"permissions": {"allow": [A]}})
    _allow.sync_allow(ws, src, apply=True)
    (ws / ".claude/settings.json").write_text(json.dumps({"permissions": {"allow": [A]}}))
    assert _allow.sync_allow(ws, src, apply=True) == []
    assert allow_of(ws) == [A]


def test_only_entries_new_in_this_release_are_added(tmp_path):
    src = make_source(tmp_path, [A, B, C])
    ws = make_ws(tmp_path, {"permissions": {"allow": [A]}}, record=[A, B])
    actions = _allow.sync_allow(ws, src, apply=True)
    assert actions == [f"added permission: {C}"]
    assert allow_of(ws) == [A, C]
    assert record_of(ws) == [A, B, C]


def test_missing_settings_file_is_created_with_the_entries(tmp_path):
    src = make_source(tmp_path, [A])
    ws = make_ws(tmp_path, None)
    _allow.sync_allow(ws, src, apply=True)
    assert allow_of(ws) == [A]


def test_retired_entry_is_reported_with_its_reason_and_kept(tmp_path):
    src = make_source(tmp_path, [A], retired=[{"entries": [OLD], "reason": WHY}])
    ws = make_ws(tmp_path, {"permissions": {"allow": [A, OLD]}}, record=[A])
    actions = _allow.sync_allow(ws, src, apply=True)
    notice = next(a for a in actions if a.startswith("you may want to remove from .claude/settings.json"))
    assert OLD in notice and WHY in notice and "relies on" in notice
    assert allow_of(ws) == [A, OLD]


def test_retired_entry_still_shipped_is_not_reported(tmp_path):
    src = make_source(tmp_path, [A, OLD], retired=[{"entries": [OLD], "reason": WHY}])
    ws = make_ws(tmp_path, {"permissions": {"allow": [A, OLD]}}, record=[A, OLD])
    assert _allow.sync_allow(ws, src, apply=False) == []


def test_retired_entry_in_local_settings_is_reported_not_edited(tmp_path):
    src = make_source(tmp_path, [A], retired=[{"entries": [OLD], "reason": WHY}])
    local = {"permissions": {"allow": [OLD]}}
    ws = make_ws(tmp_path, {"permissions": {"allow": [A]}}, record=[A], local=local)
    actions = _allow.sync_allow(ws, src, apply=True)
    assert any(a.startswith("you may want to remove from .claude/settings.local.json") for a in actions)
    assert json.loads((ws / ".claude/settings.local.json").read_text()) == local


@pytest.mark.parametrize("content", ['{"permissions": {"allow": "x"}}', '{"permissions": []}', "[1]", "{oops"])
def test_malformed_settings_are_left_alone(tmp_path, content):
    src = make_source(tmp_path, [A])
    ws = make_ws(tmp_path, content)
    actions = _allow.sync_allow(ws, src, apply=True)
    assert len(actions) == 1 and actions[0].startswith("skipped ")
    assert (ws / ".claude/settings.json").read_text() == content
    assert not (ws / _allow.RECORD_REL).exists()


def test_symlinked_settings_are_refused(tmp_path):
    src = make_source(tmp_path, [A])
    ws = make_ws(tmp_path, None)
    target = tmp_path / "elsewhere.json"
    target.write_text("{}")
    os.symlink(target, ws / ".claude/settings.json")
    actions = _allow.sync_allow(ws, src, apply=True)
    assert actions[0].startswith("skipped .claude/settings.json: it is a symlink")
    assert target.read_text() == "{}"


def test_source_without_settings_changes_nothing(tmp_path):
    src = tmp_path / "src"
    (src / ".claude").mkdir(parents=True)
    ws = make_ws(tmp_path, {"permissions": {"allow": [A]}})
    actions = _allow.sync_allow(ws, src, apply=True)
    assert actions[0].startswith("skipped permissions")
    assert not (ws / _allow.RECORD_REL).exists()


def test_the_shipped_retired_list_is_well_formed():
    """Every group in this repo's retired list has entries and a reason, so none is
    silently dropped by the reader."""
    path = SCRIPTS_DIR.parents[2] / "settings.retired.json"
    if not path.is_file():
        pytest.skip("not a Memnyx source checkout (the retired list is not deployed)")
    raw = json.loads(path.read_text())
    assert raw["allow"], "empty retired list"
    for group in raw["allow"]:
        assert group["entries"] and all(isinstance(e, str) for e in group["entries"])
        assert isinstance(group["reason"], str) and group["reason"].strip()


# --- integration: init and sync ------------------------------------------------

def test_init_records_what_it_offered(tmp_path):
    src = build_source(tmp_path)
    ws = tmp_path / "ws"
    run(tmp_path, src, INIT_REL, "--workspace", str(ws), "--source", str(src))
    assert record_of(ws) == _allow.shipped_allow(src)
    assert allow_of(ws) == _allow.shipped_allow(src)


def test_sync_adds_a_new_entry_once_and_respects_its_removal(tmp_path):
    src = build_source(tmp_path)
    ws = tmp_path / "ws"
    run(tmp_path, src, INIT_REL, "--workspace", str(ws), "--source", str(src))
    # A release ships one entry this workspace has not been offered.
    data = json.loads((src / ".claude/settings.json").read_text())
    data["permissions"]["allow"].append(C)
    (src / ".claude/settings.json").write_text(json.dumps(data))

    report = run(tmp_path, src, SYNC_REL, "--workspace", str(ws), "--source", str(src))
    assert f"added permission: {C}" in report.stdout
    assert C not in allow_of(ws)  # report mode wrote nothing

    run(tmp_path, src, SYNC_REL, "--workspace", str(ws), "--source", str(src), "--apply-all")
    assert allow_of(ws)[-1] == C

    # The user removes it; the next sync leaves it removed.
    settings = json.loads((ws / ".claude/settings.json").read_text())
    settings["permissions"]["allow"].remove(C)
    (ws / ".claude/settings.json").write_text(json.dumps(settings))
    report = run(tmp_path, src, SYNC_REL, "--workspace", str(ws), "--source", str(src))
    assert f"added permission: {C}" not in report.stdout
    run(tmp_path, src, SYNC_REL, "--workspace", str(ws), "--source", str(src), "--apply-all")
    assert C not in allow_of(ws)


# --- review follow-ups -----------------------------------------------------------

def test_a_sync_from_an_older_source_does_not_forget_what_was_offered(tmp_path):
    ws = make_ws(tmp_path, {"permissions": {"allow": [A]}}, record=[A, B])
    older = make_source(tmp_path / "old", [A])
    _allow.sync_allow(ws, older, apply=True)
    assert record_of(ws) == [A, B]
    newer = make_source(tmp_path / "new", [A, B])
    assert _allow.sync_allow(ws, newer, apply=True) == []
    assert allow_of(ws) == [A]


@pytest.mark.parametrize("record_text", ["<<<<<<< HEAD\n", '{"allow": "x"}', "[]", '{"allow": [null]}'])
def test_an_unreadable_record_stops_the_step(tmp_path, record_text):
    src = make_source(tmp_path, [A, B])
    ws = make_ws(tmp_path, {"permissions": {"allow": [A]}})
    (ws / _allow.RECORD_REL).write_text(record_text)
    before = (ws / ".claude/settings.json").read_bytes()
    actions = _allow.sync_allow(ws, src, apply=True)
    assert actions[0].startswith("skipped permissions:") and "not readable" in actions[0]
    assert (ws / ".claude/settings.json").read_bytes() == before
    assert (ws / _allow.RECORD_REL).read_text() == record_text


def test_retired_entry_in_local_settings_is_reported_when_settings_json_is_skipped(tmp_path):
    src = make_source(tmp_path, [A], retired=[{"entries": [OLD], "reason": WHY}])
    ws = make_ws(tmp_path, "{oops", local={"permissions": {"allow": [OLD]}})
    actions = _allow.sync_allow(ws, src, apply=True)
    assert actions[0].startswith("skipped ")
    assert any(a.startswith("you may want to remove from .claude/settings.local.json") for a in actions)


def test_a_repeated_shipped_entry_is_added_once(tmp_path):
    src = make_source(tmp_path, [A, B, B])
    ws = make_ws(tmp_path, {"permissions": {"allow": [A]}})
    assert _allow.sync_allow(ws, src, apply=True)[:1] == [f"added permission: {B}"]
    assert allow_of(ws) == [A, B]


def test_no_retired_entry_is_still_shipped():
    """The repo's own lists agree: an entry is retired only once settings.json drops it."""
    repo = SCRIPTS_DIR.parents[3]
    if not (repo / _allow.RETIRED_REL).is_file():
        pytest.skip("not a Memnyx source checkout (the retired list is not deployed)")
    shipped = _allow.shipped_allow(repo)
    still = [e for e, _ in _allow.retired_entries(repo) if e in shipped]
    assert shipped and not still, still


def test_init_dry_run_on_a_new_workspace_adds_nothing(tmp_path):
    src = build_source(tmp_path)
    ws = tmp_path / "ws"
    out = run(tmp_path, src, INIT_REL, "--workspace", str(ws), "--source", str(src), "--dry-run")
    assert "added permission" not in out.stdout
    assert "note: no " not in out.stdout


def test_a_retired_entry_shipped_again_is_offered_again(tmp_path):
    ws = make_ws(tmp_path, {"permissions": {"allow": [A]}}, record=[A, OLD])
    retiring = make_source(tmp_path / "r1", [A], retired=[{"entries": [OLD], "reason": WHY}])
    _allow.sync_allow(ws, retiring, apply=True)
    assert OLD not in record_of(ws)
    reshipping = make_source(tmp_path / "r2", [A, OLD], retired=[{"entries": [OLD], "reason": WHY}])
    assert _allow.sync_allow(ws, reshipping, apply=True) == [f"added permission: {OLD}"]


def test_a_symlinked_settings_json_is_not_reported_on(tmp_path):
    src = make_source(tmp_path, [A], retired=[{"entries": [OLD], "reason": WHY}])
    ws = make_ws(tmp_path, None)
    target = tmp_path / "shared.json"
    target.write_text(json.dumps({"permissions": {"allow": [OLD]}}))
    os.symlink(target, ws / ".claude/settings.json")
    actions = _allow.sync_allow(ws, src, apply=True)
    assert not any(a.startswith("you may want to remove") for a in actions)


def test_init_dry_run_still_reports_retired_local_entries(tmp_path):
    if not (SCRIPTS_DIR.parents[3] / _allow.RETIRED_REL).is_file():
        pytest.skip("not a Memnyx source checkout (the retired list is not deployed)")
    src = build_source(tmp_path)
    ws = tmp_path / "ws"
    (ws / ".claude").mkdir(parents=True)
    retired = _allow.retired_entries(src)[0][0]
    (ws / ".claude/settings.local.json").write_text(json.dumps({"permissions": {"allow": [retired]}}))
    out = run(tmp_path, src, INIT_REL, "--workspace", str(ws), "--source", str(src), "--dry-run")
    assert "added permission" not in out.stdout
    assert "you may want to remove from .claude/settings.local.json" in out.stdout
