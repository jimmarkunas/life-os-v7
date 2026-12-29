"""Turn what the present Personal readers return into rows of the workspace graph, one row at a time.

No source clients and no reads here: callers pass the readers' own output (Career Evidence, JFM goals and quarter
pages, the people table: contacts, LinkedIn, mail headers, calendar, meeting notes). A row that does not fit is left out
and counted with its reason; it never stops the rest of its source. Every row first meets the G2 exclusion step
(`graph_workspace_exclude`: health, money, TGP, confidential client records). A made-up source (`fixture:`) always
passes; a real one only when gate G2 lists it for that workspace and no other (`graph_workspace.G2_LIST`), and only when
the row itself says the same workspace: a row whose workspace is unclear is left out. TGP is refused whole. Counts carry
source labels, kinds and reason codes only, never a value.
"""

import re

from lifeos.platform.graph import graph_index as gi, graph_workspace as gw, graph_workspace_exclude as gwx

_CODE = re.compile(r"^[A-Z][A-Z_]{2,63}$")
_KIND = re.compile(r"^[A-Za-z_]{1,40}$")
_DATED = re.compile(r"^(.+?)-(20[0-9]{2}-[0-9]{2}-[0-9]{2})$")
# A person's relationship fields are not copied: the people reader sets them from facts, memory among them, and memory is
# not on the G2 list. The relationship links themselves carry their own source and meet the gate.
_NOT_COPIED = {"Person": ("rel", "relc")}


def _reason(error):
    code = str(error).split(":", 1)[0]
    return code if isinstance(error, gi.Refused) and _CODE.match(code) else "SOURCE_SHAPE"


def _label(source):
    """A source label as counts may show it: a well-formed label, else unknown."""
    try:
        gw._text(source, gw._SOURCE, "source")
    except gi.Refused:
        return gw.UNKNOWN
    return source


def _reject(rejected, source, kind, reason):
    kind = kind if isinstance(kind, str) and _KIND.match(kind) else gw.UNKNOWN
    rejected.append({"source": _label(source), "kind": kind, "reason": reason})


def _excluded(row):
    """The G2 exclusion step, on the reader's own row before anything is made from it."""
    if row.get("ws") == "Personal" and gwx.names_bytalos(row):
        raise gi.Refused("WORKSPACE_UNCLEAR")
    code = gwx.record_left_out(row)
    if code:
        raise gi.Refused(code)


def _no_contact_name(row):
    """A person or company name that is an email address, a phone number or a street address is left out, and so is a
    company that is a support group."""
    if row.get("kind") in ("Person", "Company") and any(gwx.contact_data(row.get(f)) for f in ("name", "alias")):
        raise gi.Refused("NAME_IS_CONTACT_DATA")
    if row.get("kind") == "Company" and any(gwx.support_group(row.get(f)) for f in ("name", "alias")):
        raise gi.Refused("SUPPORT_GROUP_LEFT_OUT")


def _allowed(source, workspace):
    """A made-up source passes; a real one only for the one workspace whose list holds it."""
    if not isinstance(source, str):
        raise gi.Refused("SOURCE_SHAPE")
    if source.startswith("fixture:"):
        return
    holders = gw.g2_workspaces(source)
    if not holders:
        raise gi.Refused("REAL_DATA_NOT_APPROVED")
    if holders != {workspace}:
        raise gi.Refused("WORKSPACE_UNCLEAR")


def stable_source(ref, version):
    """-> (label, version). A run day at the end of a reader's ref moves to the version, so a link keeps one id from run
    to run instead of a new one each day."""
    found = _DATED.match(ref) if isinstance(ref, str) else None
    return (found.group(1), found.group(2)) if found else (ref, version)


def sources_by_record(links, workspace):
    """-> {reader id: source label}: the label of a link that documents the record, else of a link that touches it; a
    label the list allows comes first."""
    documented, touched = {}, {}
    for link in links:
        if not isinstance(link, dict) or not isinstance(link.get("ref"), str):
            continue
        label = stable_source(link["ref"], "")[0]
        if link.get("type") == "DOCUMENTED_IN" and isinstance(link.get("src"), str):
            documented.setdefault(link["src"], set()).add(label)
        for end in ("src", "dst"):
            if isinstance(link.get(end), str):
                touched.setdefault(link[end], set()).add(label)

    def pick(labels):
        return min(labels, key=lambda label: (not gw.g2_approved(workspace, label), label))

    return {i: pick(labels) for i, labels in touched.items()} | {i: pick(labels) for i, labels in documented.items()}


def _field_key(node):
    """The reader's own key, without its readable id."""
    fields = gi.KINDS.get(node.get("kind"))
    if not fields:
        raise gi.Refused("NODE_KIND_NOT_ALLOWED")
    key = node.get(fields[0][0])
    if not isinstance(key, str):
        raise gi.Refused("SOURCE_SHAPE")
    return key


