"""Reconcile source deltas into scoped Followup threads; failed reads never advance cursors."""

import json
import os
import re
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable

from lifeos.inbox import followup, meeting_steps
from lifeos.inbox.followup_store import FollowupRejected, FollowupStore, FollowupStoreError, SOURCES
from lifeos.inbox.ledger import Ledger, digest
from lifeos.inbox.model import UNRELEASED_WORKSPACES, WORKSPACES
from lifeos.platform import db, gcal, switches
from lifeos.platform import followup_readers as readers
from lifeos.platform import ct_stamp, isolate

COMPONENT = "followup"
TGP_DOMAINS = ("tgpinternational.com",)
STATE_OF = dict(
    zip(
        ("needs_action_today", "waiting_aging", "upcoming", "review_needed"),
        ("needs_action", "waiting", "upcoming", "review"),
        strict=True,
    )
)
KLASS_ORDER = ("waiting_on", "promise", "deliverable", "jim_capture", "implied_promise", "value_add", "outcome_thread")
KLASS_OF = dict(
    zip(KLASS_ORDER, ("waiting", "owed", "owed", "owed", "owed", "value_add", "outcome_thread"), strict=True)
)
KIND_OF = {"waiting": "waiting_on", "owed": "deliverable", "value_add": "value_add", "outcome_thread": "outcome_thread"}


def tgp_account(account):
    return any(marker in str(account).lower() for marker in TGP_DOMAINS)


def observe(item):
    return None


@dataclass(frozen=True)
class Scope:
    workspace: str
    account: str
    sources: tuple


@dataclass(frozen=True)
class Wiring:
    store: Any
    scopes: tuple
    grants: tuple
    fetchers: dict
    audit: Callable
    sink: Callable
    clock: Callable = lambda: datetime.now(timezone.utc)
    classify: Callable = observe
    captures: Callable = lambda workspace, account: []
    jira_base: str = ""
    close: Callable = lambda: None  # ends the stage's shared store connection
    status: Any = None  # {source: status(credential_ref, keys) -> {key: "done" | "open"}}, GET only


def production_wiring(environ=None, live=False):
    return build(os.environ if environ is None else environ, live)


def _utc(text):
    parsed = followup._dt(text)
    return parsed.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if parsed else ""


def _seen(item):
    """-> the UTC time an evidence item was seen, or "" when it carries none that can be read (never a failed run)."""
    try:
        return _utc(item.get("observed_at")) if item.get("observed_at") else ""
    except (TypeError, ValueError):
        return ""


def _stored_evidence(thread):
    override = thread["checkpoint_basis_effective"] == "override"
    return {
        "kind": KIND_OF[thread["klass"]],
        "outcome_key": thread["outcome"],
        "workspace": thread["workspace"],
        "owner": thread["owner"],
        "who": "",
        "title": thread["outcome"],
        "link": thread["source_refs"][0],
        "checkpoint": thread["effective_checkpoint"] or None,
        "checkpoint_source": "source" if thread["checkpoint_basis"] == "source" else "suggested",
        "override": thread["effective_checkpoint"] if override else None,
        "observed_at": thread["last_accepted"],
    }


def _group(evidence):
    out = {}
    for item in evidence:
        out.setdefault(item.get("outcome_key"), []).append(item)
    return out


