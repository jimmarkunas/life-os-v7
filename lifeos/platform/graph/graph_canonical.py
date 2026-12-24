"""On-demand canonical answers for the questions the graph no longer stores: tickets, pull requests and requirement links.

The recurring loader keeps architecture only, so a question about a ticket's pull requests, a requirement's tickets, a ticket's requirements or
untraced work is answered here from the sources that own them, held in memory for a few minutes: Jira (tickets, `Blocks` links,
parents), the pull requests of both repositories (the ticket key in the title) and the requirements database in Notion (status and `LIFE keys`). It
reuses the loader's own readers, so the bounds, the shapes and the refusals are the same: a read that is incomplete raises and the caller says
"unavailable", never "empty". The first read starts with the gateway; later ones re-read only the pull requests that changed, and a question
that would wait too long is answered from the last whole copy, which carries its own read time. Nothing is written anywhere. Ids and status words only; titles and text are never read into a result."""

from concurrent.futures import Future, ThreadPoolExecutor, wait as wait_for
from datetime import datetime, timezone
import json
import threading
import time
import urllib.error
import urllib.request

from lifeos.platform.graph import graph_index as gi, graph_sources as src
from lifeos.platform.jira.jira_adapter import Jira
from lifeos.platform.notion.notion_adapter import Client as Notion
from lifeos.platform.notion.notion_ids import configured_id

TTL_SECONDS = 300
WAIT_SECONDS = 5  # how long a question waits for a newer copy before the last whole one answers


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


def builder(jira, query, source_id, fetch, clock=time.monotonic, ttl=TTL_SECONDS, wait=WAIT_SECONDS):
    """-> build(): (nodes, edges, read time) of the active ticket, pull request and requirement records, read at most once per `ttl`.

    One load runs at a time and every waiting question shares it. With no copy yet a question waits for the load; with an older copy it waits
    `wait` seconds and then answers from that copy. A load that fails drops the copy, so the next question is "unavailable", never old."""
    held, loading, lock = {}, [], threading.Lock()
    pulls = {repo: {"synced": None, "prs": {}} for repo in src.REPOS}

    def read():
        with ThreadPoolExecutor(len(src.REPOS) + 1) as pool:  # the sources are read side by side
            rows = pool.submit(src.requirement_rows, query, source_id)
            reads = {r: pool.submit(src.github_pages, fetch, repo=r, cache=pulls[r]) for r in src.REPOS}
            pages = {r: lambda n, f=f: f.result()(n) for r, f in reads.items()}
            later = (row for part in (rows,) for row in part.result())
            nodes, edges, _ = src.real_records(jira, pages, later, receipts=False)
        return gi.validate_all(nodes, edges)

    def load(done):
        try:
            nodes, edges = read()
            copy = (nodes, edges, datetime.now(timezone.utc))
            with lock:
                held.update(at=clock(), copy=copy)
            done.set_result(copy)
        except BaseException as error:  # noqa: BLE001  raised again in every thread that waits for this load
            with lock:
                held.clear()
            done.set_exception(error)

    def start():
        """-> (the load under way, started now if none is, and the last whole copy or None)."""
        with lock:
            if not loading or loading[0].done():
                loading[:] = [Future()]
                threading.Thread(target=load, args=(loading[0],), daemon=True).start()
            return loading[0], held.get("copy")

    def build():
        with lock:
            if held and clock() - held["at"] < ttl:
                return held["copy"]
        done, last = start()
        wait_for([done], wait if last else None)
        return done.result() if done.done() else last

    build.start = start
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
    build = builder(
        jira, notion.query_data_source, source, pull_fetcher((environ.get("GITHUB_READ_TOKEN") or "").strip())
    )
    build.start()  # the first load begins with the gateway, not with the first question
    return build
