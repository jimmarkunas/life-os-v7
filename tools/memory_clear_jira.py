"""Clear every shared-memory fact that points to a Jira ticket: revoke the active ones, then purge each (active or already quarantined).

Jim, Nov 30 2026 4:07 PM CT: "Clear everything that points to a Jira ticket". A fact points to one when its source starts with `jira` or its text
names a `LIFE-n` key. Dry run by default: counts only. The purge deletes memory text for good (the separately approved capability of
tools/memory_purge.py); Jim's words are the approval for each id.

Run on the Oracle host that holds HONCHO_URL and HONCHO_MEMORY_TOKEN:
    python3 tools/memory_clear_jira.py                                   dry run: counts before
    MEMORY_CLEAR_JIRA_APPROVED=1 python3 tools/memory_clear_jira.py --apply   revoke, purge, then counts after
Prints counts only, never memory text. Exit 0 done, 2 refused."""

import argparse
import json
import os
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from lifeos.platform import memory_honcho as mh  # noqa: E402

APPROVAL = "Jim, Nov 30 2026 4:07 PM CT: clear everything that points to a Jira ticket"
CLIENT = "memory-clear-jira"


def _fact(row):
    env = mh._envelope(row)
    return env if env and env.get("kind") == "fact" else None


def scan(honcho, ws):
    """-> (active facts to revoke {id: envelope}, quarantined ids to purge, counts). Reads only."""
    dead = mh._tombstones(honcho, ws)
    facts = [(row["id"], _fact(row)) for row in honcho.listing(ws)]
    facts = [(cid, env) for cid, env in facts if env]
    active = {
        cid: env for cid, env in facts if cid not in dead and mh.points_to_jira(env.get("text"), env.get("source"))
    }
    held = {}
    for row in honcho.listing(ws, mh.QUARANTINE):
        env = mh._envelope(row)
        fact = env.get("fact") if env and env.get("kind") == "quarantined" else None
        if isinstance(fact, dict) and mh.points_to_jira(fact.get("text"), fact.get("source")):
            held[env["of"]] = row["id"]
    counts = {
        "facts": len(facts),
        "active_pointing_to_jira": len(active),
        "quarantined_pointing_to_jira": len(held),
        "active_not_pointing": len(facts) - len(active) - len([1 for cid, _ in facts if cid in dead]),
    }
    return active, held, counts


def clear(honcho, ws, ct):
    """Revoke every active fact that points to a ticket, then purge all of them and the ones already held. -> counts."""
    active, held, before = scan(honcho, ws)
    revoked = 0
    for cid, env in active.items():
        honcho.create(
            ws, {"lifeos_memory": 1, "kind": "tombstone", "of": cid, "why": "revoked", "client": CLIENT, "ct": ct}
        )
        mh._suppress(honcho, ws, cid, env, "revoked", CLIENT, ct)
        revoked += 1
    purged = 0
    for cid in sorted({*active, *held}):
        mh.purge(honcho, ws, cid, f"{APPROVAL} [{cid}]", CLIENT, ct)
        purged += 1
    return before, {"revoked": revoked, "purged": purged}, scan(honcho, ws)[2]


def main(argv=None, env=None, honcho=None, now=None):
    env = os.environ if env is None else env
    args = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    args.add_argument("--apply", action="store_true")
    args.add_argument("--workspace", default="Personal", choices=sorted(mh.WORKSPACES))
    opts = args.parse_args(argv)
    if opts.apply and env.get("MEMORY_CLEAR_JIRA_APPROVED") != "1":
        print(json.dumps({"ok": False, "reason": "approval_required"}))
        return 2
    honcho = honcho or mh.client_from_env(env)
    if honcho is None:
        print(json.dumps({"ok": False, "reason": "memory_not_configured"}))
        return 2
    ws = mh.WORKSPACES[opts.workspace]
    try:
        if not opts.apply:
            print(json.dumps({"ok": True, "mode": "dry-run", "before": scan(honcho, ws)[2]}))
            return 0
        ct = (now or datetime.now(ZoneInfo("America/Chicago"))).isoformat(timespec="seconds")
        before, done, after = clear(honcho, ws, ct)
    except mh.MemoryError_ as error:
        print(json.dumps({"ok": False, "reason": error.reason}))
        return 2
    print(json.dumps({"ok": True, "mode": "applied", "before": before, **done, "after": after}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
