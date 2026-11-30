"""Fill the derived Aura relationship index. Dry run by default; the synthetic fixture unless `--source real` is given.

  python tools/graph_index_sync.py                       plan only, against an empty in-memory graph (nothing is sent anywhere)
  python tools/graph_index_sync.py --apply               apply to the in-memory graph and checkpoint (--times N repeats it)
  python tools/graph_index_sync.py --apply --live        the one additive write of the fixture to Aura namespace gi1-fixture-v1
  python tools/graph_index_sync.py --readback --live     read-only: the live namespace equals its source or checkpoint, pilot data unchanged
  python tools/graph_index_sync.py --rebuild             wipe and rebuild the in-memory graph only (refused with --live: no live delete)
  python tools/graph_index_sync.py --source real --preview               read Jira and GitHub and print COUNTS only; no Aura, no checkpoint
  python tools/graph_index_sync.py --source repo --preview               read only this repo's files (agents, tools, hosts, decisions) and print COUNTS; never live
  python tools/graph_index_sync.py --source real --apply --live --ns both   the real additive load into build-v1, then the same records
                                                         into gi3-rebuild-v1 (never served); --ns prod loads only the personal (non-build) records into gi3-prod-v1; needs GI3_PROD_LOAD_APPROVED=1 in this run's environment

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
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from lifeos.platform import (  # noqa: E402
    graph_aura,
    graph_index as gi,
    graph_life_live,
    graph_notion_sources,
    graph_repo_sources,
    graph_sources,
)
from lifeos.platform.jira import Jira  # noqa: E402
from lifeos.platform.notion_client import Client as Notion, NotionError  # noqa: E402
from lifeos.platform.notion_ids import configured_id  # noqa: E402

NAMES = {
    "uri": "lifeos/edge/NEO4J_AURA_FREE_URI",
    "user": "lifeos/edge/NEO4J_AURA_FREE_USERNAME",
    "pw": "lifeos/edge/NEO4J_AURA_FREE_PASSWORD",
    "host": "lifeos/edge/CKPT_DB_HOST",
    "name": "lifeos/edge/CKPT_DB_NAME",
    "user_db": "lifeos/edge/CKPT_DB_USER",
    "password": "lifeos/edge/CKPT_DB_PASSWORD",
}
JIRA_NAMES = {"jira_token": "LIFEOS-OpenClaw-Jira", "jira_email": "openclaw/jira/email"}
SOURCE_NAMES = {**JIRA_NAMES, "notion_token": "lifeos/edge/NOTION_READONLY_TOKEN"}


GITHUB_TOKEN_NAME = "lifeos/edge/GITHUB_READ_TOKEN"  # optional: with it the pull-request read is an authenticated caller (5,000 calls an hour)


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


def live_parts():
    secrets = load_secrets(NAMES)
    driver = graph_aura.HttpDriver(secrets["uri"], secrets["user"], secrets["pw"], read_only=False)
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
    """Read Jira, the repository's pull requests and the requirements database; ids and status words only leave graph_sources."""
    secrets = load_secrets(SOURCE_NAMES, optional={"github_token": GITHUB_TOKEN_NAME})
    base = (environ.get("JIRA_BASE_URL") or "").strip()
    jira = Jira(base, secrets["jira_email"], secrets["jira_token"])
    source = configured_id("PRODUCT_REQUIREMENTS_SOURCE", environ)
    if not source:
        raise graph_sources.SourceError("SOURCE_INCOMPLETE")  # a load without the requirements list would be partial
    notion = Notion(
        {"NOTION_READONLY_TOKEN": secrets["notion_token"], "REQUIREMENTS_SOURCE": source},
        token_name="NOTION_READONLY_TOKEN",
        source_name="REQUIREMENTS_SOURCE",
    )

    def fetch(url, headers):
        if secrets.get("github_token"):
            headers = {**headers, "Authorization": "Bearer " + secrets["github_token"]}  # never printed or logged
        request = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=30) as reply:
                return reply.status, reply.headers.get("ETag"), json.loads(reply.read())
        except urllib.error.HTTPError as error:
            if error.code == 304:
                return 304, None, None
            raise

    state_dir = environ.get(
        "STATE_DIRECTORY"
    )  # systemd's per-service state folder; none in a checkout, so no cache there
    pages = graph_sources.github_pages(fetch, os.path.join(state_dir, "github-pulls.json") if state_dir else None)

    try:
        rows = graph_sources.requirement_rows(notion.query_data_source, source)
    except NotionError:
        raise graph_sources.SourceError("SOURCE_INCOMPLETE") from None
    nodes, edges, excluded = graph_sources.real_records(jira, pages, rows)
    today = utc_now().date().isoformat()
    # the two Notion registries, when their data-source ids are configured: a load without them would suppress what an earlier load held
    directory, registry = (configured_id(n, environ) for n in ("AGENT_DIRECTORY_SOURCE", "SOFTWARE_REGISTRY_SOURCE"))
    excluded["notion_registries_configured"] = int(bool(directory)) + int(bool(registry))
    if directory and registry:
        try:
            note_nodes, note_edges = graph_notion_sources.notion_records(
                graph_sources.requirement_rows(notion.query_data_source, directory),
                graph_sources.requirement_rows(notion.query_data_source, registry),
                today,
                excluded,
            )
        except NotionError:
            raise graph_sources.SourceError("SOURCE_INCOMPLETE") from None
        nodes, edges = [*nodes, *note_nodes], [*edges, *note_edges]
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
    "build": (
        gi.NS_BUILD,
        gi.NS_REBUILD,
    ),  # every real record into the build area, then the same records into the never-served twin
    "both": (gi.NS_BUILD, gi.NS_REBUILD),
}


def life_records_live(environ, excluded, now):
    """The personal job-search records (Job Ledger, Recruiter Outreach, personal calendar). Each source is optional: no id or no gateway key leaves it out, counted."""
    secrets = load_secrets({"notion_token": SOURCE_NAMES["notion_token"]})
    notion = Notion(
        {"NOTION_READONLY_TOKEN": secrets["notion_token"]},
        token_name="NOTION_READONLY_TOKEN",
        allow_missing_source=True,
    )
    ledger, outreach = (configured_id(n, environ) for n in ("JOB_LEDGER_SOURCE", "RECRUITER_OUTREACH_SOURCE"))
    read = graph_life_live.gateway_read((environ.get("LIFEOS_GATEWAY_KEY") or "").strip())
    try:
        return graph_life_live.live_life_records(
            notion.query_data_source, ledger, outreach, read, now.date().isoformat(), now, excluded
        )
    except NotionError:
        raise graph_sources.SourceError("SOURCE_INCOMPLETE") from None


def main(argv=None, client=None, store=None, now=utc_now, records=None, environ=None, life=None):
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
        if real and args.ns == "prod":
            nodes, edges = gi.personal_records(nodes, edges)
            if life or (
                args.source == "real" and not records
            ):  # the injected `records` of a test carry no live sources
                life_nodes, life_edges = (life or life_records_live)(environ, excluded, now())
                nodes, edges = [*nodes, *life_nodes], [*edges, *life_edges]
        if args.live:
            client, store = (client, store) if client else live_parts()
        else:
            client, store = client or gi.MemoryClient(), store or gi.MemoryStore()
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
            out(
                mode="rebuild-proof",
                rebuild_equals_build=done[0]["checksum16"] == done[1]["checksum16"]
                and done[0]["nodes"] == done[1]["nodes"],
            )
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
