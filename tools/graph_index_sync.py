"""Fill the derived Aura relationship index. Dry run by default; the synthetic fixture unless `--source real` is given.

  python tools/graph_index_sync.py                       plan only, against an empty in-memory graph (nothing is sent anywhere)
  python tools/graph_index_sync.py --apply               apply to the in-memory graph and checkpoint (--times N repeats it)
  python tools/graph_index_sync.py --apply --live        the one additive write of the fixture to Aura namespace gi1-fixture-v1
  python tools/graph_index_sync.py --readback --live     read-only: the live namespace equals its source or checkpoint, pilot data unchanged
  python tools/graph_index_sync.py --rebuild             wipe and rebuild the in-memory graph only (refused with --live: no live delete)
  python tools/graph_index_sync.py --source real --preview               read Jira and GitHub and print COUNTS only; no Aura, no checkpoint
  python tools/graph_index_sync.py --source repo --preview               read only this repo's files (agents, tools, hosts, decisions) and print COUNTS; never live
  python tools/graph_index_sync.py --source real --apply --live --ns build   the recurring load into build-v1: architecture records only (agents, tools,
                                                         hosts, decisions, sources), never a ticket, pull request, proof or requirement; --ns prod loads only the personal
                                                         (non-build) records into gi3-prod-v1; needs GI3_PROD_LOAD_APPROVED=1 in this run's environment
  python tools/graph_index_sync.py --source real --apply --live --ns both    on demand only: the same records into build-v1 and then the never-served twin gi3-rebuild-v1, which prints the rebuild proof

A remote write needs both --apply and --live, and a real load also needs that environment value (the value alone authorizes nothing: Jim's
approval is on the ticket). Live runs happen on Oracle, as the host user that reads the Bitwarden project, with `pymysql` importable
(the gateway release carries one under vendor/); Aura is reached over HTTPS with the standard library. Output is counts, booleans and
16-character checksums; never a credential, host, id or text. Exit codes: 0 done, 2 refused before any write, 1 failed."""

import argparse
from datetime import datetime, timezone
import json
import os
import pathlib
import subprocess
import sys
from zoneinfo import ZoneInfo

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
# The gateway release carries the database driver in vendor/ (a repo checkout has it installed instead). It goes on the path
# here, before any source is read, because the LinkedIn reader needs it before the Aura client is built.
if (ROOT / "vendor").is_dir() and str(ROOT / "vendor") not in sys.path:
    sys.path.append(str(ROOT / "vendor"))

from lifeos.platform.graph import (
    graph_aura,
    graph_career_sources,
    graph_index as gi,
    graph_jfm_sources,
    graph_life_live,
    graph_notion_sources,
    graph_people_sources,
    graph_repo_sources,
    graph_sources,
)
from lifeos.platform.jira.jira import Jira, JiraError  # noqa: E402
from lifeos.platform.notion.notion_adapter import Client as Notion, NotionError  # noqa: E402
from lifeos.sources.pipeline import graph_notes  # noqa: E402
from lifeos.platform.notion.notion_ids import configured_id  # noqa: E402

NAMES = {
    "uri": "lifeos/edge/NEO4J_AURA_FREE_URI",
    "user": "lifeos/edge/NEO4J_AURA_FREE_USERNAME",
    "pw": "lifeos/edge/NEO4J_AURA_FREE_PASSWORD",
    "host": "lifeos/edge/CKPT_DB_HOST",
    "name": "lifeos/edge/CKPT_DB_NAME",
    "user_db": "lifeos/edge/CKPT_DB_USER",
    "password": "lifeos/edge/CKPT_DB_PASSWORD",
}
SOURCE_NAMES = {"notion_token": "lifeos/edge/NOTION_READONLY_TOKEN"}
JIRA_NAMES = {
    "jira_token": "LIFEOS-OpenClaw-Jira",
    "jira_email": "openclaw/jira/email",
}  # read from Bitwarden by name, as the other secrets are


