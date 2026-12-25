"""Adapt existing Personal graph reader output to the approved workspace graph.

This module has no source clients and performs no reads. Callers pass normalized
output from the existing Career Evidence, JFM, life-ledger/calendar and
people/LinkedIn/meeting readers. Real-source rows stay closed until a separate,
reviewed code change records G2 approval. Dry-run examples use fixture sources.
"""

from lifeos.platform.graph import graph_index as gi, graph_workspace as gw


# This is deliberately a code gate, not an environment switch. A later reviewed
# change may open a source only after Jim approves the G2 list.
G2_REAL_DATA_APPROVED = False


def _source_allowed(source):
    if not isinstance(source, str):
        raise gi.Refused("SOURCE_SHAPE")
    if source.startswith("fixture:"):
        return
    if not G2_REAL_DATA_APPROVED:
        raise gi.Refused("REAL_DATA_NOT_APPROVED")


def _field_key(node):
    """Return the existing graph key without copying the old readable id."""
    kind = node.get("kind")
    fields = gi.KINDS.get(kind)
    if not fields:
        raise gi.Refused("NODE_KIND_NOT_ALLOWED")
    key = node.get(fields[0][0])
    if not isinstance(key, str):
        raise gi.Refused("SOURCE_SHAPE")
    return key


def _node_row(old, workspace, source, source_version):
    kind = old.get("kind")
    key = _field_key(old)
    row = {
        "kind": kind,
        "ws": workspace,
        "key": key,
        "source": source,
        "source_version": source_version,
        "suppressed": old.get("suppressed", False),
    }
    # Only G1-approved properties are copied. Source text and arbitrary reader
    # fields never cross this boundary.
    if kind in gw.NAMED and isinstance(old.get("name"), str):
        row["name"] = old["name"]
    for name in gw._FIELDS.get(kind, {}):
        field = name.rstrip("!")
        if field in old:
            row[field] = old[field]
    return gw.validate_node(row)


def _link_row(old, ids, workspace, source_version):
    if old.get("ws", workspace) != workspace:
        raise gi.Refused("EDGE_CROSSES_WORKSPACES")
    source = old.get("ref")
    _source_allowed(source)
    basis = old.get("basis")
    if basis not in ("confirmed", "inferred"):
        raise gi.Refused("SOURCE_SHAPE")
    # Existing readers record confirmed/inferred, while the new model also
    # requires confidence. Keep this explicit, deterministic translation.
    confidence = old.get("confidence") or ("high" if basis == "confirmed" else "medium")
    row = {
        "type": old.get("type"),
        "src": ids.get(old.get("src"), ""),
        "dst": ids.get(old.get("dst"), ""),
        "ws": workspace,
        "true_from": old.get("true_from") or gw.UNKNOWN,
        "true_until": old.get("true_until") or gw.UNKNOWN,
        "seen_on": old.get("seen_on") or old.get("evidence_at") or gw.UNKNOWN,
        "source": source,
        "source_version": source_version,
        "basis": basis,
        "confidence": confidence,
        "suppressed": old.get("suppressed", False),
    }
    return gw.validate_link(row, set(ids.values()))


def from_source_rows(records, links):
    """Validate source-normalized G1 rows, including the seven new kinds.

    Existing readers can provide a row as an approved record plus zero or more
    approved links. This function does no reads and never retains source prose.
    All rows in the batch are accepted or none are returned.
    """
    made, made_links, rejected = [], [], []
    for index, row in enumerate(records):
        try:
            if not isinstance(row, dict):
                raise gi.Refused("SOURCE_SHAPE")
            _source_allowed(row.get("source"))
            made.append(gw.validate_node(dict(row)))
        except (gi.Refused, KeyError, TypeError):
            rejected.append({"row": f"record:{index}", "reason": "SOURCE_ROW_REJECTED"})

    ids = {gw.record_id(row) for row in made}
    for index, row in enumerate(links):
        try:
            if not isinstance(row, dict):
                raise gi.Refused("SOURCE_SHAPE")
            _source_allowed(row.get("source"))
            prepared = dict(row)
            for name in ("true_from", "true_until", "seen_on"):
                prepared.setdefault(name, gw.UNKNOWN)
            if prepared.get("basis") in ("confirmed", "inferred"):
                prepared.setdefault("confidence", "high" if prepared["basis"] == "confirmed" else "medium")
            made_links.append(gw.validate_link(prepared, ids))
        except (gi.Refused, KeyError, TypeError):
            rejected.append({"row": f"link:{index}", "reason": "SOURCE_ROW_REJECTED"})

    if not rejected:
        try:
            gw.validate_all(made, made_links)
        except gi.Refused:
            rejected.append({"row": "batch", "reason": "SOURCE_BATCH_REJECTED"})
    if rejected:
        return [], [], rejected
    return made, made_links, []


