"""The bounded Aura cleanup: remove suppressed routine records from one namespace, or retire the never-served twin, and nothing else.

Selection is computed from the namespace as it is now, never from remembered totals. It takes only SUPPRESSED nodes of the kinds that do not
belong in that namespace (or, as the `meeting-copies` target in the personal namespace, the suppressed per-day Meeting copies of a recurring series
that is now one active node), plus every relationship that touches them, including one whose other end is a retained node. A selected relationship
that is still active, foreign content in the namespace, or a protected namespace (fixture, pilot) stops the plan before any write. The plan has a
digest; an apply names that digest, recomputes the plan and refuses when the namespace moved. The deleted rows are returned as a snapshot, and
`restore` writes them back into the namespace they came from only: it never puts a build record into the personal graph. The delete itself is
the fixed statements in graph_index (suppressed rows only, relationships first, no DETACH). Counts and 16-character digests leave here, nothing else."""

from datetime import timedelta
import hashlib
import json

from lifeos.platform.graph import graph_index as gi
from lifeos.platform.graph.graph_life_key import norm

PROTECTED = (gi.NS_FIXTURE, *gi.PILOT_NAMESPACES)
SCOPE = {gi.NS_PROD: gi.BUILD_KINDS, gi.NS_BUILD: gi.ROUTINE_KINDS, gi.NS_REBUILD: None}  # None: retire the whole twin
_LIFE_KINDS = frozenset(("Company", "Role", "Person", "Meeting", "Page", "Goal", "Task", "Skill", "Industry"))
MEETING_COPIES = "meeting-copies"  # the old per-day Meeting copies of a recurring series, personal graph only


def _meeting_copies(nodes):
    """The suppressed per-occurrence Meetings an earlier load made of a series that is now ONE active series node (it has `count`): matched by
    normalized name. A one-off Meeting, active or suppressed, whose name is no active series stays."""
    names = {
        norm(n.get("name"))
        for n in nodes.values()
        if n["kind"] == "Meeting" and not n["suppressed"] and "count" in n and norm(n.get("name"))
    }
    return {
        k
        for k, n in nodes.items()
        if n["kind"] == "Meeting" and n["suppressed"] and "count" not in n and norm(n.get("name")) in names
    }


def select(client, ns, base_generation=0, target=None):
    """-> the plan for `ns`: the exact rows to delete and what stays. Raises Refused before anything is written.
    `base_generation` is the checkpoint generation the plan is made against; the digest covers it, the namespace and every selected row in full.
    `target` MEETING_COPIES selects only the old per-occurrence Meetings of a recurring series, in the personal namespace only."""
    if ns in PROTECTED or ns not in SCOPE or (target is not None and (target != MEETING_COPIES or ns != gi.NS_PROD)):
        raise gi.Refused("CLEANUP_NAMESPACE_NOT_ALLOWED")
    nodes, edges, foreign = client.read_namespace(ns)
    if foreign:
        raise gi.Refused("NAMESPACE_OCCUPIED")
    kinds = SCOPE[ns] if target is None else frozenset(("Meeting",))
    if target is None:
        chosen = {k for k, n in nodes.items() if kinds is None or (n["suppressed"] and n["kind"] in kinds)}
    else:
        chosen = _meeting_copies(nodes)
    gone_edges = {
        k: e
        for k, e in edges.items()
        if e["src"] in chosen or e["dst"] in chosen or (kinds is None)  # every relationship that touches a chosen node
    }
    if kinds is not None and any(not e["suppressed"] for e in gone_edges.values()):
        raise gi.Refused("ACTIVE_INCIDENT_RELATIONSHIP")
    gone_nodes = {k: nodes[k] for k in sorted(chosen)}
    kept_nodes = {k: n for k, n in nodes.items() if k not in chosen}
    kept_edges = {k: e for k, e in edges.items() if k not in gone_edges}
    gone_edges = dict(sorted(gone_edges.items()))
    selection = json.dumps(
        [
            ns,
            base_generation,
            list(gone_nodes.values()),
            [gone_edges[k] for k in gone_edges],
            *([target] if target else []),
        ],
        sort_keys=True,
    )  # full rows, so the same keys with changed evidence are a different plan; a target is its own plan
    by_kind = {}
    for n in gone_nodes.values():
        by_kind[n["kind"]] = by_kind.get(n["kind"], 0) + 1
    return {
        "ns": ns,
        **({"target": target} if target else {}),
        "retire": kinds is None,
        "base_generation": base_generation,
        "nodes": gone_nodes,
        "edges": gone_edges,
        "delete_nodes": len(gone_nodes),
        "delete_edges": len(gone_edges),
        "by_kind": dict(sorted(by_kind.items())),
        "keep_nodes": len(kept_nodes),
        "keep_edges": len(kept_edges),
        "keep_active_nodes": sum(1 for n in kept_nodes.values() if not n["suppressed"]),
        "keep_active_edges": sum(1 for e in kept_edges.values() if not e["suppressed"]),
        "digest16": hashlib.sha256(selection.encode()).hexdigest()[:16],
        "membership16": gi.membership_digest(kept_nodes, kept_edges)[:16],
    }