def load_secrets(names, env_file="~/.config/bws/openclaw.env", optional=None):
    """Oracle only: the machine-account token is read from its file into this process, `bws` lists the project, and only the named values are kept."""
    token = ""
    for line in open(os.path.expanduser(env_file)):
        line = line.strip().removeprefix("export ")
        if line.startswith("BWS_ACCESS_TOKEN="):
            token = line.split("=", 1)[1].strip().strip("'\"")
    done = subprocess.run(
        ["bws", "secret", "list", "-o", "json"],
        env={"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": "/tmp", "BWS_ACCESS_TOKEN": token},
        capture_output=True,
        text=True,
        timeout=30,
    )
    if done.returncode:
        raise SystemExit("bws_list_failed")
    by = {r["key"]: r.get("value") for r in json.loads(done.stdout)}
    if not all(by.get(n) for n in names.values()):
        raise SystemExit("secret_missing")
    out = {k: by[v] for k, v in names.items()}
    out.update(
        {k: by[v] for k, v in (optional or {}).items() if by.get(v)}
    )  # an optional secret that is missing is simply absent
    return out


def live_parts(read_only=False, allow_delete=False):
    secrets = load_secrets(NAMES)
    driver = graph_aura.HttpDriver(
        secrets["uri"], secrets["user"], secrets["pw"], read_only=read_only, allow_delete=allow_delete
    )
    config = {
        "host": secrets["host"],
        "name": secrets["name"],
        "user": secrets["user_db"],
        "password": secrets["password"],
    }
    vendor = ROOT / "vendor"  # the gateway release carries the driver there; a repo checkout has it installed instead
    if vendor.is_dir() and str(vendor) not in sys.path:
        sys.path.append(str(vendor))
    store = gi.CheckpointStore(gi.connect_checkpoint(config))
    store.ensure_table()
    return gi.AuraClient(driver), store


def real_records_live(environ):
    """The architecture records: the two Notion registries (both required; one missing is SOURCE_INCOMPLETE) and this repository's files.
    Jira tickets, pull requests, proofs and requirements are not replicated here; Jira and GitHub answer those questions directly."""
    secrets = load_secrets(SOURCE_NAMES)
    notion = Notion(
        {"NOTION_READONLY_TOKEN": secrets["notion_token"]},
        token_name="NOTION_READONLY_TOKEN",
        allow_missing_source=True,
    )
    excluded = {}
    today = utc_now().date().isoformat()
    # both Notion registries are required: a load without either would suppress the agents and tools an earlier load held
    directory, registry = (configured_id(n, environ) for n in ("AGENT_DIRECTORY_SOURCE", "SOFTWARE_REGISTRY_SOURCE"))
    excluded["notion_registries_configured"] = int(bool(directory)) + int(bool(registry))
    if not (directory and registry):
        raise graph_sources.SourceError("SOURCE_INCOMPLETE")
    try:
        nodes, edges = graph_notion_sources.notion_records(
            graph_sources.requirement_rows(notion.query_data_source, directory),
            graph_sources.requirement_rows(notion.query_data_source, registry),
            today,
            excluded,
        )
    except NotionError:
        raise graph_sources.SourceError("SOURCE_INCOMPLETE") from None
    repo_nodes, repo_edges = graph_repo_sources.repo_records(ROOT, today, excluded)
    return (
        [*nodes, *repo_nodes],
        [*edges, *repo_edges],
        excluded,
    )  # one namespace holds both: a load of only one would suppress the other


def emit(**kv):
    print(json.dumps(kv, sort_keys=True))


def utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


NAMESPACES = {
    "fixture": (gi.NS_FIXTURE,),
    "prod": (gi.NS_PROD,),  # the personal graph: the real records that are not build kinds
    "rebuild": (gi.NS_REBUILD,),
    "build": (gi.NS_BUILD,),  # the recurring load: architecture records into the build area, no twin write
    "both": (gi.NS_BUILD, gi.NS_REBUILD),  # on demand: the same records into the twin too, for the rebuild proof
}


