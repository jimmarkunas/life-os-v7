"""Load the workspace graph: the made-up records into the test area, and the approved real sources (gate G2) into the real area.

  python tools/graph_workspace.py                    check the made-up records and print counts; nothing is sent
  python tools/graph_workspace.py --apply --live     on Oracle: load them into their own test area in AuraDB, then run the checks there
  python tools/graph_workspace.py --remove           say what a removal would do; nothing is sent
  python tools/graph_workspace.py --remove --apply --live     on Oracle: take the made-up records and the load number out of the test area
  python tools/graph_workspace.py --real             on Oracle: read the Personal sources on the G2 list and print counts per source,
                                                     kind and reason a row was left out, and each source as read, read and empty,
                                                     or unavailable with a fixed code; nothing is sent to AuraDB
  python tools/graph_workspace.py --real --apply --live --backup FILE    on Oracle: write every area to FILE (new, mode 0600),
                                                     then load the real area within its limits; a source never loaded may
                                                     be unavailable and is left out; the load is refused when a source with
                                                     records or links in the area is unavailable, partial or empty (they
                                                     would be hidden), or brings over 20 percent fewer of them, unless
                                                     --allow-drop is given
  python tools/graph_workspace.py --real --hide      say what hiding the real area would do; nothing is sent
  python tools/graph_workspace.py --real --hide --apply --live           on Oracle: hide every record and link of the real area;
                                                     nothing is deleted, and the next load shows them again

It never writes a served area, and never reads TGP. Output is counts, source labels, codes and true or false; never a
value. Exit codes: 0 done, 2 refused, 1 failed or a check is false."""

import argparse
import json
import os
import pathlib
import sys
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from lifeos.platform.gate.authorization_gate import Grant  # noqa: E402
from lifeos.platform.graph import graph_aura, graph_connected as gc, graph_index as gi  # noqa: E402
from lifeos.platform.graph import graph_workspace as gw, graph_workspace_read as gwr  # noqa: E402
from lifeos.platform.graph import graph_workspace_sources as gws  # noqa: E402
from lifeos.platform.graph.graph_sources import SourceError  # noqa: E402
from lifeos.sources.pipeline import graph_workspace_readers as gwn  # noqa: E402
from tools import graph_index_backup as backup  # noqa: E402

# The one delete, and its read-back. The area is written into the text: no argument can name another one.
_MARKED = "n.ns = 'gi4-fixture-v1' AND (n:WsLoad OR (n:WsRecord AND n.source STARTS WITH 'fixture:'))"
REMOVE = f"MATCH (n) WHERE {_MARKED} DETACH DELETE n"
LEFT = f"MATCH (n) WHERE {_MARKED} RETURN count(n) AS c"


class LoaderDriver(graph_aura.HttpDriver):
    """The transport that writes, used by this command only: the loader's fixed statements, the removal and the totals."""

    def __init__(self, uri, user, password, **kw):
        super().__init__(uri, user, password, read_only=True, **kw)
        self._allowed = gw.LOADER | gc.SYNC | {REMOVE, LEFT, gi.READ_TOTAL_NODES, gi.READ_TOTAL_RELS}


def remove(area):
    """Take out the marked made-up records and the load record of the test area. -> counts, read back."""
    if area.read_area(gw.NS_TEST)[2]:
        _refused("NAMESPACE_OCCUPIED")  # a link into another area would go with its record
    before = area.run(LEFT, "READ")[0]["c"]
    if before:
        area.run(REMOVE, "WRITE")
    left = area.run(LEFT, "READ")[0]["c"]
    return {"ns": gw.NS_TEST, "removed": before - left, "left": left}


def _refused(code):
    raise gi.Refused(code)