def _row(key, group, state):
    kinds = {i["kind"] for i in group}
    kind = next(k for k in KLASS_ORDER if k in kinds)
    lead = next((i for i in group if i["kind"] in followup.CREATES_LOOP), group[0])
    dated = next(
        (
            i
            for i in group
            if i["kind"] in followup.CREATES_LOOP and i.get("checkpoint") and i.get("checkpoint_source") == "source"
        ),
        None,
    )
    stamped = (dated or lead).get("checkpoint")
    basis = "source" if dated else "suggested" if stamped else ""
    links = sorted({i["link"] for i in group})[:5]
    owner = lead.get("owner") if lead.get("owner") in ("jim", "external", "ambiguous") else "ambiguous"
    confidence = "high" if dated else "medium" if kind != "implied_promise" else "low"
    seen = sorted(t for t in map(_seen, group) if t)  # the meeting day, or the item's own date
    return {
        "identity_key": key,
        "outcome": key,
        "klass": KLASS_OF[kind],
        "owner": owner,
        "state": STATE_OF[state],
        "checkpoint_at": _utc(stamped) if stamped else "",
        "checkpoint_basis": basis,
        "confidence": confidence,
        "source_refs": links,
        "evidence_fp": digest(json.dumps([links, _utc(stamped) if stamped else "", KLASS_OF[kind]], sort_keys=True)),
        **({"seen_at": seen[0]} if seen else {}),
    }


_NATIVE = (
    ("jira", re.compile(r"/browse/([A-Z][A-Z0-9]+-\d+)(?:[/?#]|$)")),
    ("todoist", re.compile(r"^https://app\.todoist\.com/app/task/([A-Za-z0-9_-]+)$")),
)


def _native(link):
    """-> (source, its id) of a stored row's source link, or (None, None)."""
    hits = ((source, pattern.search(str(link or ""))) for source, pattern in _NATIVE)
    return next(((source, found.group(1)) for source, found in hits if found), (None, None))


def _finished(wiring, workspace, account, threads, now):
    """-> (outcomes whose every source link reads as done, rows a link of which could not be read, links that read as
    done). One status call per source, for the open rows behind it, under the scope's own live grant. A row closes only
    when every link on it is a ticket or task that reads as done; a meeting link, an open one or one that cannot be read
    keeps it open."""
    asked = {}
    for t in threads:
        for ref in t.get("source_refs") or ():
            source, native = _native(ref)
            if source:
                asked.setdefault(source, set()).add(native)
    states = {}  # (source, id) -> "done" | "open"; a link that was asked and is missing could not be read
    checked = set()
    for source, keys in sorted(asked.items()):
        check = (wiring.status or {}).get(source)
        grant = next(
            (
                g
                for g in wiring.grants
                if (g.source, g.tenant, g.account) == (source, workspace, account) and not g.revoked and g.expires > now
            ),
            None,
        )
        if check is None or grant is None:
            continue  # not asked: its rows stay as they are today
        checked.add(source)
        try:
            got = check(grant.credential_ref, sorted(keys))
        except Exception:  # noqa: BLE001 - a connector failure is counted, never its message
            got = {}
        got = got if isinstance(got, dict) else {}
        states.update({(source, k): got[k] for k in keys if got.get(k) in ("done", "open")})

    def said(ref):  # "done", "open", "unread" (asked, not answered) or "other" (no ticket or task, or not asked)
        key = _native(ref)
        return states.get(key, "unread") if key[0] in checked else "other"

    marks = {t["outcome"]: [said(ref) for ref in t.get("source_refs") or ()] for t in threads}
    ended = {o for o, m in marks.items() if m and all(state == "done" for state in m)}
    unread = {o for o, m in marks.items() if o not in ended and "unread" in m}
    done = {ref for t in threads for ref in t.get("source_refs") or () if said(ref) == "done"}
    return ended, unread, done


def _engineering(refs):
    """True when every link of a row is an engineering Jira ticket (followup.link_ok): such a row is no commitment."""
    refs = list(refs or ())
    return bool(refs) and not any(followup.link_ok(r) for r in refs)


def _cursor(store, workspace, account, source):
    row = store.cursor_for(workspace, account, source)
    return datetime.fromisoformat(row["cursor"]) if row else None


_WORD = re.compile(r"[^A-Za-z0-9_-]+")


def _stamp(text):
    """Format a checkpoint as one CT log word, or a fixed missing/invalid marker."""
    try:
        return ct_stamp.when(datetime.fromisoformat(text)).replace(" · ", "_").replace(" ", "_") if text else "none"
    except (TypeError, ValueError):
        return "-"


