"""The canon rule-copy drift check, run inside the Buzz gateway (S-06).

It reads the canon page and the checked-in rule copies through `source_read` (the gateway's own readers, so no token
leaves the gateway), compares them with `rule_materializer.inspect`, and keeps one flag. The flag carries the canon
source and its revision and the repository commit it read; it clears on the first check that finds the copies match
again. A destination is written only when CANON_DRIFT_DESTINATION names one: it stays off until Jim's yes, and the
System Plan sheet has no writer yet (the gateway's Google writer may write the inventory tab only), so a named
destination is reported `unwired` and nothing is written.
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

from lifeos.platform import rule_materializer as rules
from lifeos.platform.source_lookup import LookupError_, read_source

INTERVAL = 3600  # one check an hour, the first one at gateway start
FIRST_DELAY = 30  # let the gateway finish starting before the first read
READ_WINDOW_SECONDS = 31_536_000  # source_read's largest freshness window: an old unchanged file is not a failure here
PAGE = 40_000
SATURN = "docs/platform/saturn-foundation.json"
STATE_FILE = "canon-drift.json"
DESTINATIONS = ("system-plan-sheet",)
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


def deliver(state, environ, writer=None):
    """The write destination: `off` unless CANON_DRIFT_DESTINATION names one (Jim's yes), else the destination's name,
    or `unwired` while it has no writer. Nothing is written while it is off or unwired."""
    name = (environ.get("CANON_DRIFT_DESTINATION") or "off").strip().lower()
    if name in ("", "off"):
        return "off"
    if name not in DESTINATIONS or writer is None:
        return "unwired"
    writer(state)
    return name


def run_once(environ, fetchers, audit, now=None, ref=None, writer=None):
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
    destination = deliver(state, environ, writer) if changed and state["status"] != "clear" else "unchanged"
    audit(
        {
            "event": "canon_drift",
            "status": state["status"],
            "changed": changed,
            "source": state["source"],
            "copies": state["copies"],
            "drift": state.get("drift"),
            "reason": state.get("reason"),
            "destination": destination,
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


def main(argv=None) -> int:
    """One check from the command line with this process's own environment (no gateway state is changed)."""
    from lifeos.platform.source_lookup import github_fetch, notion_fetch

    parser = argparse.ArgumentParser(prog="canon-drift")
    parser.add_argument("--ref", default="main")
    args = parser.parse_args(argv)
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