def life_records_live(environ, excluded, now):
    """The personal job-search records (Job Ledger, Recruiter Outreach, personal calendar, Career Evidence). Each source is optional: no id or no gateway key leaves it out, counted."""
    secrets = load_secrets({"notion_token": SOURCE_NAMES["notion_token"]})
    notion = Notion(
        {"NOTION_READONLY_TOKEN": secrets["notion_token"]},
        token_name="NOTION_READONLY_TOKEN",
        allow_missing_source=True,
    )
    ledger, outreach = (configured_id(n, environ) for n in ("JOB_LEDGER_SOURCE", "RECRUITER_OUTREACH_SOURCE"))
    read = graph_life_live.gateway_read((environ.get("LIFEOS_GATEWAY_KEY") or "").strip())
    pipeline = configured_id("HIRING_PIPELINE_PAGE_ID", environ)  # optional: the opportunity pages' verified recruiters
    notes = (lambda: graph_notes.read_notes(notion, pipeline, excluded)) if pipeline else None
    career = configured_id("CAREER_EVIDENCE_SOURCE", environ)  # optional: the reviewed Career Evidence rows
    try:
        nodes, edges = graph_life_live.live_life_records(
            notion.query_data_source,
            ledger,
            outreach,
            read,
            now.date().isoformat(),
            now,
            excluded,
            notes,
            lambda rows: graph_notes.ledger_rounds(notion, rows, excluded),
        )
        career_nodes, career_edges = graph_career_sources.live_career_records(
            notion.query_data_source, career, now.date().isoformat(), excluded
        )
    except NotionError:
        raise graph_sources.SourceError("SOURCE_INCOMPLETE") from None
    merged = {gi.node_id(n): n for n in career_nodes}
    merged.update(
        {gi.node_id(n): n for n in nodes}
    )  # a company or the goal both sources hold is one node; the job-search name stands
    return sorted(merged.values(), key=gi.node_id), [*edges, *career_edges]


def quarter_pages(notion, parent):
    """-> [(page id, title)] of the child pages of Vision Master (the quarter pages), or None when that page is not configured. Titles stay in this process."""
    if not parent:
        return None
    out, cursor = [], None
    for _ in range(graph_sources.NOTION_PAGES):
        reply = notion.call(
            "GET", f"/blocks/{parent}/children?page_size=100" + (f"&start_cursor={cursor}" if cursor else "")
        )
        results = reply.get("results") if isinstance(reply, dict) else None
        if not isinstance(results, list):
            raise graph_sources.SourceError("SOURCE_INCOMPLETE")
        out += [
            (b["id"], (b.get("child_page") or {}).get("title") or "")
            for b in results
            if isinstance(b, dict) and b.get("type") == "child_page" and isinstance(b.get("id"), str)
        ]
        cursor = reply.get("next_cursor")
        if not (reply.get("has_more") and cursor):
            return out
    raise graph_sources.SourceError("SOURCE_INCOMPLETE")


def jfm_records_live(environ, excluded, now):
    """JFM goals and tasks (read-only Jira, credential by name from Bitwarden) and the Notion quarter pages they link to. Any failed read is SOURCE_INCOMPLETE: nothing partial is loaded."""
    secrets = load_secrets({**SOURCE_NAMES, **JIRA_NAMES})
    notion = Notion(
        {"NOTION_READONLY_TOKEN": secrets["notion_token"]},
        token_name="NOTION_READONLY_TOKEN",
        allow_missing_source=True,
    )
    try:
        jira = Jira((environ.get("JIRA_BASE_URL") or "").strip(), secrets["jira_email"], secrets["jira_token"])
        pages = quarter_pages(notion, configured_id("VISION_MASTER_PAGE_ID", environ))
        return graph_jfm_sources.jfm_records(jira, now.date().isoformat(), excluded, pages)
    except (JiraError, NotionError):
        raise graph_sources.SourceError("SOURCE_INCOMPLETE") from None