def _node_row(old, workspace, source, source_version):
    kind = old.get("kind")
    row = {
        "kind": kind,
        "ws": workspace,
        "key": _field_key(old),
        "source": source,
        "source_version": source_version,
        "suppressed": old.get("suppressed", False),
    }
    # Only the fields the model allows cross: a named kind keeps the served graph's own short fields, and the other
    # kinds their listed ones. Source text and any other reader field stay behind.
    if kind in gw.NAMED:
        kept = [f for f in gi.OPTIONAL[kind] if f not in _NOT_COPIED.get(kind, ())]
        row.update({f: old[f] for f in kept if old.get(f) not in (None, "")})
    title = gw.title_name(kind, old)
    if title:
        row["name"] = title
    for name in gw._FIELDS.get(kind, {}):
        field = name.rstrip("!")
        if field in old:
            row[field] = old[field]
    _no_contact_name(row)
    return gw.validate_node(row)


def _own_workspace(row):
    """The workspace a reader's row names itself, else None."""
    for field in ("ws", "workspace"):
        if row.get(field) is not None:
            return row[field]
    return None


def _link_row(old, ids, workspace, source, source_version):
    if _own_workspace(old) != workspace:
        raise gi.Refused("WORKSPACE_UNCLEAR")
    basis = old.get("basis")
    if basis not in ("confirmed", "inferred"):
        raise gi.Refused("SOURCE_SHAPE")
    # The readers say confirmed or inferred; the model also wants a confidence, so it is derived the same way each time.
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
        "confidence": old.get("confidence") or ("high" if basis == "confirmed" else "medium"),
        "suppressed": old.get("suppressed", False),
    }
    return gw.validate_link(row, set(ids.values()))


def _whole(records, links):
    """Check every row; dedupe ids and retain target-company provenance. -> rows, links, rejected, merged."""
    by_id, by_link, rejected = {}, {}, []
    target_sources = {"notion:target-companies", "drive:target-companies"}
    for row in records:
        ident = gw.record_id(row)
        current = by_id.get(ident)
        if current is None:
            by_id[ident] = row
        else:
            merged_row = current
            if not current.get("name") and row.get("name"):
                merged_row = {**merged_row, "name": row["name"]}
            if (
                row.get("kind") == "Company"
            ):  # what the target list says about a company stays with it, whoever came first
                more = {f: row[f] for f in gw.COMPANY_TARGET_FIELDS if row.get(f) and not merged_row.get(f)}
                merged_row = {**merged_row, **more}
            if (
                row.get("kind") == "Company"
                and row.get("source", "").casefold() in target_sources
                and current.get("source", "").casefold() not in target_sources
            ):
                merged_row = {
                    **merged_row,
                    "source": row["source"],
                    "source_version": row["source_version"],
                }
            by_id[ident] = merged_row
    for row in links:
        by_link.setdefault(gw.link_id(row), row)
    proven = {e["src"] for e in by_link.values() if e["type"] == "SUPPORTED_BY" and not e.get("suppressed")}
    kept = []
    for link in by_link.values():
        if link["type"] == "DEMONSTRATES" and link["basis"] == "confirmed" and link["src"] not in proven:
            _reject(rejected, link["source"], link["type"], "SKILL_WITHOUT_EVIDENCE")
        else:
            kept.append(link)
    gw.validate_all(list(by_id.values()), kept)  # every row passed alone; a refusal here is a fault in this module
    return list(by_id.values()), kept, rejected, len(records) - len(by_id)


def from_source_rows(records, links):
    """Rows already in the model's shape, the seven new kinds included; each row names its own workspace in `ws`.
    -> (records, links, rejected)."""
    made, dropped, rejected = [], set(), []
    for row in records:
        source, kind = (row.get("source"), row.get("kind")) if isinstance(row, dict) else (None, None)
        try:
            if not isinstance(row, dict):
                raise gi.Refused("SOURCE_SHAPE")
            _excluded(row)
            _allowed(source, row.get("ws"))
            _no_contact_name(row)
            prepared = dict(row)
            title = gw.title_name(kind, row)
            if kind in gw.TITLE_KINDS:
                for field in ("title", "statement", "text"):
                    prepared.pop(field, None)
            if title:
                prepared["name"] = title
            made.append(gw.validate_node(prepared))
        except Exception as error:
            if isinstance(row, dict) and all(isinstance(row.get(f), str) for f in ("ws", "kind", "key")):
                dropped.add(gw.record_id(row))
            _reject(rejected, source, kind, _reason(error))
    ids = {gw.record_id(row) for row in made}
    made_links = []
    for row in links:
        source, kind = (row.get("source"), row.get("type")) if isinstance(row, dict) else (None, None)
        try:
            if not isinstance(row, dict):
                raise gi.Refused("SOURCE_SHAPE")
            _excluded(row)
            _allowed(source, row.get("ws"))
            if row.get("src") in dropped or row.get("dst") in dropped:
                raise gi.Refused("ENDPOINT_LEFT_OUT")
            prepared = dict(row)
            for name in ("true_from", "true_until", "seen_on"):
                prepared.setdefault(name, gw.UNKNOWN)
            if prepared.get("basis") in ("confirmed", "inferred"):
                prepared.setdefault("confidence", "high" if prepared["basis"] == "confirmed" else "medium")
            made_links.append(gw.validate_link(prepared, ids))
        except Exception as error:
            _reject(rejected, source, kind, _reason(error))
    made, made_links, more, _ = _whole(made, made_links)
    return made, made_links, rejected + more


