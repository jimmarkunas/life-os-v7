"""The graph's Notion source: the agent directory and the software registry reduced to ids.

Only slugs, a day and a constant source reference (`notion:agent-directory`, `notion:software-registry`) leave this module: no page title, text, URL or Notion
id. A slug comes from the row's `Agent ID` or its software name, lower-cased to the graph's slug shape; a row that cannot make one is left out and counted. Only
the Personal workspace is read in; other workspaces, retired agents and software that is not approved are left out and counted. A row of the wrong shape stops
the read with a fixed code, so nothing partial is loaded."""

import re

from lifeos.platform.graph import graph_index as gi
from lifeos.platform.graph.graph_sources import SourceError

DIRECTORY_REF, REGISTRY_REF = "notion:agent-directory", "notion:software-registry"
HOSTS = {"Mac": "mac-worktree", "Oracle": "oracle-edge"}
APPROVED = ("Approved", "Existing - approval unverified", "Evaluation approved")
_DAY = re.compile(r"^20[0-9]{2}-[01][0-9]-[0-3][0-9]")


def _text(prop):
    parts = (prop or {}).get("rich_text") or (prop or {}).get("title") or []
    return "".join(p.get("plain_text") or "" for p in parts if isinstance(p, dict))


def _select(prop):
    return ((prop or {}).get("select") or {}).get("name")


def _multi(prop):
    return [o.get("name") for o in (prop or {}).get("multi_select") or [] if isinstance(o, dict)]


def _day(prop, today):
    start = (((prop or {}).get("date")) or {}).get("start") or ""
    return start[:10] if _DAY.match(start) else today


def slug_of(text):
    value = re.sub(r"[^a-z0-9._-]+", "-", str(text).strip().lower()).strip("-.")
    return value if re.match(r"^[a-z0-9][a-z0-9._-]{0,63}$", value) else None


def _props(page):
    props = page.get("properties") if isinstance(page, dict) else None
    if not isinstance(props, dict):
        raise SourceError("SOURCE_SHAPE")
    return None if page.get("archived") or page.get("in_trash") else props


def _record(nodes, edges, kind, slug, ref, day, basis, host=None):
    who = f"{kind}:{slug}"
    nodes[who] = {"kind": kind, "slug": slug}
    nodes["SourceRef:" + ref] = {"kind": "SourceRef", "src": ref}
    prov = {"ws": "Personal", "evidence_at": day, "basis": basis, "ref": ref}
    edges[("DOCUMENTED_IN", who, "SourceRef:" + ref)] = {
        "type": "DOCUMENTED_IN",
        "src": who,
        "dst": "SourceRef:" + ref,
        **prov,
    }
    if host:
        nodes["Host:" + host] = {"kind": "Host", "slug": host}
        edges[("USES", who, "Host:" + host)] = {"type": "USES", "src": who, "dst": "Host:" + host, **prov}


def directory_records(rows, today, nodes, edges, excluded):
    for page in rows:
        props = _props(page)
        if props is None:
            continue
        spaces, state = _multi(props.get("Space")), _select(props.get("Discovery State"))
        slug = slug_of(_text(props.get("Agent ID")))
        if spaces != ["Personal"]:
            excluded["directory_other_workspace"] += 1
        elif state == "Retired":
            excluded["directory_retired"] += 1
        elif slug is None:
            excluded["directory_no_id"] += 1
        else:
            basis = "confirmed" if _select(props.get("Evidence")) == "Repo Config" else "inferred"
            _record(
                nodes,
                edges,
                "Agent",
                slug,
                DIRECTORY_REF,
                _day(props.get("Last Checked"), today),
                basis,
                HOSTS.get(_select(props.get("Host"))),
            )


def registry_records(rows, today, nodes, edges, excluded):
    for page in rows:
        props = _props(page)
        if props is None:
            continue
        slug = slug_of(_text(props.get("Software")))
        spaces = _multi(props.get("Workspace"))
        if "Personal" not in spaces and (
            "Bytalos" in spaces or "TGP" in spaces
        ):  # Jim, Nov 30: an untagged or unverified row counts as Personal
            excluded["registry_other_workspace"] += 1
        elif _select(props.get("Decision")) not in APPROVED:
            excluded["registry_not_approved"] += 1
        elif slug is None:
            excluded["registry_no_id"] += 1
        else:
            sure = (
                _select(props.get("Decision")) == "Approved"
                and _select(props.get("Operational State")) == "Documented operational"
            )
            _record(
                nodes,
                edges,
                "Tool",
                slug,
                REGISTRY_REF,
                _day(props.get("Last Reviewed"), today),
                "confirmed" if sure else "inferred",
            )


def notion_records(directory_rows, registry_rows, today, excluded=None):
    """-> (nodes, edges) from the two registries; `excluded` receives counts. Validated by the graph's own rules before anything leaves."""
    excluded = {} if excluded is None else excluded
    for name in (
        "directory_other_workspace",
        "directory_retired",
        "directory_no_id",
        "registry_other_workspace",
        "registry_not_approved",
        "registry_no_id",
    ):
        excluded[name] = 0
    nodes, edges = {}, {}
    directory_records(directory_rows, today, nodes, edges, excluded)
    registry_records(registry_rows, today, nodes, edges, excluded)
    node_list, edge_list = sorted(nodes.values(), key=gi.node_id), sorted(edges.values(), key=gi.edge_key)
    try:
        gi.validate_all(node_list, edge_list)
    except gi.Refused:
        raise SourceError("SOURCE_SHAPE") from None
    return node_list, edge_list