def main(argv=None, client=None, store=None, now=utc_now, records=None, environ=None, life=None, jfm=None):
    environ = os.environ if environ is None else environ
    ap = argparse.ArgumentParser(prog="graph_index_sync")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--readback", action="store_true")
    ap.add_argument("--rebuild", action="store_true")
    ap.add_argument("--preview", action="store_true")
    ap.add_argument("--source", choices=("fixture", "real", "repo"), default="fixture")
    ap.add_argument("--ns", choices=tuple(NAMESPACES), default=None)
    ap.add_argument("--times", type=int, default=1)
    ap.add_argument(
        "--people-file",
        default=None,
        help="private JSON-lines people rows (outside the repository); the personal graph only",
    )
    ap.add_argument(
        "--inbox-file",
        default=None,
        help="private run state: item keys already sent, and this run's new Agent Inbox items",
    )
    args = ap.parse_args(argv)
    real = args.source in ("real", "repo")
    args.ns = args.ns or ("prod" if real else "fixture")
    out = emit
    refused = None
    if args.live and not (args.apply or args.readback):
        refused = "LIVE_NEEDS_APPLY_OR_READBACK"
    elif args.live and args.rebuild:
        refused = "NO_LIVE_DELETE"
    elif args.readback and not args.live:
        refused = "READBACK_IS_LIVE"
    elif args.source == "repo" and (args.live or args.readback):
        refused = "REPO_SOURCE_NOT_LIVE"  # the repo records alone would suppress every Jira, GitHub and requirement record in the namespace
    elif args.preview and (not real or args.apply or args.readback or args.live):
        refused = "PREVIEW_IS_REAL_AND_READ_ONLY"
    elif (args.ns == "fixture") == real:
        refused = "SOURCE_AND_NAMESPACE_DISAGREE"
    elif real and args.apply and args.live and environ.get("GI3_PROD_LOAD_APPROVED") != "1":
        refused = "REAL_LOAD_NOT_APPROVED"
    if refused:
        out(refused=refused)
        return 2
    try:
        if args.source == "repo":
            excluded = {}
            nodes, edges = graph_repo_sources.repo_records(ROOT, now().date().isoformat(), excluded)
        elif real:
            nodes, edges, excluded = records() if records else real_records_live(environ)
        else:
            (nodes, edges), excluded = gi.fixture(), {}
        if args.preview:
            gi.validate_all(nodes, edges)
            out(mode="preview", **graph_sources.preview(nodes, edges, excluded))
            return 0
        if real and args.ns != "prod":
            before = len(nodes)
            nodes, edges = gi.architecture_records(nodes, edges)
            excluded["routine_records_dropped"] = before - len(nodes)
        if real and args.ns == "prod":
            nodes, edges = gi.personal_records(nodes, edges)
            if life or (
                args.source == "real" and not records
            ):  # the injected `records` of a test carry no live sources
                life_nodes, life_edges = (life or life_records_live)(environ, excluded, now())
                nodes, edges = [*nodes, *life_nodes], [*edges, *life_edges]
            if jfm or (args.source == "real" and not records):  # JFM is one additive source beside the others
                jfm_nodes, jfm_edges = (jfm or jfm_records_live)(environ, excluded, now())
                nodes, edges = [*nodes, *jfm_nodes], [*edges, *jfm_edges]
        if args.people_file and not (real and args.source == "real" and args.ns == "prod" and not records):
            if not (real and args.ns == "prod"):
                out(refused="PEOPLE_FILE_NEEDS_THE_PERSONAL_GRAPH")
                return 2
            counts, proposals, info = {}, [], {}
            p_nodes, p_edges, people = graph_people_sources.people_records(
                graph_people_sources.load_rows(args.people_file), now().date().isoformat(), counts, proposals, info
            )
            have = {gi.node_id(n) for n in nodes}
            nodes = [
                *nodes,
                *(n for n in p_nodes if gi.node_id(n) not in have),
            ]  # a node an earlier source holds keeps its own name
            edges = [*edges, *p_edges]
            if (
                args.inbox_file
            ):  # private run state: the item keys already sent in; this run's new items go back in the same file
                state = (
                    json.loads(open(args.inbox_file).read())
                    if os.path.exists(args.inbox_file)
                    else {"seen": [], "items": []}
                )
                state["items"] = graph_people_sources.suggestions(
                    proposals, info, now().date().isoformat(), state["seen"]
                )
                state["seen"] += [i["key"] for i in state["items"]]
                open(args.inbox_file, "w").write(json.dumps(state))
                counts["inbox_items"] = len(state["items"])
            out(mode="people", **counts, people=len(people))
        elif real and args.source == "real" and args.ns == "prod" and not records:
            read = graph_life_live.gateway_read((environ.get("LIFEOS_GATEWAY_KEY") or "").strip())
            if (
                environ is os.environ
            ):  # the LinkedIn reader opens the Hostinger tunnel from these, in this process only; absent means DEGRADED
                graph_people_sources.use_hostinger_settings(
                    load_secrets({}, optional=graph_people_sources.HOSTINGER_NAMES)
                )
            local_rows = graph_people_sources.load_rows(args.people_file) if args.people_file else ()
            p_nodes, p_edges = graph_people_sources.live_people_records(
                read,
                now().replace(tzinfo=timezone.utc).astimezone(ZoneInfo("America/Chicago")).date().isoformat(),
                excluded,
                additional_rows=local_rows,
                additional_sources=("contacts",) if args.people_file else (),
            )
            have = {gi.node_id(n) for n in nodes}
            nodes = [*nodes, *(n for n in p_nodes if gi.node_id(n) not in have)]
            edges = [*edges, *p_edges]
            out(
                mode="people-sources",
                gmail_messages=excluded.get("people_gmail_messages", 0),
                gmail_rows=excluded.get("people_gmail_rows", 0),
                gmail_unavailable=excluded.get("people_gmail_unavailable", 0),
                gmail_partial=excluded.get("people_gmail_partial", 0),
                gmail_covered_days=excluded.get("people_gmail_covered_days", 0),
                gmail_people=excluded.get("people_from_gmail", 0),
                calendar_events=excluded.get("people_calendar_events", 0),
                calendar_rows=excluded.get("people_calendar_rows", 0),
                calendar_people=excluded.get("people_from_calendar", 0),
                calendar_unavailable=excluded.get("people_calendar_unavailable", 0),
                granola_meetings=excluded.get("people_granola_meetings", 0),
                granola_rows=excluded.get("people_granola_rows", 0),
                granola_people=excluded.get("people_from_granola", 0),
                granola_unavailable=excluded.get("people_granola_unavailable", 0),
                memory_items=excluded.get("people_memory_items", 0),
                memory_rows=excluded.get("people_memory_rows", 0),
                memory_people=excluded.get("people_from_memory", 0),
                memory_unavailable=excluded.get("people_memory_unavailable", 0),
                contacts_people=excluded.get("people_from_contacts", 0),
                contacts_rows=excluded.get("people_contacts_rows", 0),
                contacts_unavailable=excluded.get("people_contacts_unavailable", 0),
                linkedin_people=excluded.get("people_from_linkedin", 0),
                linkedin_rows=excluded.get("people_linkedin_rows", 0),
                linkedin_unavailable=excluded.get("people_linkedin_unavailable", 0),
                linkedin_degraded=excluded.get("people_linkedin_degraded", 0),
                gmail_reason=excluded.get("people_gmail_reason", "") + ":" + excluded.get("people_gmail_error", ""),
                calendar_reason=excluded.get("people_calendar_reason", "")
                + ":"
                + excluded.get("people_calendar_error", ""),
                granola_reason=excluded.get("people_granola_reason", "")
                + ":"
                + excluded.get("people_granola_error", ""),
                memory_reason=excluded.get("people_memory_reason", "") + ":" + excluded.get("people_memory_error", ""),
                linkedin_reason=excluded.get("people_linkedin_reason", "")
                + ":"
                + excluded.get("people_linkedin_error", ""),
                contacts_reason="no_mac_stream" if excluded.get("people_contacts_unavailable") else "",
                linkedin_status=excluded.get("people_linkedin_status", "LinkedIn last updated unknown"),
            )
        if args.live:
            client, store = (client, store) if client else live_parts()
        else:
            client, store = client or gi.MemoryClient(), store or gi.MemoryStore()
        if (
            args.source == "real" and args.ns == "prod"
        ):  # a refresh without the private file keeps the people the graph holds
            kept = graph_people_sources.carry(*client.read_namespace(NAMESPACES["prod"][0])[:2])
            nodes, edges = [*nodes, *kept[0]], [*edges, *kept[1]]
        spaces = NAMESPACES[args.ns]
        if args.readback:
            return readback(client, store, spaces[0], nodes, edges, now(), out, real)
        if args.rebuild:
            for ns in spaces:
                client.wipe(ns)
            args.apply = True
        if not args.apply:
            desired_nodes, desired_edges = gi.validate_all(nodes, edges)
            for ns in spaces:
                existing_nodes, existing_edges, _ = client.read_namespace(ns)
                node_rows, edge_rows = gi.plan(existing_nodes, existing_edges, desired_nodes, desired_edges)
                out(mode="dry-run", ns=ns, would_write_nodes=len(node_rows), would_write_edges=len(edge_rows))
            return 0
        done = []
        for _ in range(max(1, args.times)):
            for ns in spaces:
                result = gi.apply(client, store, ns, nodes, edges, now(), live=args.live)
                done.append(result)
                out(mode="live" if args.live else "memory", **result)
        if len(spaces) == 2:
            build_run, twin_run = done[0], done[1]
            out(
                mode="rebuild-proof",
                active_parity=build_run["membership16"] == twin_run["membership16"]
                and build_run["active_nodes"] == twin_run["active_nodes"]
                and build_run["active_edges"] == twin_run["active_edges"],
                physical_nodes_differ=build_run["nodes"] - twin_run["nodes"],
                physical_edges_differ=build_run["edges"] - twin_run["edges"],
            )  # the proof is the active records this run wrote (provenance included); suppressed history is reported, never part of the pass
        return 0
    except gi.Refused as error:
        out(refused=str(error))
        return 2
    except graph_sources.SourceError as error:
        out(refused=str(error))
        return 2
    except (gi.Failed, graph_aura.AuraHttpError) as error:
        out(failed=str(error))
        return 1