def _workspaces_by_record(links):
    """-> {reader id: the workspaces its links name}; a link that names none adds None."""
    out = {}
    for link in links:
        if not isinstance(link, dict):
            continue
        for end in ("src", "dst"):
            if isinstance(link.get(end), str):
                out.setdefault(link[end], set()).add(_own_workspace(link))
    return out


def from_reader_output(nodes, links, *, workspace, source, source_version, node_sources=None, versions_by_source=None):
    """One present reader's output, for the workspace the caller says it reads -> (records, links, rejected).

    Every row meets the G2 exclusion step first. A record's workspace is the one its own row and every link that
    touches it name; when that is not exactly `workspace` (none named, or two), the record is left out as unclear, and so
    is a link that does not name `workspace`. A record takes the source of the link that documents it (else of a link
    that touches it, else `source`); a link takes its own `ref`, with a run day at its end moved to the version.
    SourceRef records and the links to them are dropped: every row carries its source itself. A row that does not fit is
    left out with its reason, and so is a link whose end was left out.
    """
    if workspace not in ("Personal", "Bytalos"):
        raise gi.Refused("WORKSPACE_NOT_ALLOWED")  # TGP is outside gate G2
    if not (isinstance(source, str) and isinstance(source_version, str)):
        raise gi.Refused("SOURCE_SHAPE")
    node_sources = {**sources_by_record(links, workspace), **(node_sources or {})}
    spaces = _workspaces_by_record(links)
    versions = versions_by_source or {}

    made, ids, dropped, rejected = [], {}, set(), []
    for old in nodes:
        kind = old.get("kind") if isinstance(old, dict) else None
        if kind == "SourceRef":
            continue
        legacy, record_source = None, source
        try:
            if not isinstance(old, dict):
                raise gi.Refused("SOURCE_SHAPE")
            legacy = gi.node_id(old)
            record_source = node_sources.get(legacy, source)
            _excluded(old)
            own = _own_workspace(old)
            if spaces.get(legacy, set()) | ({own} if own is not None else set()) != {workspace}:
                raise gi.Refused("WORKSPACE_UNCLEAR")
            _allowed(record_source, workspace)
            converted = _node_row(old, workspace, record_source, versions.get(record_source, source_version))
        except Exception as error:
            if legacy:
                dropped.add(legacy)
            _reject(rejected, record_source, kind, _reason(error))
            continue
        ids[legacy] = gw.record_id(converted)
        made.append(converted)

    made_links = []
    for old in links:
        kind, ref = (old.get("type"), old.get("ref")) if isinstance(old, dict) else (None, None)
        label, version = stable_source(ref, source_version)
        try:
            if not isinstance(old, dict):
                raise gi.Refused("SOURCE_SHAPE")
            if kind == "DOCUMENTED_IN" and str(old.get("dst", "")).startswith("SourceRef:"):
                continue
            _excluded(old)
            _allowed(label, workspace)
            if old.get("src") in dropped or old.get("dst") in dropped:
                raise gi.Refused("ENDPOINT_LEFT_OUT")
            made_links.append(_link_row(old, ids, workspace, label, versions.get(label, version)))
        except Exception as error:
            _reject(rejected, label, kind, _reason(error))
    made, made_links, more, _ = _whole(made, made_links)
    return made, made_links, rejected + more


def combine(batches):
    """Several sources' (records, links, rejected) -> (records, links, rejected, records merged). A record two sources
    hold is one record; the first source's copy is kept."""
    records, links, rejected = [], [], []
    for made, made_links, left in batches:
        records, links, rejected = records + list(made), links + list(made_links), rejected + list(left)
    records, links, more, merged = _whole(records, links)
    return records, links, rejected + more, merged


def counts(nodes, links, rejected=(), merged=0):
    """Counts only: by source, by kind and by the reason a row was left out."""

    def tally(rows, key):
        out = {}
        for row in rows:
            out[row[key]] = out.get(row[key], 0) + 1
        return dict(sorted(out.items()))

    by_source = {}
    for row in rejected:
        reasons = by_source.setdefault(row["source"], {})
        reasons[row["reason"]] = reasons.get(row["reason"], 0) + 1
    return {
        "records": len(nodes),
        "links": len(links),
        "records_by_source": tally(nodes, "source"),
        "records_by_kind": tally(nodes, "kind"),
        "links_by_source": tally(links, "source"),
        "links_by_kind": tally(links, "type"),
        "records_merged": merged,
        "rejected": len(rejected),
        "rejected_by_reason": tally(rejected, "reason"),
        "rejected_by_kind": tally(rejected, "kind"),
        "rejected_by_source": {s: dict(sorted(r.items())) for s, r in sorted(by_source.items())},
        "fits_area": len(nodes) <= gi.NODE_CAP and len(links) <= gi.REL_CAP,
    }
