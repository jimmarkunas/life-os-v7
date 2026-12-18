"""The canon rule-copy drift check, run inside the Buzz gateway (S-06).

It reads the canon page and the checked-in rule copies through `source_read` (the gateway's own readers, so no token
leaves the gateway), compares them with `rule_materializer.inspect`, and keeps one flag. The flag carries the canon
source and its revision and the repository commit it read; it clears on the first check that finds the copies match
again. A copy is stale only when its rule text differs from canon (`rule_materializer.inspect`), so an edit elsewhere
on the page flags nothing. The gateway writes nowhere else. After each V7 tick, `--rows` writes drift rows to the
Drift Check tab. When S-09 is enabled, duplicate-rule findings go to System Plan (E2E) through the same writer.
CANON_DRIFT_DESTINATION=system-plan-sheet enables the row destination.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time

from lifeos.platform import rule_groom, rule_materializer as rules, switches
from lifeos.platform.source_lookup import LookupError_, read_source

INTERVAL = 3600  # one check an hour, the first one at gateway start
FIRST_DELAY = 30  # let the gateway finish starting before the first read
READ_WINDOW_SECONDS = 31_536_000  # source_read's largest freshness window: an old unchanged file is not a failure here
PAGE = 40_000
SATURN = "docs/platform/saturn-foundation.json"
STATE_FILE = "canon-drift.json"
GROOM_SWITCH = "AGENT_RULES_GROOM"
_PAGE_ID = {}


def _whole(fetchers, now, args):
    """-> (revision, text): one source read whole through source_read, page by page, pinned to one content digest."""
    base = {**args, "max_age_seconds": READ_WINDOW_SECONDS, "max_chars": PAGE}
    got = read_source(base, fetchers, now)
    parts = [got["content"]]
    while got["truncated"]:
        got = read_source({**base, "offset": got["next_offset"], "expect_sha256": got["content_sha256"]}, fetchers, now)
        parts.append(got["content"])
    return got["revision"], "".join(parts)


def check(fetchers, page_id, ref="main", now=None):
    """-> {"drift", "canon_revision", "commit"}; raises LookupError_ or RuleMaterializationError on a failed read."""
    now = now or datetime.now(timezone.utc)
    page, text = _whole(fetchers, now, {"source": "notion", "page_id": page_id})
    revision = rules.canon_revision(datetime.fromisoformat(page["last_edited_time"]))
    head, manifest = _whole(fetchers, now, {"source": "github", "path": rules.MANIFEST.as_posix(), "ref": ref})
    commit = head["commit_sha"]  # every copy is read at the commit the manifest came from
    try:
        names = sorted(json.loads(manifest).get("copies") or {})
    except (ValueError, AttributeError):
        names = []
    names = sorted({*names, *(p.as_posix() for p in rules.TEXT_TARGETS), SATURN})
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / rules.MANIFEST).parent.mkdir(parents=True, exist_ok=True)
        (root / rules.MANIFEST).write_text(manifest, encoding="utf-8")
        for name in names:
            _, body = _whole(fetchers, now, {"source": "github", "path": name, "ref": commit})
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_text(body, encoding="utf-8")
        try:
            drift = rules.inspect(root, revision, text)
        except (
            rules.RuleMaterializationError
        ) as error:  # the page was read but does not parse: the flag keeps its revision
            return {"error": str(error), "canon_revision": revision, "commit": commit}
    return {"drift": drift, "canon_revision": revision, "commit": commit}


def _source(revision=None):
    return {"canon": "REQ-83", "title": rules.CANON_TITLE, "revision": revision}


def record(path, result, now, ref="main"):
    """Turn one check into the flag's next state, keep it at `path`, and -> (state, changed)."""
    try:
        prior = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        prior = {}
    stamp = now.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    copies = {"repo": "jimmarkunas/life-os-v7", "ref": ref, "commit_sha": result.get("commit")}
    if result.get("error"):
        state = {
            "flag": rules.DRIFT_KEY,
            "status": "unreadable",
            "reason": result["error"],
            "source": _source(result.get("canon_revision") or (prior.get("source") or {}).get("revision")),
            "copies": copies,
            "since": prior.get("since") if prior.get("status") == "unreadable" else stamp,
        }
    elif result["drift"]:
        same = prior.get("status") == "raised"
        state = {
            "flag": rules.DRIFT_KEY,
            "status": "raised",
            "source": _source(result["canon_revision"]),
            "copies": copies,
            "drift": result["drift"][:12],
            "since": prior.get("since") if same else stamp,
        }
    elif prior.get("status") in ("raised", "unreadable"):
        state = {
            "flag": rules.DRIFT_KEY,
            "status": "cleared",
            "source": _source(result["canon_revision"]),
            "copies": copies,
            "since": stamp,
            "cleared": {k: prior.get(k) for k in ("status", "source", "copies", "drift", "reason", "since")},
        }
    else:
        state = {
            "flag": rules.DRIFT_KEY,
            "status": "clear",
            "source": _source(result["canon_revision"]),
            "copies": copies,
            "since": prior.get("since") if prior.get("status") in ("clear", "cleared") else stamp,
        }
    key = ("status", "reason", "drift")
    changed = {k: state.get(k) for k in key} != {k: prior.get(k) for k in key} or (state.get("source") or {}).get(
        "revision"
    ) != (prior.get("source") or {}).get("revision")
    state["checked_at"] = stamp
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(state, handle, indent=2, sort_keys=True)
    os.replace(tmp, path)
    return state, changed


