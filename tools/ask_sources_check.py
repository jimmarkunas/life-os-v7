"""Try the search behind ask_sources on the real pages before a release: on Oracle, with this checkout's code, read only.

  python tools/ask_sources_check.py FOLDER                    read and measure what changed since the last run into FOLDER
                                                              (all of it the first time); print counts, seconds and memory
  python tools/ask_sources_check.py FOLDER --ask QUESTIONS    ask every question of a private file one at a time, then four at
                                                              once; print how many answers stand in the first 3 and first 10
                                                              passages, and the seconds
  python tools/ask_sources_check.py FOLDER --ask QUESTIONS --service
                                                              the same with every source the gateway has (memory, Jira, Drive
                                                              and GitHub too), from the service's own environment: only inside
                                                              the one-off unit in docs/buzz-remote-mcp-deploy.md. Read only:
                                                              no loader and no port is started, and what could write is closed

With --service the Jira tickets are first read into FOLDER/notion-search.db too (all of them the first time, minutes; then
only what changed), so that a question finds them by meaning as in the gateway. Keep that file: it is the finished index.

A page or ticket that quotes one of the questions holds the test itself: it is taken out of the copy that is asked, and counted.
FOLDER is private to its owner (mode 0700). QUESTIONS is a JSON list of {"set", "question", "answer"}, `answer` being a
pattern that a right passage holds; what came back goes to FOLDER/answers.json (mode 0600). Nothing is sent to the gateway,
so without --service its memory is not asked, and nothing is written to Notion or AuraDB. Output is counts, never a text, title or id. Run
it inside the limits of the service: `systemd-run --user --scope -q -p CPUQuota=100% -p MemoryMax=512M python3 ...`."""

import argparse
import concurrent.futures
import contextlib
import json
import os
import pathlib
import re
import resource
import sqlite3
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from lifeos.platform.graph import graph_canon_search as canon, graph_jira_index, graph_tools  # noqa: E402
from lifeos.platform.notion.notion_adapter import Client  # noqa: E402
from tools.graph_index_sync import NAMES, SOURCE_NAMES, load_secrets  # noqa: E402

AURA = {"uri": "NEO4J_AURA_FREE_URI", "user": "NEO4J_AURA_FREE_USERNAME", "pw": "NEO4J_AURA_FREE_PASSWORD"}
CALLER = "mac-claude-code"  # its live grants decide what is read


def place(facts, pattern):
    """Where the first passage that holds the answer stands, from 1; None when none does. A Notion page counts by its
    title, heading and words; a Jira ticket only by the passage it shows, never by its key or its header."""
    held = [
        f["value"].split("\n", 1)[-1] if f["source"] == "jira" else f"{f.get('title')} {f.get('heading')} {f['value']}"
        for f in facts
        if f["source"] in ("notion", "jira")
    ]
    return next((n for n, text in enumerate(held, 1) if re.search(pattern, text, re.I | re.S)), None)


def score(rows):
    """{set: {"questions", "at_3", "at_10"}} of rows with their `set` and `place`."""
    out = {}
    for row in rows:
        one = out.setdefault(row["set"], {"questions": 0, "at_3": 0, "at_10": 0})
        one["questions"] += 1
        one["at_3"] += (row["place"] or 99) <= 3
        one["at_10"] += (row["place"] or 99) <= 10
    return out


def without_the_test(path, copy, questions):
    """Copy the file of the search without the pages and tickets that quote a question. -> how many of each that were"""
    with contextlib.closing(sqlite3.connect(path)) as held, contextlib.closing(sqlite3.connect(copy)) as db:
        held.backup(db)
        find = "SELECT DISTINCT p.page FROM passage p JOIN words w ON w.rowid = p.id WHERE instr(lower(w.text), ?)"
        pages = {page for q in questions for (page,) in db.execute(find, (q.casefold(),))}
        for page in pages:
            db.execute("DELETE FROM words WHERE rowid IN (SELECT id FROM passage WHERE page = ?)", (page,))
            db.execute("DELETE FROM passage WHERE page = ?", (page,))
        tickets = 0
        if db.execute("SELECT 1 FROM sqlite_master WHERE name = 'ticket'").fetchone():
            for q in questions:
                quote = "DELETE FROM ticket WHERE instr(lower(title || ' ' || passage), ?)"
                tickets += db.execute(quote, (q.casefold(),)).rowcount
        db.commit()
    return len(pages), tickets


def tickets_without_the_test(search, questions):
    """The live word search of Jira without the tickets that quote a question, in the title or in the text."""
    asked = [q.casefold() for q in questions]

    def found(words, limit):
        kept = lambda row: not any(q in f"{row['summary']}\n{row['text']}".casefold() for q in asked)
        return [row for row in search(words, limit) if kept(row)]

    return found


def ask(state, row):
    state["shown"] = {}  # every question is a first one; the rest of the state stays, as in the service
    began = time.monotonic()
    out = graph_tools.run("ask_sources", {"question": row["question"], "_client": CALLER}, state)
    facts = [{k: f.get(k) for k in ("source", "title", "heading", "subject", "ref", "value")} for f in out["facts"]]
    seconds = round(time.monotonic() - began, 2)
    return {
        **row,
        "place": place(facts, row["answer"]),
        "seconds": seconds,
        "status": out["status"],
        "skipped": out.get("skipped"),
        "notice": out.get("notice"),
        "facts": facts,
    }