def readback(client, store, ns, nodes, edges, now, out, real=False):
    """No write: the namespace equals its source (the fixture) or its checkpoint (real data moves), the checkpoint serves it,
    and the pilot data matches its baseline."""
    live_nodes, live_edges, foreign = client.read_namespace(ns)
    row = store.latest(ns)
    if real:
        equal = bool(row) and not foreign and row["checksum"] == gi.checksum(live_nodes, live_edges)
    else:
        desired_nodes, desired_edges = gi.validate_all(nodes, edges)
        equal = (live_nodes, live_edges) == (desired_nodes, desired_edges) and not foreign
    try:
        served_nodes, served_edges = gi.serve(client, store, ns, now)
        served = len(served_nodes) == counts_of(live_nodes, live_edges)["active_nodes"] and len(served_edges) <= len(
            live_edges
        )
    except gi.Unserved as error:
        served = str(error)
    pilot = client.pilot_state() if hasattr(client, "pilot_state") else None
    pilot_unchanged = pilot == gi.PILOT_BASELINE if pilot is not None else None
    out(
        mode="readback",
        ns=ns,
        equals_source=equal,
        foreign=foreign,
        under_caps=len(live_nodes) < gi.NODE_CAP and len(live_edges) < gi.REL_CAP,
        **counts_of(live_nodes, live_edges),
        checksum16=gi.checksum(live_nodes, live_edges)[:16],
        served=served,
        checkpoint_generation=row["generation"] if row else None,
        checkpoint_status=row["status"] if row else None,
        pilot_unchanged=pilot_unchanged,
        pilot=pilot,
    )
    return 0 if equal and served is True and pilot_unchanged is not False else 1


def counts_of(nodes, edges):
    return gi.counts(nodes, edges)


if __name__ == "__main__":
    sys.exit(main())