def run_once(environ, fetchers, audit, now=None, ref=None):
    """One check end to end -> the flag's state. Every outcome leaves one audit line with the source and revision."""
    now = now or datetime.now(timezone.utc)
    ref = ref or "main"
    try:
        if "id" not in _PAGE_ID:
            _PAGE_ID["id"] = rules.canon_page_id(rules.canon_client(environ))
        result = check(fetchers, _PAGE_ID["id"], ref=ref, now=now)
    except (LookupError_, rules.RuleMaterializationError) as error:
        result = {"error": getattr(error, "reason", None) or str(error)}
    except Exception as error:  # noqa: BLE001 - a live-source failure is reported by class only, never its text
        result = {"error": f"check_failed:{type(error).__name__}"}
    folder = (environ.get("STATE_DIRECTORY") or "").split(":")[0] or tempfile.gettempdir()
    state, changed = record(os.path.join(folder, STATE_FILE), result, now, ref=ref)
    audit(
        {
            "event": "canon_drift",
            "status": state["status"],
            "changed": changed,
            "source": state["source"],
            "copies": state["copies"],
            "drift": state.get("drift"),
            "reason": state.get("reason"),
            "rows": "Drift Check tab of the System Plan sheet, written after each V7 tick",
        }
    )
    return state


def start(environ, fetchers, audit, interval=INTERVAL, sleep=time.sleep):
    """Run the check in the gateway: once shortly after start, then every `interval` seconds, on a daemon thread."""

    def loop():
        sleep(FIRST_DELAY)
        while True:
            try:
                run_once(environ, fetchers, audit)
            except Exception as error:  # noqa: BLE001 - the loop outlives any one failed check
                audit({"event": "canon_drift", "status": "error", "reason": type(error).__name__})
            sleep(interval)

    thread = threading.Thread(target=loop, daemon=True, name="canon-drift")
    thread.start()
    return thread


def _row(key, status, text, state):
    """One A to P row of the Drift Check tab for one stale copy (or the canon page itself)."""
    source, copies = state.get("source") or {}, state.get("copies") or {}
    commit = (copies.get("commit_sha") or "")[:8]
    return [
        "",
        f"S06-DRIFT:{key}",
        "0B Sustainability",
        "3 Brain",
        status,
        "LIFE-1334",
        "Canon drift check (gateway), written after each V7 tick",
        f"Regenerate {key} from canon" if key != "canon" else "Make the canon page readable to the drift check",
        text,
        "S-06: a stale generated copy is flagged where the plan is read",
        "REQ-83 changing lock; Jim Dec 15 2026 9:02 PM and 10:34 PM CT (LIFE-1334 comments 19093, 19113)",
        "S-06",
        "Cleared when the next check finds the copy matches canon again",
        "",
        "",
        f"source_read {source.get('canon')} revision {source.get('revision')}; {copies.get('ref')} at {commit}; "
        f"checked {state.get('checked_at')}",
    ]


