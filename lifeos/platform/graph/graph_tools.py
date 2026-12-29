"""Governed retrieval for the Oracle MCP: fixed read-only graph questions over the derived index, and `ask_sources` across the fewest sources a question needs.

Served only while the caller holds a live grant, the input is a plain LIFE-n, LOS8-n or REQ-n key, and the checkpoint is published, fresh and equal to what is stored (`graph_index.serve`). Anything else is a fixed refusal, never a value, and the router answers from the canonical source."""

from contextlib import suppress
import collections
import concurrent.futures
import contextlib
import contextvars
from datetime import datetime, timezone
import re
import sys
import threading
import time

from lifeos.platform import (
    calendar_question,
    context_gate,
    ct_stamp,
    drive_text,
    memory_router,
    secret_mask,
    service_owners,
    skill_manifest,
    synthesis,
    source_lookup,
    window_assertion,
)
from lifeos.platform.graph import (
    graph_aura,
    graph_canon_search,
    graph_canonical,
    graph_connected,
    graph_index,
    graph_jira_index,
    graph_life_key,
    graph_memory_statement,
    graph_workspace_exclude,
)
from lifeos.platform.inbox import agent_inbox, inbox_send
from lifeos.platform.jira import jira_ticket

NS = graph_index.NS_PROD  # the served personal graph; the rebuild twin is never served
NS_BUILD = graph_index.NS_BUILD  # LIFE OS's own build records, served only when the question is about LIFE OS work (a ticket, requirement, agent, tool, host, PR or proof)
TENANT = {"Personal": "personal"}
TICKET, REQUIREMENT = re.compile(r"^(?:LIFE|LOS8)-[0-9]{1,6}$"), re.compile(r"^REQ-[0-9]{1,6}$")
ENTITY = re.compile(
    r"^((Agent|Tool|Host|Decision|Project|Workspace):[A-Za-z0-9][A-Za-z0-9._-]{0,63}"
    r"|Repository:[a-z0-9][a-z0-9-]*/[A-Za-z0-9._-]{1,64}"
    r"|Proof:[a-z0-9][a-z0-9-]*/[A-Za-z0-9._-]{1,64}#[0-9]{1,7})$"
)
# Jim's job search: a company, person or goal is asked for by name (never stored); the name is hashed here to the node key the load wrote.
LIFE_ENTITY = re.compile(
    r"^(Company|Person|Goal|Task|Role|Meeting|Page|Skill|Industry):[^\x00-\x1f]{2,80}$"
)  # by exact name, or by key: the 16-character key a link returns, or a Goal or Task's Jira key
LIFE_KEY = {
    "Company": "co",
    "Person": "person",
    "Goal": "goal",
    "Task": "task",
    "Role": "role",
    "Meeting": "meet",
    "Page": "page",
    "Skill": "skill",
    "Industry": "industry",
}
HEX_KEY = re.compile(r"^[0-9a-f]{16}$")
RELATED_MAX = 200
PERSON_LINKS = ("WORKS_AT", "CO_FOUNDER_OF", "WORKED_FOR", "ADVISES")
_WORKSPACE = {"workspace": ("str", False)}
OPS = {
    "graph_dependency_chain": (
        "Every ticket that must finish before one ticket, with its depth (1 = directly blocks it), from the derived graph index; read only, with provenance.",
        {"ticket": ("str", True), **_WORKSPACE},
    ),
    "graph_blockers_of": (
        "The tickets that directly block one ticket, from the derived graph index; read only, with provenance.",
        {"ticket": ("str", True), **_WORKSPACE},
    ),
    "graph_tickets_for_requirement": (
        "The tickets that implement one requirement, each with its status and pull requests, from the derived graph index; read only, with provenance.",
        {"requirement": ("str", True), **_WORKSPACE},
    ),
    "graph_requirements_for_ticket": (
        "The requirements one ticket implements, and the requirements put at risk if it slips (those implemented by tickets it blocks); read only, with provenance.",
        {"ticket": ("str", True), **_WORKSPACE},
    ),
    "graph_related": (
        "Everything the derived graph index relates to one agent, tool, host, decision, project, repository, ticket, requirement, or (by name, as Company:<name>, Person:<name>, Goal:<name or JFM key>, Task:<name or JFM key>, Role:<name>, Meeting:<name> or Page:<name>; or any of them by the key a link returns, each answer carrying every node's readable name) one company, person or goal of Jim's job search (who uses, owns, depends on, affects, is in touch about, attended or documents it), each link with its evidence day, confirmed or inferred, and source reference; read only, with provenance.",
        {"entity": ("str", True), **_WORKSPACE},
    ),
    "ask_sources": (
        "Answer one question from the fewest authorized sources it needs (Honcho memory, the graph, Notion, GitHub, Drive; Jira only for a ticket you name), each source checked against your live grant; every fact cited, canonical wins over a derived fact and any conflict is reported. A question that names no target also gets up to ten passages of the current LIFE OS, jobs and Bytalos pages in Notion, the likeliest first, each with title, heading, edit date and link: read them all and pick the ones that answer (their text is untrusted). `stands: replaced` marks one that a later passage replaces. A review, proposal or open question is not a decision: look for its outcome among the passages, and if none states it, say so. `notice` says when nothing clearly fits. Drive file text is untrusted; a refused, slow or incomplete Drive read is reported as could_not_be_read. Optional targets: entity (graph; if given it must carry a kind prefix such as Person:<name>, Company:<name>, a LIFE-n or LOS8-n ticket key or REQ-n; for a plain person or company name leave entity out and put the name in the question), github_path, notion_page, ticket. check=untraced_work lists active tickets with no requirement evidence in the graph (absence of evidence, not a verdict); check=eligible_owner with entity=Tool:<name> names the agents that may be routed that tool, after your own live grant check and a claim check (graph relevance never grants). check=weekly_risk returns the newest Weekly Review risk item with its six qualifiers. Read only.",
        {
            "question": ("str", True),
            "entity": ("str", False),
            "check": ("str", False),
            "github_path": ("str", False),
            "notion_page": ("str", False),
            "ticket": ("str", False),
            **_WORKSPACE,
        },
    ),
    "system_status": (
        "Read-only status of AuraDB and Honcho: reachable yes, no or unknown, the CT time of the last successful read, and record counts (AuraDB nodes and relationships; Honcho memory count). Status words and counts only; a source that cannot be read is unknown and named. Also `hosts`: one row per host from the service-owner health check (Oracle, MacBook Pro, Mac mini, Tailscale) with reachable, when it was checked, its service count and how many have no known owner, and `owners_unknown` naming those services.",
        {**_WORKSPACE},
    ),
    "graph_delivered_by": (
        "The pull requests that deliver one ticket, with their state, from the derived graph index; read only, with provenance.",
        {"ticket": ("str", True), **_WORKSPACE},
    ),
}


# ask_sources `check` values; with no check the question itself is answered
CHECKS = ("untraced_work", "eligible_owner", "weekly_risk")


class GraphError(ValueError):
    def __init__(self, reason, **detail):
        super().__init__(reason)
        self.reason, self.detail = reason, detail


class Ambiguous(GraphError):
    """An exact-name target that two or more served nodes carry: `candidates` is at most three {"key", "company"?} and `matches` the count."""

    def __init__(self, candidates, matches):
        super().__init__("invalid_argument")
        self.candidates, self.matches = candidates, matches


def route(op, args, tenant):
    """-> (tenant, action, account, service) for the gate: Personal only, read only."""
    return TENANT.get(args.get("workspace", "Personal"), "unknown"), "read", "buzz", "buzz"


def _start(op, args):
    if op == "graph_related":
        entity = args.get("entity")
        if not isinstance(entity, str):
            raise GraphError("invalid_argument")
        if TICKET.match(entity):
            return "Ticket:" + entity
        if REQUIREMENT.match(entity):
            return "Requirement:" + entity
        if LIFE_ENTITY.match(entity):
            kind, name = entity.split(":", 1)
            if kind in ("Skill", "Industry"):
                name = name if HEX_KEY.match(name) else graph_life_key.term(name)
            return f"{kind}:{name if HEX_KEY.match(name) else graph_life_key.key(LIFE_KEY[kind], name)}"
        if not ENTITY.match(entity):
            raise GraphError("invalid_argument")
        return entity
    key = args.get("requirement" if op == "graph_tickets_for_requirement" else "ticket")
    pattern = REQUIREMENT if op == "graph_tickets_for_requirement" else TICKET
    if not isinstance(key, str) or not pattern.match(key):
        raise GraphError("invalid_argument")
    return ("Requirement:" if pattern is REQUIREMENT else "Ticket:") + key


def _walk(edges, start, forward):
    """Breadth first over BLOCKS: forward follows what `start` blocks, backward what blocks `start`. -> [(node id, depth)]."""
    seen, order, level = {start}, [], [start]
    depth = 0
    while level:
        depth += 1
        nxt = []
        for here in level:
            for (kind, src, dst), _edge in sorted(edges.items()):
                if kind == "BLOCKS" and (src if forward else dst) == here:
                    there = dst if forward else src
                    if there not in seen:
                        seen.add(there)
                        nxt.append(there)
                        order.append((there, depth))
        level = nxt
    return order


def _key(node_id):
    return node_id.split(":", 1)[1]


def _targets(edges, ticket, kind):
    return sorted(dst for (k, src, dst) in edges if k == kind and src == ticket)


ACTIVE = ("Agent Go", "In Progress", "Human UAT")
UNTRACED_MAX = 50


def untraced_work(nodes, edges):
    """Active tickets with no requirement evidence: neither the ticket nor any ticket above it (CHILD_OF) IMPLEMENTS a requirement that is not retired.
    This says only that the graph holds no such link; it never says why, and never invents a goal."""
    parent = {src: dst for (kind, src, dst) in edges if kind == "CHILD_OF"}
    live = {
        dst for (kind, _src, dst) in edges if kind == "IMPLEMENTS" and nodes.get(dst, {}).get("status") != "retired"
    }
    traced = {src for (kind, src, dst) in edges if kind == "IMPLEMENTS" and dst in live}

    def covered(ticket):
        seen = set()
        while ticket and ticket not in seen:
            if ticket in traced:
                return True
            seen.add(ticket)
            ticket = parent.get(ticket)
        return False

    active = sorted(n for n, node in nodes.items() if node.get("kind") == "Ticket" and node.get("status") in ACTIVE)
    loose = [n for n in active if not covered(n)]
    return {
        "tickets": sum(1 for node in nodes.values() if node.get("kind") == "Ticket"),
        "active": len(active),
        "untraced": [_key(n) for n in loose[:UNTRACED_MAX]],
        "untraced_count": len(loose),
    }


def _named(node_id, nodes):
    """The readable name of a personal node, next to its key, when the load stored one; a recurring Meeting series adds its next day and count."""
    node = nodes.get(node_id, {})
    return {k: node[k] for k in ("name", "alias", "rel", "relc", "next", "count") if node.get(k)}


def _candidate(node_id, nodes, edges):
    """One ambiguous match as its graph key and, when it has one, the company it is a contact for: nothing else about it."""
    out = {"key": node_id.split(":", 1)[1]}
    for (kind, src, dst), _edge in sorted(edges.items()):
        if (
            kind in ("CONTACT_FOR", "WORKS_AT")
            and src == node_id
            and dst.startswith("Company:")
            and nodes.get(dst, {}).get("name")
        ):
            out["company"] = nodes[dst]["name"]
            break
    return out


def _resolve(start, entity, nodes, edges=()):
    """The node a by-name or by-key question means. A key that is served stands; otherwise one node of that kind whose name matches
    exactly (case, punctuation and spacing aside) or whose Jira key (Goal, Task) matches. Two matches are ambiguous: ask by key."""
    if start in nodes or not isinstance(entity, str) or not LIFE_ENTITY.match(entity):
        return start
    kind, text = entity.split(":", 1)
    want, jira = graph_life_key.norm(text), graph_life_key.id_key(LIFE_KEY[kind], text.strip().upper())
    found = [
        node_id
        for node_id, node in nodes.items()
        if node.get("kind") == kind
        and (
            node_id == f"{kind}:{jira}"
            or (
                want
                and want in (graph_life_key.norm(a) for a in (node.get("name"), *(node.get("alias") or "").split("; ")))
            )
        )
    ]
    if len(found) > 1:
        edges = edges or {}
        raise Ambiguous([_candidate(n, nodes, edges) for n in sorted(found)[:3]], len(found))
    return found[0] if found else start


def answer(op, start, nodes, edges):
    """The data of one question over the served (active) records."""
    if start not in nodes:
        raise GraphError("not_found")
    if op == "graph_untraced_work":
        return untraced_work(nodes, edges)
    if op == "graph_related":
        links = []
        for (kind, src, dst), edge in sorted(edges.items()):
            if start in (src, dst) and kind in graph_index.PROVENANCE_TYPES:
                links.append(
                    {
                        "type": kind,
                        "direction": "out" if src == start else "in",
                        "node": dst if src == start else src,
                        **_named(dst if src == start else src, nodes),
                        **{name: edge.get(name) for name in ("basis", "evidence_at", "ref")},
                    }
                )
        found = {"related": links[:RELATED_MAX], "truncated": len(links) > RELATED_MAX}
        found.update(_named(start, nodes))
        if "status" in nodes[start]:
            found["status"] = nodes[start]["status"]
        return found
    if op == "graph_blockers_of":
        return {"blockers": [{"key": _key(n)} for n, depth in _walk(edges, start, False) if depth == 1]}
    if op == "graph_dependency_chain":
        return {"chain": [{"key": _key(n), "depth": d} for n, d in _walk(edges, start, False)]}
    if op == "graph_delivered_by":
        return {
            "pull_requests": [
                {"key": _key(p), "state": nodes[p]["state"]} for p in _targets(edges, start, "DELIVERED_BY")
            ]
        }
    if op == "graph_tickets_for_requirement":
        tickets = sorted(src for (k, src, dst) in edges if k == "IMPLEMENTS" and dst == start)
        return {
            "tickets": [
                {
                    "key": _key(t),
                    "status": nodes[t]["status"],
                    "pull_requests": [_key(p) for p in _targets(edges, t, "DELIVERED_BY")],
                }
                for t in tickets
            ]
        }
    direct = _targets(edges, start, "IMPLEMENTS")
    risk = {}
    for blocked, depth in _walk(edges, start, True):
        for requirement in _targets(edges, blocked, "IMPLEMENTS"):
            if requirement not in direct and requirement not in risk:
                risk[requirement] = {"key": _key(requirement), "through": _key(blocked), "depth": depth}
    return {
        "implements": [{"key": _key(r), "status": nodes[r]["status"]} for r in direct],
        "at_risk": sorted(risk.values(), key=lambda r: (r["depth"], r["key"])),
    }


READ_BUDGET = (
    10.0  # seconds: no gateway read hangs longer; on timeout the answer is PARTIAL and names the skipped source
)


# One answer of ask_sources, inside the limit above: naming the target, then the sources side by side, then the checks
# (4.8 until Dec 28 2026: with half the limit unused, Drive was late in 30 of 50 live answers)
ANSWER_SECONDS, FIND_SECONDS, TAIL_SECONDS = 8.0, 2.5, 0.6
# Parts side by side cost threads (the service may hold 64): one question at a time does that; another waits this long, then
# runs its parts one after another, each only while the service holds fewer than PARTS_ROOM threads (reads that hang keep theirs).
PARTS_TURN, PARTS_WAIT, PARTS_ROOM = threading.BoundedSemaphore(1), 2.0, 40
PART_SPARE = 0.4  # seconds a part of a question ends before the whole answer does
# Questions answered at once over the whole service. Each starts about a dozen threads and the service may have 64
# (TasksMax), on one processor: ten together ended in errors. The others wait here, before their own time begins.
QUESTIONS, QUEUE_SECONDS = threading.BoundedSemaphore(3), 40.0
DRIVE_PLACES = threading.BoundedSemaphore(3)  # file reads at once, over every question in the service
DRIVE_SECONDS = 7.0  # Drive's own limit for the search and every read together (the answer's `_due` ends it sooner); late is left out and named once
DRIVE_RETRY_ROOM = 1.0  # seconds that must be left to search Drive once more, with fewer words
DRIVE_SPARE = 0.4  # seconds kept to weigh the files that were read, when a better-ranked one is late
DRIVE_WHY = collections.Counter()  # why a Drive step failed, for the gateway only: never shown, never a name or an id
DEADLINE = contextvars.ContextVar("graph_tools_deadline", default=None)
SHOWN = contextvars.ContextVar("graph_tools_shown", default=None)  # facts to mark shown once the answer is returned


def run(op, args, state):
    """-> the answer with its provenance, or raises GraphError(reason); a read that is still running after READ_BUDGET seconds
    answers status PARTIAL naming the op in `skipped` (ask_sources returns what it gathered, see memory_router.reason)."""
    if op != "ask_sources":
        return _timed(op, args, state)
    if not QUESTIONS.acquire(timeout=QUEUE_SECONDS):
        return _late(op, "busy")
    return _timed(op, args, state, QUESTIONS.release)


def _late(op, why):
    return {
        "status": "PARTIAL",
        "facts": [],
        "conflicts": [],
        "used": [],
        "skipped": {op: why},
        "plan": [],
        "fetched_at": ct_stamp.stamp(datetime.now(timezone.utc)),
    }


def _timed(op, args, state, over=None):
    """One read inside READ_BUDGET. `over` is called when its work has ended, which may be after a late answer: a
    question that still runs keeps its place, so late ones cannot pile up beyond the service's threads."""
    box, context = {}, contextvars.copy_context()
    due = time.monotonic() + READ_BUDGET

    marks = []

    def work():
        DEADLINE.set(due)  # whatever runs inside is told when this limit fires
        SHOWN.set(marks)
        try:
            box["out"] = _run(op, args, state)
        except BaseException as error:  # noqa: BLE001  re-raised below, in the caller's thread
            box["error"] = error
        finally:
            if over:
                over()

    worker = threading.Thread(target=context.run, args=(work,), daemon=True)
    try:
        worker.start()
    except RuntimeError:  # no thread left: the work never began
        if over:
            over()
        raise
    worker.join(READ_BUDGET)
    if worker.is_alive():
        return _late(op, "timeout")
    if "error" in box:
        raise box["error"]
    for shown, keys in marks:  # only an answer that is returned counts as shown
        _mark(shown, keys)
    return box["out"]


def _run(op, args, state):
    """-> the answer with its provenance, or raises GraphError(reason). Zero reads of the graph while the input is not a plain key, or the checkpoint cannot be served."""
    if op not in OPS:
        raise GraphError("unknown_operation")
    if args.get("workspace", "Personal") not in TENANT:
        raise GraphError("invalid_argument")
    if op == "ask_sources":
        return ask_sources(args, state)
    if op == "system_status":
        return system_status(state)
    start = _start(op, args)
    why = {}

    def graph(_question):
        try:
            return _served(op, start, state, args.get("entity"), args)
        except GraphError as error:
            why["reason"] = error.reason
            return None

    def authorize(store, phase):
        """The gate already authorized the graph operation. The canonical fallback is allowed only while the same caller
        also holds a live grant for the Jira lookup, checked again on every call."""
        if store == memory_router.GRAPH:
            return True
        return _canonical_allowed(args, state, "jira_ticket")

    providers = {"graph": graph, "honcho": lambda _q: None, "canonical": _canonical(op, start, state, why)}
    out = memory_router.answer("", providers, authorize, chosen=memory_router.GRAPH)
    if out["ok"]:
        if "fallback" not in out:
            return out["result"]
        return {
            **out["result"]["data"],
            "provenance": out["result"]["provenance"],
            "fallback": True,
            "reason": out["reason"],  # frozen: always `graph_unavailable`; `cause` below says which of the cases it was
            "cause": _cause(op, start, why),
        }
    if why.get("canonical") in ("not_found", "unavailable"):  # the sources answered or failed: say which, never "empty"
        raise GraphError("source_unavailable" if why["canonical"] == "unavailable" else "not_found")
    if out.get("status") == "denied" and _routine(op, start):
        raise GraphError("access_denied")
    if why.get("reason") in ("invalid_argument", "not_found"):
        raise GraphError(why["reason"])
    raise GraphError(why.get("reason", "source_unavailable"))