def current(client, store, ns, target=None):
    """-> the plan against the newest checkpoint, for a dry run."""
    row = store.latest(ns)
    return select(client, ns, row["generation"] if row else 0, target)


def report(plan):
    """The plan as counts and digests only: what a dry run prints and what an approval is asked about."""
    return {k: v for k, v in plan.items() if k not in ("nodes", "edges")}


def _publish_state(client, store, ns, generation, now):
    nodes, edges, _ = client.read_namespace(ns)
    check, digest = gi.checksum(nodes, edges), gi.membership_digest(nodes, edges)
    store.publish(ns, generation, len(nodes), len(edges), check, digest, now)
    return nodes, edges, check, digest


def _proven(client, ns, base):
    """True when the newest published checkpoint still equals what is stored: the proof a loader wrote, which a cleanup may build on."""
    if not base or base["status"] != "published":
        return False
    nodes, edges, foreign = client.read_namespace(ns)
    return (
        not foreign
        and gi.checksum(nodes, edges) == base["checksum"]
        and gi.membership_digest(nodes, edges) == base["membership_digest"]
    )


def _keep_proof(client, store, ns, generation, base):
    """After a refusal that changed nothing: carry the previous proof forward with its own publish time, so a graph that was served stays served and
    one that was stale, building, mismatched or foreign stays unserved. Never a fresh certificate for a state a loader did not prove."""
    if _proven(client, ns, base):
        store.publish(
            ns,
            generation,
            base["nodes"],
            base["edges"],
            base["checksum"],
            base["membership_digest"],
            base["published_at"],
        )


def apply(client, store, ns, expect_digest16, now, backup, target=None):
    """Take the checkpoint gate (a loader running now is refused, and a loader that starts after is refused), recompute the plan under it, refuse
    unless it is exactly the approved one, make `backup(snapshot)` durable and verified, delete, read back and publish. -> (result, snapshot).
    A refusal before the first delete publishes the unchanged state again; a failure after it leaves the checkpoint `building` (unserved)
    and the backup holds the exact rows."""
    base = store.latest(ns)
    generation = store.begin(ns, now)  # the one writer gate the loader uses
    try:
        if not _proven(client, ns, base) or now - base["published_at"] > timedelta(hours=gi.FRESH_HOURS):
            raise gi.Refused(
                "CHECKPOINT_NOT_VERIFIED"
            )  # a cleanup never certifies a graph its loader did not prove, and lately
        plan = select(client, ns, base["generation"], target)
        if plan["digest16"] != expect_digest16:
            raise gi.Refused("PLAN_CHANGED")
        snapshot = {
            "ns": ns,
            "nodes": plan["nodes"],
            "edges": plan["edges"],
            "proof": {
                "checksum": base["checksum"],
                "membership_digest": base["membership_digest"],
            },  # what a restore must reach to be certified
        }
        backup(snapshot)  # raises unless the file holds exactly this selection
    except (gi.Refused, gi.Failed, OSError, ValueError) as error:
        _keep_proof(client, store, ns, generation, base)  # nothing was changed
        if isinstance(error, (OSError, ValueError)):
            raise gi.Failed("BACKUP_NOT_DURABLE") from None
        raise
    try:
        if plan[
            "retire"
        ]:  # retire only ever turns the twin's rows to suppressed first, so the one delete statement stays suppressed-only
            client.write(
                ns,
                {k: {**n, "suppressed": True} for k, n in plan["nodes"].items()},
                {k: {**e, "suppressed": True} for k, e in plan["edges"].items()},
            )
        client.delete(ns, plan["nodes"], plan["edges"])
        nodes, edges, foreign = client.read_namespace(ns)
        left = set(nodes) & set(plan["nodes"]) or set(edges) & set(plan["edges"])
        if foreign or left or len(nodes) != plan["keep_nodes"] or len(edges) != plan["keep_edges"]:
            raise gi.Failed("CLEANUP_READBACK_MISMATCH")
        if not plan["retire"] and gi.membership_digest(nodes, edges)[:16] != plan["membership16"]:
            raise gi.Failed("CLEANUP_TOUCHED_ACTIVE")
        _, _, check, _ = _publish_state(client, store, ns, generation, now)
    except (gi.Failed, gi.Refused):
        raise  # the checkpoint stays building: unserved, never half-served
    except Exception:
        raise gi.Failed("CLEANUP_FAILED") from None
    return {**report(plan), "ns": ns, "generation": generation, "checksum16": check[:16]}, snapshot


