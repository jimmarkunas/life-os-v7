"""On-demand canonical answers for the questions the graph no longer stores: tickets, pull requests and requirement links.

The recurring loader keeps architecture only, so a question about a ticket's pull requests, a requirement's tickets, a ticket's requirements or
untraced work is answered here from the sources that own them, read now and held in memory for a few minutes: Jira (tickets, `Blocks` links,
parents), the pull requests of both repositories (the ticket key in the title) and the requirements database in Notion (status and `LIFE keys`). It
reuses the loader's own readers, so the bounds, the shapes and the refusals are the same: a read that is incomplete raises and the caller says
"unavailable", never "empty". Nothing is written anywhere. Ids and status words only; titles and text are never read into a result."""

from datetime import datetime, timezone
import json
import time
import urllib.error
import urllib.request

from lifeos.platform.graph import graph_index as gi, graph_sources as src
from lifeos.platform.jira.jira_adapter import Jira
from lifeos.platform.notion.notion_adapter import Client as Notion
from lifeos.platform.notion.notion_ids import configured_id

TTL_SECONDS = 300


def pull_fetcher(token=""):
    """-> fetch(url, headers) for `graph_sources.github_pages`; the token, when there is one, is sent and never printed."""

    def fetch(url, headers):
        if token:
            headers = {**headers, "Authorization": "Bearer " + token}
        request = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=30) as reply:
                return reply.status, reply.headers.get("ETag"), json.loads(reply.read())
        except urllib.error.HTTPError as error:
            if error.code == 304:
                return 304, None, None
            raise

    return fetch


def builder(jira, query, source_id, fetch, clock=time.monotonic, ttl=TTL_SECONDS):
    """-> build(): (nodes, edges, read time) of the active ticket, pull request and requirement records, from at most one read of each source per `ttl`."""
    held = {}

    def build():
        if held and clock() - held["at"] < ttl:
            return held["nodes"], held["edges"], held["when"]
        pages = {repo: src.github_pages(fetch, repo=repo) for repo in src.REPOS}
        rows = src.requirement_rows(query, source_id)
        nodes, edges, _ = src.real_records(jira, pages, rows, receipts=False)
        by_id, by_edge = gi.validate_all(nodes, edges)
        held.update(at=clock(), nodes=by_id, edges=by_edge, when=datetime.now(timezone.utc))
        return by_id, by_edge, held["when"]

    return build


def wire(environ):
    """-> build() when Jira, the read-only Notion token and the requirements database are all configured, else None (the questions then say unavailable)."""
    base, email, token = (
        (environ.get("JIRA_BASE_URL") or "").strip(),
        (environ.get("JIRA_EMAIL") or "").strip(),
        (environ.get("JIRA_API_TOKEN") or "").strip(),
    )
    notion_token, source = (
        (environ.get("NOTION_READONLY_TOKEN") or "").strip(),
        configured_id("PRODUCT_REQUIREMENTS_SOURCE", environ),
    )
    if not (base and email and token and notion_token and source):
        return None
    try:
        jira = Jira(base, email, token)
        notion = Notion(
            {"NOTION_READONLY_TOKEN": notion_token, "REQUIREMENTS_SOURCE": source},
            token_name="NOTION_READONLY_TOKEN",
            source_name="REQUIREMENTS_SOURCE",
        )
    except Exception:  # noqa: BLE001  a bad setting is "not configured", never a guess
        return None
    return builder(
        jira, notion.query_data_source, source, pull_fetcher((environ.get("GITHUB_READ_TOKEN") or "").strip())
    )
