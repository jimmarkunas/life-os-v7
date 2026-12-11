"""Hourly capture of LIFE-project decisions from Jira into shared memory through the governed memory tools.

A comment created in the last two hours is a decision when it has a `[memory-ok]` or `[decision]` line, or when it is unsigned (no agent signature, so Jim's own) and a line opens with decision wording (switch MEMORY_OK_GATE on; off
keeps the old `[approvals]` / opening-wording rule); each becomes one Personal memory item. Output: counts and fixed
words, never text.
"""

# A comment never stores twice (one private state row each); an edit corrects its item, a deletion revokes it; nothing
# older than the window is backfilled.
# Writes go through the governed MCP as the `jira-capture` client, whose server applies the sensitive-text filter; a
# refused decision is counted, never stored or logged. No filter here; never recalls.
import hashlib
import json
import os
import http.client
import re
import socket
import ssl
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

from lifeos.jira.search import search
from lifeos.platform import db
from lifeos.platform.jira.jira_adapter import Jira, JiraError
from lifeos.platform.store_adapter import Store

PROJECT = "LIFE"
WINDOW_HOURS = 2
MAX_ISSUES, WRITE_CAP, TEXT_MAX = 40, 30, 500
SOURCE = "jira-decision"
TAG = re.compile(r"\[approvals\]", re.I)
MARK = re.compile(r"\[(?:memory-ok|decision)\]", re.I)
# Agents sign every comment with their full id (CLAUDE.md), so a comment with no such signature is Jim's own words.
SIGNED = re.compile(
    r"^\W*(?:(?:ORCA|APP|VSC)-C[CX]\d{1,2}|OC|MC\d{0,2}|CODEX|HERMES|CHATGPT|CLAUDE|MUSE|DUET|OPENCLAW|LIBRARIAN|WRITER)\b",
    re.I,
)
DECISIVE = re.compile(
    r"^\W*(?:decision|decided|approved?|drop(?:ped)?|cancel(?:l?ed)?|from now on|going forward|rule)\b", re.I
)
LEAD = re.compile(
    r"^\W*(?:jim'?s (?:decisions?|rules?|approvals?)\b|jim,\s+[A-Z][a-z]{2,8}\s+\d{1,2}\b[^\n:]{0,60}:)", re.I
)
MEMORY_WRITE = False  # Jim, Nov 30 2026 4:07 PM CT: memory never holds a pointer to a Jira ticket, so this step writes nothing to it
COMMENT_STORE = Store("jira_capture_comment", "comment_id", "BIGINT")
ISSUE_STORE = Store("jira_capture_issue", "issue_key", "VARCHAR(32)")


def flatten(node):
    if isinstance(node, dict):
        inner = "".join(flatten(c) for c in node.get("content") or ())
        text = node.get("text", "") + inner
        return (
            text + "\n"
            if node.get("type") in ("paragraph", "heading", "listItem", "hardBreak", "bulletList", "orderedList")
            else text
        )
    return str(node or "")


def gate_on(environ=os.environ):
    """MEMORY_OK_GATE: off (unset or anything else) keeps the old rule; `on`, `1`, `true` or `yes` turns the marker rule on."""
    return (environ.get("MEMORY_OK_GATE") or "").strip().lower() in ("on", "1", "true", "yes")


def decision_text(body, gate=False):
    """The decision a comment states ("" when it is not one).

    Gate on: only the `[memory-ok]` lines, marker stripped; none or empty means nothing. Gate off: the `[approvals]`
    lines, else the opening paragraph."""
    text = flatten(body).strip()
    if gate:
        rows = [ln for ln in text.splitlines() if ln.strip()]
        signed = bool(rows) and bool(SIGNED.search(re.sub(r"^\W+", "", rows[-1])))
        pick = [ln for ln in rows if MARK.search(ln) or (not signed and DECISIVE.search(ln))]
        lines = (re.sub(r"\s+", " ", MARK.sub(" ", ln)).strip() for ln in pick)
        return " ".join(ln for ln in lines if ln)[:TEXT_MAX]
    tagged = [ln.strip() for ln in text.splitlines() if TAG.search(ln)]
    if tagged:
        return " ".join(tagged)[:TEXT_MAX]
    first = next((p.strip() for p in text.split("\n\n") if p.strip()), "")
    return re.sub(r"\s+", " ", first)[:TEXT_MAX] if LEAD.search(text[:160]) else ""


def public_address(host, urlopen=urllib.request.urlopen):
    """The public (Funnel) address of a name, over DNS-over-HTTPS. A runner on the tailnet resolves the name to a tailnet address its policy does not allow; the public address answers."""
    request = urllib.request.Request(
        f"https://cloudflare-dns.com/dns-query?name={host}&type=A",
        headers={"Accept": "application/dns-json", "User-Agent": "life-os-v7"},
    )
    with urlopen(request, timeout=10) as reply:
        answers = json.loads(reply.read()).get("Answer") or []
    return next(a["data"] for a in answers if a.get("type") == 1)