def rows(state, table):
    """-> [(row number, 16 cells)] to write: one row per stale copy, found again by its ID (deduplicated), and each
    open row turned Cleared once the check no longer finds it. `table` is columns A to P, row 1 first; a new row goes
    after the last row holding anything, so no note is overwritten."""
    source, copies = state.get("source") or {}, state.get("copies") or {}
    commit = (copies.get("commit_sha") or "")[:8]
    held = {r[1]: (n, r[4]) for n, r in enumerate(table, start=1) if len(r) > 4 and r[1].startswith("S06-DRIFT:")}
    cited = {r[1]: r[15] for r in table if len(r) > 15 and r[1].startswith("S06-DRIFT:")}
    mark = f"revision {source.get('revision')};"
    if state.get("status") == "raised":
        stale = [d for d in state.get("drift") or [] if d != "stale-revision"]
    elif state.get("status") == "unreadable":
        stale = ["canon"]
    else:
        stale = []
    free = len(table) + 1
    out = []
    for key in stale:
        name = f"S06-DRIFT:{key}"
        row, status = held.get(name, (None, ""))
        if status == "Stale" and mark in cited.get(name, ""):
            continue  # already open at this revision: one row per stale copy, never a second
        if row is None:
            row, free = free, free + 1
        why = state.get("reason")
        text = (
            f"{key} does not match REQ-83 at revision {source.get('revision')} (copies read at {commit}); flagged {state.get('since')}"
            if key != "canon"
            else f"The canon page could not be checked: {why}; flagged {state.get('since')}"
        )
        out.append((row, _row(key, "Stale", text, state)))
    for name, (row, status) in sorted(held.items()):
        key = name.split(":", 1)[1]
        if status == "Stale" and key not in stale:
            text = f"{key} matches REQ-83 again at revision {source.get('revision')} (copies read at {commit}); cleared {state.get('checked_at')}"
            out.append((row, _row(key, "Cleared", text, state)))
    return out


def _groom_row(finding, status, commit, checked_at):
    finding_id = finding["id"]
    return [
        "",
        f"S09-GROOM:{finding_id}",
        "0B Sustainability",
        "3 Brain",
        status,
        "LIFE-1334",
        "Agent rules groom (V7 tick)",
        f"Remove duplicate line from {finding['path']}",
        f"Repeated-line hash {finding['line_hash']}; occurrences {','.join(map(str, finding['line_numbers']))}",
        "S-09: a duplicate rule line is removed by one groom PR on a live V7 tick",
        "Jim approval: LIFE-1334 comment 19093",
        "S-09",
        "Cleared when the merged groom PR removes the duplicate",
        "",
        "",
        f"Public GitHub main at {commit}; checked {checked_at}",
    ]


def groom_rows(findings, table, commit, checked_at):
    """-> one S-09 row per current duplicate, and a Cleared update for a previously logged duplicate."""
    held = {
        row[1]: (number, row[4], row)
        for number, row in enumerate(table, start=1)
        if len(row) > 4 and row[1].startswith("S09-GROOM:")
    }
    current = {f"S09-GROOM:{finding['id']}": finding for finding in findings}
    free = len(table) + 1
    out = []
    for name, finding in sorted(current.items()):
        row, status, _ = held.get(name, (None, "", []))
        if status == "Stale":
            continue
        if row is None:
            row, free = free, free + 1
        out.append((row, _groom_row(finding, "Stale", commit, checked_at)))
    for name, (row, status, prior) in sorted(held.items()):
        if status == "Stale" and name not in current:
            path = prior[7].removeprefix("Remove duplicate line from ") if len(prior) > 7 else "unknown"
            details = prior[8] if len(prior) > 8 else ""
            line_hash = details.removeprefix("Repeated-line hash ").split(";", 1)[0] or "unknown"
            numbers = details.partition("occurrences ")[2]
            finding = {
                "id": name.removeprefix("S09-GROOM:"),
                "path": path,
                "line_hash": line_hash,
                "line_numbers": [int(item) for item in numbers.split(",") if item.isdigit()],
            }
            out.append((row, _groom_row(finding, "Cleared", commit, checked_at)))
    return out


