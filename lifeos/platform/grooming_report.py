"""The weekly Honcho and AuraDB grooming report (V8 Production Contract, platform part, "Grooming report"): zero LLM, read-only, no cleanup.

It lists what a person could groom and leaves every change to a separate, exact approval:
  * Honcho memory: exact duplicates (identical text, hashed in this process), and memories a tombstone hides (revoked or
    superseded) that are still present. Expiry is UNKNOWN (no field exists), so nothing is ever an expiry candidate. A listing
    that cannot be read completely is UNKNOWN, never a clean result.
  * AuraDB: per namespace the node and relationship counts, exact-key duplicates, active nodes with no active relationship
    (reported, never a candidate), the suppressed routine rows the existing bounded cleanup would take (its plan digest), and
    the checkpoint freshness. A namespace that cannot be read is UNKNOWN.
Only counts, fixed codes, 16-character digests and Honcho's own opaque ids leave this module (never a memory text). One Agent
Inbox item a week at most, with a stable weekly key, when something is actionable or degraded; a clean week writes status only."""

from datetime import datetime, timedelta, timezone
import hashlib
import json
import os

from lifeos.platform import memory_honcho as mh
from lifeos.platform.graph import graph_cleanup, graph_index as gi
from lifeos.platform.inbox import inbox_send

SENDER = "grooming-report"
DETAILS_MAX = 1500
IDS_SHOWN = 8
FRESH = timedelta(hours=24)  # the reader's own freshness bound for a checkpoint
HONCHO_MAX_AGE = timedelta(
    hours=2
)  # the Honcho step runs just before the report; an older file is not this week's reading
CLEANUP_SCOPE = (gi.NS_PROD, gi.NS_BUILD, gi.NS_REBUILD)  # the fixture and the pilot are never cleanup candidates here
READ_SCOPE = (gi.NS_PROD, gi.NS_BUILD, gi.NS_REBUILD)
PURGE_THRESHOLD = 100  # suppressed nodes a namespace may hold before the report proposes a purge; report only, nothing deletes on a timer
CLEAN_ALIAS = {
    gi.NS_PROD: "prod",
    gi.NS_BUILD: "build",
    gi.NS_REBUILD: "rebuild",
}  # the --ns names of tools/graph_index_clean.py


def _h16(text):
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def honcho_report(honcho, workspaces=None):
    """-> {workspace: {"status": OK|ACTION|UNKNOWN, ...counts, "duplicate_ids": [...], "hidden_ids": [...]}}."""
    out = {}
    for name, ws in (workspaces or mh.WORKSPACES).items():
        try:
            rows = honcho.listing(ws)
        except mh.MemoryError_ as error:
            out[name] = {"status": "UNKNOWN", "code": error.reason}
            continue
        dead, held = {}, {}
        for row in rows:
            env = mh._envelope(row)
            if not env or not row.get("id"):
                continue
            if env.get("kind") == "tombstone" and isinstance(env.get("of"), str):
                dead[env["of"]] = env.get("why") if env.get("why") in ("revoked", "superseded") else "other"
            elif isinstance(env.get("text"), str):
                held[row["id"]] = _h16(env["text"].strip())
        hidden = {i: dead[i] for i in held if i in dead}
        groups = {}
        for cid, digest in held.items():
            if cid not in dead:
                groups.setdefault(digest, []).append(cid)
        duplicate_ids = sorted(i for ids in groups.values() if len(ids) > 1 for i in sorted(ids)[1:])
        out[name] = {
            "status": "ACTION" if hidden or duplicate_ids else "OK",
            "memories": len(held),
            "tombstones": len(dead),
            "duplicate_groups": sum(1 for ids in groups.values() if len(ids) > 1),
            "duplicate_extra": len(duplicate_ids),
            "hidden_revoked": sum(1 for why in hidden.values() if why == "revoked"),
            "hidden_superseded": sum(1 for why in hidden.values() if why == "superseded"),
            "expiry": "UNKNOWN",
            "duplicate_ids": duplicate_ids[:IDS_SHOWN],
            "hidden_ids": sorted(hidden)[:IDS_SHOWN],
        }
    return out


def _fresh(row, now):
    if not row or row.get("status") != "published" or not row.get("published_at"):
        return {"generation": row["generation"] if row else 0, "fresh": False}
    when = row["published_at"]
    when = when if when.tzinfo else when.replace(tzinfo=timezone.utc)
    return {
        "generation": row["generation"],
        "fresh": now - when <= FRESH,
        "age_hours": round((now - when).total_seconds() / 3600, 1),
    }