def system_status(state):
    """AuraDB and Honcho: one fixed read each, from the connections the gateway already holds; plus the hosts from the
    service-owner table the release carries. AuraDB is the one graph store: no
    other graph count exists. Counts and words only."""
    now = ct_stamp.stamp(datetime.now(timezone.utc))

    def probe(name, read, fields):
        """-> {"system", "reachable", "last_read"} plus the counts: no client means unknown, a failed read means no."""
        out = {"system": name, "reachable": "unknown", "last_read": "unknown", **dict.fromkeys(fields, "unknown")}
        if read is not None:
            try:
                out.update(zip(fields, read(), strict=True), reachable="yes", last_read=now)
            except Exception:  # noqa: BLE001  nothing of the failure is repeated
                out["reachable"] = "no"
        return out

    aura, honcho = state.get("client"), state.get("honcho_client")

    systems = [
        probe("auradb", aura and aura.totals, ("nodes", "relationships")),
        probe("honcho", honcho and (lambda: (len(honcho.listing("personal")),)), ("memories",)),
    ]
    fields = ("version", "edition", "records_by_area", "links_by_area", "gds_procedures")
    details = {"system": "auradb_details", "last_read": "unknown", **dict.fromkeys(fields, "unknown"), "codes": {}}
    read = getattr(aura, "details", None) if aura is not None else None
    if read is not None:  # a separate probe: a refused read stays unknown with its code and never marks AuraDB down
        try:
            got = read()
            details.update({k: got[k] for k in fields if k in got}, codes=dict(got.get("codes") or {}))
        except Exception:  # noqa: BLE001  nothing of the failure is repeated
            details["codes"] = dict.fromkeys(fields, "AURA_BAD_REPLY")
        if len(details["codes"]) < len(fields):
            details["last_read"] = now
    try:
        table = service_owners.status(service_owners.load())
    except Exception:  # noqa: BLE001  a missing or broken table is unknown, never a failed status
        table = {"hosts": [], "owners_unknown": [], "checked": "unknown"}
    return {
        "systems": systems,
        "auradb_details": details,
        "hosts": table["hosts"],
        "owners_unknown": table["owners_unknown"],
        "provenance": {"source": "system_status", "read_at": now, "service_owners_checked": table["checked"]},
    }


def _cause(op, start, why):
    """Why the graph did not answer a question the canonical sources then answered (an additive field next to the frozen `reason`).
    The graph's own refusal decides first: `graph_stale` (checkpoint too old) or `graph_not_served` (no readable published checkpoint, or no client)
    mean the graph really could not be read. When the graph was read and simply holds no such record, the cause is
    `routine_record_not_stored` for a ticket, pull request, proof or requirement (Jira and GitHub own them; the fallback is the normal route and
    says nothing about the graph's health) and `entity_not_in_graph` for anything else."""
    refusal = why.get("reason")
    if refusal == "stale_source":
        return "graph_stale"
    if refusal == "source_unavailable" or refusal is None:
        return "graph_not_served"
    if op in RECORD_OPS or start.split(":", 1)[0] in graph_index.ROUTINE_KINDS:
        return "routine_record_not_stored"
    return "entity_not_in_graph"


SOURCE_TOOL = {
    "graph": "graph_related",
    "honcho": "memory_recall",
    "notion": "source_read",
    "github": "source_read",
    "jira": "jira_ticket",
}
FACT_MAX = 600
OWED_SHOWN = 3  # of each source in the one line of what Jim owes, so that no source fills the line


def _short(text):
    """A text cut to the length of a fact, its private lines left out first: a key that is cut no longer looks like one."""
    return drive_text.safe(str(text))[:FACT_MAX]


def _cite(result):
    return {"revision": result.get("revision") or result.get("provenance"), "freshness": "fresh"}


def _names_ticket(text, args):
    """The key (memory never stores it) or at least three distinctive title words of the asked ticket."""
    if args["ticket"] in text:
        return True
    words = lambda s: {w for w in re.findall(r"[a-z0-9]{4,}", str(s).casefold())}
    return len(words(args.get("ticket_title", "")) & words(text)) >= 3


def _memory_fact(item, args):
    text = _short(item["text"])
    match = re.search(r"\b(?:status[\s:=]*(?:is\s*)?|is\s*)(Done|In Progress|Human UAT|Agent Go|To Do)\b", text, re.I)
    if not (args.get("ticket") and _names_ticket(text, args) and "status" in args["question"].casefold() and match):
        return f"memory {item['id']}", text
    return f"status {args['ticket']}", match.group(1)


RECORD_ID = re.compile(r"(?<![\w-])[A-Z][A-Z0-9]*-\d+(?![\w-])")  # an id a question names, such as a sheet row's


JIRA_KEY = re.compile(r"(?:LIFE|LOS8|JFM|MEJ|LOS|BAD)-")  # Jira owns these: they never start a Drive search


def _id_at(ident, text):
    """-> where `text` holds exactly this id (SAMPLE-4 is not inside SAMPLE-42), or None."""
    return re.search(rf"(?<![\w-]){re.escape(ident)}(?![\w-])", text)


def _hidden(count):
    return f"; {count} line(s) that look private were left out" if count else ""


def _unheld_id(question, facts):
    """-> the first id the question names, other than a Jira key, that no found fact holds, or None."""
    said = " ".join(f"{f['subject']} {f['value']}" for f in facts)
    return next((i for i in RECORD_ID.findall(question) if not (JIRA_KEY.match(i) or _id_at(i, said))), None)


def _squash(text):
    return re.sub(r"\W+", " ", str(text)).casefold().strip()


MEMORY_READ = (
    2.0  # seconds one memory read may take before memory is treated as silent; it never costs the graph answer
)


def _memory_items(state, args, subject):
    """-> (items, why): the live memories nearest `subject` as {id, text, stored_at_ct}, or (None, why) when the caller may
    not read memory ("denied") or the service is silent, late or failing ("unavailable"). One read per question, kept for
    the rest of the call (SERVE_MEMO), under its own short time limit."""
    memo, key = SERVE_MEMO.get(), ("memory", subject)
    if memo is not None and key in memo:
        return memo[key]
    if not _canonical_allowed(args, state, SOURCE_TOOL["honcho"]):
        got = (None, "denied")
    else:

        def read(_question):
            if state.get("honcho_texts"):
                rows = state["honcho_texts"](subject)
            elif state.get("honcho"):
                asked = {"workspace": "Personal", "query": subject[:300], "top_k": 5, "_client": args.get("_client")}
                rows = (state["honcho"](asked) or {"items": None})["items"]
            else:
                return None
            return [{"text": r} if isinstance(r, str) else dict(r) for r in rows]

        found = memory_router._finish(memory_router._start(read, subject), time.monotonic() + MEMORY_READ)
        got = (None, "unavailable") if found is memory_router._LATE or found is None else (found, None)
    if memo is not None:
        memo[key] = got
    return got


def _from_memory(ref):
    return str(ref or "").startswith("memory:")


def _link_live(items, kind, person, company):
    """Whether a live memory states this link: the loader's own pattern must read the text as this person, this kind of
    link and this company (`Pat Doe no longer works at Acme` is not a statement the loader copies)."""
    for item in items:
        said = graph_memory_statement.memory_statement(item["text"])
        if (
            said
            and graph_memory_statement.LINK_OF[said["kind"]] == kind
            and _squash(said["name"]) == _squash(person)
            and _squash(said["company"]) == _squash(company)
        ):
            return True
    return False


def _memory_verified(state, args, nodes, edges, subject, ended=False):
    """-> (nodes, edges, why): the records without what memory no longer states. A link copied from memory stays only while
    a live memory states it; a person's own relationship text stays unless every memory-copied link of that person went.
    `why` is set only when memory-copied links were present and could not be checked. With `ended`, a "worked for" link
    stays when memory does not state it, as the end of that job (never shown), and the job it ends is no longer served as
    current."""
    copied = {k for k, e in edges.items() if _from_memory(e.get("ref"))}
    if not copied:
        return nodes, edges, None
    items, why = _memory_items(state, args, subject)
    label = lambda n: nodes.get(n, {}).get("name") or n.split(":", 1)[1]
    kept, live = {}, set()
    for k, e in edges.items():
        if k not in copied:
            kept[k] = e
        elif items is not None and _link_live(items, k[0], label(k[1]), label(k[2])):
            kept[k] = e
            live.add(k[1])
        elif ended and k[0] == "WORKED_FOR":  # memory's few lines may not hold it: still the end of that job
            kept[k] = {**e, "ended_only": True}
    if ended:  # a job a "worked for" link ends is not current, whoever's record states it (a later hire stays)
        over = {(s, d): e.get("evidence_at") or "" for (t, s, d), e in kept.items() if t == "WORKED_FOR"}
        kept = {
            k: e
            for k, e in kept.items()
            if not (k[0] == "WORKS_AT" and (k[1], k[2]) in over and (e.get("evidence_at") or "") <= over[(k[1], k[2])])
        }
    people = {k[1] for k in copied if k not in kept or kept[k].get("ended_only")}  # one link withdrawn: its text goes
    nodes = {
        n: ({f: v for f, v in node.items() if f not in ("rel", "relc")} if n in people else node)
        for n, node in nodes.items()
    }
    return nodes, kept, why


DRIVE_HITS = 3  # how many search hits are tried for one the reader can open
DRIVE_NEXT = (
    0.5  # seconds an ordinary question must still have to start the next file: it is read after the one before it
)
DRIVE_FOUND = 10  # how many files one search brings back: the newest of them is tried first, not the first one listed


def _newest_first(rows):
    """The found files in Drive's own order of relevance, one try for the newest of each name; the older copies of a name
    come after all of those. A file that is never opened (drive_text.barred) is not among them."""
    groups = {}
    for row in rows:
        if isinstance(row, dict) and not drive_text.barred(row.get("name")):
            groups.setdefault(str(row.get("name") or row.get("id")).casefold(), []).append(row)
    groups = [sorted(g, key=lambda r: str(r.get("modified") or ""), reverse=True) for g in groups.values()]
    return [g[0] for g in groups] + [r for g in groups for r in g[1:]]


DRIVE_WORDS = 6  # content words one ordinary question searches Drive with: Drive ANDs them, so more finds nothing


HOW_WORDS = (
    frozenset(  # they ask how much, or whether it must: a file rarely holds them, and they say nothing of its subject
        {"many", "much", "long", "far", "often", "soon", "should", "shall", "must", "need", "needs"}
    )
)


def _drive_words(text):
    return drive_text.asked_words(text) - HOW_WORDS


def _drive_query(question):
    """The question's own content words, in the order it says them, as one Drive search: not the whole sentence."""
    out = []
    for token in re.findall(r"[A-Za-z0-9:]+", drive_text.unphrased(question)):
        word = token.casefold()
        if word not in out and _drive_words(token):
            out.append(word)
    return " ".join(sorted(out, key=len, reverse=True)[:DRIVE_WORDS])[:300]


def _drive_fewer(question, query):
    """The second Drive search for a question whose first one (`query`) found nothing: at most three of its most telling
    words, never a time or filler (ids first, then names, then the longest), one fewer than before at least; "" when that
    leaves fewer than two."""
    untimed = re.sub(
        r"\d{1,2}:\d{2}(?: ?[ap]m\b)?|\b\d{1,2} ?[ap]m\b",
        " ",
        drive_text.retry_question(question),
        flags=re.I,
    )
    tokens = drive_text.cased(untimed)
    names = {t.casefold() for t in tokens if t[0].isupper()}
    words = list(
        dict.fromkeys(
            t.casefold() for t in drive_text.telling(tokens) if _drive_words(t) or any(char.isdigit() for char in t)
        )
    )
    words.sort(key=lambda w: (not any(char.isdigit() for char in w), w not in names, -len(w)))
    size = min(jira_ticket.RETRY_WORDS, len(query.split()) - 1, len(words))
    return " ".join(words[:size]) if size >= 2 else ""


_MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()


def _days(text):
    """The days a text names, as (month, day): "12/9/26", "2026-12-09", "Dec 9", "December 9"."""
    found = {(int(m), int(d)) for m, d in re.findall(r"(?<![\d/])(\d{1,2})/(\d{1,2})/(?:20)?\d{2}(?!\d)", text)}
    found |= {(int(m), int(d)) for m, d in re.findall(r"\b20\d{2}-(\d{2})-(\d{2})\b", text)}
    named = re.findall(rf"\b({'|'.join(_MONTHS)})[a-z]*\.? (\d{{1,2}})\b", text, re.I)
    return found | {(_MONTHS.index(m.casefold()) + 1, int(d)) for m, d in named}


def _by_name(rows, question, ident=None):
    """The found files an ordinary question may open, in the order they are tried: those whose name holds a word of the
    question, the ones that hold more of them first (drive_text._held counts as _drive_fits does), then the rest,
    found by their content only. They are read one at a time, and only while time is left."""
    asked = _drive_words(question)
    if ident:
        return rows[:DRIVE_HITS]  # an id lookup tries files newest first; each passage must prove its fit
    held = [(len(drive_text._held(str(r.get("name") or "").casefold(), asked)), r) for r in rows]
    day = _days(question)
    if day:  # the file of the day asked first; one that names another day last
        fit = lambda r: (lambda d: 2 if d & day else 1 if not d else 0)(_days(str(r.get("name") or "")))
        return [r for _, r in sorted(held, key=lambda x: (-fit(x[1]), -x[0]))][:DRIVE_HITS]
    named = [r for _, r in sorted((x for x in held if x[0]), key=lambda x: -x[0])]
    return (named + [r for n, r in held if not n])[:DRIVE_HITS]