def sync_vectors(area, ns, search, *, embed=None, today=None):
    """Keep connected-search vectors in step with the just-loaded snapshot, when its existing switch is on."""
    if gc.way(search) != "vectors":
        return {"wanted": 0, "embedded": 0, "removed": 0}
    nodes, _, foreign = area.read_area(ns)
    if foreign:
        _refused("NAMESPACE_OCCUPIED")
    embed = embed or gc.Embedder(timeout=60)
    today = today or datetime.now(timezone.utc).date()
    return gc.sync(
        area.run,
        ns,
        nodes,
        gc.loader_vector_text,
        embed,
        today,
    )


def made_up_access(**tenants):
    """Made-up readers and grants, e.g. owner=("personal", "tgp"). Nothing here is a grant of the real gateway."""
    end = datetime.now(timezone.utc) + timedelta(days=1)

    def grant(name, tenant):
        principal = name if tenant == "personal" else f"{name}-{tenant}"
        return Grant(f"g-{principal}", principal, tenant, "none", gwr.TOOL, "test", ("read",), "none", end, False)

    return SimpleNamespace(
        clients=tuple({"id": n, "transport": "http", "facts": {"credential": n}} for n in tenants),
        grants=tuple(grant(n, t) for n, ts in tenants.items() for t in ts),
    )


def refused(call):
    try:
        call()
    except gi.Refused:
        return True
    return False


def checks(run):
    """{check: true or false} for the two attacks on every step: one key in three workspaces, and a reader who asks for more."""
    access = made_up_access(owner=("personal", "bytalos", "tgp"), partner=("bytalos",))
    sent = []

    def watched(text, mode, **params):
        sent.append(text)
        return run(text, mode, **params)

    def reader(name, want=None, **kw):
        return gwr.Reader(watched, gw.NS_TEST, "http", {"credential": name}, want, access=lambda: access, **kw)

    def spaces(rows):
        return {r["ws"] for r in rows}

    owner, partner, greedy = reader("owner"), reader("partner"), reader("partner", gw.WORKSPACES)
    key = gw.fixture()[0][0]["key"]
    person = {ws: f"{ws}/Person:{key}" for ws in gw.LIFE}
    company = {n["ws"]: gw.record_id(n) for n in gw.fixture()[0] if n["kind"] == "Company"}
    everyone = owner.search("Person")

    def names(r):
        return r.search("Person", "made-up")

    held = [spaces(r.cached("people", names)) for r in (owner, partner, greedy, reader("owner", ["TGP"]))]
    vector = [spaces(r.per_workspace(lambda ws: [{"ws": ws}])) for r in (owner, partner, greedy)]
    out = {
        "same_key_stays_three_records": len(everyone) == 3 and {r["key"] for r in everyone} == {key},
        "search": all(spaces(r.search(k)) <= {"Bytalos"} for r in (partner, greedy) for k in gw.KINDS),
        "path_inside": len(partner.path(person["Bytalos"], company["Bytalos"]) or ()) == 1,
        "path_never_crosses": all(owner.path(person[a], company[b]) is None for a in person for b in person if a != b),
        "path_hidden": all(r.path(person["Personal"], company["Personal"]) is None for r in (partner, greedy)),
        "count": owner.count("Person") == dict.fromkeys(gw.LIFE, 1)
        and all(r.count("Person") == {"Bytalos": 1} for r in (partner, greedy)),
        "cached": held == [set(gw.LIFE), {"Bytalos"}, {"Bytalos"}, {"TGP"}],
        "vector_and_analysis_scope": vector == [set(gw.LIFE), {"Bytalos"}, {"Bytalos"}],
        "build_is_apart": set(reader("owner", build=True).count("Page")) == {"Build"},
    }
    sent.clear()
    nobody, outside = reader("nobody"), reader("partner", ["Personal"])
    steps = (
        lambda r: r.search("Person"),
        lambda r: r.count("Person"),
        lambda r: r.path(person["Personal"], company["Personal"]),
        lambda r: r.cached("people", names),
        lambda r: r.per_workspace(lambda ws: sent.append(ws) or []),
    )
    out["refused_with_nothing_read"] = (
        all(refused(lambda r=r, s=s: s(r)) for r in (nobody, outside, reader("partner", build=True)) for s in steps)
        and not sent
    )
    return out