class ReadOnlyMemory:
    """The memory client with its reads alone: what is not named here cannot be called."""

    def __init__(self, client):
        for name in ("query", "listing", "get", "chat"):
            setattr(self, name, getattr(client, name))


def service_state(environ):
    """The sources of ask_sources as lifeos.buzz.mcp wires them, but nothing that writes, loads, alerts or listens."""
    from lifeos.buzz import mcp  # noqa: PLC0415  only here: the service's own wiring and its names
    from lifeos.platform import google_read, jim_context, memory_honcho, source_lookup  # noqa: PLC0415
    from lifeos.platform.graph import auradb_tools  # noqa: PLC0415
    from lifeos.platform.jira import jira_ticket  # noqa: PLC0415

    env = {k: v for k, v in mcp.credentials(environ).items() if k != "STATE_DIRECTORY" and "GOOGLE_RW_" not in k}
    state, google, look, jira, about = {}, {"creds": google_read.creds_from_env(env)}, {"fetchers": {}}, {}, {}
    graph_tools.wire(env, state)
    state["inbox_client"] = state["canon_search"] = None
    memory = ReadOnlyMemory(state["honcho_client"]) if state["honcho_client"] else None
    state["honcho_client"] = memory
    state["honcho"] = lambda recall: memory_honcho.run("memory_recall", recall, {"client": memory}) if memory else None
    state["honcho_texts"] = (lambda subject: memory_honcho.live_texts(memory, subject)) if memory else None
    state["drive_search"] = lambda account, query, limit: google_read.run(
        "drive_search", {"account": account, "query": query, "limit": limit}, google
    )
    state["drive_read"] = lambda account, file_id, find=None, question=None: google_read.run(
        "drive_read", {"account": account, "file_id": file_id, "find": find, "question": question}, google
    )
    source_lookup.wire(env, look)
    jira_ticket.wire(env, jira)
    people = (lambda n: auradb_tools.key_people(state, n)) if state.get("client") and state.get("store") else None
    sources = {"notion": look.get("client"), "fetch": look["fetchers"].get("notion"), "people": people}
    jim_context.wire(env, about, {**sources, "todoist": None, "followup": None, "jira": jira.get("search_active")})
    state["jim_context"] = lambda: jim_context.run("jim_context", {}, about)
    state["jira_list"] = jira.get("list")
    return env, state


def fill_tickets(client, path, lister):
    """Read and measure the Jira tickets that changed into the search's file. -> {"tickets", "unmeasured", "ticket_seconds"}"""
    began = time.monotonic()
    index = graph_jira_index.JiraIndex(canon.CanonSearch(client, path), lister)
    index.refresh()
    return {**index.counts(), "ticket_seconds": round(time.monotonic() - began)}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder", type=pathlib.Path)
    ap.add_argument("--ask", type=pathlib.Path)
    ap.add_argument("--service", action="store_true")
    args = ap.parse_args(argv)
    if not args.folder.is_dir() or args.folder.stat().st_mode & 0o077:
        ap.error("the folder must exist with mode 0700")
    if args.service and not args.ask:
        ap.error("--service only asks")
    if args.service:
        env, state = service_state(os.environ)
        token = env["NOTION_READONLY_TOKEN"]
    else:
        secrets, state = load_secrets({**SOURCE_NAMES, **NAMES}), {}
        token = secrets["notion_token"]
    client = Client(
        {"NOTION_READONLY_TOKEN": token},
        token_name="NOTION_READONLY_TOKEN",
        allow_missing_source=True,
    )
    path, out, rows = str(args.folder / "notion-search.db"), {}, []
    if args.service and state["jira_list"]:
        out.update(fill_tickets(client, path, state["jira_list"]))
    if args.ask:
        rows, copy = json.loads(args.ask.read_text()), str(args.folder / "asked.db")
        held = without_the_test(path, copy, [r["question"] for r in rows])
        out["pages_that_hold_the_test"], out["tickets_that_hold_the_test"] = held
        path = copy
        if args.service and state.get("jira_text"):
            state["jira_text"] = tickets_without_the_test(state["jira_text"], [r["question"] for r in rows])
    began = time.monotonic()
    search = canon.CanonSearch(client, path)
    out["open_seconds"] = round(time.monotonic() - began, 2)
    if args.ask is None:
        search.refresh()
        out["refresh_seconds"] = round(time.monotonic() - began)
    else:
        if not args.service:
            graph_tools.wire({AURA[k]: secrets[k] for k in AURA}, state)
        state["canon_search"] = search
        if state.get("jira_list"):  # as the gateway wires it, but no thread: the tickets are read already
            state["jira_meaning"] = graph_jira_index.JiraIndex(search, state["jira_list"]).ask
        state["held"].get()  # the service has it before the first question comes
        alone = [ask(state, row) for row in rows]
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            together = list(pool.map(lambda row: ask(state, row), rows))
        with open(os.open(args.folder / "answers.json", os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o600), "w") as file:
            json.dump(alone, file, indent=1)
        for name, found in (("one_at_a_time", alone), ("four_at_once", together)):
            slow = sorted(r["seconds"] for r in found)
            seconds = {"seconds_median": slow[len(slow) // 2], "seconds_most": slow[-1]}
            out[name] = {
                **score(found),
                **seconds,
                "late": sum("timeout" in (r["skipped"] or {}).values() for r in found),
            }
    most = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    print(json.dumps({**out, **search.counts(), "memory_mb": round(most / 1024)}, indent=1))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:  # noqa: BLE001  a message could hold a question or a name
        sys.exit(f"stopped: {type(error).__name__}")