def aura_report(client, store, now, namespaces=READ_SCOPE, threshold=PURGE_THRESHOLD):
    """-> {namespace: {...}}; one failed namespace is UNKNOWN and the others are still read."""
    out = {}
    for ns in namespaces:
        try:
            nodes, edges, foreign = client.read_namespace(ns)
            rows, distinct, edge_rows, edge_distinct = client.duplicate_counts(ns)
            check = _fresh(store.latest(ns), now)
        except (gi.Refused, gi.Failed, OSError, ValueError, KeyError) as error:
            out[ns] = {"status": "UNKNOWN", "code": str(error)[:40] or error.__class__.__name__[:40]}
            continue
        linked = set()
        for edge in edges.values():
            if not edge["suppressed"]:
                linked.update((edge["src"], edge["dst"]))
        item = {
            "nodes": len(nodes),
            "edges": len(edges),
            "foreign_rows": foreign,
            "suppressed_nodes": sum(1 for n in nodes.values() if n["suppressed"]),
            "node_duplicates": rows - distinct,
            "edge_duplicates": edge_rows - edge_distinct,
            "active_orphans": sum(1 for k, n in nodes.items() if not n["suppressed"] and k not in linked),
            "checkpoint": check,
            "constraints": "UNKNOWN",
        }
        if ns in CLEANUP_SCOPE:
            try:
                plan = graph_cleanup.report(graph_cleanup.select(client, ns, check["generation"]))
                item["eligible"] = {
                    k: plan[k] for k in ("delete_nodes", "delete_edges", "by_kind", "digest16", "base_generation")
                }
            except gi.Refused as refusal:
                item["eligible"] = {"refused": str(refusal)[:40]}
        stale = not check["fresh"] and ns not in gi.NEVER_SERVED  # a twin that is never served has no freshness to keep
        degraded = foreign or stale or item["node_duplicates"] or item["edge_duplicates"]
        eligible = item.get("eligible", {})
        item["purge_proposal"] = (
            eligible.get("delete_nodes", 0) > threshold
        )  # above the threshold only; a few leftovers are not a weekly nag
        item["status"] = "ACTION" if degraded or item["purge_proposal"] else "OK"
        out[ns] = item
    return out


def week_key(now):
    year, week, _ = now.isocalendar()
    return f"{year}-W{week:02d}"


def render(honcho, aura, now):
    """-> (subject, key, urgency, details) when something is actionable or unreadable, else None (a clean week)."""
    lines, unknown, action = [], [], []
    for name, r in sorted(honcho.items()):
        if r["status"] == "UNKNOWN":
            unknown.append(f"Honcho {name}")
            lines.append(f"Honcho {name}: UNKNOWN ({r['code']})")
        elif r["status"] == "ACTION":
            action.append(f"Honcho {name}")
            lines.append(
                f"Honcho {name}: {r['duplicate_groups']} exact-duplicate groups ({r['duplicate_extra']} extra), "
                f"{r['hidden_revoked']} revoked and {r['hidden_superseded']} superseded still present. Expiry UNKNOWN."
            )
            if r["duplicate_ids"]:
                lines.append("  duplicate ids: " + ", ".join(r["duplicate_ids"]))
            if r["hidden_ids"]:
                lines.append("  hidden ids: " + ", ".join(r["hidden_ids"]))
    for ns, r in sorted(aura.items()):
        if r["status"] == "UNKNOWN":
            unknown.append(f"Aura {ns}")
            lines.append(f"Aura {ns}: UNKNOWN ({r['code']})")
        elif r["status"] == "ACTION":
            action.append(f"Aura {ns}")
            e = r.get("eligible", {})
            lines.append(
                f"Aura {ns}: {r['nodes']} nodes, {r['edges']} edges; duplicates {r['node_duplicates']}/{r['edge_duplicates']}; "
                f"{r['suppressed_nodes']} suppressed; "
                f"{r['active_orphans']} active without a relationship (not candidates); "
                f"checkpoint {'fresh' if r['checkpoint']['fresh'] else 'STALE'} g{r['checkpoint']['generation']}; "
                + (
                    f"PURGE PROPOSAL for Jim: {e['delete_nodes']} nodes/{e['delete_edges']} edges, "
                    f"tools/graph_index_clean.py --ns {CLEAN_ALIAS[ns]}, digest {e['digest16']}"
                    if r.get("purge_proposal")
                    else f"cleanup {e.get('refused', 'below threshold')}"
                )
            )
    if not lines:
        return None
    parts = []
    if unknown:
        parts.append(f"{len(unknown)} unreadable")
    if action:
        parts.append(f"{len(action)} to review")
    subject = f"Grooming report {week_key(now)}: " + ", ".join(parts)
    note = "Read-only report. Nothing was changed. Any cleanup needs a separate approval naming the store, namespace or ids, the action and this week's digest."
    details = "\n".join([*lines, note])
    return subject[:160], f"grooming-report-{week_key(now)}", "Today" if unknown else "This week", details[:DETAILS_MAX]


def deliver(item, client, now):
    subject, key, urgency, details = item
    return inbox_send.deliver(
        {
            "from": SENDER,
            "subject": subject,
            "urgency": urgency,
            "workspace": "Personal",
            "key": key,
            "details": details,
        },
        client,
        now,
        DETAILS_MAX,
    )


def status_line(honcho, aura, written, now):
    """The record a clean week keeps: states and the time only."""
    return {
        "at": now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "week": week_key(now),
        "honcho": {k: v["status"] for k, v in sorted(honcho.items())},
        "aura": {k: v["status"] for k, v in sorted(aura.items())},
        "inbox": written,
    }


def honcho_reading_ok(doc, now):
    """True when a saved Honcho reading is this run's: it parses, is recent and holds only the expected shape."""
    try:
        at = datetime.strptime(doc["at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        return isinstance(doc["honcho"], dict) and timedelta(0) <= now - at <= HONCHO_MAX_AGE
    except (KeyError, TypeError, ValueError):
        return False


def dump(path, doc):
    with open(path + ".part", "w") as f:
        json.dump(doc, f, sort_keys=True)
    os.replace(path + ".part", path)