# ---------------------------------------------------------------------------------------------- the real area


READ, EMPTY = "read", "read, empty"
# The people table's own states -> ours. Only a source whose last run worked counts as read: a partial one is not read (its rows would hide earlier rows).
_PEOPLE_STATE = {"ok": None, "partial": "SOURCE_PARTIAL", "stale": "SOURCE_STALE"}
# The people table's sources on the G2 list, by the name the counts show. Memory is not on the list and is not read.
PEOPLE = {
    "contacts": "contacts",
    "linkedin": "LinkedIn",
    "gmail": "mail headers",
    "calendar": "calendar",
    "granola": "meeting notes",
}


# Jim, Dec 28 2026: use the LinkedIn export we hold, as a new one takes days. It is read however old it is, with its
# own date on every record and link from it. A failed, partial or empty read still stops, and no other source is eased.
OLD_OK = ("linkedin",)


def export_versions(links):
    """-> {LinkedIn label: the newest date its links carry}: a record only LinkedIn holds says as of then, not today."""
    out = {}
    for link in links:
        label, version = gws.stable_source(link.get("ref"), "")
        if label in gw.people_labels("drive") and version > out.get(label, ""):
            out[label] = version
    return out


def people_states(report):
    """The people table's report -> {source: read, read and empty, or unavailable:<code>} for the sources on the list."""
    out, by_source = {}, {row.get("source"): row for row in report if isinstance(row, dict)}
    for source, name in PEOPLE.items():
        row = by_source.get(source) or {}
        state = row.get("state")
        if state not in _PEOPLE_STATE:
            out[f"people: {name}"] = "unavailable:SOURCE_INCOMPLETE"
        elif _PEOPLE_STATE[state]:
            out[f"people: {name}"] = "unavailable:" + _PEOPLE_STATE[state]
        else:
            out[f"people: {name}"] = READ if isinstance(row.get("rows"), int) and row["rows"] > 0 else EMPTY
    return out


def career_result(nodes, links, excluded):
    """The Career Evidence reader always adds its job-search goal, so its rows alone do not say a row was read: the count
    of rows it loaded does. With none, nothing of it is real data and the source is read and empty."""
    if not excluded.get("career_rows_loaded"):
        return [], [], {"career evidence": EMPTY}
    return nodes, links, {"career evidence": READ}


def personal_readers(environ, now):
    """name -> (read, the source label a record takes when no link names one, the workspace it reads): the present
    Personal readers whose sources are on the G2 list. A read returns (nodes, links, {source: state}). The job-search
    reader is not called (its Job Ledger and Recruiter Outreach are not on the list); the people table's memory rows are
    refused by the gate. Each read is in this process only."""
    from tools import graph_index_sync as sync

    excluded, day = {}, now.date().isoformat()

    def goals():
        if not sync.configured_id("VISION_MASTER_PAGE_ID", environ):
            raise sync.graph_sources.SourceError("SOURCE_NOT_CONFIGURED")  # no quarter page: not empty, unavailable
        nodes, links = sync.jfm_records_live(environ, excluded, now, workspace_g2=True)
        if not any(n.get("kind") in ("Goal", "Task") for n in nodes):
            raise sync.graph_sources.SourceError(
                "SOURCE_NO_ISSUES"
            )  # a Jira that returns none is a fault, not a quiet day
        return nodes, links, {"goals, quarter pages and Jira tickets": READ}

    def people():
        people_sources = sync.graph_people_sources
        people_sources.use_hostinger_settings(sync.load_secrets({}, optional=people_sources.HOSTINGER_NAMES))
        central = now.replace(tzinfo=timezone.utc).astimezone(ZoneInfo("America/Chicago")).date().isoformat()
        nodes, links, report = sync.graph_people_jobs.table_people_records(
            central, excluded, only=tuple(PEOPLE), old_ok=OLD_OK
        )
        return nodes, links, people_states(report)

    return {
        "goals, quarter pages and Jira tickets": (goals, "jira:jfm", "Personal"),
        "people table": (people, "contacts:people2", "Personal"),
    }