def source_lines(workspace, report):
    """Render one safe status and checkpoint summary per source."""
    clean = lambda value, width: _WORD.sub("_", str(value or "-"))[:width]
    return [
        f"followup-source {clean(workspace, 20)} {clean(r.get('source'), 20)} {clean(r.get('status'), 12)} "
        f"{clean(r.get('reason'), 60)}"
        + (
            f" items={int(r['items'])} since={_stamp(r.get('last_accepted'))} next={_stamp(r.get('next_checkpoint'))}"
            if isinstance(r.get("items"), int)
            else ""
        )
        for r in report
    ]


def reconcile(wiring, scope, live, now):
    workspace, account = scope.workspace, scope.account
    counts = dict.fromkeys(TOTALS[4:], 0)
    wanted = [s for s in scope.sources if s != "asana"]
    since = {(s, workspace, account): _cursor(wiring.store, workspace, account, s) for s in wanted if s in SOURCES}
    deltas = readers.read_all(
        [(s, workspace, account) for s in wanted],
        wiring.grants,
        wiring.fetchers,
        wiring.audit,
        now,
        since,
        wiring.jira_base,
    )
    evidence, report, degraded = list(wiring.captures(workspace, account)), [], False
    for (source, _, _), delta in deltas.items():
        ok = delta.status == "ok"
        # The checkpoint accept() stores for a good read; a read that failed keeps the one it started from
        proposed = (delta.next_checkpoint or now) if ok else delta.last_accepted
        degraded = degraded or not ok
        counts["sources_ok" if ok else "sources_degraded"] += 1
        report.append(
            {
                "source": source,
                "status": delta.status,
                "reason": delta.reason,
                "last_accepted": delta.last_accepted.isoformat() if delta.last_accepted else None,
                "items": len(delta.items) if ok else 0,
                "next_checkpoint": proposed.isoformat() if proposed else None,
            }
        )
        for item in delta.items if ok else ():
            found = wiring.classify(item)
            if found:
                evidence.append(
                    {
                        **found,
                        "workspace": workspace,
                        "link": found.get("link") or item["link"],
                        "observed_at": found.get("observed_at") or item["observed_at"],
                    }
                )
    for line in source_lines(workspace, report):
        print(line)
    open_rows = [t for t in wiring.store.threads(workspace, account) if t["resolution"] == "open"]
    # a thread read only from engineering Jira tickets is no commitment: it leaves the projection and is closed
    engineering = [t for t in open_rows if _engineering(t.get("source_refs"))]
    stored = [t for t in open_rows if not _engineering(t.get("source_refs"))]
    finished, unread, done = _finished(wiring, workspace, account, stored, now)  # every link Done or completed
    counts["not_readable"] = len(unread)
    # a finished ticket in this read ends a stored row only when every link on that row is finished too
    ended_links = {}
    for e in evidence:
        if e.get("ticket_ended"):
            ended_links.setdefault(e.get("outcome_key"), set()).add(e.get("link"))
    refs_of = {t["outcome"]: set(t.get("source_refs") or ()) for t in stored}
    evidence = [
        e
        for e in evidence
        if e.get("outcome_key") not in finished
        and not (
            e.get("ticket_ended")
            and e.get("outcome_key") in refs_of
            and not refs_of[e["outcome_key"]] <= ended_links[e["outcome_key"]] | done
        )
    ]
    evidence += [_stored_evidence(t) for t in stored if t["outcome"] not in finished]
    evidence = [e for e in evidence if e.get("outcome_key") and len(e["outcome_key"]) <= 120]
    projection = followup.project(evidence, now, workspace)
    degraded = degraded or projection.degraded
    groups = _group(i for i in evidence if i.get("workspace") == workspace)
    rows = [_row(key, groups[key], state) for key, state in sorted(projection.states.items()) if key in groups]
    counts["threads"], counts["review"] = len(projection.native), len(projection.review)
    if live:
        ok_sources = [r["source"] for r in report if r["status"] == "ok"]
        try:
            for key in sorted(
                k
                for k, g in groups.items()
                if {i["kind"] for i in g} & followup.OUTCOME_ENDED and k in {t["outcome"] for t in stored}
            ):
                # Strong proof the OUTCOME ended: closed, and the same evidence never reopens it
                proof = digest(json.dumps(sorted({i["link"] for i in groups[key]}) + ["closed"]))
                shut = wiring.store.resolve(workspace, account, key, "closed", proof, now)
                counts["closed"] += shut
            ending = [("closed_status", t) for t in stored if t["outcome"] in finished]
            ending += [("closed_engineering", t) for t in engineering]
            for reason, thread in ending:
                try:  # one row that cannot be closed leaves the others to close; the run is DEGRADED
                    proof = digest(json.dumps(sorted(thread.get("source_refs") or ()) + [reason]))
                    shut = wiring.store.resolve(workspace, account, thread["outcome"], "closed", proof, now)
                except (FollowupRejected, FollowupStoreError):
                    degraded = True
                    continue
                counts["closed"] += shut
                counts[reason] += shut
            first = (ok_sources or [s for s in wanted if s in SOURCES])[:1]
            for source in first:
                cursor = (deltas[(source, workspace, account)].next_checkpoint or now).isoformat() if ok_sources else ""
                done = wiring.store.accept(workspace, account, source, rows, cursor, now, complete=bool(ok_sources))
                for k in ("written", "unchanged", "suppressed"):
                    counts[k] += done[k]
            for source in ok_sources[1:]:
                delta = deltas[(source, workspace, account)]
                wiring.store.accept(workspace, account, source, [], (delta.next_checkpoint or now).isoformat(), now)
        except (FollowupRejected, FollowupStoreError):
            degraded = True
    print(  # counts only
        f"followup-closed {_WORD.sub('_', workspace)[:20]} by_status={counts['closed_status']} "
        f"as_engineering={counts['closed_engineering']} not_readable={counts['not_readable']}"
    )
    payload = {
        "component": COMPONENT,
        "state": "DEGRADED" if degraded else "PASS",
        "workspace": workspace,
        "account": account,
        "generated_at": now.isoformat(),
        "last_accepted": max((r["last_accepted"] for r in report if r["last_accepted"]), default=None),
    }
    return payload, counts