def from_reader_output(
    nodes, links, *, workspace="Personal", source, source_version, node_sources=None, versions_by_source=None
):
    """Convert one source-specific output from an existing graph reader.

    `nodes` and `links` are the old reader's already-normalized rows. A batch
    must describe one source/version unless `node_sources` and
    `versions_by_source` identify the source of each record/link. Mixed-source
    links are preserved by their `ref`. SourceRef nodes and their
    DOCUMENTED_IN edges are omitted because provenance is stored directly on
    every output record and link in the new model.
    """
    if workspace not in ("Personal", "Bytalos"):
        raise gi.Refused("WORKSPACE_NOT_ALLOWED")
    _source_allowed(source)
    if not isinstance(source_version, str):
        raise gi.Refused("SOURCE_SHAPE")
    node_sources = node_sources or {}
    versions_by_source = versions_by_source or {}

    made, ids, rejected = [], {}, []
    for index, old in enumerate(nodes):
        try:
            if not isinstance(old, dict):
                raise gi.Refused("SOURCE_SHAPE")
            if old.get("kind") == "SourceRef":
                continue
            legacy_id = gi.node_id(old)
            record_source = node_sources.get(legacy_id, source)
            _source_allowed(record_source)
            converted = _node_row(
                old, workspace, record_source, versions_by_source.get(record_source, source_version)
            )
            ids[legacy_id] = gw.record_id(converted)
            made.append(converted)
        except (gi.Refused, KeyError, TypeError):
            rejected.append({"row": f"record:{index}", "reason": "SOURCE_ROW_REJECTED"})

    made_links = []
    for index, old in enumerate(links):
        try:
            if not isinstance(old, dict):
                raise gi.Refused("SOURCE_SHAPE")
            # Old reader provenance-only edges point to a SourceRef node. G1
            # carries provenance directly, so these are intentionally omitted.
            if old.get("type") == "DOCUMENTED_IN" and old.get("dst", "").startswith("SourceRef:"):
                continue
            edge_source = old.get("ref")
            made_links.append(
                _link_row(old, ids, workspace, versions_by_source.get(edge_source, source_version))
            )
        except (gi.Refused, KeyError, TypeError):
            rejected.append({"row": f"link:{index}", "reason": "SOURCE_ROW_REJECTED"})

    if rejected:
        return [], [], rejected
    return from_source_rows(made, made_links)


def counts(nodes, links, rejected=()):
    """Counts only. Rejected row ids are synthetic positions, never source text."""
    records_by_source, records_by_kind = {}, {}
    links_by_source, links_by_kind = {}, {}
    for row in nodes:
        records_by_source[row["source"]] = records_by_source.get(row["source"], 0) + 1
        records_by_kind[row["kind"]] = records_by_kind.get(row["kind"], 0) + 1
    for row in links:
        links_by_source[row["source"]] = links_by_source.get(row["source"], 0) + 1
        links_by_kind[row["type"]] = links_by_kind.get(row["type"], 0) + 1
    return {
        "records": len(nodes),
        "links": len(links),
        "records_by_source": dict(sorted(records_by_source.items())),
        "records_by_kind": dict(sorted(records_by_kind.items())),
        "links_by_source": dict(sorted(links_by_source.items())),
        "links_by_kind": dict(sorted(links_by_kind.items())),
        "rejected_rows": list(rejected),
    }