def _code(error):
    """A fixed code for a failed read: a registered code a reader raised on purpose, else SOURCE_INCOMPLETE. An error's
    own text is never printed: it may hold a name."""
    text = str(error)
    if isinstance(error, (gi.Refused, SourceError)) and text in _registered():
        return text
    return "SOURCE_INCOMPLETE"


def _registered():
    from lifeos.platform import codes

    return codes.declared()[0]


# which status of the present readers answers each list item that has no reader of its own in graph_workspace_readers
PRESENT = {
    "goals and quarter pages": "goals, quarter pages and Jira tickets",
    "LinkedIn export": "people: LinkedIn",
    "calendar": "people: calendar",
    "contacts": "people: contacts",
    "mail headers only": "people: mail headers",
    "meeting notes": "people: meeting notes",
}


def approved(records, status, own, links=()):
    """Every item of the approved list with its state, record count and link count. A source that brings links and no
    records is read, not empty: its links are real rows."""
    out = {}
    for ws, items in gw.G2_LIST.items():
        out[ws] = {}
        for item, labels in items.items():
            count = sum(1 for r in records if r["ws"] == ws and r["source"] in labels)
            joined = sum(1 for e in links if e.get("ws") == ws and e.get("source") in labels)
            state = own.get((ws, item))
            if state is None and ws == "Personal":
                name = PRESENT.get(item, "")
                state = (
                    status.get(name)
                    or status.get(item)
                    or (status.get("people table") if name.startswith("people: ") else None)
                )
            state = state or "unavailable:SOURCE_INCOMPLETE"
            if state in (READ, EMPTY):
                state = READ if count or joined else EMPTY
            out[ws][item] = {"state": state, "records": count, "links": joined}
    return out


DROP_LIMIT = (
    0.2  # a read source that brings more than this share fewer records or links than the area holds stops a load
)


def load_stop(have_nodes, have_links, records, links, items, allow_drop=False):
    """-> the refusal code for a live load, or None. A load hides what it does not carry, so for each list item it
    compares the active records and links the area holds for that item's sources with what this load brings:
    - a source that cannot be read now (unavailable or partial) and holds any record or link in the area stops it;
    - so does one that came back empty, since an empty read would hide all of its earlier rows;
    - one that brings more than 20 percent fewer records or links stops it unless `allow_drop` is set.
    A source never loaded holds nothing in the area and is simply left out."""

    def held(rows, ws, labels):
        return sum(1 for r in rows if not r.get("suppressed") and r.get("ws") == ws and r.get("source") in labels)

    for ws, found in items.items():
        for item, entry in found.items():
            labels = gw.G2_LIST[ws][item]
            area = (held(have_nodes.values(), ws, labels), held(have_links.values(), ws, labels))
            if not any(area):
                continue
            if entry["state"] != READ:
                return "SOURCE_INCOMPLETE"  # unavailable, partial or empty: its rows in the area would be hidden
            now = (held(records, ws, labels), held(links, ws, labels))
            if not allow_drop and any(n < a * (1 - DROP_LIMIT) for n, a in zip(now, area, strict=True)):
                return "SOURCE_DROPPED"
    return None


def _whole_sources(records, links, rejected, states):
    """The people table keeps the last rows of a source that failed, is stale or came in part: those rows stay out."""
    from lifeos.platform.graph.graph_people_sources import PREFIX

    labels = {
        label
        for source, name in PEOPLE.items()
        if states.get(f"people: {name}", READ) not in (READ, EMPTY)
        for label in gw.people_labels(PREFIX[source])
    }
    kept = [row for row in records if row["source"] not in labels]
    ids = {gw.record_id(row) for row in kept}
    links = [e for e in links if e["source"] not in labels and e["src"] in ids and e["dst"] in ids]
    return kept, links, rejected