TOTALS = (
    "unwired",
    "scopes",
    "refused",
    "published",
    "written",
    "unchanged",
    "suppressed",
    "closed",
    "closed_status",
    "closed_engineering",
    "not_readable",
    "sources_ok",
    "sources_degraded",
    "threads",
    "review",
)


def run(limit, live, wiring=None):
    """Returns counts only. No wiring: a no-op. Dry run: write nothing. One scope's failure never stops the other."""
    wiring = wiring or production_wiring(live=live)
    totals = dict.fromkeys(TOTALS, 0)
    if wiring is None:
        totals["unwired"] = 1
        return totals
    try:
        return _run(wiring, live)
    finally:
        wiring.close()


def _run(wiring, live):
    totals = dict.fromkeys(TOTALS, 0)
    now = wiring.clock()
    allowed = [
        s
        for s in wiring.scopes
        if s.workspace in WORKSPACES and s.workspace not in UNRELEASED_WORKSPACES and not tgp_account(s.account)
    ]
    totals["refused"] = len(wiring.scopes) - len(allowed)

    def one(scope):
        payload, counts = reconcile(wiring, scope, live, now)
        if live:
            wiring.sink(payload)
            counts["published"] = 1
        return counts

    isolated = isolate.run_items(allowed, one)
    for _, counts in isolated.results:
        totals["scopes"] += 1
        for key, value in counts.items():
            totals[key] = totals.get(key, 0) + value
    return isolate.record(totals, isolated)