class _Pinned(http.client.HTTPSConnection):
    """HTTPS to a fixed address with the certificate and SNI checked against the real name."""

    address = ""

    def connect(self):
        sock = socket.create_connection((self.address, self.port or 443), timeout=30)
        self.sock = ssl.create_default_context().wrap_socket(sock, server_hostname=self.host)


def pinned_open(address):
    class Handler(urllib.request.HTTPSHandler):
        def https_open(self, req):
            return self.do_open(lambda host, **kw: type("Pinned", (_Pinned,), {"address": address})(host, **kw), req)

    return urllib.request.build_opener(Handler).open


class Memory:
    def __init__(self, url, token, urlopen=urllib.request.urlopen):
        self.url, self.token, self.urlopen = url, token, urlopen
        self.public = False
        self.down = ""  # the error class of the first failed call; later calls fail at once instead of waiting out 30 seconds each

    def call(self, operation, arguments):
        if self.down:
            return {"ok": False, "error": "capture_unreachable"}
        body = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": operation, "arguments": arguments},
            }
        ).encode()
        request = urllib.request.Request(
            self.url,
            data=body,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
                "MCP-Protocol-Version": "2025-06-18",
                "Authorization": "Bearer " + self.token,
                "User-Agent": "life-os-v7",
            },
        )
        try:
            try:
                with self.urlopen(request, timeout=30) as reply:
                    return json.loads(json.loads(reply.read())["result"]["content"][0]["text"])
            except (urllib.error.URLError, OSError) as error:
                if (
                    self.urlopen is not urllib.request.urlopen
                    or self.public
                    or not isinstance(getattr(error, "reason", error), (TimeoutError, socket.timeout))
                ):
                    raise
                self.public = True  # one retry through the public address; the first failure is not the answer
                host = urllib.parse.urlsplit(self.url).hostname
                self.urlopen = pinned_open(public_address(host))
                with self.urlopen(request, timeout=30) as reply:
                    return json.loads(json.loads(reply.read())["result"]["content"][0]["text"])
        except (urllib.error.URLError, OSError, ValueError, KeyError, IndexError, TypeError) as error:
            reason = getattr(error, "reason", None)
            self.down = (type(error).__name__ + ("/" + type(reason).__name__ if reason is not None else ""))[:40]
            return {"ok": False, "error": "capture_unreachable"}

    def store(self, text, source):
        return self.call("memory_store", {"workspace": "Personal", "text": text, "source": source})

    def correct(self, memory_id, text, source):
        return self.call("memory_correct", {"workspace": "Personal", "id": memory_id, "text": text, "source": source})

    def revoke(self, memory_id):
        return self.call("memory_revoke", {"workspace": "Personal", "id": memory_id})


class State:
    def __init__(self, connection):
        self.connection = connection
        COMMENT_STORE.ensure(connection)
        ISSUE_STORE.ensure(connection)

    @staticmethod
    def _wrap(payload, now):
        return {"taken_at": now.isoformat(), "schema": 1, **payload}

    def comment(self, comment_id):
        return COMMENT_STORE.load(self.connection, int(comment_id))

    def _write(self, store, key, payload, now):
        """The row is an upsert, so a write that lost its session (the database drops an idle one within seconds) may reconnect and run once more; the shared cursor only retries reads."""
        try:
            store.save(self.connection, key, self._wrap(payload, now))
        except Exception as error:  # noqa: BLE001
            if not db._lost(error):
                raise
            try:
                self.connection._reconnect(error)
                store.save(self.connection, key, self._wrap(payload, now))
            except Exception:  # noqa: BLE001
                return False
        return True

    def put_comment(self, comment_id, payload, now):
        return self._write(COMMENT_STORE, int(comment_id), payload, now)

    def issue(self, key):
        return (ISSUE_STORE.load(self.connection, key) or {}).get("comments") or []

    def put_issue(self, key, ids, now):
        return self._write(ISSUE_STORE, key, {"comments": sorted(ids)}, now)


def _tick(total, key, why=None):
    total[key] += 1
    if why:
        total["why"][why] = total["why"].get(why, 0) + 1


def _item(key, comment_id, decision):
    return f"{decision} (Jira {key}, comment {comment_id}; Jira is the source of truth)"


def _state_write(total, write, *args):
    if write(*args) is False:
        total["warnings"] = total.get("warnings", 0) + 1
        total["why"]["capture_state_unavailable"] = 1
        return False
    return True


def _created(comment):
    try:
        return datetime.strptime(str(comment.get("created")), "%Y-%m-%dT%H:%M:%S.%f%z")
    except ValueError:
        return None