def real_rows(readers, day, more=None):
    """Read each source and turn it into rows. Each source is read with rows, read and empty, or unavailable with a fixed
    code; one reader may report several sources.
    -> (records, links, rejected rows, records merged, {source: state}, {(workspace, item): state})."""
    batches, status, own = [], {}, {}
    for name, (read, fallback, workspace) in readers.items():
        try:
            nodes, links, states = read()
        except (Exception, SystemExit) as error:  # the secret reader stops with SystemExit
            status[name] = "unavailable:" + _code(error)
            continue
        if not isinstance(states, dict) or not states:
            status[name] = "unavailable:SOURCE_INCOMPLETE"
            continue
        status.update(states)
        if nodes and any(state in (READ, EMPTY) for state in states.values()):  # else the reader read nothing whole
            made = gws.from_reader_output(
                nodes,
                links,
                workspace=workspace,
                source=fallback,
                source_version=day,
                versions_by_source=export_versions(links),
            )
            batches.append(_whole_sources(*made, states))
    for (ws, item), read in (more or {}).items():
        try:
            nodes, links, left = read()
        except (Exception, SystemExit) as error:
            own[ws, item] = "unavailable:" + _code(error)
            continue
        made, made_links, rejected = gws.from_source_rows(nodes, links)
        batches.append((made, made_links, left + rejected))
        own[ws, item] = READ if made else EMPTY
    return (*gws.combine(batches), status, own)


def _load(names, optional=None):
    from tools.graph_index_sync import load_secrets

    return load_secrets(names, optional=optional)


def _login():
    from tools.graph_index_sync import NAMES, load_secrets

    secrets = load_secrets(NAMES)
    return secrets["uri"], secrets["user"], secrets["pw"]


def snapshot(served, area):
    """Every served area and pilot (as the backup tool reads them) and both workspace areas, hidden rows too."""
    out = backup.snapshot_all(served)
    out["workspace_areas"] = {}
    for ns in (gw.NS_TEST, gw.NS_REAL):
        nodes, links, foreign = area.read_area(ns)
        out["workspace_areas"][ns] = {
            "records": [nodes[k] for k in sorted(nodes)],
            "links": [links[k] for k in sorted(links)],
            "foreign": foreign,
        }
    return out


def _in_repository(path):
    """True when a path would land inside this repository: a backup holds the real rows and never goes where git can see it."""
    root, target = pathlib.Path(__file__).resolve().parents[1], pathlib.Path(path).resolve()
    return root in (target, *target.parents) or any((p / ".git").exists() for p in target.parents)  # any checkout


def _back_up(args, out, area, served):
    """Before a live write to the real area: write a new backup file of every area first. -> (area, served)."""
    if area is None:
        from tools.graph_index_sync import live_parts

        area, served = gw.AuraArea(LoaderDriver(*_login())), live_parts(read_only=True)[0]
    saved = snapshot(served, area)
    try:
        digest = backup.write_backup(args.backup, saved)
    except (OSError, ValueError):
        _refused("BACKUP_NOT_DURABLE")
    areas = {ns: [len(v["records"]), len(v["links"])] for ns, v in saved["workspace_areas"].items()}
    out(json.dumps({"mode": "backup", "sha256": digest, "counts": {**backup.counts(saved), **areas}}))
    return area, served