def _live_groom_findings():
    """Read the public rule masters from one pinned main commit, without adding a credential."""
    from lifeos.platform.source_lookup import github_fetch

    fetch = github_fetch(token="")
    first = fetch("AGENTS.md", "main")
    commit = first["commit"]
    texts = {"AGENTS.md": first["text"]}
    for path in rule_groom.TARGETS[1:]:
        texts[path] = fetch(path, commit)["text"]
    findings = [item for path, body in texts.items() for item in rule_groom.findings_for_text(path, body)]
    return findings, commit


def rows_job(environ):
    """After each V7 tick on Oracle (lifeos-tool-inventory.service): write the flag's rows -> (exit code, receipt)."""
    from lifeos.platform import google_read, google_write

    env = dict(environ)
    folder = env.get("CREDENTIALS_DIRECTORY") or ""
    for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else ():
        with open(os.path.join(folder, name), encoding="utf-8") as handle:
            env[name.upper()] = handle.read().strip()
    if (env.get("CANON_DRIFT_DESTINATION") or "off").strip().lower() != "system-plan-sheet":
        return 0, {"result": "off"}
    sheet, creds = env.get("TOOL_INVENTORY_SHEET"), google_read.creds_from_env(env)  # the same spreadsheet
    if not sheet or creds is None:
        return 3, {"result": "refused", "reason": "not_configured"}
    path = os.path.join((env.get("STATE_DIRECTORY") or "").split(":")[0], STATE_FILE)
    try:
        state = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = None
    groom_enabled = switches.state(GROOM_SWITCH, env)
    if state is None and not groom_enabled:
        return 0, {"result": "no_flag"}
    writer = google_write.GoogleWrite(creds)
    written = []
    try:
        for row, values in rows(state, writer.drift_rows("personal", sheet)):
            done = writer.drift_row_write("personal", sheet, row, values)
            written.append({"row": row, "id": values[1], "status": values[4], "cells": done["cells"]})
        if groom_enabled:
            table = writer.plan_rows("personal", sheet)
            findings, commit = _live_groom_findings()
            checked_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
            for row, values in groom_rows(findings, table, commit, checked_at):
                done = writer.plan_row_write("personal", sheet, row, values)
                written.append({"row": row, "id": values[1], "status": values[4], "cells": done["cells"]})
                while len(table) < row:
                    table.append([""] * 16)
                table[row - 1] = values
    except google_write.GoogleError as error:
        return 5, {"result": "failed", "reason": str(error), "written": written}
    except (LookupError_, OSError, ValueError):
        return 4, {"result": "failed", "reason": "groom_source_unavailable", "written": written}
    return 0, {
        "result": "written" if written else "unchanged",
        "flag": state.get("status") if state else None,
        "revision": (state.get("source") or {}).get("revision") if state else None,
        "commit": (state.get("copies") or {}).get("commit_sha") if state else None,
        "rows": written,
    }


def main(argv=None) -> int:
    """One check from the command line with this process's own environment (no gateway state is changed), or with
    --rows the Drift Check rows from the gateway's flag."""
    from lifeos.platform.source_lookup import github_fetch, notion_fetch

    parser = argparse.ArgumentParser(prog="canon-drift")
    parser.add_argument("--ref", default="main")
    parser.add_argument(
        "--rows", action="store_true", help="after a V7 tick on Oracle: write the flag's Drift Check rows"
    )
    args = parser.parse_args(argv)
    if args.rows:
        code, receipt = rows_job(os.environ)
        print(json.dumps(receipt))
        return code
    client = rules.canon_client(os.environ)
    fetchers = {
        "github": github_fetch(token=(os.environ.get("GITHUB_READ_TOKEN") or "").strip()),
        "notion": notion_fetch(client),
    }
    result = check(fetchers, rules.canon_page_id(client), ref=args.ref)
    print(json.dumps(result))
    return 1 if result["drift"] else 0


if __name__ == "__main__":
    sys.exit(main())
