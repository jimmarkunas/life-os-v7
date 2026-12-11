"""The graph's repository source: who the agents and tools are, where they run and what they use, read from files in this repo and reduced to ids.

Three files, no network: the capability catalog (principals, tools, hosts and which `working` capability each agent has), the MCP access file (which chat
clients hold a live grant on which tool) and a curated architecture file (systems, hosts, owner decisions, each fact naming the file or requirement that
states it). Only slugs, keys, a day and a source reference leave this module: no title, text, URL, hash or Notion id. Workspaces other than Personal are
left out and counted. A record that fails the graph's own validation stops the read with a fixed code, so nothing partial is ever loaded."""

import json
import os
import re

from lifeos.platform import orchestrator
from lifeos.platform.graph import graph_index as gi

FILES = {
    "catalog": "lifeos/platform/capability_catalog.json",
    "access": "lifeos/platform/mcp_access.json",
    "architecture": "lifeos/platform/graph_architecture.json",
}
_SLUG = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_DAY = re.compile(r"^20[0-9]{2}-[01][0-9]-[0-3][0-9]$")


class RepoSourceError(Exception):
    """Fixed codes: REPO_SOURCE_MISSING, REPO_SOURCE_SHAPE."""


def _load(root, name):
    try:
        with open(os.path.join(root, FILES[name]), encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        raise RepoSourceError("REPO_SOURCE_MISSING") from None
    if not isinstance(doc, dict):
        raise RepoSourceError("REPO_SOURCE_SHAPE")
    return doc


def _slug(value):
    return value if isinstance(value, str) and _SLUG.match(value) else None


def _personal(principal):
    """Bytalos and TGP principals carry a workspace suffix; only Personal is authorized, so they are left out."""
    return not principal.endswith(("-bytalos", "-tgp"))


def repo_records(root, today, excluded=None, code=True):
    """-> (nodes, edges) read from the repo at `root`, evidence dated `today` (YYYY-MM-DD) where a file has no day of its own; `excluded` receives counts."""
    excluded = {} if excluded is None else excluded
    excluded.update(other_workspace=0, not_working=0, bad_slug=0, expired_or_revoked=0)
    if not _DAY.match(str(today)):
        raise RepoSourceError("REPO_SOURCE_SHAPE")
    nodes, edges = {}, {}

    def node(kind, **ids):
        record = {"kind": kind, **ids}
        nodes[gi.node_id(record)] = record
        return gi.node_id(record)

    def edge(etype, src, dst, ref, day, basis="confirmed"):
        edges.setdefault(
            (etype, src, dst),
            {"type": etype, "src": src, "dst": dst, "ws": "Personal", "evidence_at": day, "basis": basis, "ref": ref},
        )

    catalog, access, arch = _load(root, "catalog"), _load(root, "access"), _load(root, "architecture")
    catalog_ref = "repo:" + FILES["catalog"]
    for cap in sorted(
        (c for c in catalog.get("capabilities", []) if isinstance(c, dict)),
        key=lambda c: (str(c.get("principal")), str(c.get("tool")), str(c.get("action"))),
    ):
        principal, tool, host = cap.get("principal"), cap.get("tool"), cap.get("host")
        if not _personal(str(principal)):
            excluded["other_workspace"] += 1
        elif cap.get("status") != "working":
            excluded["not_working"] += 1
        elif not (_slug(principal) and _slug(tool) and _DAY.match(str(cap.get("as_of")))):
            excluded["bad_slug"] += 1
        else:
            who, what = node("Agent", slug=principal), node("Tool", slug=tool)
            ref = (
                "repo:" + cap["source"] if str(cap.get("source", "")).startswith(("lifeos/", "docs/")) else catalog_ref
            )
            edge("USES", who, what, ref if gi._PATTERN["ref"].match(ref) else catalog_ref, cap["as_of"])
            node("SourceRef", src=catalog_ref)
            edge("DOCUMENTED_IN", what, "SourceRef:" + catalog_ref, catalog_ref, cap["as_of"])
            if _slug(host):
                edge("USES", who, node("Host", slug=host), catalog_ref, cap["as_of"])
    access_ref = "repo:" + FILES["access"]
    for grant in sorted((g for g in access.get("grants", []) if isinstance(g, dict)), key=lambda g: str(g.get("id"))):
        principal, tool = grant.get("principal"), grant.get("tool")
        if not _personal(str(principal)) or str(grant.get("tenant")) not in ("personal", "None"):
            excluded["other_workspace"] += 1
        elif grant.get("revoked") or str(grant.get("expires", "")) < today:
            excluded["expired_or_revoked"] += 1
        elif not (_slug(principal) and _slug(tool)):
            excluded["bad_slug"] += 1
        else:
            edge("USES", node("Agent", slug=principal), node("Tool", slug=tool), access_ref, today)
    for n in arch.get("nodes", []):
        node(**n)
    day = str(arch.get("as_of"))
    for e in arch.get("edges", []):
        for end in ("src", "dst"):
            if e[end].startswith("SourceRef:"):
                node("SourceRef", src=e[end].split(":", 1)[1])
        edge(e["type"], e["src"], e["dst"], e["ref"], day)
    # Concord and Buzz: the agents the Concord gateway can address, the orchestrator identities per chat client, and which Buzz operation needs which system
    gateway_ref, orchestrator_ref = "repo:lifeos/edge/concord/gateway.py", "repo:lifeos/platform/orchestrator.py"
    concord, orca, buzz = (node("Tool", slug=name) if code else None for name in ("concord", "orca", "buzz"))
    for name in orchestrator.KINDS if code else ():
        edge("USES", node("Agent", slug=name), concord, gateway_ref, today)
    for client in orchestrator.CLIENTS if code else ():
        who = node("Agent", slug=f"orchestrator-{client}")
        edge("USES", who, concord, gateway_ref, today)
        edge("USES", who, buzz, orchestrator_ref, today)
    for op in orchestrator.OPS if code else ():
        tool = node("Tool", slug=op)
        edge("DEPENDS_ON", tool, buzz, orchestrator_ref, today)
        if op in ("agent_status", "agent_dispatch", "agent_messages"):
            edge("DEPENDS_ON", tool, concord, gateway_ref, today)
        if op in (
            "agent_dispatch",
            "agent_sessions",
            "agent_session_status",
            "agent_reply",
            "agent_cancel",
            "agent_rename",
        ):
            edge("DEPENDS_ON", tool, orca, orchestrator_ref, today)
    if code:
        for ref in (gateway_ref, orchestrator_ref):
            node("SourceRef", src=ref)
        edge("DOCUMENTED_IN", concord, "SourceRef:" + gateway_ref, gateway_ref, today)
        edge(
            "DOCUMENTED_IN",
            node("Tool", slug="agent_dispatch"),
            "SourceRef:" + orchestrator_ref,
            orchestrator_ref,
            today,
        )
    # every record read here belongs to the one authorized workspace: say so, as an inference from that scope, not as a fact a file states
    workspace = node("Workspace", slug="personal")
    for node_key, record in list(nodes.items()):
        if record["kind"] in ("Agent", "Tool", "Host", "Decision"):
            edge("OWNS", workspace, node_key, "repo:" + FILES["architecture"], today, "inferred")
    node_list, edge_list = sorted(nodes.values(), key=gi.node_id), sorted(edges.values(), key=gi.edge_key)
    try:
        gi.validate_all(node_list, edge_list)
    except gi.Refused:
        raise RepoSourceError("REPO_SOURCE_SHAPE") from None
    return node_list, edge_list