def restore(client, store, snapshot, now):
    """Write a snapshot back into the namespace it came from, rows still suppressed, under the checkpoint gate. Never a build record into the
    personal graph, and never over a row that exists now (an active or retained row is current, the snapshot is not)."""
    ns = snapshot["ns"]
    if ns in PROTECTED or ns not in SCOPE:
        raise gi.Refused("CLEANUP_NAMESPACE_NOT_ALLOWED")
    kinds = {n["kind"] for n in snapshot["nodes"].values()}
    if (ns == gi.NS_PROD and kinds & gi.BUILD_KINDS) or (ns != gi.NS_PROD and kinds & _LIFE_KINDS):
        raise gi.Refused("RESTORE_WOULD_CONTAMINATE")
    base = store.latest(ns)
    generation = store.begin(ns, now)
    try:
        held, held_edges, foreign = client.read_namespace(ns)  # a relationship may end at a node that was never deleted
        if foreign:
            raise gi.Refused("NAMESPACE_OCCUPIED")
        nodes, edges = gi.validate_all(
            [*held.values(), *snapshot["nodes"].values()], snapshot["edges"].values(), stored=True
        )
        nodes = {k: v for k, v in nodes.items() if k in snapshot["nodes"]}
        if any(held[k] != nodes[k] for k in set(nodes) & set(held)) or any(
            held_edges[k] != edges[k] for k in set(edges) & set(held_edges)
        ):
            raise gi.Refused(
                "RESTORE_WOULD_OVERWRITE"
            )  # a row that is identical is already back; a different one is current and stays
        nodes = {k: v for k, v in nodes.items() if k not in held}
        edges = {k: v for k, v in edges.items() if k not in held_edges}
    except (gi.Refused, gi.Failed):
        _keep_proof(client, store, ns, generation, base)
        raise
    client.write(
        ns,
        {k: {**n, "suppressed": True} for k, n in nodes.items()},
        {k: {**e, "suppressed": True} for k, e in edges.items()},
    )
    after_nodes, after_edges, foreign = client.read_namespace(ns)
    if foreign or not (
        set(nodes) <= set(after_nodes) and set(edges) <= set(after_edges)
    ):  # only what was missing was written
        raise gi.Failed("RESTORE_READBACK_MISMATCH")
    proof = snapshot.get("proof") or {}
    certified = (
        not foreign
        and gi.checksum(after_nodes, after_edges) == proof.get("checksum")
        and gi.membership_digest(after_nodes, after_edges) == proof.get("membership_digest")
    )
    if (
        certified
    ):  # only a state equal to the one a loader proved before the cleanup is served again; anything else stays unserved
        _publish_state(client, store, ns, generation, now)
    return {
        "ns": ns,
        "restored_nodes": len(nodes),
        "restored_edges": len(edges),
        "generation": generation,
        "certified": certified,
    }