# Production wiring lives beside the stage that consumes it.
SWITCH = "FOLLOWUP_WIRING"
PRINCIPAL = "followup-stage"
RELEASED = tuple(w for w in WORKSPACES if w not in UNRELEASED_WORKSPACES)
ALLOWED_SOURCES = ("gmail", "calendar", "jira", "todoist")
SOURCE_WORKSPACES = {source: ("personal",) for source in ALLOWED_SOURCES}
JIRA_SITE = "https://jimmarkunas.atlassian.net"
FIXED_ACCOUNTS = {("jira", "personal"): "jira-personal"}
DEFAULT_LABELS = {
    ("calendar", "personal", 1): "personal calendar",
    ("gmail", "personal", 1): "personal inbox",
    ("todoist", "personal", 1): "personal todoist",
}
INVENTORY = {
    "JIRA_API_TOKEN": "jira_api_token",
    "GCAL_SERVICE_ACCOUNT_JSON": "gcal_service_account",
    "GMAIL_OAUTH_REFRESH_TOKEN": "gmail_oauth_refresh_token",
    "FOLLOWUP_TODOIST_PERSONAL_TOKEN": "followup_todoist_personal_token",
}
NO_EXPIRY = "2099-12-31"
EXPIRES = {}


class WiringError(RuntimeError):
    """The message is always a fixed code."""


def _fetchers():
    try:
        from lifeos.platform import followup_fetchers
    except ImportError:
        return None
    return followup_fetchers


def credential_names():
    return dict(getattr(_fetchers(), "GRANT_REFS", {}) or {})


def accounts(environ, source, workspace):
    if workspace not in RELEASED or workspace not in SOURCE_WORKSPACES.get(source, ()):
        return []
    if (source, workspace) in FIXED_ACCOUNTS:
        return [(1, FIXED_ACCOUNTS[(source, workspace)])]
    fetchers = _fetchers()
    names = getattr(fetchers, "CREDENTIAL_NAMES", {}) or {}
    slots = getattr(fetchers, "ACCOUNT_NAMES", {}) or {}
    keys = sorted((key for key in names if key[:2] == (source, workspace)), key=lambda key: key[2])
    out = []
    for key in keys:
        stored = bool(fetchers) and key[0] in fetchers.STORED_TOKENS
        signed_in = ((environ.get("OUTLOOK_CLIENT_ID") if stored else environ.get(names[key])) or "").strip()
        if not signed_in and source == "calendar":
            signed_in = gcal.keyless_available(environ)
        label = (
            (environ.get(slots.get(key, "")) or "").strip()
            or (DEFAULT_LABELS.get(key, "") if names[key] and signed_in else "")
        )[:80]
        if label and not tgp_account(label) and all(label != seen for _, seen in out):
            out.append((key[2], label))
    return out


def configured(environ):
    scopes = {}
    for workspace in RELEASED:
        covered = set()
        for source in SOURCES:
            for slot, label in accounts(environ, source, workspace):
                scopes.setdefault((workspace, label), []).append((source, slot))
                covered.add(source)
        mine = sorted(key for key in scopes if key[0] == workspace)
        if mine:
            scopes[mine[0]] += [
                (source, None)
                for source in SOURCES
                if workspace in SOURCE_WORKSPACES.get(source, ()) and source not in covered
            ]
    return scopes


def expiry_table():
    from lifeos.platform.credential_list import CREDENTIALS  # noqa: PLC0415

    rows = {row.get("key"): row for row in CREDENTIALS}
    table = {
        key: row.get("expires") or NO_EXPIRY
        for key, raw in (getattr(_fetchers(), "CREDENTIAL_NAMES", {}) or {}).items()
        if (row := rows.get(INVENTORY.get(raw)))
    }
    table.update(EXPIRES)
    return table


def grants_for(environ, names, expires=None):
    expires = expiry_table() if expires is None else expires
    out = []
    for (workspace, label), members in sorted(configured(environ).items()):
        for source, slot in sorted(members, key=lambda member: (member[0], member[1] or 0)):
            key = (source, workspace, slot or 1)
            name, day = names.get(key), expires.get(key)
            if not slot or not name or not day:
                continue
            out.append(readers.Grant(source, workspace, label, name, datetime.fromisoformat(day + "T23:59:59+00:00")))
    return tuple(out)


