"""The fixer's gates: what it may touch, the off switch, and output without ids. No Notion call is made here."""

import json
from datetime import datetime, timezone

from lifeos.platform.notion import notion_fixer as F

NOW = datetime(2026, 12, 26, tzinfo=timezone.utc)
ROOT, HELD, ART = "a" * 32, "b" * 32, "c" * 32


def page(parent=ROOT, kind="page_id", **more):
    return {"parent": [kind, parent], "edited": "2026-12-01T00:00:00.000Z", "chars": 100, "chars_v": 2, **more}


def manifest():
    return {
        "pages": {
            ROOT: page("", "workspace", title_key="r"),
            "1" * 32: page(title_key=""),  # untitled: a candidate
            "2" * 32: page(title_key="same"),  # a pair of same titles under one parent: a candidate
            "3" * 32: page(title_key="same"),
            "4" * 32: page(HELD, title_key=""),  # under a protected page: never touched
            "5" * 32: page(ART, title_key=""),  # under a creative page: never touched
            "6" * 32: page(title_key="", findings=[["x", "api_key"]]),  # a credential: listed only
            "7" * 32: page("d" * 32, "data_source_id", chars=40_000),  # a database row: never touched
            "8" * 32: page(links=["9" * 32], title_key="l"),  # links to a trashed page: a candidate
            "9" * 32: page(trashed=True),
            HELD: page(title_key="h"),
            ART: page(title_key="a"),
        }
    }


POLICY = {"protected": {HELD: "original"}, "creative": {ART: "chapters"}}


def test_candidates_leave_held_rows_and_credentials_alone():
    found, listed, skipped = F.candidates(manifest(), POLICY, NOW)
    touched = {pid for _, ids in found for pid in ids}
    assert touched == {"1" * 32, "2" * 32, "3" * 32, "8" * 32}
    assert ("duplicate_title", ["2" * 32, "3" * 32]) in found
    assert listed == {"credential": 1}
    assert skipped == {"protected_or_creative": 1, "credential_or_unread": 1, "database_row": 1}


def test_apply_is_refused_while_the_switch_is_off(tmp_path):
    out = F.run(manifest(), POLICY, None, apply=True, environ={"NOTION_FIXER_BACKUP_DIR": str(tmp_path)})
    assert out == {"mode": "refused", "reason": "switch_off"}


def test_apply_needs_a_backup_folder_outside_the_repository():
    for folder in ("", str(F.REPO), str(F.REPO / "lifeos")):
        out = F.run(manifest(), POLICY, None, apply=True, environ={F.SWITCH: "on", "NOTION_FIXER_BACKUP_DIR": folder})
        assert out["reason"] == "backup_dir_missing_or_in_repo"


def test_output_holds_counts_and_no_page_ids():
    only_listed = {"pages": {ROOT: page("", "workspace", title_key="r", findings=[["x", "api_key"]])}}
    out = F.run(only_listed, {}, None, environ={})
    assert out["mode"] == "preview" and out["listed_only"] == {"credential": 1} and out["changed"] == {}
    assert ROOT not in json.dumps(out)