def capture_issue(jira, key, memory, state, live, now, total, gate=False):
    data = jira.get(f"/rest/api/3/issue/{key}/comment", {"maxResults": 100, "orderBy": "created"})
    comments = [c for c in (data or {}).get("comments") or [] if isinstance(c, dict) and str(c.get("id", "")).isdigit()]
    seen = set()
    if gate:
        # Only comments created inside the window are read. An older comment is never read, but one still on the ticket
        # that we already stored stays in `seen`, so it is not revoked as gone merely for aging out of the window.
        start = now - timedelta(hours=WINDOW_HOURS)
        kept = set(state.issue(key)) if state else set()
        recent = []
        for comment in comments:
            made = _created(comment)
            if made and made >= start:
                recent.append(comment)
            elif int(comment["id"]) in kept:
                seen.add(int(comment["id"]))
        comments = recent
    for comment in comments:
        decision = decision_text(comment.get("body"), gate)
        if not decision:
            continue
        cid = int(comment["id"])
        seen.add(cid)
        total["decisions"] += 1
        digest = hashlib.sha256(decision.encode()).hexdigest()
        prior = state.comment(cid) if state else None
        if prior and prior.get("state") in ("stored", "filtered") and prior.get("sha") == digest:
            total["unchanged"] += 1
            continue
        if total["writes"] >= WRITE_CAP:
            _tick(total, "deferred")
            continue
        if not live:
            total["would_write"] += 1
            continue
        total["writes"] += 1
        text, source = _item(key, cid, decision), f"{SOURCE}:{key}#{cid}"
        reply = (
            memory.correct(prior["memory_id"], text, source)
            if prior and prior.get("state") == "stored"
            else memory.store(text, source)
        )
        new = reply.get("id")
        if reply.get("ok") and new:
            _tick(total, "corrected" if prior and prior.get("state") == "stored" else "stored")
            if not _state_write(
                total, state.put_comment, cid, {"issue": key, "sha": digest, "memory_id": new, "state": "stored"}, now
            ):
                return False
        elif reply.get("error") == "sensitive_refused":
            _tick(total, "filtered")
            if not _state_write(
                total, state.put_comment, cid, {"issue": key, "sha": digest, "memory_id": "", "state": "filtered"}, now
            ):
                return False
        else:
            _tick(total, "failed", str(reply.get("error") or "capture_failed")[:40])
            if getattr(memory, "down", ""):
                total["why"]["down_" + memory.down.replace("/", "_")] = 1
                return
    if live and state:
        for gone in sorted(set(state.issue(key)) - seen):
            prior = state.comment(gone) or {}
            if prior.get("state") == "stored" and prior.get("memory_id") and total["writes"] < WRITE_CAP:
                total["writes"] += 1
                if memory.revoke(prior["memory_id"]).get("ok"):
                    _tick(total, "revoked")
                    if not _state_write(total, state.put_comment, gone, {**prior, "state": "revoked"}, now):
                        return False
                else:
                    _tick(total, "failed", "revoke_failed")
        if not _state_write(total, state.put_issue, key, seen, now):
            return False
    return True


def run(limit, live, environ=os.environ, jira=None, now=None, connect=None, memory=None):
    """Counts and fixed words only; not configured is the fixed `capture_not_configured`, never a failure."""
    now = now or datetime.now(timezone.utc)
    total = {
        "issues": 0,
        "decisions": 0,
        "stored": 0,
        "corrected": 0,
        "revoked": 0,
        "unchanged": 0,
        "filtered": 0,
        "failed": 0,
        "warnings": 0,
        "deferred": 0,
        "would_write": 0,
        "writes": 0,
        "why": {},
    }
    if not MEMORY_WRITE:
        return {**total, "why": {"memory_write_off": 1}}
    token = (environ.get("LIFEOS_MCP_JIRA_CAPTURE") or "").strip()
    if live and memory is None and not token:
        return {**total, "why": {"capture_not_configured": 1}}
    url = (environ.get("LIFEOS_MCP_URL") or "").strip()
    if memory is None and not url:
        if live:
            raise JiraError("JIRA_CAPTURE_FAILED:LIFEOS_MCP_URL_not_set")
        url = "https://unset.invalid"  # a dry run never calls memory
    memory = memory or Memory(url, token)
    jira = jira or Jira.from_env(environ)
    issues = search(jira, f"project = {PROJECT} AND updated >= -{WINDOW_HOURS}h ORDER BY updated DESC", "summary")[
        :MAX_ISSUES
    ]
    total["issues"] = len(issues)
    gate = gate_on(environ)
    state = None
    if live or connect:
        with (connect or __import__("lifeos.platform.db", fromlist=["connect"]).connect)() as connection:
            state = State(connection)
            for issue in issues:
                try:
                    if capture_issue(jira, issue["key"], memory, state, live, now, total, gate) is False:
                        break
                except JiraError:
                    _tick(total, "failed", "jira_comments")
    if total["failed"]:
        raise JiraError("JIRA_CAPTURE_FAILED:" + ",".join(sorted(total["why"])))
    return total