def receipt_id(receipt):
    return digest("|".join(str(receipt.get(key, "")) for key in ("t", "source", "tenant", "account", "request_id")))


def make_audit(ledger):
    def audit(receipt):
        request = receipt_id(receipt)
        try:
            if receipt["outcome"] in ("allow", "deny"):
                ledger.record_access(
                    {
                        "request_id": request,
                        "principal_id": PRINCIPAL,
                        "source": receipt["source"],
                        "workspace": receipt["tenant"],
                        "account": receipt["account"][:80],
                        "decision": receipt["outcome"],
                        "reason": str(receipt["reason"])[:40],
                    },
                    datetime.fromisoformat(receipt["t"]),
                )
            else:
                ledger.settle_access(request, str(receipt["outcome"])[:24])
        except Exception:  # noqa: BLE001
            raise WiringError("FOLLOWUP_AUDIT_UNAVAILABLE") from None

    return audit


class DryStore:
    def __init__(self, store):
        self._store = store

    def cursor_for(self, workspace, account, source):
        try:
            return self._store.cursor_for(workspace, account, source)
        except FollowupStoreError:
            return None

    def threads(self, workspace, account):
        try:
            return self._store.threads(workspace, account)
        except FollowupStoreError:
            return []

    def __getattr__(self, name):
        raise WiringError("FOLLOWUP_DRY_RUN_NO_WRITE")


def make_sink(store):
    def sink(payload):
        save = getattr(store, "save_payload", None)
        if save is None:
            raise WiringError("FOLLOWUP_PAYLOAD_STORE_MISSING")
        save(payload["workspace"], payload["account"], payload)

    return sink


def fetcher_environment(environ):
    out = dict(environ)
    out.setdefault("JIRA_BASE_URL", JIRA_SITE)
    return out


class SharedConnection:
    def __init__(self, connect):
        self._open, self._stack, self._connection = connect, ExitStack(), None

    @contextmanager
    def connect(self):
        if self._connection is None:
            self._connection = self._stack.enter_context(self._open())
        yield self._connection

    def close(self):
        self._connection = None
        self._stack.close()


def build(environ, live=False, clock=None):
    if not switches.state(SWITCH, environ):
        return None
    scopes = configured(environ)
    if not scopes:
        return None
    clock = clock or (lambda: datetime.now(timezone.utc))
    shared = SharedConnection(db.connect)
    real = FollowupStore(shared.connect)
    store = real if live else DryStore(real)
    module = _fetchers()
    fetchers = (
        module.build_fetchers(fetcher_environment(environ)) if module and hasattr(module, "build_fetchers") else {}
    )
    status = module.build_status(fetcher_environment(environ)) if module and hasattr(module, "build_status") else {}
    made = tuple(
        Scope(workspace, label, tuple(sorted({source for source, _ in members})))
        for (workspace, label), members in sorted(scopes.items())
    )
    first = next(
        (s.account for s in made if s.workspace == "personal"), None
    )  # meeting steps enter once, not per account
    steps = meeting_steps.reader(environ, clock)
    return Wiring(
        store=store,
        scopes=made,
        captures=lambda workspace, account: steps(workspace, account) if account == first else [],
        grants=grants_for(environ, credential_names()),
        fetchers=fetchers,
        audit=make_audit(Ledger(shared.connect)),
        sink=make_sink(real),
        clock=clock,
        jira_base=JIRA_SITE,
        classify=classify_and_propose,
        close=shared.close,
        status=status,
    )


def classify_and_propose(item):
    found = followup.classify(item)
    return {**found, "proposal": followup._proposal(found)} if found else None


__all__ = [
    "Scope",
    "Wiring",
    "production_wiring",
    "reconcile",
    "run",
    "observe",
    "tgp_account",
]