def real(args, out, area=None, readers=None, served=None, environ=None, now=None, more=None):
    live = args.apply and args.live
    if live and not args.backup:
        _refused("BACKUP_REQUIRED")
    if live and (os.path.exists(args.backup) or _in_repository(args.backup)):
        _refused("BACKUP_NOT_DURABLE")  # the backup is always a new file, outside the repository
    if args.hide:
        out(json.dumps({"mode": "dry-run", "action": "hide", "ns": gw.NS_REAL, "deleted": 0}))
        if not live:
            return 0
        area, served = _back_up(args, out, area, served)  # hide too: what it removes can be put back from the file
        out(json.dumps({"mode": "live", "action": "hide", **gw.hide(area)}))
        return 0
    if now is None:
        now = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
    environ = os.environ if environ is None else environ
    named = {}  # commitments switch on: the person each commitment's words seem to name
    if more is None:
        from tools import graph_index_sync as sync

        more = (
            {} if readers else gwn.readers(environ, now, _load, named, jira_factory=sync.Jira)
        )  # made-up readers bring no live ones
    readers = readers or personal_readers(environ, now)
    records, links, rejected, merged, status, own = real_rows(readers, now.date().isoformat(), more)
    links += gwn.link_people(records, named)
    waiting = {ws: [name for name, labels in items.items() if not labels] for ws, items in gw.G2_LIST.items()}
    out(
        json.dumps(
            {
                "mode": "dry-run",
                "action": "load",
                "ns": gw.NS_REAL,
                "approval": gw.G2_APPROVAL,
                "sources": status,
                "approved_sources": approved(records, status, own, links),
                "on_the_list_without_a_reader": waiting,
                **gws.counts(records, links, rejected, merged),
            }
        )
    )
    if not live:
        return 0
    missing = any(state not in (READ, EMPTY) for state in [*status.values(), *own.values()])
    if missing and not records:
        _refused("SOURCE_INCOMPLETE")  # nothing could be read
    area, served = _back_up(args, out, area, served)
    have_nodes, have_links, _ = area.read_area(gw.NS_REAL)
    stop = load_stop(
        have_nodes,
        have_links,
        records,
        links,
        approved(records, status, own, links),
        getattr(args, "allow_drop", False),
    )
    if stop:
        _refused(stop)  # the load would hide records or links of a source it cannot read whole now
    loaded = gw.apply(area, gw.NS_REAL, records, links)
    vectors = sync_vectors(area, gw.NS_REAL, environ.get("GRAPH_SEARCH", "off"))
    out(json.dumps({"mode": "live", "action": "load", **loaded, "vectors": vectors}))
    return 0


def main(argv=None, out=print, area=None, reads=None, readers=None, served=None, environ=None, now=None, more=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--live", action="store_true")
    which = parser.add_mutually_exclusive_group()
    which.add_argument("--remove", action="store_true")
    which.add_argument("--real", action="store_true")
    parser.add_argument("--hide", action="store_true")
    parser.add_argument("--allow-drop", action="store_true", help="load even when a source brings over 20%% fewer rows")
    parser.add_argument("--backup")
    args = parser.parse_args(argv)
    if args.hide and not args.real:
        parser.error("--hide is for the real area: add --real")
    try:
        if args.real:
            return real(args, out, area, readers, served, environ, now, more)
        nodes, links = gw.validate_all(*gw.fixture())
        action = "remove" if args.remove else "load"
        out(
            json.dumps(
                {
                    "mode": "dry-run",
                    "action": action,
                    "ns": gw.NS_TEST,
                    **gws.counts(list(nodes.values()), list(links.values())),
                }
            )
        )
        if not (args.apply and args.live):
            return 0
        if area is None:
            login = _login()
            area, reads = gw.AuraArea(LoaderDriver(*login)), gw.AuraArea(gwr.Driver(*login)).run
        if args.remove:
            result = remove(area)
            out(json.dumps({"mode": "live", **result}))
            return 0 if not result["left"] else 1
        out(json.dumps({"mode": "live", **gw.apply(area, gw.NS_TEST, *gw.fixture())}))
        result = checks(reads or area.run)
        out(json.dumps({"mode": "checks", **result}))
        return 0 if all(result.values()) else 1
    except gi.Refused as error:
        out(json.dumps({"refused": str(error)}))
        return 2
    except (gi.Failed, gi.Unserved, graph_aura.AuraHttpError) as error:
        out(json.dumps({"failed": str(error)}))
        return 1
    except Exception as error:  # noqa: BLE001  only the kind of fault is printed: its text may hold a row
        out(json.dumps({"failed": "UNEXPECTED:" + type(error).__name__}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