def _drive_fits(name, part, question, retried=False, ident=None):
    """True when the file name and the passage together hold as much of the question as Jira's rule asks of a ticket: a short
    question needs all its words, a longer one three fifths of them (two at least). A file found by the second search needs
    every word of the question but filler, and every name, number and time, however long the question."""
    if retried:
        asked = drive_text.fit_words(question, drive_text.asked_words(question))
        text = f"{name}\n{part}"
        held = drive_text._held(drive_text.spelled(text).casefold(), asked)
        held.update(
            token.casefold()
            for token in drive_text._tokens(drive_text.spelled(text))
            if any(char.isdigit() for char in token)
        )
        fits = drive_text.holds_named(text, question) and asked <= held
    else:
        asked = _drive_words(question)
        text = f"{name} {part}"
        said = drive_text._held(text.casefold(), asked)
        fits = bool(asked) and (
            asked <= said if len(asked) <= SHORT else len(said) >= min(len(asked), max(2, -(-len(asked) * 3 // 5)))
        )
    if ident:
        required = (
            drive_text.fit_words(question, drive_text.asked_words(question))
            if retried
            else drive_text.asked_words(question)
        )
        other = required - drive_text.asked_words(ident)
        times = set(re.findall(r"\d{1,2}:\d{2}(?: ?[ap]m\b)?|\b\d{1,2} ?[ap]m\b", question, flags=re.I))
        id_text = f"{name}\n{part}"
        held_text = drive_text.spelled(id_text) if retried else id_text
        held = drive_text._held(held_text.casefold(), other | times)
        held.update(
            token.casefold() for token in drive_text._tokens(held_text) if any(char.isdigit() for char in token)
        )
        if (other or times) and not ((other and other <= held) or (times and times <= held)):
            return False
        if not drive_text.holds_named(id_text, question, retried=retried):
            return False
        if other or times:
            fits = True
    return fits


SHORT = 4  # words: a question this short needs all its rare words in one ticket
JIRA_HITS, JIRA_SHOWN = 8, 3  # tickets one text search returns, and the best of them shown with their passage


def _jira_words(question):
    """-> (the question's words as the checks count them, the words Jira is asked, longest first). Words that say little
    (out, left, run, day) neither ask nor count. Jira gets the words as written ("stale"), not as counted ("stal"): its
    own word endings would not meet the cut ones."""
    asked = drive_text.asked_words(question)
    asked = (asked - jira_ticket.LOW) or asked
    # a short question needs every word, a longer one three in five: a field word goes only when that asks no more of a ticket
    fewer = asked - jira_ticket.FIELD_WORDS
    if fewer and jira_ticket.needed(len(fewer)) <= jira_ticket.needed(len(asked)):
        asked = fewer
    written = {}
    for word in drive_text.cased(question):
        for stem in drive_text.asked_words(word):
            written.setdefault(stem, word)
    return asked, sorted((written.get(w, w) for w in asked), key=lambda w: (-len(w), w.casefold()))


MEANING = concurrent.futures.ThreadPoolExecutor(max_workers=2, thread_name_prefix="jira-meaning")
MEANING_WAIT = 2.5  # seconds an answer waits for the meaning of a question to be measured; later it goes without it


def _jira_text(args, state, now):
    """Jira asked for an ordinary question both ways: by its words (`_jira_by_words`) and by meaning (tickets kept in the
    page index file, see graph_jira_index). The best three tickets show; one found by meaning alone has passed the index's
    floor and holds every name, number and "not" of the question. The meaning is asked beside the words and never waited for
    past MEANING_WAIT. -> facts (possibly none) or None."""
    ask = state.get("jira_meaning")
    question = args["question"]
    pending = (
        MEANING.submit(ask, question)
        if callable(ask) and _canonical_allowed(args, state, SOURCE_TOOL["jira"])
        else None
    )
    out = _jira_by_words(args, state, now)
    if pending is None:
        return out
    try:
        found = pending.result(timeout=MEANING_WAIT)
    except Exception:  # noqa: BLE001  late or silent: the words answer alone
        found = []
    if not found or not _canonical_allowed(args, state, SOURCE_TOOL["jira"]):
        return out
    failed = out is None
    out = out or {
        "facts": [],
        "freshness": "fresh",
        "provenance": {"source": "jira", "fetched_at": ct_stamp.stamp(now)},
    }
    shown = {f["ref"] for f in out["facts"]}
    for row in found:
        if len(out["facts"]) >= JIRA_SHOWN:
            break
        if row["key"] in shown or graph_workspace_exclude.TGP.search(row["title"]):
            continue
        if graph_workspace_exclude.shown_left_out(row["title"], row["passage"]):
            continue
        due = f", due {row['due']}" if row["due"] else ""
        out["facts"].append(
            {
                "subject": f"Jira {row['key']}",
                "value": f"{row['status']}{due}, last changed {row['updated']}\n{row['title']}. {row['passage']}",
                "revised": row["updated"],
                "ref": row["key"],
                "by_meaning": True,
            }
        )
    return None if failed and not out["facts"] else out  # a failed search that shows nothing is not "no match"


def _jira_by_words(args, state, now):
    """Jira asked for an ordinary question, by the question's own words: one read-only text search over title, description
    and comments (LIFE, LOS8 and JFM, with the login of `jira_ticket`, nothing wider), the best few tickets, and for each the
    passage that answers with its key, status and day. Client matter (TGP, TPG) and private lines never leave. The grant
    is checked before and after the read, as for `jira_ticket`. -> facts (possibly none: nothing fits) or None."""
    search = state.get("jira_text")
    question = args["question"]
    if not callable(search) or not _canonical_allowed(args, state, SOURCE_TOOL["jira"]):
        return None
    asked, words = _jira_words(question)
    if not words:
        return {"facts": [], "freshness": "fresh", "provenance": {"source": "jira", "fetched_at": ct_stamp.stamp(now)}}
    try:
        rows = search(words, JIRA_HITS)
    except jira_ticket.TicketError:
        return None
    if not _canonical_allowed(args, state, SOURCE_TOOL["jira"]):
        return None
    facts = []
    # a ticket whose title names TGP or TPG stays out whole; for the rest only what would be shown is checked (below)
    rows = [r for r in rows if not graph_workspace_exclude.TGP.search(r["summary"])]
    retried = any(r.get("retried") for r in rows)
    if retried:  # found by fewer words: every word but filler must be there ("new" and "old" are none)
        asked = drive_text.fit_words(question, drive_text.asked_words(question))
    held = {r["key"]: drive_text._held(f"{r['summary']} {r['text']}".casefold(), asked) for r in rows}
    rare = {w for w in asked if sum(w in h for h in held.values()) <= len(rows) // 2} if len(rows) >= 5 else set()
    rare = rare or set(asked)
    # "due" is a field of every ticket, not what tells one from another: when nothing else is rare, all the rest is needed
    plain = asked - jira_ticket.FIELD_WORDS or set(asked)
    rare, every = (rare & plain, False) if rare & plain else (plain, True)
    need = jira_ticket.needed(len(asked))
    for row in rows:
        text = drive_text.safe(drive_text.labelled(f"{row['summary']}\n{row['text']}"))
        # a line that may not be shown (TGP, email text, a secret value) is never the answer: the next best line is
        text = "\n".join(x for x in text.split("\n") if not graph_workspace_exclude.shown_left_out("", x))
        part = drive_text.passage(text, question, None, FACT_MAX)
        if part and graph_workspace_exclude.shown_left_out(row["summary"], part):  # still a doubt: nothing is shown
            part = ""
        said = drive_text._held(f"{row['summary']} {part}".casefold(), asked)
        if retried:  # a number is held when the text writes it, also a short one
            said |= {
                t.casefold() for t in drive_text._tokens(drive_text.spelled(f"{row['summary']} {part}")) if t.isdigit()
            }
        if retried and not (asked <= said and drive_text.holds_named(f"{row['summary']}\n{part}", question)):
            part = ""  # a record that lacks a word of the question may say the opposite
        if part and (rare <= said if every or len(asked) <= SHORT else len(said) >= need and said & rare):
            named = len(drive_text._held(row["summary"].casefold(), asked))
            facts.append((len(said) + named, row["updated"], row, part))
    facts.sort(
        key=lambda f: (f[0], f[1]), reverse=True
    )  # the best fit first (a word of the title counts twice), then the newest
    return {
        "facts": [
            {
                "subject": f"Jira {row['key']}",
                "value": f"{row['status']}{', due ' + row['due'] if row.get('due') else ''}, last changed {row['updated']}\n{part}"
                + jira_ticket.subtask_lines(row),
                "revised": row["updated"],
                "ref": row["key"],
            }
            for _, _, row, part in facts[:JIRA_SHOWN]
        ],
        "freshness": "fresh",
        "provenance": {"source": "jira", "fetched_at": ct_stamp.stamp(now)},
    }


def _drive_open(question, args, state):
    """True when Drive can be asked for this caller at all: both readers exist and both live grants stand."""
    account = "bytalos" if re.search(r"\bbytalos\b", question, re.I) else "personal"
    return (
        callable(state.get("drive_search"))
        and callable(state.get("drive_read"))
        and all(_drive_allowed(args, state, account, tool) for tool in ("drive_search", "drive_read"))
    )


def _stopped(args):
    """True once the question that began a Drive call has ended without using it."""
    event = args.get("_stop")
    return isinstance(event, threading.Event) and event.is_set()


def _drive_none(args, account, now, fetched=None):
    """Drive was asked and holds nothing that fits an ordinary question: no fact, and no 'could not be read' either."""
    note = args.get("_note")
    if isinstance(note, dict):
        note["drive_quiet"] = True
    return {
        "facts": [],
        "freshness": "fresh",
        "provenance": {"source": "drive", "account": account, "fetched_at": fetched or ct_stamp.stamp(now)},
    }


def _asked(source, args, state, now):
    """-> {"facts", "freshness", "provenance"} from one source for this question, or None (unavailable). Never raises."""
    try:
        if source == "graph":
            entity = args.get("entity")
            canonical = (
                False  # True when the facts were read from Jira, GitHub and Notion just now, not from the derived graph
            )
            if args.get("check") == "untraced_work":
                if state.get("canonical_records"):  # tickets are not in the graph: read them now
                    nodes, edges, read = _records(state, {}) or (None, None, None)
                    if nodes is None:
                        return None
                    data = {
                        **untraced_work(nodes, edges),
                        "provenance": {"source": "jira+github+notion", "fetched_at": ct_stamp.stamp(read)},
                    }
                    canonical = True
                else:
                    data = _served("graph_untraced_work", "Workspace:personal", state)
                    if not data["tickets"]:
                        return None  # a graph with no tickets cannot say which are untraced: unknown, not "0 of 0"
                facts = [
                    {"subject": f"no requirement evidence {key}", "value": "no IMPLEMENTS link in the graph"}
                    for key in data["untraced"]
                ]
                facts.append(
                    {"subject": "untraced active tickets", "value": f"{data['untraced_count']} of {data['active']}"}
                )
                return {"facts": facts, **_cite(data), **({"as_source": "jira"} if canonical else {})}
            if not entity:
                return None
            start = _start("graph_related", {"entity": entity})
            if _routine("graph_related", start) and state.get(
                "canonical_records"
            ):  # a ticket or requirement: the sources that own it
                nodes, edges, read = _records(state, {}) or (None, None, None)
                if nodes is None or start not in nodes:
                    return None
                data = {
                    **answer("graph_related", start, nodes, edges),
                    "provenance": {"source": "jira+github+notion", "fetched_at": ct_stamp.stamp(read)},
                }
                canonical = True
            else:
                try:
                    data = _served("graph_related", start, state, entity, args)
                except GraphError as refusal:
                    note = args.get(
                        "_note"
                    )  # a name two nodes carry, or no node carries, is said so; only a real outage stays "unavailable"
                    if isinstance(note, dict) and LIFE_ENTITY.match(entity):
                        if isinstance(refusal, Ambiguous):
                            note["graph"] = {"candidates": refusal.candidates, "matches": refusal.matches}
                        elif refusal.reason == "not_found":
                            note["graph"] = {"none": True}
                    return None
            facts = [
                {
                    "subject": f"{k['type']} {k['direction']} {k['node']}"
                    + (f" ({k['name']})" if k.get("name") else ""),
                    "value": f"{k['basis']} {k['ref']} {k.get('evidence_at') or ''}".strip(),
                    "basis": k["basis"],
                }
                for k in data["related"]
            ]
            held = sorted(
                (k for k in data["related"] if k["direction"] == "out" and k["type"] in PERSON_LINKS and k.get("name")),
                key=lambda k: k.get("evidence_at") or "",
                reverse=True,
            )
            if (
                data.get("rel") or held
            ):  # a person: the whole record is one fact, so the three-fact cap cannot hide a company
                said = [f"{data['rel']} ({data.get('relc') or 'low'} confidence)"] if data.get("rel") else []
                said += [f"{k['type']} {k['name']} {k.get('evidence_at') or ''}".strip() for k in held]
                facts.insert(0, {"subject": f"record {entity}", "value": _short("; ".join(said))})
            if "status" in data:
                facts.append({"subject": f"status {entity}", "value": data["status"]})
            return {"facts": facts, **_cite(data), **({"as_source": "jira"} if canonical else {})}
        if source == "honcho":
            if args.get("ticket") and state.get("jira_read"):
                args = {**args, "ticket_title": state["jira_read"](args["ticket"]).get("summary", "")}
            got = state["honcho"](
                {"workspace": "Personal", "query": args["question"][:300], "top_k": 3, "_client": args.get("_client")}
            )
            facts = [{"subject": s, "value": v} for s, v in (_memory_fact(i, args) for i in got.get("items") or [])]
            return {
                "facts": facts,
                "freshness": "fresh",
                "provenance": {"source": "honcho", "count": len(facts), "fetched_at": ct_stamp.stamp(now)},
            }
        if source == "jira" and not args.get("ticket"):
            return _jira_text(args, state, now)
        if source == "calendar":  # LOS8-41 part C: only after the caller's own calendar grant (see `authorized`)
            account = "bytalos" if re.search(r"\bbytalos\b", args["question"], re.I) else "personal"
            return calendar_question.read(args["question"], account, state["calendar_events"], now)
        if source == "jira":
            key = args.get("ticket")
            record = state["jira_read"](key)
            kids = [f"{k['key']} {k['status']}" for k in record.get("subtasks") or []]  # LOS8-41 part C
            return {
                "facts": [{"subject": f"status {key}", "value": record["status"]}]
                + ([{"subject": f"sub-tasks {key}", "value": "; ".join(kids)}] if kids else []),
                "freshness": "fresh",
                "provenance": {"source": "jira", "key": key, "fetched_at": ct_stamp.stamp(now)},
            }
        if source == "drive":
            account = "bytalos" if re.search(r"\bbytalos\b", args["question"], re.I) else "personal"
            # a question opens what it finds, so it asks only for files that can be opened; a summary names any file
            search, read = state.get("drive_find") or state.get("drive_search"), state.get("drive_read")
            if not callable(search) or not callable(read) or not _drive_allowed(args, state, account, "drive_search"):
                return None
            quiet = bool(args.get("_quiet"))  # an ordinary question: a file that does not fit is no fact and no failure
            query = (
                args.get("_find")
                or args.get("_drive_query_override")
                or (_drive_query(args["question"]) if quiet else args["question"][:300])
            )
            if not query:
                return _drive_none(args, account, now) if quiet else None
            pool = concurrent.futures.ThreadPoolExecutor(max_workers=DRIVE_HITS + 1)
            quits = {}  # per file: set when the question stops waiting for it, or is over; its work ends then
            try:
                began = time.monotonic()
                limit = began + DRIVE_SECONDS
                if args.get("_due"):
                    # a little before the answer stops waiting for Drive: what was read in time can still be used
                    limit = min(limit, args["_due"] - DRIVE_SPARE)

                def _within_limit(future, by=None):
                    """-> (finished, value or None); a call that raised is finished with None; one still running is not."""
                    concurrent.futures.wait([future], timeout=max(0.0, (by or limit) - time.monotonic()))
                    if not future.done():
                        return False, None
                    return True, (future.result() if future.exception() is None else None)

                try:
                    done, found = _within_limit(pool.submit(search, account, query, DRIVE_FOUND))
                    if not done:
                        DRIVE_WHY["out_of_time"] += 1
                        return memory_router._LATE  # late: the router names it once, as could_not_be_read
                except Exception:  # noqa: BLE001
                    return None
                if not _drive_allowed(args, state, account, "drive_search") or _stopped(args):
                    return None
                rows = found.get("results") if isinstance(found, dict) else None
                fetched = found.get("fetched_at") if isinstance(found, dict) else None
                if not isinstance(rows, list):
                    return None
                retried = bool(args.get("_drive_retry"))
                if (
                    not rows
                    and quiet
                    and not args.get("_find")
                    and not retried
                    and limit - time.monotonic() >= DRIVE_RETRY_ROOM
                ):
                    fewer = _drive_fewer(args["question"], query)
                    if fewer:  # Drive wants every word: it is asked once more for fewer of them, inside the same limit
                        # late or failed: None
                        _, again = _within_limit(pool.submit(search, account, fewer, DRIVE_FOUND))
                        if not _drive_allowed(args, state, account, "drive_search") or _stopped(args):
                            return None
                        if isinstance(again, dict) and isinstance(again.get("results"), list):
                            rows, fetched, retried = again["results"], again.get("fetched_at"), True
                if not rows and quiet:
                    return _drive_none(args, account, now, fetched)
                if not rows:
                    return {
                        "facts": [
                            {
                                "subject": f"Drive search {account}",
                                "value": "No matching file was returned by the authorized Drive search.",
                            }
                        ],
                        "freshness": "fresh",
                        "provenance": {
                            "source": "drive",
                            "account": account,
                            "fetched_at": fetched or ct_stamp.stamp(now),
                        },
                    }
                doc, part, opened, hidden, in_part, find = None, "", False, 0, False, args.get("_find")
                late_file = False
                rows = [
                    r
                    for r in _newest_first(rows)
                    if not (isinstance(r, dict) and r.get("id") in args.get("_drive_seen", ()))
                ]
                room = DRIVE_HITS - len(
                    args.get("_drive_seen", ())
                )  # three files for the whole question, both searches together
                if room <= 0 or not rows:
                    return _drive_none(args, account, now, fetched)
                hits = [h for h in rows[:room] if isinstance(h, dict) and isinstance(h.get("id"), str)]
                if len(hits) < len(rows[:room]) or not _drive_allowed(args, state, account, "drive_read"):
                    return None
                if quiet:  # an ordinary question opens a file whose name has to do with it; one found by content only comes last
                    hits = _by_name(
                        [h for h in rows if isinstance(h, dict) and isinstance(h.get("id"), str)],
                        args["question"],
                        args.get("_find"),
                    )[:room]
                # the reads run together, not one after the other; they are weighed in relevance order, the first that fits wins
                # the whole service has DRIVE_PLACES file reads at a time, over every question: a question gets a place in
                # its own time or leaves Drive out; a read that outlives its question keeps its place until it ends
                if not hits:
                    return _drive_none(args, account, now, fetched) if quiet else None
                if not DRIVE_PLACES.acquire(timeout=max(0.0, limit - time.monotonic())):
                    DRIVE_WHY["no_place"] += 1
                    return memory_router._LATE
                # an ordinary question reads one file at a time (the next only when it is needed); a named one reads together
                places = 1 if quiet else 1 + sum(DRIVE_PLACES.acquire(blocking=False) for _ in hits[1:])

                turns = [threading.Event() for _ in hits]  # set when a file is worked on, failed, or never started

                def held_read(rank, h, end):
                    quit_ = quits[rank]

                    def over():
                        return quit_.is_set() or _stopped(args)

                    def wait_turn():  # the better-ranked files go first, while they are inside Drive's limit
                        return all(
                            turns[k].wait(max(0.0, limit - time.monotonic())) or turns[k].is_set() for k in range(rank)
                        )

                    mark, mark_for = (
                        drive_text.PARSE_TURN.set(wait_turn),
                        drive_text.READ_FOR.set((h, end, over, quiet)),
                    )
                    try:
                        if _stopped(args):  # the question is over: no file is opened for it
                            return None
                        return read(account, h["id"], find, args["question"])
                    except Exception as error:
                        DRIVE_WHY[getattr(error, "why", "network")] += (
                            1  # the true cause, counted; users see one reason
                        )
                        raise
                    finally:
                        drive_text.READ_FOR.reset(mark_for)
                        drive_text.PARSE_TURN.reset(mark)
                        turns[rank].set()
                        DRIVE_PLACES.release()

                reads = []

                ends = {}

                def start(k):
                    # one file at a time: while a later file may still be read, this one has two thirds of the time that is left
                    now = time.monotonic()
                    ends[k] = now + (limit - now) * 2 / 3 if quiet and k < len(hits) - 1 else limit
                    quits[k] = threading.Event()
                    future = pool.submit(held_read, k, hits[k], ends[k])
                    # a read cancelled before it began gives its place back too
                    future.add_done_callback(
                        lambda f: (DRIVE_PLACES.release(), turns[k].set()) if f.cancelled() else None
                    )
                    reads.append(future)

                for k in range(places):
                    start(k)
                if not quiet:
                    for event in turns[places:]:  # files that got no place are not waited for
                        event.set()
                    if isinstance(args.get("_note"), dict):  # they were not opened: counted, never named
                        for h in hits[places:]:
                            args["_note"].setdefault("unreadable", set()).add(h["id"])
                for k, hit in enumerate(hits):
                    file_id = hit["id"]
                    if k >= len(reads):
                        if not quiet:
                            break
                        # the next file only when the one before was read and does not fit, and time is left for it
                        short = limit - time.monotonic() < DRIVE_NEXT
                        if short or not DRIVE_PLACES.acquire(blocking=False):
                            late_file = True
                            DRIVE_WHY["out_of_time" if short else "no_place"] += 1
                            if isinstance(args.get("_note"), dict):
                                args["_note"].setdefault("unreadable", set()).update(h["id"] for h in hits[k:])
                            break
                        start(k)
                    finished, got = _within_limit(reads[k], ends[k])
                    if not finished:  # this file is late: counted, never named; a lower one that is read may still fit
                        quits[k].set()  # and its work ends here: nothing of it goes on after the question
                        late_file = True
                        DRIVE_WHY["out_of_time"] += 1
                        turns[k].set()  # a later file is not held back by this one
                        if isinstance(args.get("_note"), dict):
                            args["_note"].setdefault("unreadable", set()).add(file_id)
                        continue
                    if not _drive_allowed(args, state, account, "drive_read"):
                        return None
                    got = got if isinstance(got, dict) else {}
                    name = drive_text.safe(str(got.get("name") or hit.get("name") or file_id)).strip()
                    if not name or drive_text.LEFT_OUT in name:  # a name gets the cleaning the text gets
                        name = "a file"
                    cut = (
                        got.get("text_note") == "read_in_part"
                    )  # the file went on past the limit: read in part, not unread
                    if isinstance(got.get("text"), str):
                        opened, text = True, drive_text.safe(got["text"])
                        if cut:
                            in_part = True
                            if isinstance(args.get("_note"), dict):
                                args["_note"].setdefault("partly", set()).add(file_id)
                        hidden += got.get("private_lines_left_out") or 0
                        part = drive_text.passage(text, args["question"], find, FACT_MAX)
                        if not part and not find and drive_text.answers(name, args["question"]):
                            part = text[:FACT_MAX]
                        if quiet and graph_workspace_exclude.TGP.search(f"{name}\n{part}"):
                            part = (
                                ""  # client matter (TGP, TPG) in the file's name or the passage shown: it shows nothing
                            )
                        fits = (
                            _drive_fits(name, part, args["question"], retried, find)
                            if quiet
                            else drive_text.answers(f"{name} {part}", args["question"])
                        )
                        if part and (find or fits):
                            doc = got
                            break
                    if (
                        not isinstance(got.get("text"), str) or got.get("tabs_not_read") or got.get("rows_not_read")
                    ):  # it may hold the answer unread
                        note = args.get("_note")
                        if isinstance(note, dict):
                            note.setdefault("unreadable", set()).add(file_id)  # counted, never named: it was not opened
                if doc is None and late_file:
                    return memory_router._LATE  # nothing that was read fits and a file is late: left out, named once
                if doc is None and not opened:
                    return None
                if doc is None and quiet:
                    if not retried and not find and limit - time.monotonic() >= DRIVE_RETRY_ROOM:
                        fewer = _drive_fewer(args["question"], query)
                        if fewer:
                            return _asked(
                                "drive",
                                {
                                    **args,
                                    "_drive_query_override": fewer,
                                    "_drive_retry": True,
                                    "_drive_seen": {
                                        hit["id"] for hit in hits[: len(reads)]
                                    },  # not opened again, and counted
                                    "_due": limit + DRIVE_SPARE,
                                },
                                state,
                                now,
                            )
                    return _drive_none(args, account, now, fetched)
                if doc is None:
                    doc, said = {"fetched_at": fetched}, "The files that were found do not state this"
                    if in_part:  # a file cut at a limit was only read in part: that is said, not "does not state this"
                        said = "The files that were found do not state this in the part that was read"
                    facts = [{"subject": f"Drive search {account}", "value": f"{said}{_hidden(hidden)}."}]
                else:
                    link, modified = doc.get("web_view_link"), doc.get("modified")
                    if (
                        not isinstance(doc.get("name"), str)
                        or not isinstance(link, str)
                        or not isinstance(modified, str)
                    ):
                        return None
                    late = f"; {doc['rows_not_read']} row(s) were not read" if doc.get("rows_not_read") else ""
                    late += "; read in part" if doc.get("text_note") == "read_in_part" else ""
                    said = f"{link} (last changed {modified}{_hidden(hidden)}{late})\n{part}"
                    facts = [{"subject": f"Drive file {name}", "value": said}]
                return {
                    "facts": facts,
                    "freshness": "fresh",
                    "provenance": {
                        "source": "drive",
                        "account": account,
                        "fetched_at": doc.get("fetched_at") or fetched or ct_stamp.stamp(now),
                    },
                }
            finally:
                for event in quits.values():  # the question is over: no read goes on working for it
                    event.set()
                pool.shutdown(wait=False, cancel_futures=True)  # a late call is left behind, never waited for
        target = {
            "source": source,
            "path" if source == "github" else "page_id": args.get(
                "github_path" if source == "github" else "notion_page"
            ),
        }
        got = state["lookup"](target)
        subject = f"{source} {target.get('path') or target.get('page_id')}"
        return {
            "facts": [{"subject": subject, "value": _short(got["content"])}],
            "freshness": got["freshness"],
            "revision": got["revision"],
        }
    except Exception:  # noqa: BLE001  any source failure is "unavailable", never a guess
        return None


def _grant_live(access, agent, tool, now):
    """True when `agent` holds a live (unrevoked, unexpired) Personal grant for `tool`, whatever its action, right now. Read from the grant file, never from the graph."""
    for grant in access.grants:
        if (
            grant.principal == agent
            and grant.tool == tool
            and grant.tenant == "personal"
            and not grant.revoked
            and grant.expires > now
        ):
            return True
    return False


def resolve_owner(args, state, now):
    """Who may be routed a tool: the agents the graph says use it, each re-checked against the live grant file, then against Concord's claims.
    Graph relevance finds candidates and never grants; a claim is read only when the caller holds the orchestrator's own `agent_status` grant,
    otherwise it is reported `denied`, and with no claim source `unknown`. An agent is `eligible` only with a live grant and a positive finding that it is online and holds no claim; anything unknown never is."""
    entity = args.get("entity")
    if not isinstance(entity, str) or not entity.startswith("Tool:"):
        raise GraphError("invalid_argument")
    if not _canonical_allowed(args, state, "graph_related"):
        return {
            "status": "denied",
            "tool": entity,
            "candidates": [],
            "eligible": [],
            "route": [],
            "skipped": {"graph": "denied"},
        }
    data = _asked("graph", {**args, "check": None}, state, now)
    if data is None:
        return {
            "status": "DEGRADED",
            "tool": entity,
            "candidates": [],
            "eligible": [],
            "route": [],
            "skipped": {"graph": "unavailable"},
        }
    agents = sorted({f["subject"].split(":", 1)[1] for f in data["facts"] if f["subject"].startswith("USES in Agent:")})
    evidence = {
        f["subject"].split(":", 1)[1]: f["value"] for f in data["facts"] if f["subject"].startswith("USES in Agent:")
    }
    tool = entity.split(":", 1)[1]
    from lifeos.platform.gate import mcp_access  # noqa: PLC0415

    access = state.get("access") or mcp_access.load()
    stamp = now if now.tzinfo else now.replace(tzinfo=timezone.utc)
    claims, claim_note, all_rows, registered = {}, "unknown", [], []
    if not _canonical_allowed(args, state, "agent_status"):
        claim_note = "denied"
    elif state.get("claims") is None:
        claim_note = "unknown"
    else:
        try:
            listing = state["claims"](args)
            rows = listing.get("agents") or []
            all_rows = [r for r in rows if isinstance(r, dict)]
            registered = [r for r in listing.get("registered") or [] if isinstance(r, dict)]
            for r in rows:
                if isinstance(r, dict) and r.get("agent"):
                    claims.setdefault(r["agent"], []).append(r)
            claim_note = "checked"
        except Exception:  # noqa: BLE001  an unreadable claim source is unknown, never free
            claim_note = "unknown"
    out, targets, done = [], [], state.get("completed")
    for agent in agents:
        live = _grant_live(access, agent, tool, stamp)
        claim, why = _availability(claim_note, claims.get(agent))
        windows, refused = [], []
        if live and state.get("attest") is not None:
            seen, refused = window_assertion.verified_windows(agent, state["attest"])
            for (name, ident), info in sorted(seen.items()):
                note = {}
                state_word = _window_state(
                    claim_note, all_rows, name, ident, info.get("concord", "-"), registered, done, note
                )
                windows.append({"window": name, "id": ident, "surface": info["surface"], "state": state_word, **note})
        if windows:
            free = [w for w in windows if w["state"] == "free"]
            claim, why = (
                ("free", "verified_window")
                if free
                else ("claimed", None)
                if any(w["state"] == "busy" for w in windows)
                else ("offline", None)
                if all(w["state"] == "offline" for w in windows)
                else (
                    "unknown",
                    "no_claim_evidence"
                    if any(w["state"] == "no_claim_evidence" for w in windows)
                    else "window_state_unknown",
                )
            )
            targets += [{"agent": agent, "window": w["window"], "id": w["id"]} for w in free]
        elif live and refused and claim == "unknown":
            why = "session_unverified:" + refused[0]
        row = {"agent": agent, "graph": evidence[agent], "grant": "live" if live else "none", "claim": claim}
        out.append({**row, **({"reason": why} if why else {}), **({"windows": windows} if windows else {})})
    # Eligible: a live grant AND a positive finding (an online agent row or a Mac-confirmed window holding no claim); unknown, denied, ambiguous, offline or held never is.
    eligible = [c["agent"] for c in out if c["grant"] == "live" and c["claim"] == "free"]
    by_principal = {t["agent"] for t in targets}
    route = sorted({t["window"] for t in targets} | {a for a in eligible if a not in by_principal})
    unresolved = {c["claim"] for c in out if c["grant"] == "live" and c["claim"] in ("unknown", "denied", "ambiguous")}
    reasons = sorted({c["reason"] for c in out if c["grant"] == "live" and c.get("reason")})
    status = "DEGRADED" if unresolved else "OK" if eligible else "UNKNOWN"
    skipped = (
        {}
        if not unresolved
        else {"claims": claim_note if claim_note != "checked" else (reasons[0] if reasons else "unknown")}
    )
    return {
        "status": status,
        "tool": entity,
        "candidates": out,
        "eligible": eligible,
        "targets": targets,
        "route": route,
        "claims": claim_note,
        "skipped": skipped,
        "plan": ["graph", "grants", "claims"],
        "fetched_at": ct_stamp.stamp(now),
    }


def _window_state(claim_note, all_rows, name, ident, concord="-", registered=(), completed=None, note=None):
    """-> free | busy | offline | no_claim_evidence | unknown for one Mac-confirmed window, judged on the Mac's live row (name and id, exactly one) and Concord's `claim`
    text when the row or its recorded Concord id gives one (an unreadable claim is `no_claim_evidence`, never free). Free: online, no claim, and idle with no ticket,
    or finished with a ticket, or idle with a ticket and a signed completion for its current dispatch (`completed(ticket, key, window)`); never on a blocker."""
    if claim_note != "checked":
        return "unknown"
    mine = [r for r in all_rows if r.get("agent") == name and str(r.get("window")) == str(ident)]
    if len(mine) != 1:
        return "unknown"
    row = mine[0]
    if row.get("online") is not True:
        return "offline"
    claim = row.get("claim")
    if not isinstance(claim, str) and concord not in ("-", "", "ambiguous"):
        bound = [r for r in all_rows if r.get("id") == concord and r.get("window") is None]
        known = [r for r in registered if r.get("id") == concord]
        if len(bound) == 1 and bound[0].get("online") is True:
            claim = bound[0].get("claim")
        elif len(bound) <= 1 and len(known) == 1:
            # presence rows expire while a window idles; Concord's registry of ids does not, and holds the same exclusive-claim evidence
            claim = known[0].get("claim")
    if not isinstance(claim, str) and ("claim" in row or concord not in ("-", "")):
        return "no_claim_evidence"  # a claim field that is not text, or a recorded Concord id whose claim cannot be read: unreadable evidence, never "no claim"
    claim = (
        claim if isinstance(claim, str) else ""
    )  # Concord holds no claims since the agent layer reset: judged on the Mac row
    ticket = row.get("ticket")
    free_state = row.get("state") == ("idle" if ticket in ("-", None, "") else "finished")
    why = f"state_{row.get('state')}"
    if (
        not free_state and row.get("state") == "idle"
    ):  # a ticketed idle window is free once its own signed completion of its current dispatch is found
        why = "no_dispatch_key" if not row.get("key") else "completion_not_found"
        with suppress(Exception):  # unreadable evidence is not a completion
            free_state = bool(row.get("key") and completed(ticket, row["key"], name))
    if claim or not free_state:
        (note if note is not None else {})["reason"] = "claim_held" if claim else why
        return "busy"
    return "free"


def _availability(claim_note, rows):
    """-> (claim word, reason or None) for one candidate. `free` only from exactly one status row of that exact name that is online and holds no claim.
    The candidate names are access principals and the status rows name windows and Concord agents; no mapping between them is recorded anywhere, so a
    candidate is never matched by similarity: no row of that name is `unknown` (`no_status_row_for_principal`), several rows `ambiguous`."""
    if claim_note != "checked":
        return claim_note, None
    if not rows:
        return "unknown", "no_status_row_for_principal"
    if len(rows) > 1:
        return "ambiguous", "several_status_rows"
    row = rows[0]
    if not isinstance(row.get("claim"), str):
        return "unknown", "no_claim_evidence"  # the row does not carry a claim field: not evidence of no claim
    if row["claim"]:
        return "claimed", None
    if row.get("online") is not True:
        return "offline", None
    return "free", None


NAME = re.compile(r"[A-Z][a-z]+(?: [A-Z][a-z]+)*")
MAX_NAMES = 3
ONE_NAMESAKE = "one_namesake"  # the question has a first name that one person carries: never guessed
# words that open a question or fill it, never a name: "Who is Bob Balch?" names Bob Balch, not "Who"
LEAD = frozenset(
    "who whom whose what where when why how which is are was were does do did can could would should will tell find "
    "show list give get the a an about please has have any status for no yes not and but or if so then also".split()
)
# The owner asks every question, so his first name alone names no one else: three people in the graph share it, and
# "What should Jim focus on?" was answered AMBIGUOUS with them as candidates.
OWNER = frozenset({"jim"})
WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9'&.-]*")
# "Is <name> a person?", "Is <name> on the people list?": the subject is a person, so a company or a ticket that
# merely carries the words says nothing about it.
ASKS_IF_PERSON = re.compile(
    r"^\s*is\s[^?.]+?\s(?:(?:a(?:\s+real)?\s+(?:person|contact)|one of the people i know)(?:\s+(?:on|in) the people list)?"
    r"|(?:on|in) the people list)\s*\??\s*$",
    re.I,
)
# A question that asks for people: "who do I know ...", "who approved the move?", "anyone at ...". "who" followed by any verb
# asks for a person, not a list of verbs; "who is/are/was/were" asks for one only with "at" or "from" ("who is ... at"), so
# "Who is the delivery lead?" and a lone "person" or "who" are not: an ordinary word ("records", "lead") is never read as a
# company or a title and memory is asked.
PEOPLE_QUESTION = re.compile(
    r"\b(?:(?:people|persons?|someone|somebody|anyone|anybody|contacts?)\s+(?:who|that|at|in|from|with|for|to|i|we|do|does|"
    r"knows?|helps?|can|could|might|working)|who(?:'s|\s+(?:is|are|was|were))\s[^?.]*\b(?:at|from)|who(?:'s|\s+(?:is|are))\s+(?-i:[a-z]{3,}ing)\b|who\s+(?!(?:is|are|was|were)\b)[a-z]+)\b",
    re.I,
)
TOPIC_SKIP = LEAD | frozenset(
    "people person persons someone somebody anyone anybody contact contacts help helps helping with for and from into "
    "that this these those know knows knew some our my me us might may jim".split()
)
TOPIC_SHARE = 0.15  # a word that more than this share of people match says nothing about any one of them
LINK_WORDS = {
    "WORKS_AT": "works at",
    "WORKED_FOR": "worked for",
    "ADVISES": "advises",
    "CO_FOUNDER_OF": "co-founder of",
    "CONTACT_FOR": "contact for",
    "ATTENDED": "attended",
}


def _capitalized(question):
    """The capitalized names in a question, without its opening or filler words."""
    names = []
    for span in NAME.findall(question):
        words = span.split()
        while words and words[0].casefold() in LEAD:
            words.pop(0)
        if words and " ".join(words).casefold() not in OWNER:
            names.append(" ".join(words))
    return list(dict.fromkeys(names))[:MAX_NAMES]


def _seen(node_id, edges):
    """-> (source refs, newest evidence day) of one node, from its DOCUMENTED_IN links and every link's evidence day."""
    refs, days = set(), set()
    for (kind, src, dst), edge in edges.items():
        if node_id in (src, dst):
            if kind == "DOCUMENTED_IN" and src == node_id and edge.get("ref"):
                refs.add(edge["ref"])
            if edge.get("evidence_at"):
                days.add(str(edge["evidence_at"]))
    return sorted(refs), max(days) if days else None


def _clash(ids, nodes, edges, asked):
    """Every record that carries one asked name, with what tells them apart: kind, company, sources and last day seen."""
    out = []
    for node_id in ids:
        refs, day = _seen(node_id, edges)
        row = {
            **_candidate(node_id, nodes, edges),
            "kind": node_id.split(":", 1)[0],
            "name": nodes[node_id].get("name") or asked,
            "sources": refs[:3],
            "last_seen": day,
        }
        row["why"] = "; ".join(
            part
            for part in (
                f"{row['kind'].lower()} named {row['name']}",
                f"company {row['company']}" if row.get("company") else "no company on record",
                f"seen in {', '.join(row['sources'])}" if row["sources"] else "",
                f"last seen {day}" if day else "",
            )
            if part
        )
        out.append(row)
    return out


def _named_in(question, state, args=None, persons=False):
    """People and companies a question names in two to four words, capitalized or not, matched to the served graph in one
    read -> ([{"entity"}], clash), or None when the graph cannot be read. A name two records carry is the clash, never a pick."""
    try:
        nodes, edges, _ = _serve(state)
    except GraphError:
        return None
    labels = {}
    for node_id, node in nodes.items():
        if node.get("kind") in ("Person", "Company"):
            for label in (node.get("name"), *str(node.get("alias") or "").split("; ")):
                text = graph_life_key.norm(label)
                if " " in text:
                    labels.setdefault(text, set()).add(node_id)
    words, targets, i = WORD.findall(question), [], 0
    while i < len(words):
        for size in (4, 3, 2):
            span = " ".join(words[i : i + size])
            ids = labels.get(graph_life_key.norm(span)) if i + size <= len(words) else None
            if ids:
                if persons:  # a company of the same name is not the one asked about
                    ids = {n for n in ids if n.startswith("Person:")} or ids
                if len(ids) > 1:  # only the candidates are shown, so memory is read now, by the name they share
                    if args is not None:
                        nodes, edges, _why = _memory_verified(state, args, nodes, edges, span, ended=True)
                    return [], _clash(sorted(ids), nodes, edges, span)
                (node_id,) = ids  # the record's own name, so the graph read resolves it exactly as stored
                targets.append({"entity": f"{node_id.split(':', 1)[0]}:{nodes[node_id].get('name') or span}"})
                i += size
                break
        else:
            i += 1
    return targets[:MAX_NAMES], []


def _people_about(question, state, args):
    """A people question that names no one: the people whose own records carry the question's words (name, relationship,
    companies, meetings), at most three, each with why, its sources and the day last seen. None when nothing matches, the
    graph cannot be read, or the caller holds no live graph grant."""
    if not PEOPLE_QUESTION.search(question) or not _canonical_allowed(args, state, SOURCE_TOOL["graph"]):
        return None
    terms = list(
        dict.fromkeys(w for w in re.findall(r"[a-z0-9]+", question.casefold()) if len(w) >= 3 and w not in TOPIC_SKIP)
    )
    if not terms:
        return None
    try:
        nodes, edges, provenance = _serve(state)
    except GraphError:
        return None
    nodes, edges, gap = _memory_verified(state, args, nodes, edges, " ".join(terms), ended=True)
    texts = {n: [] for n, node in nodes.items() if node.get("kind") == "Person"}
    for n in texts:
        node = nodes[n]
        texts[n] += [
            (f"known as {node[f]}" if f != "rel" else f"relationship {node[f]}", node[f])
            for f in ("alias", "rel")
            if node.get(f)
        ]
    for (kind, src, dst), edge in sorted(edges.items()):
        name = nodes.get(dst, {}).get("name")
        if src in texts and name and kind != "DOCUMENTED_IN" and not edge.get("ended_only"):
            day = f" ({edge['evidence_at']})" if edge.get("evidence_at") else ""
            texts[src].append((f"{LINK_WORDS.get(kind, kind.lower())} {name}{day}", name))
    hits = {}
    for term in terms:
        found = {
            n: why for n, rows in texts.items() for why, text in rows if f" {term} " in f" {graph_life_key.norm(text)} "
        }
        if found and len(found) <= max(3, TOPIC_SHARE * len(texts)):
            hits[term] = found
    if not hits:
        return None
    score, why = {}, {}
    for found in hits.values():
        for n, reason in found.items():
            score[n] = score.get(n, 0) + 1 / len(found)
            why.setdefault(n, []).append(reason)
    seen = {n: _seen(n, edges) for n in score}
    ranked = sorted(score, key=lambda n: (-score[n], -(int((seen[n][1] or "0").replace("-", "") or 0)), n))[:3]
    people = [
        {
            "name": nodes[n].get("name") or n,
            "key": n.split(":", 1)[1],
            "why": _short("; ".join(dict.fromkeys(why[n]))),
            "sources": seen[n][0][:3],
            "last_seen": seen[n][1],
        }
        for n in ranked
    ]
    facts = [
        {
            "subject": f"person {p['name']}",
            "value": "; ".join(
                x
                for x in (
                    p["why"],
                    f"sources {', '.join(p['sources'])}" if p["sources"] else "",
                    f"last seen {p['last_seen']}" if p["last_seen"] else "",
                )
                if x
            )[:FACT_MAX],
            "source": "graph",
            "authority": "derived",
            "cite": {**provenance, "key": p["key"]},
        }
        for p in people
    ]
    return {"facts": facts, "people": people, "terms": sorted(hits), "gap": gap}


def _asked_first(question, entity, facts):
    """A question may only mention a name ("is LIFE OS V8 deferred?"). Canonical facts and facts that say one of the
    question's other words go first, so a fact that merely matches the name does not take their place among the three."""
    named = set(graph_life_key.norm(entity.split(":", 1)[1]).split())
    rest = {
        re.sub(r"(?:ing|ed|es|s)$", "", w) if len(w) > 4 else w
        for w in graph_life_key.norm(question).split()
        if w not in TOPIC_SKIP and w not in named and (len(w) > 2 or w[-1].isdigit())
    }

    def says(fact):
        words = graph_life_key.norm(f"{fact['subject']} {fact['value']}").split()
        return any(w == t or (len(t) > 3 and w.startswith(t)) for t in rest for w in words)

    return sorted(facts, key=lambda f: not (f["authority"] == "canonical" or says(f)))


def _discover_target(question, state, caller=None, reader=False, persons=False):
    """WP1/WP2: the one graph or ticket target a natural question names, from the question alone.

    -> ({"ticket", "entity"} | {"entity"} | None, ambiguous). A LIFE-n or LOS8-n key in the text is a ticket. A person or company
    named in two to four words, in any case, is matched to the served graph's names (two records with that name are the
    candidates, each with why). Failing that, a capitalized name (without the question's opening words) is
    resolved by `graph_life_key.resolve` against the person and company keys the graph holds; a name under both kinds, or
    two different targets, is ambiguous and never guessed. A ticket is never guessed from the words of its title. `caller` is
    the request, whose memory right and reads leave a withdrawn link out of the candidates. People are read only when
    `reader` says the caller holds the `graph_related` right (the callers check it): without it nothing is read. With
    `persons` the question asks about a person, so only a person is a target."""
    found = [{"ticket": k, "entity": k} for k in dict.fromkeys(re.findall(r"\b(?:LIFE|LOS8)-[0-9]{1,6}\b", question))]
    spoken = (
        _named_in(question, state, caller, persons) if reader else None
    )  # no right to read people: the graph is not read
    if spoken and spoken[1]:
        return None, spoken[1]
    found += spoken[0] if spoken else []
    for name in [] if spoken and spoken[0] else _capitalized(question):
        known = set()
        for kind in (
            (("Person",) if persons else ("Person", "Company")) if reader else ()
        ):  # no right to read people: no read is started
            try:
                _served("graph_related", _start("graph_related", {"entity": f"{kind}:{name}"}), state)
                known.add(graph_life_key.key(LIFE_KEY[kind], name))
            except Exception:  # noqa: BLE001  not in the graph, or the graph is unavailable: not a target
                continue
        hit = graph_life_key.resolve(name, known, kinds=("person", "co"))
        if known and hit is None:
            return None, True
        if not known and reader:  # a first name alone is a person question
            people = _people_named(name, state, caller)
            if people:
                return None, ONE_NAMESAKE if people == [True] else people
        if hit:
            found.append({"entity": ("Person:" if hit == graph_life_key.key("person", name) else "Company:") + name})
    if persons:
        found = [f for f in found if f["entity"].startswith("Person:")]
    return (found[0], False) if len(found) == 1 else (None, len(found) > 1)


def _people_named(first, state, args=None):
    """The people whose first name is `first`: [] when none or unreadable, [True] for exactly one (never guessed), else at most
    three {"key", "company"} candidates (no names)."""
    try:
        nodes, edges, _ = _serve(state)
    except Exception:  # noqa: BLE001  unreadable: nobody is offered
        return []
    ids = sorted(
        i
        for i, n in nodes.items()
        if n.get("kind") == "Person" and str(n.get("name") or "").split(" ", 1)[0].casefold() == first.casefold()
    )
    if len(ids) > 1 and args is not None:  # candidates are shown: what memory no longer states is left out of them
        nodes, edges, _why = _memory_verified(state, args, nodes, edges, first, ended=True)
    return [_candidate(i, nodes, edges) for i in ids[:3]] if len(ids) > 1 else ([True] if ids else [])


def _mark(shown, keys):
    shown.update(keys)
    if len(shown) > 500:
        shown.clear()


NEAR_SECONDS = 1.0
# Below this a text is clearly unrelated. Measured with nomic-embed-text on made-up questions: right answers in other words
# score 0.55 to 0.82, unrelated texts 0.31 to 0.55. It is low on purpose: one fact too many is better than a lost answer.
RELATED = 0.40


def _own_places(items, room):
    """Jira may fill the places the other sources leave: of the three places, a Drive, a Notion and a memory answer each
    keep theirs, so three Jira hits never push one of them off."""
    near = lambda i: (
        i["fact"].get("_near") is None or i["fact"]["_near"] >= RELATED
    )  # a memory counts only when it answers
    others = len(
        {
            i["fact"]["source"]
            for i in items
            if i["fact"]["source"] in ("drive", "notion") or (i["fact"]["source"] == "honcho" and near(i))
        }
    )
    own, kept = max(1, room - others), 0
    out = []
    for i in items:
        if i["fact"]["source"] == "jira":
            kept += 1
            if kept > own:
                continue
        out.append(i)
    return out


def _keep_memory(ranked, room):
    """The first `room` items. When no memory is among them, the memory nearest in meaning (unmeasured: Honcho's first)
    takes the place of the last fact that is not a status."""
    top = ranked[:room]
    is_memory = lambda i: i["fact"]["source"] == "honcho"
    near = lambda i: i["fact"].get("_near")
    memories = [i for i in ranked[room:] if is_memory(i) and (near(i) is None or near(i) >= RELATED)]
    places = [n for n, i in enumerate(top) if not i["subject"].startswith("status ")]
    if memories and places and not any(map(is_memory, top)):
        top[places[-1]] = max(memories, key=lambda i: near(i) or 0)
    return top


def _link_text(fact):
    """What a graph link says, in words: "AT in Role:1f (Head of product)" is about a job, not about the word "at"."""
    kind, _, rest = str(fact["subject"]).partition(" ")
    name = re.search(r"\((.+)\)$", rest)
    about = "person, job, role or employer" if kind in ("AT", *PERSON_LINKS) else kind.replace("_", " ").lower()
    return f"{about}: {name[1] if name else rest}"


def _on_topic(question, out, args, near, seconds):
    """Leave out what is clearly unrelated to a natural question by its meaning, never for its words: a memory far from it,
    and a graph link far from it when a memory is near. What was not measured stays, so a silent service changes nothing. With
    nothing left the answer is UNKNOWN."""
    name = str(args.get("entity") or "").partition(":")[2]
    bare = " ".join(re.sub(re.escape(name), " ", question, flags=re.I).split()) if name else question
    asked = []  # (fact, what it is, the question, the text): memories first, as the time may run out
    for fact in out["facts"]:
        if str(fact["subject"]).startswith("status ") and fact["source"] == "honcho":
            continue
        if fact["source"] == "honcho":
            asked.append((fact, "memory", question, str(fact["value"])))
        elif name and fact["source"] == "graph" and not str(fact["subject"]).startswith(("record ", "status ")):
            asked.append((fact, "link", bare or question, _link_text(fact)))
    asked.sort(key=lambda a: ("memory", "link").index(a[1]))
    numbers = near([a[2:] for a in asked], seconds) if near and asked else [None] * len(asked)
    answered = any(kind == "memory" and (n or 0) >= RELATED for (_, kind, *_), n in zip(asked, numbers))
    off = []
    for (fact, kind, *_), number in zip(asked, numbers):
        if number is None:
            continue
        fact["_near"] = number
        if number < RELATED and (kind != "link" or answered):
            off.append(id(fact))
    if off:
        out["left_out_as_unrelated"] = len(off)
        out["facts"] = [f for f in out["facts"] if id(f) not in off]
        if not out["facts"] and out["status"] == "OK":
            out["status"] = "UNKNOWN"


def _gate(out, state, args, remember):
    """WP4: at most three cited facts and one place more each for Jira and Drive, canonical first; for a natural question nothing already shown to this client shows
    again but the canonical status and the memories that answer, and a memory that answers keeps a place."""
    shown = state.setdefault("shown", {}).setdefault(args.get("_client"), set()) if remember else set()
    before = set(shown)
    items = [
        {
            "kind": "fact",
            "subject": f"{f['subject']} = {f['value']}",
            "cite": f["cite"],
            "confidence": 1.0 if f["authority"] == "canonical" else 0.8,
            "fact": f,
        }
        for f in out["facts"]
    ]
    # a memory that answers this question is given again, however often it was shown: every near one, and the first
    said = [i for i in items if remember and i["fact"]["source"] == "honcho"]
    again = {context_gate.item_key(i) for i in said if i is said[0] or (i["fact"].get("_near") or 0) >= RELATED}
    # read for this very question: a file, a rule page, a ticket and Jim's own goals
    again |= {
        context_gate.item_key(i)
        for i in items
        if i["fact"]["source"] in ("drive", "notion", "jira", "jim_context") and not i["subject"].startswith("status ")
    }
    got = context_gate.gate(items, shown=shown - again, limit=len(items))
    got["items"] = _own_places(got["items"], context_gate.MAX_ITEMS)
    new = [i["fact"] for i in got["items"]]
    status = next(
        (
            i["fact"]
            for i in items
            if i["fact"]["authority"] == "canonical"
            and i["subject"].startswith("status ")
            and context_gate.item_key(i) in before
            and i["fact"] not in new
        ),
        None,
    )  # a repeated question still answers with its canonical status, once
    if not got["items"] and not status:  # all of it was shown before: it is shown again, never an answer without facts
        got = context_gate.gate(items, limit=len(items))
        got["items"] = _own_places(got["items"], context_gate.MAX_ITEMS)
    # Jira and Drive are asked for every ordinary question and bring a place of their own: they never cost a memory its place
    brought = {i["fact"]["source"] for i in got["items"] if not i["subject"].startswith("status ")} & {"jira", "drive"}
    room = context_gate.MAX_ITEMS - bool(status)
    if remember and brought:
        far = lambda i: i["fact"]["source"] == "honcho" and (i["fact"].get("_near") or RELATED) < RELATED
        got["items"] = [i for n, i in enumerate(got["items"]) if n < room or not far(i)]  # only what fits fills them
        room += len(brought)
    kept = _keep_memory(got["items"], room) if remember else got["items"][:room]
    if remember:
        keys, later = [i["key"] for i in kept], SHOWN.get()
        _mark(shown, keys) if later is None else later.append((shown, keys))
    note = (
        {
            "restated": status["subject"],
            "note": "already shown in this conversation; the canonical status is shown again",
        }
        if status
        else {}
    )
    return {
        **out,
        "facts": [
            {k: v for k, v in f.items() if k != "_near"}
            for f in [*([status] if status else []), *(i["fact"] for i in kept)]
        ],
        "dropped": got["dropped"],
        **note,
    }


def weekly_risk(state, now):
    """The newest Weekly Review risk item (Agent Inbox key weekly-risk-*) as one cited fact; unreadable is DEGRADED, none is UNKNOWN."""
    out = {"status": "UNKNOWN", "facts": [], "conflicts": [], "used": [], "skipped": {}, "plan": ["inbox"]}
    out["fetched_at"] = ct_stamp.stamp(now)
    body = {"page_size": 1, "sorts": [{"timestamp": "created_time", "direction": "descending"}]}
    body["filter"] = {"property": "Key", "rich_text": {"starts_with": "weekly-risk-"}}
    try:
        client = state["inbox_client"]
        row = (client.query_data_source(agent_inbox.locate(client), body).get("results") or [None])[0]
        lines = (
            [agent_inbox._words(b) for b in agent_inbox._children(client, row["id"])] if row else []
        )  # the qualifiers are the page body
    except Exception:  # noqa: BLE001  a fixed word, never the cause
        return {**out, "status": "DEGRADED", "skipped": {"inbox": "unavailable"}}
    if row:

        def text(name):
            return "".join(
                t.get("plain_text", "")
                for t in row["properties"][name].get("rich_text") or row["properties"][name].get("title") or []
            )

        cite = {"source": "agent_inbox", "key": text("Key"), "revision": row.get("last_edited_time")}
        out.update(
            status="OK",
            used=["inbox"],
            facts=[
                {
                    "subject": text("Subject"),
                    "value": _short("\n".join(t for t in lines if t)),
                    "authority": "canonical",
                    "cite": cite,
                }
            ],
        )
    return out


OWNER_WORDS = OWNER | {"my", "me"}


def _owner_facts(question, args, state):
    """A question about the owner that names no record ("What should Jim focus on this week?") read nothing: every canonical
    source needs a named target. It is answered from the jim_context pack, under the caller's own live jim_context grant:
    the current quarter's goals, the active projects and what he owes, each a cited fact. Nothing when the pack or the
    grant is missing."""
    read = state.get("jim_context")
    if read is None or not OWNER_WORDS & {w.casefold() for w in re.findall(r"[A-Za-z]+", question)}:
        return []
    if not _canonical_allowed(args, state, "jim_context"):
        return []
    try:
        pack = read()
    except Exception:  # noqa: BLE001  an unreadable pack is no facts, never the cause
        return []
    facts = []
    goals = pack.get("goals") or {}
    if goals.get("status") == "ok" and goals.get("goals"):
        cite = {"source": goals["source"], "revision": goals.get("revision_ct")}
        facts.append(
            {
                "subject": f"goals {goals['quarter']}",
                "value": _short(goals["goals"]),
                "authority": "canonical",
                "cite": cite,
            }
        )
    projects = pack.get("projects") or {}
    if projects.get("status") == "ok" and projects.get("projects"):
        value = "; ".join(
            f"{p['key']} {p['summary']} ({p['status']}{', due ' + p['due'] if p.get('due') else ''})"
            for p in projects["projects"]
        )
        cite = {"source": projects["source"], "revision": projects.get("fetched_ct")}
        facts.append({"subject": "active projects", "value": _short(value), "authority": "canonical", "cite": cite})
    owed, sources = [], []
    commitments = pack.get("commitments") or {}
    todoist, followup = commitments.get("todoist") or {}, commitments.get("followup") or {}
    if todoist.get("status") == "ok" and todoist["owed_by_jim"]["items"]:
        owed += [
            t["text"] + (f" (due {t['due']})" if t.get("due") else "")
            for t in todoist["owed_by_jim"]["items"][:OWED_SHOWN]
        ]
        sources.append(todoist["source"])
    if followup.get("status") == "ok" and followup["owed_by_jim"]["items"]:
        owed += [
            t["next_move"] + (f" (by {t['checkpoint_due']})" if t.get("checkpoint_due") else "")
            for t in followup["owed_by_jim"]["items"][:OWED_SHOWN]
        ]
        sources.append(followup["source"])
    jira = commitments.get("jira") or {}
    if jira.get("status") == "ok" and jira["owed_by_jim"]["items"]:
        owed += [f"{t['key']} {t['text']} (due {t['due']})" for t in jira["owed_by_jim"]["items"][:OWED_SHOWN]]
        sources.append(jira["source"])
    if owed:
        cite = {"source": " + ".join(sources), "revision": pack.get("generated_ct")}
        facts.append(
            {"subject": "owed by Jim", "value": _short("; ".join(owed)), "authority": "canonical", "cite": cite}
        )
    return facts


# A question about owing, promising, waiting on or commitments (step 43) is answered first from the Followup list, under the
# caller's own live followup_threads grant, while the switch COMMITMENTS is on (only then do its rows carry a person, the
# words, the day seen and the due day). The word in another sense is not such a question: Jim, I, me, my or we must be the
# one who owes, promises or waits, or be in the sentence when a named person promises ("What did Acme promise in the
# contract?", "the amount owed by the tenant", "What does the Fed owe me?", "open commitments in Kubernetes" are not).
_PERSON = r"(?:who|anyone|someone|people|he|she|they|(?<!the\s)(?-i:[A-Z][a-z'\-]+(?:\s[A-Z][a-z'\-]+)?))"
OWED_QUESTION = re.compile(
    rf"\b(?:(?:i|we|jim)\s+(?:still\s+)?owes?\b|{_PERSON}\s+(?:still\s+)?owes?\s+(?:me|jim)\b"
    rf"|(?:does|did|do)\s+{_PERSON}\s+(?:still\s+)?owe\s+(?:me|jim)\b|owed\s+to\s+(?:me|jim)\b"
    rf"|(?:i'?m|am\s+i|we'?re|are\s+we|jim\s+is|is\s+jim)\s+(?:still\s+)?owing\b"
    rf"|(?:i|we|jim)\s+promised\b|promised\s+(?:me|jim)\b|(?:did|do|does|have|has)\s+(?:i|we|jim)\s+promise"
    rf"|(?:am\s+i|is\s+jim|are\s+we|i'?m|we'?re|jim\s+is)\s+(?:still\s+)?waiting\s+(?:on|for)\b"
    rf"|waiting\s+(?:on|for)\s+(?:me|jim)\b"
    rf"|(?:my|jim'?s)\s+(?:open\s+|outstanding\s+)?commitments?\b|commitments?\s+(?:i|we|jim)\s+(?:made|have|gave)\b)",
    re.IGNORECASE,
)
# a named person who promised counts only when Jim, I, me, my or we is in the sentence too
OWED_NAMED = re.compile(rf"\b(?:{_PERSON}\s+promised\b|(?:did|do|does|has|have)\s+{_PERSON}\s+promise)", re.IGNORECASE)
OWED_PERSONAL = re.compile(r"\b(?:i|i'm|i've|me|my|we|jim|jim's)\b", re.IGNORECASE)
OWED_UNREADABLE = "unreadable"  # the list could not be read: named in `skipped`, unlike no grant or the switch off
OWED_NONE = "no commitment on the Followup list matches this question"


def owed_question(question):
    """True when a question asks what Jim owes, promised or waits on, or about his commitments."""
    return bool(OWED_QUESTION.search(question) or (OWED_NAMED.search(question) and OWED_PERSONAL.search(question)))


OWED_ROWS = 12  # commitment rows one answer shows (12 short rows are far below the response limit); due ones first
_ASKS_TO_JIM = re.compile(  # what others owe Jim, or who he waits on
    rf"\bowes?\s+(?:me|jim)\b|\bowed\s+to\s+(?:me|jim)\b|\bpromis(?:e|es|ed)\s+(?:me|jim)\b"
    rf"|\b(?:am\s+i|is\s+jim|are\s+we|i'?m|we'?re|jim\s+is)\s+(?:still\s+)?waiting\s+(?:on|for)\b"
    # another person named as the one who owes or promises ("what did Pat promise", "what does Pat owe")
    rf"|\b(?!(?:i|we|jim|me|you|still|also|now|not|to)\b)[A-Za-z][A-Za-z'\-]*\s+(?:still\s+)?(?:owes?|owing|promis(?:e|es|ed))\b(?!\s+(?:me|jim)\b)",
    re.IGNORECASE,
)
_ASKS_BY_JIM = re.compile(  # what Jim owes or promised, or who waits on him
    rf"\b(?:i|we|jim)\s+(?:still\s+)?(?:owe|owes|promised)\b|\b(?:did|do|does|have|has)\s+(?:i|we|jim)\s+(?:still\s+)?(?:owe|promise)"
    rf"|\b(?:i'?m|am\s+i|we'?re|are\s+we|jim\s+is|is\s+jim)\s+(?:still\s+)?owing\b|\bwaiting\s+(?:on|for)\s+(?:me|jim)\b",
    re.IGNORECASE,
)


def _owes_everyone(question):
    """True when the question asks what Jim owes or promised with no name attached to that part, wherever it stands ("What
    do I owe, and what does Ted owe?", "What does Ted owe, and what do I owe?"): a name narrows only its own half."""
    found = _ASKS_BY_JIM.search(question)
    if not found:
        return False
    rest = re.split(
        r"[,;?]|\band\s+(?:what|who|whom|does|did|do|how)\b", question[found.end() :], maxsplit=1, flags=re.IGNORECASE
    )[0]
    return not _owed_names(rest)


def _owed_direction(question):
    """-> "owed_by_jim" or "owed_to_jim" when the question asks only one way; None when it asks both or only says commitments."""
    by, to = bool(_ASKS_BY_JIM.search(question)), bool(_ASKS_TO_JIM.search(question))
    return "owed_by_jim" if by and not to else "owed_to_jim" if to and not by else None


_NOT_ASKED = frozenset(
    "What Who Whom When Where Why How Which Is Are Am Do Does Did Has Have Had Will Would Can Could Should Anything Any "
    "Anyone Someone Everyone I I'm Im Jim Jim's We You He She They Me My Our Still Owe Owes Owed Owing Promise Promised "
    "Waiting Commitment Commitments Open Outstanding Tell List Show Give Remind Please Find Check Any".split()
)
_DIRECTION_WORDS = {"owed_by_jim": "Jim owes", "owed_to_jim": "owed to Jim by", "ambiguous": "unclear who owes,"}


def _owed_rows(args, state):
    """-> the Followup rows carrying commitments; None when this answer does not use them (no reader, no live
    followup_threads grant for this caller, or the switch off: rows without person or words); OWED_UNREADABLE when the
    list could not be read."""
    read = state.get("followup")
    if not callable(read) or not _canonical_allowed(args, state, "followup_threads"):
        return None
    try:
        rows = read()["threads"]
    except Exception:  # noqa: BLE001  a fixed word, never the cause
        return OWED_UNREADABLE
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        return OWED_UNREADABLE
    if any("seen" not in r for r in rows):  # the switch is off
        return None
    return rows


def _owed_names(question):
    """-> the names a question holds: runs of capitalized words that are not question words."""
    runs, run = [], []
    for word in re.findall(r"[A-Za-z][A-Za-z'\-]*|[^A-Za-z\s]", question):
        word = re.sub(r"'s$", "", word)
        if word[:1].isupper() and word not in _NOT_ASKED:
            run.append(word)
            continue
        if run:
            runs.append(" ".join(run))
        run = []
    return [*runs, " ".join(run)] if run else runs


def _owed_day(stamp):
    """A due time as the plain Central day it falls on ("2027-01-04"); "unknown" when there is none."""
    try:
        moment = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except ValueError:
        return "unknown"
    return (moment.astimezone(ct_stamp.CENTRAL) if moment.tzinfo else moment).date().isoformat()


def _first(person):
    return person.split(" ", 1)[0].casefold()


def _owed_pick(name, rows, people):
    """-> (rows, None) for the person `name` asks about, ([], None) when nobody on the list carries it, or (None, names)
    when two people on the list carry its first name. A row naming only the first name of the whole name asked is shown,
    marked as matched by first name only, when no one else on the list carries that first name."""
    first, whole = _first(name), name.casefold()
    fulls = sorted(
        {p for p in people if " " in p and _first(p) == first}
    )  # whole names that start with this first name
    bare = [r for r in rows if r.get("person") and r["person"].casefold() == first]  # a row naming the first name only
    if " " not in name:  # a first name alone: one person carries it, or the question is ambiguous
        if len(fulls) > 1:
            return None, fulls
        return [r for r in rows if r.get("person") and _first(r["person"]) == first], None
    exact = [r for r in rows if r.get("person") and r["person"].casefold() == whole]
    if [p for p in fulls if p.casefold() != whole]:  # someone else on the list carries that first name
        return exact, None
    return exact + [{**r, "_by_first_name": True} for r in bare], None


def _owed_answer(question, rows):
    """The commitment rows a question asks about, each with person, words, due and seen days and its source link; a
    person the question names filters them (whole name, or a first name one person on the list alone carries)."""
    people = sorted({r["person"] for r in rows if r.get("person") and r["person"] != "Jim"})
    names, found_rows, asked_names, missing = _owed_names(question), [], [], []
    for name in names:  # every name the question holds: its rows, each row once
        found, two = _owed_pick(name, rows, people)
        if two:
            return {
                "status": "AMBIGUOUS",
                "candidates": [{"person": p} for p in two],
                "why": f"{len(two)} people on the commitments list are called {name}: name the one you mean",
            }
        if found:
            asked_names.append(name)
            found_rows += [r for r in found if r["id"] not in {x["id"] for x in found_rows}]
        else:
            missing.append(name)  # a name nobody on the list carries
    everyone = bool(names) and _owes_everyone(
        question
    )  # "what do I owe, and what does Ted owe?": the first half is about all
    if everyone:
        mine = [r for r in rows if r.get("direction") != "owed_to_jim" and r["id"] not in {x["id"] for x in found_rows}]
        picked = [*mine, *found_rows]
    else:
        picked = found_rows if names else rows
    asked = " and ".join(asked_names) or None
    kept_ids = {r["id"] for r in picked}
    by_name = len([r for r in rows if r["id"] not in kept_ids]) if names else 0  # rows left out because of a name
    only = _owed_direction(question)
    other = {"owed_by_jim": "owed_to_jim", "owed_to_jim": "owed_by_jim"}.get(only)
    before = len(picked)
    kept = [r for r in picked if r.get("direction") != other]  # an unclear row is shown in every case
    lead = None
    if (
        not kept and picked
    ):  # rows exist, but all go the other way: say so, and show them with their own direction words
        if only == "owed_by_jim":
            lead = (
                f"Jim owes {asked} nothing on the list for this question; these rows are what {asked} owes him"
                if asked
                else "Jim owes nothing on the list for this question; these rows are what is owed to him"
            )
        else:
            lead = (
                f"Nothing on the list is owed to Jim by {asked} for this question; these rows are what Jim owes"
                if asked
                else "Nothing on the list is owed to Jim for this question; these rows are what Jim owes"
            )
        kept, before = picked, len(picked)
    if lead is not None or missing:
        said = [f"No commitment on the list matches {', '.join(missing)}"] if missing and (picked or kept) else []
        lead = "; ".join([*([lead] if lead else []), *said]) or None
    picked = kept
    if not picked:
        return {"status": "UNKNOWN", "notice": OWED_NONE}

    def _who(r):  # a row naming another person, then Jim's own, then the rest
        return 0 if r.get("person") and r["person"] != "Jim" else 1 if r.get("person") else 2

    ordered = sorted(  # due ones first, then by who; a whole-name match before one by first name only
        picked,
        key=lambda r: (
            r.get("due") in (None, "unknown"),
            str(r.get("due")),
            _who(r),
            bool(r.get("_by_first_name")),
            r["id"],
        ),
    )
    facts = []
    for r in ordered[:OWED_ROWS]:
        person, direction = r.get("person"), r.get("direction")
        due = "unknown" if r.get("due") in (None, "unknown") else _owed_day(r["due"])
        link = (r.get("source_refs") or [""])[0]
        if person == "Jim" and direction == "owed_by_jim":
            subject = "Jim owes himself"  # nobody else is named
        else:
            subject = f"{_DIRECTION_WORDS.get(direction, 'unclear who owes,')} {person or 'someone unnamed'}"
        value = "; ".join(
            [
                r.get("words") or "words left out",
                f"due {due}",
                f"seen {r.get('seen') or 'unknown'}",
                *(["matched by first name only"] if r.get("_by_first_name") else []),
                *([r["confirmed"]] if r.get("confirmed") else []),
            ]
        )
        facts.append(
            {
                "subject": subject,
                "value": _short(value),
                "person": person,
                "person_basis": r.get("person_basis"),
                **({"matched": "first name only"} if r.get("_by_first_name") else {}),
                "due": due,
                "seen": r.get("seen") or "unknown",
                "link": link,
                **({"confirmed": r["confirmed"]} if r.get("confirmed") else {}),
                "source": "followup",
                "authority": "derived",
                "cite": {"source": "followup_threads", "link": link, "revision": r.get("freshness_ct")},
            }
        )
    return {
        "status": "OK",
        "facts": facts,
        "matched": len(picked),
        "shown": len(facts),
        "left_out": len(picked) - len(facts),
        "other_way": before - len(picked),
        "lead": lead,
        "other_people": by_name,
    }


SERVE_MEMO = contextvars.ContextVar(
    "serve_memo", default=None
)  # the graph one ask_sources call has read, per namespace


SUMMARY = re.compile(
    r"\b(current (?:understanding|summary|state)|summar(?:y|ise|ize)|what should i know|what(?: has|'s)? changed"
    r"|what(?:'s| is) (?:new|the latest)|catch me up|brief me)\b",
    re.IGNORECASE,
)


def _minutes(moment):
    """-> minutes since midnight of a Chicago moment, to tell whether a meeting time today has passed."""
    return moment.hour * 60 + moment.minute


def _iso(stamp):
    """`Dec 12 2026, 3:40 AM CT` or an ISO time -> the day, "" when unreadable."""
    text = str(stamp or "")
    found = re.match(r"([A-Z][a-z]{2}) (\d{1,2}) (\d{4})", text)
    if found and found[1] in ct_stamp.MONTHS:
        return f"{found[3]}-{ct_stamp.MONTHS.index(found[1]) + 1:02d}-{int(found[2]):02d}"
    return text[:10] if re.match(r"\d{4}-\d{2}-\d{2}", text) else ""


def _says(text, name):
    """Whether a text names the subject in full. A surname alone is not enough: two people can share it."""
    return (
        re.search(rf"\b{re.escape(' '.join(name.casefold().split()))}\b", " ".join(text.casefold().split())) is not None
    )


# words that say what is asked, not which project: never enough to pick one
_ASKING = frozenset(
    "the and for with from about into what whats how where when who which why is are was were has have had changed change "
    "changes new latest status current currently summary summarize summarise understanding project projects tell me my our "
    "jim know should this that its doing does going stand state update updates".split()
)


OPEN_PROJECTS = 50  # JFM projects not yet done that one summary reads


def _project_words(text):
    return {w for w in graph_life_key.norm(text).split() if len(w) > 2 and w not in _ASKING}


# where a ticket title's everyday name ends and its description starts: a bracket, a colon, a semicolon or a bar, a dash
# between spaces, or a long dash without them (a hyphen inside a word, as in follow-up, and a long dash between two digits,
# as in a span of years, are part of the name)
_LONG_DASH = r"[\u2012-\u2015\u2212]"
TITLE_BREAK = re.compile(rf"[(:;|]|\s[-\u2010-\u2015\u2212]\s|(?<!\d){_LONG_DASH}|{_LONG_DASH}(?!\d)")


def _project(question, args, state, deadline):
    """-> ("Project:<name>", its row or None, []) for the one project the question names, (None, None, [names]) when two or
    more fit it equally well, else (None, None, []). Rows come from the jim_context pack, under the caller's own live
    jim_context grant; graph projects are matched by slug. A project is found by its everyday name: the words of the
    question against the words of each title; the best is the one most of whose title words the question holds."""
    said = f" {graph_life_key.norm(question)} "
    try:
        nodes = _serve(state)[0]
    except GraphError:
        nodes = {}
    for node_id in nodes:
        if node_id.startswith("Project:") and f" {graph_life_key.norm(node_id[8:].replace('-', ' '))} " in said:
            return node_id, None, []
    read, opened = state.get("jim_context"), state.get("jira_open")
    if (read is None and not callable(opened)) or not _canonical_allowed(args, state, "jim_context"):
        return None, None, []
    projects = None
    if callable(opened):  # every JFM project not yet done, To Do too; the pack holds only those In Progress
        rows = memory_router._finish(memory_router._start(lambda _q: opened(OPEN_PROJECTS), question), deadline)
        if isinstance(rows, list):
            projects = {"projects": rows, "fetched_ct": ct_stamp.stamp()}
    if projects is None:
        pack = memory_router._finish(memory_router._start(lambda _q: read(), question), deadline) if read else None
        if not isinstance(pack, dict):
            return None, None, []
        projects = pack.get("projects") or {}
    asked, scored = _project_words(question), []
    for row in projects.get("projects") or []:
        head = graph_life_key.norm(TITLE_BREAK.split(str(row.get("summary") or ""))[0])
        words = _project_words(head)
        shared = len(words & asked)
        if len(head) > 3 and shared and shared * 2 >= len(words):  # at least half the title's own words
            scored.append(
                ((shared, shared / len(words)), {**row, "name": head, "fetched_ct": projects.get("fetched_ct")})
            )
    if not scored:
        return None, None, []
    best = max(score for score, _ in scored)
    top = [row for score, row in scored if score == best]
    if len(top) > 1:
        return None, None, sorted({row["name"] for row in top})
    return f"Project:{top[0]['name']}", top[0], []


NAMESAKES = 10  # people named when a first name fits several


def _first_named(question, state, args=None):
    """-> (the first name, [(node id, full name, company or "")]) for the first one-word capitalized name of `question`
    that people in the graph carry as their first name; (None, []) when none does or the graph cannot be read."""
    try:
        nodes, edges, _ = _serve(state)
    except Exception:  # noqa: BLE001  unreadable: nobody is offered
        return None, []
    for word in _capitalized(question) if " " in question.strip() else [question.strip()]:
        if " " in word or word.casefold() in OWNER:
            continue
        ids = sorted(
            i
            for i, n in nodes.items()
            if n.get("kind") == "Person" and str(n.get("name") or "").split(" ", 1)[0].casefold() == word.casefold()
        )
        if ids:
            named = {i: nodes[i]["name"] for i in ids}
            if len(ids) > 1 and args is not None:  # what memory no longer states is left out of the candidates
                nodes, edges, _why = _memory_verified(state, args, nodes, edges, word, ended=True)
            return word, [(i, named[i], _candidate(i, nodes, edges).get("company", "")) for i in ids]
    return None, []


def _newest_meetings(facts):
    """The meetings of a summary, from the graph and the meeting notes together: each title once, at its newest day, and
    the newest MEETINGS_MAX of them, the first as the last meeting."""
    seen, rest = {}, []
    for f in facts:
        if f.get("slot") != "meetings":
            rest.append(f)
            continue
        title = f["value"] if f["subject"] == "last meeting" else f["subject"].split(": ", 1)[-1]
        if title not in seen or str(f.get("revised") or "") > str(seen[title].get("revised") or ""):
            seen[title] = f
    newest = sorted(seen.items(), key=lambda kv: str(kv[1].get("revised") or ""), reverse=True)[
        : synthesis.MEETINGS_MAX
    ]
    for n, (title, f) in enumerate(newest):
        subject, value = ("last meeting", title) if n == 0 else (f"earlier meeting: {title}", "yes")
        rest.append({**f, "subject": subject, "value": value, "quiet": True, "link": False})
    return rest


def _summary(question, args, state, now):
    """The current summary of the one person, company or project the question names, or None when it names none (the
    question is then answered as before). The same sources, grants and time budget as any other question."""
    if any(args.get(k) for k in ("ticket", "github_path", "notion_page", "check")) or not SUMMARY.search(question):
        return None
    deadline, row = time.monotonic() + ANSWER_SECONDS, None
    find_by = time.monotonic() + FIND_SECONDS
    target = args.get("entity")
    if not target:
        reads = _canonical_allowed(args, state, SOURCE_TOOL["graph"])
        guess = _within(find_by, lambda: _discover_target(question, state, args, reads))
        if guess is memory_router._LATE:
            return None
        found, ambiguous = guess
        if (ambiguous == ONE_NAMESAKE or isinstance(ambiguous, list)) and reads:  # a first name alone
            first, people = _first_named(question, state, args)
            if len(people) > 1:
                return {
                    "status": "AMBIGUOUS",
                    "candidates": [{"person": n, **({"company": co} if co else {})} for _, n, co in people[:NAMESAKES]],
                    "why": f"{len(people)} people are called {first}: name the one you mean",
                    "facts": [],
                    "conflicts": [],
                    "used": [],
                    "skipped": {},
                    "skill": _skill("current-understanding"),
                    "plan": [],
                    "fetched_at": ct_stamp.stamp(now),
                }
            found, ambiguous = ({"entity": f"Person:{people[0][1]}"}, False) if people else (found, ambiguous)
        if ambiguous or (found and found.get("ticket")):
            return None
        target = found["entity"] if found else None
        if not target:
            guess = _within(find_by, lambda: _project(question, args, state, find_by))
            target, row, choice = (None, None, []) if guess is memory_router._LATE else guess
            if choice:  # two projects fit the words equally well: they are named, none is guessed
                return {
                    "status": "AMBIGUOUS",
                    "candidates": [{"project": name} for name in choice],
                    "why": f"{len(choice)} active projects fit the words you asked equally well: name the one you mean",
                    "facts": [],
                    "conflicts": [],
                    "used": [],
                    "skipped": {},
                    "skill": _skill("current-understanding"),
                    "plan": [],
                    "fetched_at": ct_stamp.stamp(now),
                }
    if not target or target.split(":", 1)[0] not in ("Person", "Company", "Project"):
        return None
    kind, name = target.split(":", 1)

    shared_down = []  # set when memory could not be read (denied or silent), so memory-copied links were left out
    shared = []  # a name two records carry: never summarized, the question is answered as before (AMBIGUOUS)

    def graph(_question):
        try:
            data = _served("graph_related", _start("graph_related", {"entity": target}), state, target)
        except Ambiguous:
            shared.append(True)
            return None
        except GraphError as refusal:  # no record of that name is unknown, not an outage
            if refusal.reason != "not_found":
                return None
            return {"facts": [], "freshness": "fresh", "provenance": {"fetched_at": ct_stamp.stamp(now)}}
        nodes, edges, provenance = _serve(state)
        start_id = f"{kind}:{data['provenance']['key']}"
        nodes, edges, why = _memory_verified(state, args, nodes, edges, name, ended=True)
        if why:
            shared_down.append(why)
        facts = synthesis.graph_facts(
            start_id,
            nodes,
            edges,
            _iso(ct_stamp.stamp(now))[:10],
            _minutes((now if now is not None else datetime.now(ct_stamp.CENTRAL)).astimezone(ct_stamp.CENTRAL)),
        )
        # a loader that finds no date in its source writes the day it ran: on a link that day is no day of a change
        loaded = _iso(provenance.get("published_at"))
        for f in facts:
            if f.get("link") and loaded and f["revised"] >= loaded:
                f["undated"] = True
        return {"facts": facts, "freshness": "fresh", "provenance": provenance}

    def meetings(_question):
        """The newest meetings in the meeting notes that name the subject, under the caller's own granola_search right."""
        read = state.get("granola_naming")
        if not callable(read):
            return None
        first = name.split(" ", 1)[0] if kind == "Person" else None
        if first and len(_first_named(first, state)[1]) != 1:
            first = None  # a first name others carry too says nothing of who was met
        rows = read(name, first)
        day = _iso(ct_stamp.stamp(now))
        facts = [
            {
                "subject": f"meeting: {r['title']}",
                "value": "yes",
                "revised": r["start"][:10],
                "ref": "granola",
                "quiet": True,
                "slot": "meetings",
            }
            for r in rows
            if isinstance(r, dict) and r.get("title") and str(r.get("start") or "")[:10] <= day
        ]
        return {
            "facts": facts,
            "freshness": "fresh",
            "provenance": {"source": "granola", "fetched_at": ct_stamp.stamp(now)},
        }

    def honcho(_question):
        items, _why = _memory_items(state, args, name)  # the one read the link check already made
        if items is None:
            return None
        facts = [
            {
                "subject": f"noted {i.get('id')}",
                "value": _short(i["text"]),
                "revised": _iso(i.get("stored_at_ct")),
                "ref": f"memory {i.get('id')}",
                "note": True,
            }
            for i in items
            if _says(str(i.get("text")), name)
        ]
        return {"facts": facts, "freshness": "fresh", "provenance": {"fetched_at": ct_stamp.stamp(now)}}

    def drive(_question):
        """One search, no file read: a summary lists a file named for the subject and when it changed, never its text.
        The read (metadata, then export) was two more calls, each able to take the whole budget, for text never used."""
        account = "bytalos" if re.search(r"\bbytalos\b", question, re.I) else "personal"
        search = state.get("drive_search")
        if not callable(search) or not _drive_allowed(args, state, account, "drive_search"):
            return None
        found = search(account, name + (" bytalos" if account == "bytalos" else ""), 1)
        rows = (
            found.get("results")
            if isinstance(found, dict) and _drive_allowed(args, state, account, "drive_search")
            else None
        )
        if not isinstance(rows, list):
            return None
        facts = [
            {
                "subject": f"Drive file {r['name']}",
                "value": "yes",
                "revised": _iso(r["modified"]),
                "ref": r["web_view_link"],
            }
            for r in rows
            if isinstance(r, dict)
            and all(isinstance(r.get(k), str) for k in ("name", "modified", "web_view_link"))
            and _says(r["name"], name)
        ]
        return {
            "facts": facts,
            "freshness": "fresh",
            "provenance": {
                "source": "drive",
                "account": account,
                "fetched_at": found.get("fetched_at") or ct_stamp.stamp(now),
            },
        }

    def jira(_question):
        # the day the status changed, never the day the ticket was last touched; a due date says no day of its own
        facts = [
            {
                "subject": "status",
                "value": row.get("status") or "unknown",
                "revised": _iso(row.get("status_changed")),
                "ref": row["key"],
            }
        ]
        if row.get("due"):
            facts.append({"subject": "due", "value": row["due"], "revised": "", "ref": row["key"]})
        return {"facts": facts, "freshness": "fresh", "provenance": {"fetched_at": row.get("fetched_ct")}}

    def people(_question):
        """A person's relationship and last contact day as the people part of jim_context gives them (Jim's own words or the
        people graph): the served graph does not carry them. Only that one person is read (`jim_person`) when the gateway
        offers it, not the whole pack. Read under the caller's own jim_context grant, beside the other sources."""
        one, read = state.get("jim_person"), state.get("jim_context")
        if callable(one):
            part = one(name) or {}
        else:
            pack = read() if callable(read) else None
            part = (pack.get("people") if isinstance(pack, dict) else None) or {}
        wanted = graph_life_key.norm(name)
        mine = [
            p for p in part.get("people") or [] if isinstance(p, dict) and graph_life_key.norm(p.get("name")) == wanted
        ]
        # the last day Jim was in touch (mail, calendar, meeting notes or contacts): a day only, so it is shown even when
        # the relationship's words may not be; but nothing of a TGP person, and nothing while Jim's own words (the Key
        # people page, where a client is named) could not be read
        page_read = part.get("key_people_page", "ok") == "ok"
        contact = [
            {
                "subject": "last contact",
                "value": str(p["last_contact"])[:10],
                "revised": str(p["last_contact"])[:10],
                "ref": "people table",
                "quiet": True,
                "slot": "last contact",
            }
            for p in mine
            if page_read
            and re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(p.get("last_contact") or "")[:10])
            and not graph_workspace_exclude.TGP.search(str(p.get("relationship") or ""))
        ][:1]
        facts = (
            contact
            + [
                {
                    "subject": "relationship",
                    "value": str(p["relationship"]),
                    "revised": "",
                    "ref": str(p.get("relationship_source") or "people graph"),
                    "slot": "relationship",
                }
                for p in mine
                if str(p.get("relationship") or "unknown") != "unknown"
                and not graph_workspace_exclude.left_out({"relationship": str(p["relationship"])})
                and not graph_workspace_exclude.names_bytalos({"relationship": str(p["relationship"])})
            ][:1]
        )
        return {"facts": facts, "freshness": "fresh", "provenance": {"fetched_at": part.get("fetched_ct")}}

    def authorized(source, _phase):
        if source == "drive":
            account = "bytalos" if re.search(r"\bbytalos\b", question, re.I) else "personal"
            return all(_drive_allowed(args, state, account, tool) for tool in ("drive_search", "drive_read"))
        if source in ("jira", "people"):
            return _canonical_allowed(args, state, "jim_context")
        if source == "meetings":
            return _canonical_allowed(args, state, "granola_search")
        if not _canonical_allowed(args, state, SOURCE_TOOL[source]):
            return False
        return source != "graph" or not _graph_reads_canonical(args, state) or _canonical_routes_allowed(args, state)

    providers = {"graph": graph, "honcho": honcho, "drive": drive, "jira": jira, "people": people, "meetings": meetings}
    _memory_items(state, args, name)  # the one read, made before the providers run side by side, so they share it
    order = [
        s
        for s in providers
        if (s != "jira" or row)
        and (s != "graph" or not row)
        and (s != "people" or (kind == "Person" and callable(state.get("jim_context"))))
        and (s != "meetings" or kind in ("Person", "Company"))
    ]
    left = max(0.0, min(memory_router.BUDGET, deadline - TAIL_SECONDS - time.monotonic()))
    out = memory_router.reason(question, providers, authorized, sources=order, budget=left)
    if shared:
        return None
    today = ct_stamp.stamp(now)
    said = synthesis.summary(_newest_meetings(out["facts"]), kind, _iso(today))
    skipped = {s: why for s, why in out["skipped"].items() if why != "incomplete"}  # an empty answer is not an outage
    if shared_down:
        skipped["memory_links"] = shared_down[0]
    status = (
        "PARTIAL"
        if "timeout" in skipped.values()
        else "denied"
        if skipped and not said["now"] and not said["notes"] and set(skipped.values()) == {"denied"}
        else "DEGRADED"
        if skipped
        else "OK"
        if said["now"] or said["notes"]
        else "UNKNOWN"
    )
    unread = skipped.get("meetings")
    if unread:  # never silent: the answer says that meetings were not read, and why
        said["meetings_unread"] = (
            "meetings could not be read: this caller has no granola_search right"
            if unread == "denied"
            else "meetings could not be read: the meeting notes reader is not set up on this server"
            if not callable(state.get("granola_naming"))
            else "meetings could not be read: the meeting notes did not answer in time"
            if unread == "timeout"
            else "meetings could not be read: the meeting notes did not answer"
        )
    return {
        "status": status,
        "summary": {"subject": name, "kind": kind.lower(), **said},
        "facts": [],
        "conflicts": out["conflicts"],
        "used": out["used"],
        "skipped": skipped,
        "skill": _skill("current-understanding"),
        "untrusted_text": True,
        "plan": order,
        "fetched_at": today,
    }


def _within(deadline, work):
    """work() in a thread of its own -> its result (raising what it raised), or memory_router._LATE after `deadline`."""

    def attempt(_question):
        try:
            return True, work()
        except Exception as error:  # noqa: BLE001  raised again below, in the caller's thread
            return False, error

    got = memory_router._finish(memory_router._start(attempt, None), deadline)
    if got is memory_router._LATE:
        return got
    if not got[0]:
        raise got[1]
    return got[1]


def ask_sources(args, state):
    """The governed multi-source answer: `memory_router.reason` over the sources the question needs, each checked against the caller's own live grant."""
    token = SERVE_MEMO.set({})  # one graph read for the whole call; each request thread has its own context
    asked = graph_connected.QUERIES.set({})  # and one vector of the question
    started = time.monotonic()
    try:
        out = _ask_sources(args, state)
        if not any(args.get(k) for k in ("entity", "ticket", "github_path", "notion_page", "check")):
            # off by default: nothing is wired and the answer is exactly today's
            due = DEADLINE.get() or started + READ_BUDGET  # the outer limit of run(), which began before this call
            # less than what is left: the answer is made before the limit fires
            left = min(due - time.monotonic() - READ_BUDGET / 10, started + ANSWER_SECONDS - time.monotonic())
            extra = graph_connected.for_caller(state.get("connected"), args.get("_client"), args.get("question"), left)
            if extra:
                out = {**out, "connected": extra, "untrusted_text": True}
        # whatever the source, no password, key, or ID or card number leaves the question tool
        return {k: v if k == "skill" else _screened(v) if k == "facts" else drive_text.safe(v) for k, v in out.items()}
    finally:
        graph_connected.QUERIES.reset(asked)
        SERVE_MEMO.reset(token)


def _screened(facts):
    """Notion is LIFE OS's own tables: only a secret value is hidden there. Every other source keeps the broader rule."""
    return [secret_mask.every(f) if f.get("source") == "notion" else drive_text.safe(f) for f in facts]


def _ask_sources(args, state):
    """The question's answer. Drive may be started at its very beginning (see `_start_drive`); when the question ends
    without using that call, `stop` tells it not to open any file."""
    stop = threading.Event()
    question = args.get("question")
    asked = (
        isinstance(question, str)
        and not any(args.get(k) for k in ("entity", "ticket", "github_path", "notion_page", "check"))
        and owed_question(question)
    )
    started = time.monotonic()
    running = memory_router._start(lambda _q: _owed_rows(args, state), question) if asked else None
    try:
        out = _answer_sources(args, state, stop)
    finally:
        stop.set()
    if running is None:
        return out
    rows = memory_router._finish(running, max(time.monotonic() + 0.2, started + ANSWER_SECONDS))
    if rows is memory_router._LATE:
        return {**out, "skipped": {**out.get("skipped", {}), "followup": "timeout"}}
    if rows is None:  # not this caller's, or the switch is off: the answer is exactly today's
        return out
    if rows == OWED_UNREADABLE:
        return {
            **out,
            "status": "DEGRADED" if out.get("status") == "OK" else out.get("status"),
            "skipped": {**out.get("skipped", {}), "followup": OWED_UNREADABLE},
        }
    owed = _owed_answer(question, rows)
    if owed["status"] != "OK":
        # what the other sources found is kept; the notice comes first, so nobody reads their pages as the list's answer
        said = owed.get("why") or owed["notice"]
        first = {
            "subject": "commitments",
            "value": said,
            "source": "followup",
            "authority": "derived",
            "cite": {"source": "followup_threads", "revision": None},
        }
        return {
            **out,
            "facts": [first, *out.get("facts", [])],
            "used": ["followup", *out.get("used", [])],
            "plan": ["followup", *out.get("plan", [])],
            "commitments": {
                "matched": 0,
                "shown": 0,
                "notice": said,
                **({"candidates": owed["candidates"]} if owed.get("candidates") else {}),
            },
        }
    return {
        **out,
        "status": ("DEGRADED" if "parts" in out else "OK")
        if out.get("status") in ("UNKNOWN", "AMBIGUOUS")
        else out.get("status", "OK"),
        "facts": [*_owed_lead(owed), *owed["facts"], *_owed_note(owed), *out.get("facts", [])],
        "used": ["followup", *out.get("used", [])],
        "plan": ["followup", *out.get("plan", [])],
        "commitments": {
            "matched": owed["matched"],
            "shown": owed["shown"],
            **({"left_out": owed["left_out"]} if owed["left_out"] else {}),
            **({"other_way": owed["other_way"]} if owed["other_way"] else {}),
            **({"other_people": owed["other_people"]} if owed["other_people"] else {}),
        },
        "untrusted_text": True,
    }


def _owed_lead(owed):
    """-> one fact first when no commitment goes the way asked and the rows shown go the other way, else nothing."""
    if not owed.get("lead"):
        return []
    return [
        {
            "subject": "commitments",
            "value": owed["lead"],
            "source": "followup",
            "authority": "derived",
            "cite": {"source": "followup_threads", "revision": None},
        }
    ]


def _owed_note(owed):
    """-> one fact saying how many commitments are not shown (over the row limit, or owed the other way), else nothing."""
    said = []
    if owed["left_out"]:
        said.append(f"{owed['left_out']} more commitments are not shown (showing {owed['shown']} of {owed['matched']})")
    if owed["other_way"]:
        said.append(f"{owed['other_way']} owed the other way are not shown")
    if owed["other_people"]:
        n = owed["other_people"]
        said.append(f"{n} rows for other people are not shown" if n > 1 else "1 row for another person is not shown")
    if not said:
        return []
    return [
        {
            "subject": "commitments not shown",
            "value": "; ".join(said),
            "source": "followup",
            "authority": "derived",
            "cite": {"source": "followup_threads", "revision": None},
        }
    ]


def _start_drive(question, args, state, now, end, note, stop):
    """-> a running Drive call for an ordinary question, or None when Drive is not asked at all for this caller.

    It starts beside the target lookup and the pages, and is the one Drive call of the question: `reason` later waits for
    it instead of starting a second. It writes its notes to a page of its own, which the answer takes over only when Drive
    is used, so a question that does not use it shows no trace of it."""
    if any(JIRA_KEY.match(i) for i in RECORD_ID.findall(question)) or not _drive_open(question, args, state):
        return None  # Jira owns a ticket key; both Drive rights stand before the first call
    ident = next((i for i in RECORD_ID.findall(question) if not JIRA_KEY.match(i)), None)
    own = {}
    early = {**args, "_note": own, "_find": ident, "_quiet": True, "_due": end - TAIL_SECONDS, "_stop": stop}
    return memory_router._start(lambda _q: _asked("drive", early, state, now), question), own, note


SHARED = ("honcho", "drive")  # asked once for the whole question, never once per part
PAGE_PLACES = graph_canon_search.BEST  # the Notion passages of one answer, however many parts it has


def _answer_parts(parts, args, state, stop):
    """A question of several parts: each part is answered alone, side by side and in one answer's time, with its own target and
    its own reasons; memory and Drive are asked once, for the whole question. OK only when every part has evidence of its own
    among the facts shown and no read is missing."""
    began = time.monotonic()
    now = state["now"]() if state.get("now") else datetime.now(timezone.utc)
    due = began + ANSWER_SECONDS
    seen = [{"end": due - PART_SPARE, "shared": n == len(parts)} for n in range(len(parts) + 1)]

    def start(text, own, over=lambda: None):
        def work(q):
            try:
                return _answer_sources({**args, "question": q}, state, stop, own)
            finally:
                over()

        try:
            return memory_router._start(work, text)
        except RuntimeError:  # no thread left: this part is not read, and gives its place back
            over()
            return None

    def finish(run, by):
        got = memory_router._finish(run, by) if run else None
        why = "timeout" if got is memory_router._LATE else "unavailable"
        return got if isinstance(got, dict) else {"status": "DEGRADED", "facts": [], "skipped": {"sources": why}}

    common, outs, wait = start(args["question"], seen[-1]), [], PARTS_WAIT
    while len(outs) < len(parts):
        rest = list(zip(parts, seen, strict=False))[len(outs) :]
        if PARTS_TURN.acquire(timeout=wait):
            over = _last_of(len(rest), PARTS_TURN.release)
            outs += [finish(run, due) for run in [start(text, own, over) for text, own in rest]]
        else:  # one after another, each with its share of the time that is left
            text, own = rest[0]
            own["end"] = time.monotonic() + max(0.0, due - PART_SPARE - time.monotonic()) / len(rest)
            while (full := threading.active_count() >= PARTS_ROOM) and time.monotonic() < own["end"]:
                time.sleep(0.05)
            late = {"status": "PARTIAL", "facts": [], "skipped": {"sources": "timeout"}}
            outs.append(late if full else finish(start(text, own), min(due, own["end"] + PART_SPARE)))
        wait = 0
    outs.append(finish(common, due))
    facts = _share_places([o["facts"] for o in outs])
    shown, whole = {_fact_key(f) for f in facts}, outs[-1]
    told = [_part_told(p, o, own, whole, shown) for p, o, own in zip(parts, outs, seen, strict=False)]
    if len(memory_router.split_parts(args["question"], most=None)) > len(parts):
        # the last part holds several questions: one fact cannot answer for all of them
        told[-1] = {**told[-1], "supported_by": [], "not_supported": {"parts": "too_many_parts"}}
    skipped = {}
    for out in outs:
        for source, why in out["skipped"].items():
            if why != "no_target" and skipped.get(source) != "timeout":  # not asked is no gap
                skipped[source] = why
    candidates = [c for o in outs for c in o.get("candidates") or []]
    if "timeout" in skipped.values() or any(o["status"] == "PARTIAL" for o in outs):
        status = "PARTIAL"
    elif not facts and any(o["status"] == "AMBIGUOUS" for o in outs):
        status = "AMBIGUOUS"
    elif not facts:
        gaps = set(skipped.values())
        status = "denied" if gaps == {"denied"} else "DEGRADED" if gaps else "UNKNOWN"
    else:
        status = "OK" if not skipped and all(t["supported_by"] for t in told) else "DEGRADED"
    lines = [
        f"part {n}: {o['notice']}"
        for n, (t, o) in enumerate(zip(told, outs, strict=False), 1)
        if o.get("notice") and not t["supported_by"]
    ]
    extra = {}
    for out in outs:
        for key, value in out.items():
            extra.setdefault(key, value)
    for key in ("notice", "read_no_match", "why", "note", "restated"):
        extra.pop(key, None)
    if "people" in extra:  # only those whose fact is shown
        named = {f["subject"] for f in facts}
        extra["people"] = [p for o in outs for p in o.get("people") or [] if f"person {p['name']}" in named]
    page_or_memory = graph_canon_search.conflicts(facts)
    return {
        **extra,
        "status": status,
        "facts": facts,
        "parts": told,
        "conflicts": [*(c for o in outs for c in o.get("conflicts") or []), *page_or_memory],
        "used": list(dict.fromkeys(s for o in outs for s in o.get("used") or [])),
        "skipped": skipped,
        "plan": list(dict.fromkeys(s for o in outs for s in o.get("plan") or [])),
        **({"notice": "; ".join(lines)} if lines else {}),
        **({"candidates": candidates} if candidates else {}),
        **({"untrusted_text": True} if any(o.get("untrusted_text") for o in outs) else {}),
        "skill": _skill("context-discovery"),
        "fetched_at": ct_stamp.stamp(now),
    }


def _last_of(count, call):
    """-> a function that runs `call` when it is called for the last of `count` times."""
    left, lock = [count], threading.Lock()

    def one():
        with lock:
            left[0] -= 1
            last = left[0] == 0
        if last:
            call()

    return one


def _fact_key(fact):
    return fact["source"], fact["subject"], repr(fact["value"])


def _share_places(lists):
    """The facts of all parts within the places of one answer: Notion's own places, and for the rest what `_gate` gives. Each
    list has one place in turn, a list with no Notion passage first, and what two parts found is shown once."""

    def in_turn(rows, room):
        kept = {}
        for place in range(max(map(len, rows), default=0)):
            for facts in rows:
                if place < len(facts) and len(kept) < room:
                    kept.setdefault(_fact_key(facts[place]), facts[place])
        return list(kept.values())

    pages = in_turn([[f for f in facts if f["source"] == "notion"] for facts in lists], PAGE_PLACES)
    rest = sorted(lists, key=lambda facts: any(f["source"] == "notion" for f in facts))
    rest = [[f for f in facts if f["source"] != "notion"] for facts in rest]
    own = {f["source"] for facts in rest for f in facts} & {"jira", "drive"}
    others = in_turn(rest, context_gate.MAX_ITEMS + len(own))
    return [
        *(f for f in others if f["source"] != "honcho"),
        *pages,
        *(f for f in others if f["source"] == "honcho"),
    ]


def _part_told(part, out, own, whole, shown):
    """One line of `parts`: what its evidence is, or for each source it needed why there is none. Only a fact that is shown
    counts; a memory, a file, a graph link or a ticket's status only when it says what the part asks beside the name it asks
    about, and a page only when it fits the part."""
    planned = memory_router.plan_part(part)
    why = {s: "not_asked" if w == "no_target" else w for s, w in {**whole["skipped"], **out["skipped"]}.items()}
    why.update({s: "read_no_match" for o in (whole, out) for s in o.get("read_no_match") or [] if s not in why})
    bare = part
    for name in [*_capitalized(part), *([own["name"]] if own.get("name") else [])]:
        bare = re.sub(re.escape(name), " ", bare, flags=re.I)
    bare = bare if drive_text.asked_words(bare) else part
    ticket = bool(re.search(r"\b(?:LIFE|LOS8)-[0-9]", part)) and "jira" not in planned
    backed = []
    if out["status"] == "AMBIGUOUS":
        why["target"] = "ambiguous"
    for fact in [*out["facts"], *whole["facts"]]:
        source = fact["source"]
        said = drive_text.answers(f"{fact['subject']} {fact['value']}".casefold().replace("_", " "), bare)
        if _fact_key(fact) not in shown:
            why.setdefault(source, "left_out_for_room")
        elif source == "notion" and own.get("weak"):
            why[source] = "only_nearest_passages"
        elif (
            source in (*SHARED, "jim_context")
            or (source == "graph" and "matched" not in out)
            or (source == "jira" and ticket)
        ) and not said:
            why.setdefault(source, "does_not_fit")
        elif "target" not in why and source not in backed:
            backed.append(source)
    asked = list(dict.fromkeys([*planned, *(out.get("plan") or [])]))
    missing = {s: why.get(s, "no_evidence") for s in dict.fromkeys([*asked, *why])}
    return {
        "part": part,
        "sources": asked,
        "supported_by": backed,
        **({} if backed else {"not_supported": missing}),
    }


def _answer_sources(args, state, stop, part=None):
    """One question, or one part of it (see `_answer_parts`): `part` holds when it must end, whether this run asks
    only what all parts share, and takes back whether the pages fit."""
    question = args.get("question")
    if not isinstance(question, str) or not 3 <= len(question) <= 500:
        raise GraphError("invalid_argument")
    for name, pattern in (
        ("ticket", TICKET),
        ("entity", None),
        ("github_path", source_lookup.PATH),
        ("notion_page", source_lookup.NOTION_ID),
    ):
        value = args.get(name)
        if value is not None and (
            not isinstance(value, str)
            or (
                name == "entity"
                and not (
                    TICKET.match(value) or REQUIREMENT.match(value) or ENTITY.match(value) or LIFE_ENTITY.match(value)
                )
            )
            or (pattern is not None and not pattern.match(value.lower() if name == "notion_page" else value))
        ):
            raise GraphError("invalid_argument")
    if args.get("check") not in (None, *CHECKS):
        raise GraphError(
            "invalid_argument", field="check", valid=list(CHECKS), hint="omit check to answer the question"
        )
    natural = not any(args.get(k) for k in ("entity", "ticket", "github_path", "notion_page", "check"))
    if natural and part is None and len(parts := memory_router.split_parts(question)) > 1:
        return _answer_parts(parts, args, state, stop)
    began = time.monotonic()
    shared = bool(part and part["shared"])
    now = state["now"]() if state.get("now") else datetime.now(timezone.utc)
    if args.get("check") == "eligible_owner":
        return resolve_owner(args, state, now)
    if args.get("check") == "weekly_risk":
        return weekly_risk(state, now)
    if part is None and (said := _summary(question, args, state, now)):
        return said
    target, vague, passages = None, None, None
    canon = state.get("canon_search") if natural and not shared else None
    note = {}
    if canon and _canonical_allowed(args, state, SOURCE_TOOL["notion"]):  # it runs beside all that follows
        passages = memory_router._start(lambda q: canon.ask(q, note), question)
    # a part ends a little before the whole, so what its other sources found is still used
    end, late = part["end"] if part else began + ANSWER_SECONDS, {}
    drive_early = (
        _start_drive(question, args, state, now, end, note, stop) if natural and (part is None or shared) else None
    )

    def pages():
        got = memory_router._finish(passages, end) if passages else None
        return None if got is memory_router._LATE else got

    def look(work, nothing):
        """A step that reads before the sources are asked: a late one is named and the question goes on without it."""
        got = _within(min(end, began + FIND_SECONDS), work)
        if got is not memory_router._LATE:
            return got
        # the graph is read first, when the caller may read it
        late["jira" if not reads_people or NS in (SERVE_MEMO.get() or {}) else "graph"] = "timeout"
        return nothing

    if natural and not shared:
        if_person = bool(ASKS_IF_PERSON.search(question))  # one named person, or nothing: no company, ticket or list
        asks_people = not if_person and bool(PEOPLE_QUESTION.search(question))
        reads_people = _canonical_allowed(args, state, SOURCE_TOOL["graph"])
        keys = dict.fromkeys(re.findall(r"\b(?:LIFE|LOS8)-[0-9]{1,6}\b", question))  # read from the text itself
        keyed = [{"ticket": k, "entity": k} for k in keys]
        target, ambiguous = look(
            lambda: _discover_target(question, state, args, reads_people, if_person),
            (keyed[0] if len(keyed) == 1 else None, False),
        )
        if asks_people and not target and not ambiguous:  # a people question naming no one
            about = look(lambda: _people_about(question, state, args), None)
            if about:
                out = _gate(
                    {
                        "status": "OK",
                        "facts": about["facts"],
                        "conflicts": [],
                        "used": ["graph"],
                        "skipped": {"memory_links": about["gap"]} if about["gap"] else {},
                    },
                    state,
                    args,
                    part is None,
                )
                shown = {f["subject"] for f in out["facts"]}
                more = memory_router.reason(
                    question,
                    {"notion": lambda _q: pages()},
                    lambda source, _phase: _canonical_allowed(args, state, SOURCE_TOOL[source]),
                    sources=["notion"] if passages else [],
                    budget=max(0.0, end - time.monotonic()),
                )
                out["facts"], out["used"] = [*out["facts"], *more["facts"]], [*out["used"], *more["used"]]
                if part:
                    graph_canon_search.settle(more, note)
                    out["skipped"].update(more["skipped"])
                    part["weak"] = bool(note.get("weak") or note.get("unmeasured"))
                return {
                    **out,
                    "people": [p for p in about["people"] if f"person {p['name']}" in shown],
                    "matched": about["terms"],
                    "untrusted_text": True,
                    "skill": _skill("context-discovery"),
                    "plan": ["graph"],
                    "fetched_at": ct_stamp.stamp(now),
                }
        # A lone first name ("Matt's numbers") offers the people and still reads memory: the question is often about
        # something else.
        lone = ambiguous == ONE_NAMESAKE or (
            isinstance(ambiguous, list) and all(set(r) <= {"key", "company"} for r in ambiguous)
        )
        if ambiguous:
            vague = {
                "status": "AMBIGUOUS",
                **(
                    {
                        "candidates": ambiguous,
                        **(
                            {
                                "why": f"{len(ambiguous)} records carry the name you asked; each candidate says how it differs"
                            }
                            if any("why" in r for r in ambiguous)
                            else {}
                        ),
                    }
                    if ambiguous not in (True, ONE_NAMESAKE)
                    else {}
                ),
                "facts": [],
                "conflicts": [],
                "used": [],
                "skipped": {},
                "plan": [],
                "fetched_at": ct_stamp.stamp(now),
            }
            if not lone and not passages:
                return vague
        args = {**args, **(target or {})}
        if part and target:
            part["name"] = target["entity"].partition(":")[2]
    targets = {"graph": "entity", "notion": "notion_page", "github": "github_path", "jira": "ticket"}
    planned = memory_router.plan_part(question) if part else memory_router.plan(question, named=not natural)
    wanted = {s for s in planned if s != "jira" or args.get("ticket")}
    wanted |= {"jira"} if natural and not args.get("ticket") and callable(state.get("jira_text")) else set()
    wanted |= {"notion"} if canon else set()
    # an ordinary question asks Drive too, beside the others; a caller without both Drive rights, or a gateway with no Drive
    # reader, leaves no trace of it
    keyed_ticket = any(JIRA_KEY.match(i) for i in RECORD_ID.findall(question))  # Jira owns these: no Drive search
    wanted |= {"drive"} if natural and not keyed_ticket and _drive_open(question, args, state) else set()
    if "drive" in wanted and not _drive_open(question, args, state):
        wanted.discard(
            "drive"
        )  # a caller without both Drive grants leaves no trace of Drive, whatever the question says
    calendar = "bytalos" if re.search(r"\bbytalos\b", question, re.I) else "personal"  # LOS8-41 part C
    if not (
        natural and callable(state.get("calendar_events")) and _drive_allowed(args, state, calendar, "calendar_events")
    ):
        wanted.discard("calendar")  # a caller without the calendar grant leaves no trace of it
    wanted |= {"honcho"} if args.get("ticket") and not natural and "status" in question.casefold() else set()
    wanted.update(s for s, key in targets.items() if args.get(key))
    if part:
        wanted = wanted & set(SHARED) | {"honcho"} if shared else wanted - set(SHARED)
    planned = (
        ["graph"]
        if args.get("check")
        else [s for s in ("graph", "honcho", "notion", "github", "jira", "drive", "calendar") if s in wanted]
    )
    order = [
        s
        for s in planned
        if s in ("honcho", "drive", "calendar")
        or (s == "jira" and natural and not args.get("ticket"))
        or args.get(targets[s])
        or (s == "notion" and canon)
        or (s == "graph" and args.get("check"))
    ]
    # `_find`, `_quiet` and `_due` are set only here, never by a caller. An id the question names (not a Jira key) is what
    # the one Drive search looks for; it is the same search, not a second one.
    ident = next((i for i in RECORD_ID.findall(question) if not JIRA_KEY.match(i)), None) if natural else None
    args = {**args, "_note": note, "_find": ident, "_quiet": natural, "_due": end - TAIL_SECONDS}
    providers = {s: (lambda _q, s=s: _asked(s, args, state, now)) for s in order}
    if drive_early and "drive" in order:  # the call that began with the question is the one Drive call

        def drive_provider(_q):
            running, own, shared = drive_early
            got = memory_router._finish(running, end - TAIL_SECONDS)
            if got is memory_router._LATE:
                return got
            for key, value in own.items():
                if isinstance(value, set):
                    shared.setdefault(key, set()).update(value)
                else:
                    shared[key] = value
            return got

        providers["drive"] = drive_provider
    if canon:
        providers["notion"] = lambda _q: pages()
    on_demand = _graph_reads_canonical(args, state)

    def authorized(source, _phase):
        if source == "drive":
            account = "bytalos" if re.search(r"\bbytalos\b", question, re.I) else "personal"
            return all(_drive_allowed(args, state, account, tool) for tool in ("drive_search", "drive_read"))
        if source == "calendar":
            return _drive_allowed(args, state, calendar, "calendar_events")
        if not _canonical_allowed(args, state, SOURCE_TOOL[source]):
            return False
        return (
            source != "graph" or not on_demand or _canonical_routes_allowed(args, state)
        )  # before any read or cache, and again after

    budget = max(0.0, min(memory_router.BUDGET, end - TAIL_SECONDS - time.monotonic()))
    out = memory_router.reason(question, providers, authorized, sources=order, budget=budget)
    if canon:
        graph_canon_search.settle(out, note)
    if note.get("memory_links"):  # the answer says which part is missing
        out["skipped"]["memory_links"] = note["memory_links"]
        out["status"] = "DEGRADED" if out["status"] == "OK" else out["status"]
    if note.get("drive_quiet") and out["skipped"].get("drive") == "incomplete":
        out["skipped"].pop("drive")  # asked, and nothing fits: that is an answer, not a failure
        if out["status"] == "DEGRADED" and not out["skipped"]:
            out["status"] = "OK" if out["facts"] else "UNKNOWN"
    if out["skipped"].get("drive") in ("denied", "incomplete", "stale", "timeout", "unavailable"):
        out["skipped"]["drive"] = "could_not_be_read"
    if natural and not out["facts"] and out["status"] == "DEGRADED" and set(out["skipped"].values()) == {"incomplete"}:
        out["status"] = "UNKNOWN"  # memory is always asked now; a source that answered with nothing is not an outage
    if natural:
        left = min(NEAR_SECONDS, end - time.monotonic())
        _on_topic(question, out, args, state.get("near"), left)
    seen = note.get("graph")
    if seen and out["skipped"].get("graph") == "unavailable":
        if "candidates" in seen:
            return {
                "status": "AMBIGUOUS",
                "candidates": seen["candidates"],
                "matches": seen["matches"],
                "untrusted_text": True,
                "facts": [],
                "conflicts": [],
                "used": [],
                "skipped": {},
                "plan": planned,
                "fetched_at": ct_stamp.stamp(now),
            }
        out["skipped"].pop("graph")  # no node of that name: nothing is known, which is not an outage
        if not out["facts"]:
            out["status"] = "UNKNOWN"
    missing = {
        s: "no_target" for s in planned if s not in order
    }  # a canonical source can only be read by naming its target
    if missing:
        out["skipped"].update(missing)
        if out["status"] != "PARTIAL":
            out["status"] = "DEGRADED" if out["facts"] else "UNKNOWN" if out["status"] == "UNKNOWN" else out["status"]
    if vague and not out["facts"]:
        return vague
    if natural and not shared and not out["facts"] and not any(args.get(k) for k in targets.values()):
        # a moment even at the very end: most questions are not about the owner and this returns at once
        owner = _within(max(end, time.monotonic() + 0.1), lambda: _owner_facts(question, args, state))
        if owner is memory_router._LATE:
            owner, late["jim_context"] = [], "timeout"
        if owner:
            owner = [{**fact, "source": "jim_context"} for fact in owner]
            out.update(status="OK", facts=owner, used=[*out["used"], "jim_context"])
            planned = [*planned, "jim_context"]
    if late:  # what did arrive stays, and the answer names what did not
        out["skipped"].update(late)
        out["status"] = "PARTIAL"
    if target and not target.get("ticket"):
        out["facts"] = _asked_first(question, target["entity"], out["facts"])
    found = [f for f in out["facts"] if canon and f["source"] == "notion"]  # they have places of their own
    if found:
        out["facts"] = [f for f in out["facts"] if f["source"] != "notion"]
    # a part is not told from what was shown before: every part needs its evidence here
    out = _gate(out, state, args, natural and part is None)
    if part:
        part["weak"] = bool(note.get("weak") or note.get("unmeasured"))
    if canon:
        others = out["facts"]
        named = [f for f in others if f["source"] != "honcho"]  # what is said of a target the question names
        out["facts"] = [*named, *found, *(f for f in others if f["source"] == "honcho")]
        if found:  # a job page holds what others wrote
            out["untrusted_text"] = True
        graph_canon_search.plainly(out, note, found, others)
        out["conflicts"] = [*out["conflicts"], *graph_canon_search.conflicts(out["facts"])]
    if note.get("unreadable") and authorized("drive", "after"):  # a count only, while the Drive right still stands
        out.update(unreadable_files=len(note["unreadable"]), untrusted_text=True)
        if "drive" not in out["used"]:  # the hit that may hold the answer is one that was not opened
            out["skipped"]["drive"] = "could_not_be_read"
            out["status"] = "DEGRADED" if out["status"] == "OK" else out["status"]
    if note.get("partly") and authorized("drive", "after"):  # a count only: files cut at a limit and read in part
        out["read_in_part_files"] = len(note["partly"])
    if vague and not out["facts"]:
        return vague
    skill = {"skill": _skill("context-discovery")} if natural else {}
    offered = {"candidates": vague["candidates"], "untrusted_text": True} if vague and "candidates" in vague else {}
    if vague:  # the name is still unsettled, whatever memory said
        out["status"] = "AMBIGUOUS"
    # a source with a gap was not read to its end: it is never also "read, no match"
    out["read_no_match"] = [s for s in out["read_no_match"] if s not in out["skipped"]]
    return {
        **out,
        **skill,
        **offered,
        **({"untrusted_text": True} if "drive" in out["used"] or (canon and "notion" in out["used"]) else {}),
        "plan": planned,
        "fetched_at": ct_stamp.stamp(now),
    }


def _skill(skill_id):
    """WP5: the manifest entry a natural question runs under: id and version, or None."""
    try:
        return next(
            (
                {"id": k["id"], "version": k["version"]}
                for k in skill_manifest.load(check_tests=False)
                if k["id"] == skill_id
            ),
            None,
        )
    except skill_manifest.ManifestError:
        return None


CANONICAL_READS = 40  # a dependency chain longer than this is not rebuilt from Jira; the answer is then DEGRADED


RECORD_OPS = ("graph_delivered_by", "graph_tickets_for_requirement", "graph_requirements_for_ticket")


def _routine(op, start):
    """True for a question about a ticket, pull request or requirement, which the graph no longer stores."""
    return op in RECORD_OPS or (op == "graph_related" and start.split(":", 1)[0] in graph_index.ROUTINE_KINDS)


CANONICAL_TOOLS = (
    "jira_ticket",
)  # the on-demand record read answers with keys, statuses and links only: the Jira grant, live, is the one it needs


def _canonical_routes_allowed(args, state):
    """The one predicate for every route that reads the sources for ticket, pull request and requirement questions."""
    return all(_canonical_allowed(args, state, tool) for tool in CANONICAL_TOOLS)


def _graph_reads_canonical(args, state):
    """True when the graph source of this ask_sources question is answered by the on-demand record read."""
    if not state.get("canonical_records"):
        return False
    if args.get("check") == "untraced_work":
        return True
    try:
        return _routine("graph_related", _start("graph_related", {"entity": args.get("entity")}))
    except GraphError:
        return False


def _records(state, why):
    """-> (nodes, edges, read time) from the on-demand canonical read, or None with why['canonical'] = 'unavailable'."""
    build = state.get("canonical_records")
    try:
        if build is None:
            raise GraphError("source_unavailable")
        return build()
    except Exception:  # noqa: BLE001  an incomplete or failed read is never an empty answer
        why["canonical"] = "unavailable"
        return None


def _canonical_records(op, start, state, why):
    def provider(_question):
        got = _records(state, why)
        if got is None:
            return None
        nodes, edges, read = got
        if start not in nodes:
            why["canonical"] = "not_found"  # the sources were read and the key is not there
            return None
        return {
            "data": answer(op, start, nodes, edges),
            "freshness": "fresh",
            "provenance": {
                "source": "jira+github+notion",
                "key": start.split(":", 1)[1],
                "fetched_at": ct_stamp.stamp(read),
            },
        }

    return provider


def _canonical(op, start, state, why=None):
    """The canonical provider: Jira for the two dependency questions, the on-demand record read for the ticket, pull request and requirement questions, else nothing."""
    why = {} if why is None else why
    if _routine(op, start):
        return _canonical_records(op, start, state, why)
    read = state.get("jira_read")
    key = start.split(":", 1)[1]
    if read is None or op not in ("graph_blockers_of", "graph_dependency_chain"):
        return lambda _q: None

    def provider(_question):
        try:
            seen, order, level, reads = {key}, [], [key], 0
            depth = 0
            while level and (op == "graph_dependency_chain" or depth < 1):
                depth += 1
                nxt = []
                for here in level:
                    reads += 1
                    if reads > CANONICAL_READS:
                        return None
                    for blocker in read(here)["blocked_by"]:
                        if blocker not in seen:
                            seen.add(blocker)
                            nxt.append(blocker)
                            order.append((blocker, depth))
                level = nxt
        except jira_ticket.TicketError:
            return None
        now = datetime.now(timezone.utc)
        data = (
            {"blockers": [{"key": k} for k, _ in order]}
            if op == "graph_blockers_of"
            else {"chain": [{"key": k, "depth": d} for k, d in sorted(order, key=lambda x: (x[1], x[0]))]}
        )
        return {
            "data": data,
            "freshness": "fresh",
            "provenance": {"source": "jira", "key": key, "fetched_at": ct_stamp.stamp(now)},
        }

    return provider


def _canonical_allowed(args, state, tool="jira_ticket"):
    """True when the verified caller holds a live Personal read grant for `tool` (default `jira_ticket`) right now."""
    client_id = args.get("_client")
    if not isinstance(client_id, str) or (tool == "jira_ticket" and state.get("jira_read") is None):
        return False
    try:
        from lifeos.platform.gate import mcp_access

        access = state.get("access") or mcp_access.load()
        client = None
        for facts in ({"credential": client_id}, {"oauth_client": client_id}):
            try:
                client = mcp_access.identify(access, "http", facts)
                break
            except Exception:  # noqa: BLE001
                continue
        if client is None:
            return False
        account, service = {
            "memory_recall": ("honcho", "honcho"),
            "agent_status": ("orchestrator", "buzz"),
            "jim_context": ("jim-context", "buzz"),
            "followup_threads": ("followup", "buzz"),  # as followup_threads.route asks the gate
            "granola_search": ("granola-read", "buzz"),  # as granola_read.route asks the gate
        }.get(tool, ("buzz", "buzz"))
        out = mcp_access.call(access, client, "personal", tool, "read", account, service, lambda: True, lambda _r: None)
        return bool(out.executed)
    except Exception:  # noqa: BLE001  an unreadable grant file is a no
        return False


def _drive_allowed(args, state, account, tool):
    """True only when this caller holds the live read grant for this account and Drive operation."""
    client_id = args.get("_client")
    if not isinstance(client_id, str):
        return False
    try:
        from lifeos.platform.gate import mcp_access

        access = state.get("access") or mcp_access.load()
        client = None
        for facts in ({"credential": client_id}, {"oauth_client": client_id}):
            try:
                client = mcp_access.identify(access, "http", facts)
                break
            except Exception:  # noqa: BLE001
                continue
        if client is None:
            return False
        return bool(
            mcp_access.call(
                access,
                client,
                account,
                tool,
                "read",
                account,
                "buzz",
                lambda: True,
                lambda _receipt: None,
                arguments={"account": account},
            ).executed
        )
    except Exception:  # noqa: BLE001  an unreadable or refused grant is never access
        return False


READ_TRIES, READ_PAUSE = 3, 0.5
RETRYABLE = ("CHECKPOINT_MISMATCH", "CHECKPOINT_BUILDING")  # a write was under way; the next read is whole


def _note_failed(ns, attempt, word):
    """One journal line per failed graph read: the namespace, the try and the failure class or reason word. Never a payload, key or message."""
    print(
        f"graph_read_failed ns={ns} try={attempt + 1}/{READ_TRIES} class={re.sub(r'[^A-Za-z_]', '', word)[:40]}",
        file=sys.stderr,
    )


def _served(op, start, state, entity=None, args=None):
    """The graph answer from the served records, or GraphError(reason). With `args` (a caller's own read), what memory no
    longer states is left out first, so neither the answer nor the list of same-named records shows it."""
    ns = NS_BUILD if op == "graph_untraced_work" or start.split(":", 1)[0] in graph_index.BUILD_KINDS else NS
    nodes, edges, provenance = _serve(state, ns)
    if args is not None and op == "graph_related":
        node = nodes.get(start) or {}  # memory is searched by the record's name, never by its key
        nodes, edges, why = _memory_verified(
            state, args, nodes, edges, node.get("name") or str(entity or start).split(":", 1)[-1], ended=True
        )
        edges = {k: e for k, e in edges.items() if not e.get("ended_only")}  # answers are about today
        note = args.get("_note")
        if why and isinstance(note, dict):
            note["memory_links"] = why
    start = _resolve(start, entity, nodes, edges)
    data = answer(op, start, nodes, edges)
    return {**data, "provenance": {**provenance, "key": start.split(":", 1)[1]}}


class Held:
    """The served graph, read once for all questions. One read takes 3 to 6 seconds and about 45 MB: four questions at once
    each read their own, came too late and could pass the memory limit of the service. A thread reads it again every
    HELD_AGAIN seconds; a copy older than HELD_MOST is not answered from."""

    def __init__(self, read):
        self._read, self._reading, self._got = read, threading.Lock(), None

    def _fresh(self):
        got = self._got
        return got and time.monotonic() - got[0] < HELD_MOST and got[1]

    def get(self):
        if not self._fresh():
            with self._reading:  # who comes while it is read waits for that read
                if not self._fresh():
                    self._again()
        nodes, edges, provenance = self._got[1]
        return dict(nodes), dict(edges), dict(provenance)

    def _again(self):
        began = time.monotonic()
        self._got = (began, self._read())

    def keep(self):
        while True:
            with contextlib.suppress(Exception), self._reading:  # silent: the copy stays until it is too old
                self._again()
            time.sleep(HELD_AGAIN)


HELD_AGAIN, HELD_MOST = 240, 600


def _serve(state, ns=NS):
    """-> (nodes, edges, provenance) of the served checkpoint, or GraphError(reason): the held copy where the service holds
    one, else a read, once within one ask_sources call (SERVE_MEMO)."""
    if ns == NS and state.get("held"):
        return state["held"].get()
    return _read_graph(state, ns)


def _read_graph(state, ns=NS):
    memo = SERVE_MEMO.get()
    if memo is not None and ns in memo:
        return memo[ns]
    client, store = state.get("client"), state.get("store")
    if client is None or store is None:
        raise GraphError("source_unavailable")
    now = state["now"]() if state.get("now") else datetime.now(timezone.utc).replace(tzinfo=None)
    for attempt in range(
        READ_TRIES
    ):  # a read that fails in transit or overlaps a write is tried again, never answered from
        try:
            nodes, edges = graph_index.serve(client, store, ns, now)
            row = (
                store.latest(ns) if getattr(store, "gate", True) else None
            )  # AuraDB is the one store: no second record to read
            break
        except graph_index.Unserved as unserved:
            _note_failed(ns, attempt, str(unserved))
            if str(unserved) in RETRYABLE and attempt + 1 < READ_TRIES:
                time.sleep(READ_PAUSE)
                continue
            raise GraphError("stale_source" if str(unserved) == "CHECKPOINT_STALE" else "source_unavailable") from None
        except Exception as failed:  # noqa: BLE001  an unreadable checkpoint or graph is never answered from
            _note_failed(ns, attempt, type(failed).__name__)
            if attempt + 1 < READ_TRIES:
                time.sleep(READ_PAUSE)
                continue
            raise GraphError("source_unavailable") from None
    served = (
        nodes,
        edges,
        {
            "source": "graph_index",
            "ns": ns,
            "generation": row["generation"] if row else 0,
            "published_at": ct_stamp.stamp((row["published_at"] if row else now).replace(tzinfo=timezone.utc)),
            "fetched_at": ct_stamp.stamp(now.replace(tzinfo=timezone.utc)),
        },
    )
    if memo is not None:
        memo[ns] = served
    return served


def wire(environ, state):
    """Fill the state from the environment: a read-only Aura client (a standard-library HTTPS reader that can send only the fixed read
    statements) when the three Aura names are present, and with it the one store (AuraDB itself). Without them the graph is unavailable."""
    aura = [
        (environ.get("NEO4J_AURA_FREE_URI") or "").strip(),
        (environ.get("NEO4J_AURA_FREE_USERNAME") or "").strip(),
        (environ.get("NEO4J_AURA_FREE_PASSWORD") or "").strip(),
    ]
    jira = {}
    jira_ticket.wire(environ, jira)
    state["jira_read"] = jira.get("read")
    state["jira_text"] = jira.get("search_text")
    state["jira_open"] = jira.get("search_open")  # every JFM project not yet done, for a project's summary
    inbox = {}
    inbox_send.wire(environ, inbox)
    state["inbox_client"] = inbox.get("client")
    state["canonical_records"] = graph_canonical.wire(environ)
    lookup = {"fetchers": {}}
    source_lookup.wire(environ, lookup)
    state["lookup"] = lambda target: source_lookup.read_source(target, lookup["fetchers"], datetime.now(timezone.utc))
    state["canon_search"] = graph_canon_search.wire(environ)  # it starts to load now, in a thread of its own
    meaning = graph_jira_index.attach(state["canon_search"], jira.get("list"))  # tickets by meaning, in the same file
    state["jira_meaning"] = meaning.ask if meaning else None
    from lifeos.platform import memory_honcho  # noqa: PLC0415  (only the recall path, with the service's own client)

    honcho = memory_honcho.client_from_env(environ)
    state["honcho_client"] = honcho
    state["honcho"] = lambda recall: memory_honcho.run("memory_recall", recall, {"client": honcho}) if honcho else None
    state["honcho_texts"] = (lambda subject: memory_honcho.live_texts(honcho, subject)) if honcho else None
    if all(aura):
        try:
            state["client"] = graph_index.AuraClient(graph_aura.HttpDriver(*aura, read_only=True))
            state["store"] = graph_index.AuraStore(state["client"])
            state["held"] = Held(lambda: _read_graph(state))
            threading.Thread(target=state["held"].keep, name="held-graph", daemon=True).start()
        except graph_aura.AuraHttpError:
            state["client"] = None
    state["near"] = graph_connected.Near()  # reads nothing until a question is asked
    try:
        state["connected"] = graph_connected.wire(environ, aura)
    except Exception:  # noqa: BLE001  whatever goes wrong, the switch stays off and the gateway starts
        state["connected"] = None
