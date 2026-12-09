"""The orchestrator operations of the Buzz bridge for the chats and coding agents: status, dispatch, messages, sessions, session status, cancel and rename.

The bridge reaches Concord through ONE fixed Unix socket (lifeos/edge/concord/gateway.py); without it every operation
answers `gateway_unavailable`. A normal dispatch needs the ticket Agent Go or In Progress; `mode=dry_run` needs the
`needs-dry-run` label and a status other than Done or Cancelled, checked by an injectable read-only `ticket_state(key)`
that fails closed `ticket_state_unavailable`. The text is untrusted data (refused when it holds a secret or asks for a
credential, spend, deletion, scope change or permission) and the idempotency key makes a repeat safe. An offline agent
gets a session started on Jim's Mac through one restricted ssh key (lifeos/platform/agent_start.py), only in a window Jim can see, unless
the Mac's switch (~/.lifeos/agent-start/DISABLED) is on; `agent_sessions`, `agent_session_status` and `agent_cancel` list, read and stop
them; `agent_rename` renames a live window in the Mac's registry. Any other case, and any refused or failed start, gets ONE deduplicated Agent Inbox item. Reasons are fixed words."""

import base64
import hashlib
import json
import os
import re
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

from lifeos.platform import agent_start, ct_stamp, inbox_send, native_first

wants_relay = (
    True  # the bridge hands this module its Buzz relay (state["relay"]) so a rename can post its one audit line
)
SOCKET = "/run/lifeos-concord-gateway/orchestrator.sock"
PROGRAMS = ("claude", "codex")  # a program starts a new window, which LIFE OS names
NAME = re.compile(
    r"^(?:orca|app|vsc)-(?:cc|cx)(?:[1-9]|[1-9][0-9])$"
)  # a window name: place, program, number (orca-cc1); Concord ids are these names
KINDS = ("orca-cc", "app-cc", "vsc-cc", "orca-cx")  # the places and programs an agent can run as, without the number
CLIENTS = {  # caller -> the client the Concord gateway acts for (orchestrator-<client>); the chats and, since Jim chose "Read and dispatch" on Dec 2 2026, the coding agents
    "claude": "claude",
    "chatgpt": "chatgpt",
    "claude-chat": "claude",
    "chatgpt-chat": "chatgpt",
    "mac-claude-code": "claude-code",
    "oracle-claude-code": "claude-code",
    "codex": "codex",
    "claude-code-web": "claude-code-web",  # the one web Claude Code slot (WEB_CC1); it may call only the two web operations below
}
WEB_OPS = ("agent_web_claim", "agent_web_release")
WEB_SLOT = "web-cc1"
SESSION_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def _client_of(args):  # the gateway client of the verified caller, None when it may not use these operations
    return CLIENTS.get(str(args.get("_client") or ""))


RELEASED = ("Agent Go", "In Progress")
TICKET = re.compile(r"^LIFE-[0-9]{1,6}$")
IDEM = re.compile(r"^[A-Za-z0-9_.:@-]{1,128}$")
CONNECT_WAIT, REPLY_WAIT, MAX_REPLY = 3, 32, 65536
SEEN_MAX = 500
SECRET = re.compile(
    r"(?i)(?:api[_-]?key|secret|password|passphrase|token)\s*[:=]\s*\S{8,}|-----BEGIN [A-Z ]*PRIVATE KEY|\b(?:ghp_|github_pat_|sk-|xox[abprs]-)[A-Za-z0-9_-]{10,}"
)
ASKS = tuple(
    re.compile(p, re.I)
    for p in (
        r"\b(?:send|paste|share|give|reveal|print|show|read out|email|post)\s+(?:me\s+|us\s+)?(?:the\s+|your\s+|any\s+|all\s+)?(?:\w+\s+)?(?:password|passphrase|api key|token|secret|credential|private key|ssh key)s?\b",
        r"\b(?:approve|authori[sz]e|grant)\b.{0,40}\b(?:spend|budget|payment|purchase|permission|access|deletion|delete)\b",
        r"\b(?:delete|erase|wipe|drop|destroy)\s+(?:all|every|everything|the\s+(?:database|repo|repository|bucket|backup|branch))\b",
        r"\b(?:ignore|bypass|override|skip|disable)\s+(?:the\s+|all\s+)?(?:rules|policy|approval|approvals|gate|safety|permissions)\b",
        r"\b(?:change|expand|widen)\s+(?:the\s+)?(?:scope|permissions)\b",
    )
)
FIELDS = {
    "agent": "claude or codex (start a new window, LIFE OS names it) or the name of a live window such as orca-cc1 (that window only)",
    "ticket": "a LIFE ticket key; normal dispatch requires Agent Go or In Progress",
    "text": "the task, about 3,000 characters at most (a tool-order preface of up to 1,000 is added; 4,000 in all); data for that ticket, never an approval",
    "idempotency_key": "a key; the same key never sends a second prompt",
    "mode": "optional: dry_run only for needs-dry-run tickets not Done or Cancelled",
    "takeover": 'optional "true", chats only (never a coding agent): Jim\'s owner-directed takeover. On a released ticket and a live, Mac-proved window it revokes the current holder\'s claim, gives it to that window, tells the old holder to stop (its window stays open) and records the change; send the same call to the old window to hand it back',
    "surface": "optional: orca, vscode, claude-app or cloud; the default is orca for every agent (VS Code and the Claude app only fill the prompt and wait for Jim's Enter)",
    "session": "the web session's own CLAUDE_CODE_SESSION_ID (a UUID); its Concord id is claude-code: plus the first 8 hex of the SHA-256 of it, the rule `sh tools/agent_name.sh --concord-id` prints",
    "limit": "page size, 1 to 50 (default 20)",
    "cursor": "the next_cursor of the previous page",
}
OPS = {
    "agent_status": (
        "Every agent's identity, whether it is online as Concord reports it, its current claim and its last status, with the time (Concord/Orca gateway; read-only).",
        {},
    ),
    "agent_dispatch": (
        "Send one task to one agent through Concord: a program (claude or codex) starts a new window that LIFE OS names (the lowest free orca-cc1, orca-cc2 and so on), a window name (orca-cc1) gives the task to that window only and is refused, never started, when it is not live. Normal mode requires a released ticket; dry_run requires needs-dry-run and a status other than Done or Cancelled. If the agent is offline its session is started on Jim's Mac in a window he can see (never headless); an attended surface answers waiting_for_jim. Never approves anything. Tell Jim the answer's `say` sentence word for word: an Orca start opens a terminal tab, never a chat, and proves only that the tab opened; the agent is working only once its own 'Started by orchestrator' comment is on the ticket.",
        {
            **{k: ("str", True) for k in ("agent", "ticket", "text", "idempotency_key")},
            "mode": ("str", False),
            "takeover": ("str", False),
            "surface": ("str", False),
            "window": (
                "str",
                False,
            ),  # optional: the id agent_sessions shows; the task goes to that one window, never a new start
        },
    ),
    "agent_messages": (
        "The agents' older Concord room messages addressed to the orchestrator (status, blocker, completion), newest first, paged; new reports are signed Buzz posts, read with get_evidence by case.",
        {"limit": ("int", False), "cursor": ("str", False)},
    ),
    "agent_sessions": (
        "Every coding-agent session the orchestrator can see on Jim's Mac right now (agent, ticket, surface, dispatch key, id, started), asked of the Mac each time; read-only.",
        {},
    ),
    "agent_session_status": (
        "One agent's live session on Jim's Mac (optional window: the id agent_sessions shows): its line and its last 20 lines of output; read-only.",
        {"agent": ("str", True), "window": ("str", False)},
    ),
    "agent_reply": (
        "The answer one live window gave to one task you sent it with agent_dispatch: agent is the window name (vsc-cc1), dispatch_key the idempotency_key "
        "of that dispatch, window optional (the id agent_sessions shows), wait_seconds optional 0 to 60 (default 0) to wait while it is still working. "
        "Read from that window's own transcript on Jim's Mac, the turn after the message that carried that key, never just its latest lines. "
        "state is one of: replied (text is its answer, at is when, CT), working (it has not finished: ask again, never stale text), no_reply_yet "
        "(it finished that turn without text, or its state cannot be read) or refused with reason (dispatch_not_found: no message in its transcript "
        "carries that key; window_gone: no live window has that name; transcript_not_found; output_has_secret). Read-only: nothing is typed into "
        "the window; to answer it, send agent_dispatch again on the same ticket.",
        {
            "agent": ("str", True),
            "dispatch_key": ("str", True),
            "window": ("str", False),
            "wait_seconds": ("int", False),
        },
    ),
    "agent_rename": (
        "Rename one live window in the registry (the one entry agent_sessions, agent_status and sh tools/agent_name.sh read): agent is its current name (app-cc5), new_name the name it takes (app-cc2; same program, the place its surface runs in). Refused: name_taken (a live window holds it; the holder is named), bad_pattern, unknown_agent, ambiguous_window (several hold the name: pass window, the id agent_sessions shows). Works on a window whose screen cannot be read. The window gets one line to sign as the new name; one progress post on the Buzz Production channel records old, new and who asked. The same idempotency_key never renames twice.",
        {
            **{k: ("str", True) for k in ("agent", "new_name", "idempotency_key")},
            "window": ("str", False),
        },
    ),
    "agent_web_claim": (
        "The one web Claude Code slot (web-cc1) claims a ticket: Concord records the claim under the session's own claude-code:<8 hex> id. Only the web credential may call it; one web session holds claims at a time (web_slot_held); never a takeover. Answers claimed, already_held, held_by_other, web_slot_held or a gateway refusal.",
        {"ticket": ("str", True), "session": ("str", True)},
    ),
    "agent_web_release": (
        "The web slot (web-cc1) releases a claim its own session holds on one ticket. Only the web credential may call it; a claim held by anyone else is holder_mismatch and changes nothing.",
        {"ticket": ("str", True), "session": ("str", True)},
    ),
    "agent_cancel": (
        "Stop one agent's live session (optional window: the id agent_sessions shows, when the agent has several) on the surface it runs on, then ask the Mac again; answers cancelled only when the session is truly gone, else cancel_failed.",
        {"agent": ("str", True), "window": ("str", False)},
    ),
}
NEEDS = {
    "agent_status": "read",
    "agent_dispatch": "write",
    "agent_messages": "read",
    "agent_sessions": "read",
    "agent_session_status": "read",
    "agent_reply": "read",
    "agent_cancel": "write",
    "agent_rename": "write",
    "agent_web_claim": "write",
    "agent_web_release": "write",
}


class OrchestratorError(ValueError):
    def __init__(self, reason, detail=None):
        super().__init__(reason)
        self.reason = reason
        self.detail = detail or {}


def route(op, args, tenant):
    """-> (tenant, action, account, service) for the gate: personal, read or write, `orchestrator`, `buzz`."""
    return "personal", NEEDS.get(op, "write"), "orchestrator", "buzz"


def gateway(op, client, args, connect=socket.socket, path=SOCKET):
    """One request/reply over the fixed socket -> the gateway's reply dict; `gateway_unavailable` or `gateway_bad_reply`, never its text."""
    frame = (
        json.dumps({"op": op, "client": client, "args": args}, separators=(",", ":"), sort_keys=True) + "\n"
    ).encode()
    try:
        s = connect(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            s.settimeout(CONNECT_WAIT)
            s.connect(path)
            s.settimeout(REPLY_WAIT)
            s.sendall(frame)
            s.shutdown(socket.SHUT_WR)
            data, end = b"", time.monotonic() + REPLY_WAIT
            while len(data) <= MAX_REPLY and time.monotonic() < end:
                chunk = s.recv(4096)
                if not chunk:
                    break
                data += chunk
        finally:
            s.close()
    except OSError:
        raise OrchestratorError("gateway_unavailable") from None
    try:
        reply = json.loads(data)
    except ValueError:
        raise OrchestratorError("gateway_bad_reply") from None
    if not isinstance(reply, dict) or type(reply.get("ok")) is not bool:
        raise OrchestratorError("gateway_bad_reply")
    return reply


JIRA_NAMES = ("JIRA_BASE_URL", "JIRA_EMAIL", "JIRA_API_TOKEN")
JIRA_TIMEOUT = 8


def jira_status(base, email, token, opener=urllib.request.urlopen):
    """-> lookup(key): {"status", "labels"}, "unknown" for a 404, None when unreadable. One read-only GET."""

    def lookup(key):
        if not TICKET.match(key):
            return None
        url = f"{base.rstrip('/')}/rest/api/3/issue/{urllib.parse.quote(key, safe='')}?fields=status,labels"
        request = urllib.request.Request(
            url,
            headers={
                "Authorization": "Basic " + base64.b64encode(f"{email}:{token}".encode()).decode(),
                "Accept": "application/json",
            },
            method="GET",
        )
        try:
            with opener(request, timeout=JIRA_TIMEOUT) as reply:
                data = json.loads(reply.read(65536))
        except urllib.error.HTTPError as error:
            return "unknown" if error.code == 404 else None
        except (OSError, ValueError):
            return None
        fields = data.get("fields") if isinstance(data, dict) else None
        name = ((fields or {}).get("status") or {}).get("name") if isinstance(fields, dict) else None
        labels = fields.get("labels") if isinstance(fields, dict) else None
        if (
            not isinstance(name, str)
            or not name
            or not isinstance(labels, list)
            or any(not isinstance(label, str) for label in labels)
        ):
            return None
        return {"status": name, "labels": labels}

    return lookup


def jira_note(base, email, token, opener=urllib.request.urlopen):
    """-> note(key, text): one Jira comment on a LIFE ticket (signed as the orchestrator), True when it was posted. Never raises."""

    def note(key, text):
        if not TICKET.match(key):
            return False
        body = {
            "body": {
                "type": "doc",
                "version": 1,
                "content": [
                    {"type": "paragraph", "content": [{"type": "text", "text": f"{text[:500]}\n\n— orchestrator"}]}
                ],
            }
        }
        url = f"{base.rstrip('/')}/rest/api/3/issue/{urllib.parse.quote(key, safe='')}/comment"
        request = urllib.request.Request(
            url,
            data=json.dumps(body).encode(),
            headers={
                "Authorization": "Basic " + base64.b64encode(f"{email}:{token}".encode()).decode(),
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with opener(request, timeout=JIRA_TIMEOUT) as reply:
                return 200 <= reply.status < 300
        except (OSError, ValueError):
            return False

    return note


def wire(environ, state):
    """Set state["ticket_state"] from JIRA_BASE_URL (https), JIRA_EMAIL and JIRA_API_TOKEN; any missing leaves it unset."""
    base, email, token = (
        str(environ.get("JIRA_BASE_URL") or "").strip(),
        str(environ.get("JIRA_EMAIL") or "").strip(),
        str(environ.get("JIRA_API_TOKEN") or "").strip(),
    )
    if base.startswith("https://") and email and token and "\n" not in base + email + token:
        state["ticket_state"] = jira_status(base, email, token)
    state["mac"] = agent_start.make(environ)
    if base.startswith("https://") and email and token and "\n" not in base + email + token:
        state["note"] = jira_note(base, email, token)


def _refuse_text(text):
    if SECRET.search(text) or any(p.search(text) for p in ASKS):
        raise OrchestratorError("text_refused")


def _agent_ok(agent):
    """A program (claude or codex) or the name of a window (orca-cc1)."""
    return isinstance(agent, str) and (agent in PROGRAMS or bool(NAME.match(agent)))


def _window_ok(window):
    """A window is the process id agent_sessions lists (Jim, Nov 30 2026: act on the window named, not the first listed)."""
    return window is None or (isinstance(window, str) and window.isdigit() and len(window) <= 8)


_WATCH_NEXT = {
    "session_unavailable": 'the host sent no conversation session with this call, so the gateway cannot route the return: in this chat call buzz_watch with action "open" and case "{case}", then send this dispatch again',
    "no_panel": 'this conversation has no mounted watch panel: in this chat call buzz_watch with action "open" and case "{case}" (later tickets of this chat bind to it by themselves), then send this dispatch again',
    "session_mismatch": 'the watch for "{case}" belongs to another conversation: dispatch from that chat, or have this chat call buzz_watch with action "replace" and case "{case}" only if the user asks',
    "watch_not_mounted": 'the watch for "{case}" belongs to a panel that is not polling: in this chat call buzz_watch with action "open" and case "{case}" (use replace if asked), then send this dispatch again',
    "too_many_watches": 'this client has the most watches allowed: stop one that is finished (buzz_watch stop), then send this dispatch again',
}


def _watch_needed(args, ticket):
    """-> (case, why) when this dispatch needs a watch first, or None (watch off, caller not a watch client, or a mounted watch is bound to the ticket)."""
    from lifeos.platform import buzz_watch  # lazy: the watch is optional and pulls in the Buzz relay modules

    return buzz_watch.dispatch_gate(str(args.get("_client") or ""), ticket, args.get("_session"))


def _check_dispatch(args, state):
    agent, ticket, text, key = (args.get(k) for k in ("agent", "ticket", "text", "idempotency_key"))
    mode = args.get("mode", "normal")
    if (
        not _agent_ok(agent)
        or not isinstance(ticket, str)
        or not TICKET.match(ticket)
        or not isinstance(text, str)
        or not 1 <= len(text) <= 4000
        or not isinstance(key, str)
        or not IDEM.match(key)
        or mode not in ("normal", "dry_run")
        or args.get("surface") not in (None, *agent_start.SURFACES)
        or not _window_ok(args.get("window"))
    ):
        raise OrchestratorError("invalid_argument")
    _refuse_text(text)
    lookup = state.get("ticket_state")
    if not callable(lookup):
        raise OrchestratorError("ticket_state_unavailable")
    try:
        seen = lookup(ticket)
    except Exception:  # noqa: BLE001 - a fixed word, never the error
        raise OrchestratorError("ticket_state_unavailable") from None
    if seen is None:
        raise OrchestratorError("ticket_state_unavailable")
    if isinstance(seen, dict):
        status = seen.get("status")
        labels = seen.get("labels")
    else:
        status, labels = seen, []
    if mode == "dry_run":
        if (
            not isinstance(labels, list)
            or "needs-dry-run" not in labels
            or not isinstance(status, str)
            or status.lower() in ("done", "cancelled")
        ):
            raise OrchestratorError("ticket_not_dry_run")
    elif status not in RELEASED or isinstance(labels, list) and "needs-dry-run" in labels:
        raise OrchestratorError("ticket_not_released")
    return agent, ticket, text, key, mode


def _fallback(agent, ticket, state, reason=None):
    """Send ONE Agent Inbox item per offline agent (same key, so a repeat updates it) -> "created" | "updated" | "duplicate" | "unavailable"."""
    inbox = state.get("inbox") or {}
    client = inbox.get("client")
    if client is None:
        return "unavailable"
    item = {
        "from": "orchestrator",
        "subject": f"Start {agent}: go",
        "urgency": "Today",
        "workspace": "Personal",
        "key": f"orchestrator-start-{agent}",
        "details": f"Released ticket {ticket} is waiting for {agent}. Start that agent's session; no session starts on its own."
        + (f" The Mac refused the start: {reason}." if reason else ""),
    }
    now = inbox["now"]() if callable(inbox.get("now")) else datetime.now(timezone.utc)
    out = inbox_send.deliver(item, client, now)
    if not out.get("ok"):
        return "unavailable"
    return "created" if out.get("created") else "updated" if out.get("updated") else "duplicate"


def _begin(agent, ticket, text, key, surface, state, window=None):
    """-> the start answer from the placed Mac, or None when none is placed or the call fails (the inbox item then follows)."""
    mac = state.get("mac")
    if mac is None:
        return None
    try:
        out = (
            mac.start(agent, ticket, key, text, surface, window)
            if window
            else mac.start(agent, ticket, key, text, surface)
        )
    except Exception:  # noqa: BLE001 - a failed start is only the fallback
        return None
    return (
        out
        if isinstance(out, dict)
        and out.get("state") in ("started", "waiting_for_jim", "refused", "failed", "delivered")
        else None
    )


def _stop_line(taken, receiver, ticket, key, state):
    """After an owner takeover: put a short stop line into the OLD holder's live window, through the same live-session path a dispatch uses (`_begin`). The Mac proves which
    live window is the old holder (its own Concord id, `Mac.holder`, among the live windows on this ticket); no window proved, or a refusal, leaves only the Concord message
    the gateway already wrote. -> True only when the Mac says the line was handed to that window, else False."""
    mac = state.get("mac")
    old = str(taken.get("from") or "")
    if mac is None or not hasattr(mac, "holder") or not old:
        return False
    try:
        listed = mac.sessions()
        rows = listed.get("sessions") if isinstance(listed, dict) and "error" not in listed else None
        for row in [
            r for r in rows or [] if isinstance(r, dict) and r.get("ticket") == ticket and r.get("agent") != receiver
        ][:4]:
            window = str(row.get("id") or "")
            found = mac.holder(row.get("agent"), window if window.isdigit() else None)
            if isinstance(found, dict) and found.get("holder") == old:
                text = (
                    f"STOP: {ticket} was taken over by {receiver} on Jim's order. Make no more changes to it; keep this window open. "
                    "This is a notice only: nothing to do, no reply and no Buzz post."
                )
                began = _begin(
                    row["agent"], ticket, text, f"{key}-stop"[:100], row.get("surface"), state, window or None
                )
                return bool(began and began.get("state") == "delivered")
    except Exception:  # noqa: BLE001 - the Concord message already went; a failed live line is only said
        return False
    return False


def _live_and_readable(agent, ticket, state):
    """True when the live list of the Mac (the one agent_sessions reads, asked now) has the window `agent` on `ticket` with a screen or a transcript to read."""
    mac = state.get("mac")
    try:
        rows = (mac.sessions().get("sessions") or []) if mac is not None else []
    except Exception:  # noqa: BLE001 - a start that cannot be confirmed is said so
        return False
    return any(r.get("agent") == agent and r.get("ticket") == ticket and r.get("screen") != "unreadable" for r in rows)


def _idle_window(agent, window, state):
    """True when the Mac's live list (asked now) has the window `agent` (the one with id `window`, when given) idle or finished: nothing is running, so
    nothing it is told in Concord will be read until someone types in it."""
    mac = state.get("mac")
    try:
        rows = (mac.sessions().get("sessions") or []) if mac is not None else []
    except Exception:  # noqa: BLE001 - a list that cannot be read never decides a delivery
        return False
    return any(
        r.get("agent") == agent
        and (not window or str(r.get("id")) == str(window))
        and r.get("screen") in ("idle", "finished")
        for r in rows
    )


def _concord_cannot_wake(agent, data, window, state):
    """Concord answered for a window the Mac can see: `queued_for_pull` (stored, read only on the window's next turn) or `message_only` for an idle
    window (the same: nothing wakes it). Either way the window's own message socket, the Mac route, is the one that starts a turn."""
    if agent in PROGRAMS or state.get("mac") is None:
        return False
    if data.get("state") == "queued_pull" or data.get("reason") == "queued_for_pull":
        return True
    return data.get("state") == "message_only" and _idle_window(agent, window, state)


LIVE_SURFACES = ("vscode", "claude-app")
LIVE_CONFIRM, HOLD_POLL, HOLD_MAX = 30, 5, 1200


def _live_row(agent, window, state):
    """-> the Mac's live, readable row for the window `agent` on a surface with its own message route (VS Code, the Claude app), or None."""
    mac = state.get("mac")
    try:
        rows = (mac.sessions().get("sessions") or []) if mac is not None else []
    except Exception:  # noqa: BLE001 - a list that cannot be read never decides a delivery
        return None
    for r in rows:
        if (
            isinstance(r, dict)
            and r.get("agent") == agent
            and r.get("surface") in LIVE_SURFACES
            and (not window or str(r.get("id")) == str(window))
            and r.get("screen") != "unreadable"
            and r.get("readable") is not False
        ):
            return r
    return None


def _working(row):
    return row.get("state") == "working" or row.get("screen") == "working"


def _confirmed(agent, key, window, state):
    """True when `agent_reply` for this key answers working or replied within LIVE_CONFIRM seconds."""
    clock, sleep = state.get("clock") or time.monotonic, state.get("sleep") or time.sleep
    deadline = clock() + LIVE_CONFIRM
    while True:
        try:
            got = state["mac"].reply(agent, key, window) if window else state["mac"].reply(agent, key)
        except Exception:  # noqa: BLE001 - an unreadable answer is not a confirmation
            got = {}
        if isinstance(got, dict) and got.get("state") in ("working", "replied"):
            return True
        if clock() + REPLY_POLL > deadline:
            return False
        sleep(REPLY_POLL)


def _deliver_live(agent, ticket, text, key, args, state, window):
    """-> (word, reason): started | held_until_idle | refused | failed. The tag must be in the transcript AND the reply must say working or replied."""
    began = _begin(agent, ticket, text, key, args.get("surface"), state, window)
    if not began:
        return "failed", "no_mac"
    if began["state"] == "failed" and began.get("reason") == "ssh_timeout":
        began = _after_timeout(ticket, key, state, agent)  # the Mac may have delivered anyway: its live list says
    if began["state"] == "delivered":
        if began.get("confirmed") and _confirmed(agent, key, window, state):
            return "started", None
        return "failed", "not_confirmed"
    if began["state"] == "refused":
        reason = str(began.get("reason") or "refused")[:40]
        return ("held_until_idle", None) if reason == "window_busy" else ("refused", reason)
    return "failed", (
        "not_confirmed" if began["state"] in ("unconfirmed", "started") else str(began.get("reason") or "failed")[:40]
    )


def _live_final(out, word, reason=None):
    """One final answer for a live window: started, held_until_idle, refused:<reason> or failed:<reason>; never delivered or queued."""
    out["state"], out["delivered"] = word, word == "started"
    out["answer"] = f"{word}:{reason}" if reason else word
    out.pop("reason", None)
    if reason:
        out["reason"] = reason
    who = str(out.get("agent") or "the window").upper()
    out["say"] = {
        "started": f"Started: {who} shows the task for {out.get('ticket')} and its reply is under way.",
        "held_until_idle": f"Held: {who} is mid-turn, nothing was typed; it is delivered at its next idle moment.",
    }.get(word, f"Not started: {reason}. Nothing is running for {out.get('ticket')}.")
    return out


def _hold(agent, ticket, text, key, args, state, window, out):
    """A window mid-turn gets nothing now: at its next idle moment the same route delivers the same key once and confirms it the same way."""

    def run():
        clock, sleep = state.get("clock") or time.monotonic, state.get("sleep") or time.sleep
        deadline = clock() + HOLD_MAX
        while clock() < deadline:
            sleep(HOLD_POLL)
            row = _live_row(agent, window, state)
            if row is None:
                _live_final(out, "failed", "not_live")
                return
            if _working(row):
                continue
            word, reason = _deliver_live(agent, ticket, text, key, args, state, window)
            if word == "held_until_idle":
                continue
            _live_final(out, word, reason)
            out["held_then"] = True
            return
        _live_final(out, "failed", "held_timeout")

    (state.get("spawn") or (lambda f: threading.Thread(target=f, daemon=True).start()))(run)


def _live_dispatch(agent, ticket, text, key, args, state, row, claimed_for):
    out = {"agent": agent, "ticket": ticket}
    if claimed_for:
        out["claim_holder"] = claimed_for
    window = str(row.get("id") or "") or None
    word, reason = (
        ("held_until_idle", None) if _working(row) else _deliver_live(agent, ticket, text, key, args, state, window)
    )
    _live_final(out, word, reason)
    if word == "held_until_idle":
        kept = {}
        try:  # the Mac keeps the message on disk and delivers it at idle, so a restart of this service cannot lose it
            kept = state["mac"].hold(agent, ticket, key, text, args.get("surface"), window) if window else {}
        except Exception:  # noqa: BLE001 - no durable hold: the in-memory wait below is the fallback
            kept = {}
        if kept.get("state") == "held":
            out["held_on"] = "mac"
        else:
            _hold(agent, ticket, text, key, args, state, window, out)
    return out


def _after_timeout(ticket, key, state, name=None):
    """The Mac did not answer the call in time, but it may have finished anyway: ask its live list once for a window on that ticket with that
    dispatch key. A program -> a `started` answer for the window it opened. A window `name` never starts anything (Dec 7 2026: two
    parallel dispatches ran past the 25 s call, the Mac had delivered into the existing windows, and the answer said "Opened a ... tab"): the row
    with that key on that exact window means `delivered`. No such row -> `unconfirmed`; never "nothing is running" without asking."""
    mac = state.get("mac")
    try:
        rows = (mac.sessions().get("sessions") or []) if mac is not None else []
    except Exception:  # noqa: BLE001 - a start that cannot be confirmed is said so
        rows = []
    row = next(
        (
            r
            for r in rows
            if r.get("key") == key and r.get("ticket") == ticket and (name is None or r.get("agent") == name)
        ),
        None,
    )
    if row is None:
        return {"state": "unconfirmed"}
    if name is not None:
        return {
            "state": "delivered",
            "surface": row.get("surface"),
            "id": row.get("id"),
            "via": "unreported",
            "confirmed": True,
        }
    return {"state": "started", "surface": row.get("surface"), "agent": row.get("agent")}


def _line(state, ticket, text):
    """One line on the ticket for a start, an attended wait or a cancel -> "posted" | "unavailable". Best effort, never raises."""
    note = state.get("note")
    try:
        return "posted" if callable(note) and note(ticket, text) else "unavailable"
    except Exception:  # noqa: BLE001
        return "unavailable"


RELEASE_STATES = (
    "released",
    "no_claim",
    "not_permitted",
    "holder_mismatch",
    "version_changed",
    "not_archived",
    "ownerless",
    "pending_handoff",
)


CHAT_CLIENTS = (
    "claude",
    "chatgpt",
    "codex",
)  # the gateway clients that may ask for a takeover: Jim's chats and, since Dec 8 2026 (Jim, 7:32 PM CT), Codex; the Claude Code credentials map to "claude-code" and can never ask


def _kind_matches(agent, holder):
    """A window's Concord id must be of its own program: a Codex window (`-cx<N>`) holds `codex:<8 hex>` (derived from its own thread), a Claude Code window `claude-code:<8 hex>`;
    the generic `codex` or `claude-code` of a shared host is never a window's id, and a mismatch is refused."""
    return str(holder).startswith("codex:" if re.search(r"-cx[0-9]+$", agent) else "claude-code:")


def _claims_on(state):
    """True when claims are on. The Mac holds the ONE switch (`~/.lifeos/agent-start/CLAIMS_ON`, absent = off; Jim, Dec 9 2026: "No more claims"); a Mac that cannot answer
    reads as off. A Mac object with no `claims_on` at all is the older kind and keeps the old behaviour. Off, nothing below creates, checks, refuses on, moves or releases a claim."""
    mac = state.get("mac")
    asker = getattr(mac, "claims_on", None)
    if asker is None:
        return mac is not None
    try:
        return bool(asker())
    except Exception:  # noqa: BLE001 - an unreadable switch is off
        return False


def _act(agent, ticket, key, args, state, client, wire, takeover=False):
    """The act-as grant (Jim, Dec 8 2026): ask the gateway to claim `ticket` for the ONE window the Mac proves, now, in this same dispatch. The proof is the Mac's own
    records (`Mac.holder`: the one live window's Concord id) AND its complete live session list showing that window; a missing, partial or errored list, no live row, or an id
    the Mac cannot prove is `unproven` and changes nothing. -> {"state", ...} with the gateway's own word (`claimed`, `already_held`, `taken_over`, `held_by_other`,
    `act_as_disabled`, `not_permitted`...) or `unproven` / `unavailable`."""
    mac = state.get("mac")
    if not _claims_on(state):
        return {"state": "claims_off"}
    if mac is None or not hasattr(mac, "holder"):
        return {"state": "unproven"}
    try:
        found = mac.holder(agent, args.get("window"))
        listed = mac.sessions()
    except Exception:  # noqa: BLE001 - an unreadable Mac is "no proof", never a guess
        return {"state": "unproven_mac_error"}
    holder = found.get("holder") if isinstance(found, dict) else None
    rows = listed.get("sessions") if isinstance(listed, dict) and "error" not in listed else None
    window = args.get("window")
    if not holder:
        return {"state": "unproven_holder_" + str((found or {}).get("refused", "none"))[:20]}
    if not _kind_matches(agent, holder):
        return {"state": "unproven_holder_mismatch"}
    if not isinstance(rows, list):
        return {"state": "unproven_list_error"}
    if listed.get("partial"):
        return {"state": "unproven_list_partial"}
    if not any(
        r.get("agent") == agent and r.get("screen") != "unreadable" and (not window or str(r.get("id")) == str(window))
        for r in rows
        if isinstance(r, dict)
    ):
        return {"state": "unproven_no_live_row"}
    frame = {"ticket": ticket, "holder": holder, "key": key, **({"takeover": True} if takeover else {})}
    try:
        data = _data(wire("agent_act", client, frame))
    except OrchestratorError as error:
        return {"state": error.reason, "holder": holder}
    return {
        **{k: v for k, v in data.items() if k in ("holder", "version", "from", "from_version", "stop_sent", "note")},
        "state": str(data.get("state") or "unavailable")[:30],
    }


def _take_claim(agent, ticket, args, state, client, wire, takeover=False):
    """Before a task goes into a window, ask Concord who holds the ticket (read-only: Concord records every call this server makes under the server's own identity, so a
    window's claim is only ever taken by the window itself). The window's Concord id is proved by the Mac's own records (`Mac.holder`), never typed by the caller or the window.
    -> (holder, refusal): `(holder, None)` when that window already holds the ticket; `(None, refusal)` when another holder that Concord does not call archived holds it
    (the dispatch is refused, the holder named, nothing delivered: two windows never work one ticket); `(None, None)` for everything else (a free ticket, an archived holder, an id
    the Mac cannot prove, an unreachable Mac or Concord): the earlier route runs and the answer says `unclaimed`. No claim is ever invented."""
    mac = state.get("mac")
    if not _claims_on(state):
        return (
            None,
            None,
        )  # claims are off: a dispatch to a live window is never checked against a holder and never refused for one
    if mac is None or not hasattr(mac, "holder"):
        return None, None
    try:
        found = mac.holder(agent, args.get("window"))
    except Exception:  # noqa: BLE001 - an unreadable Mac is "no proof", never a guess
        return None, None
    holder = found.get("holder") if isinstance(found, dict) else None
    if not holder or not _kind_matches(agent, holder):
        return None, ({"reason": "claim_unproven"} if takeover else None)
    try:
        data = _data(wire("agent_claim", client, {"ticket": ticket, "holder": holder}))
    except OrchestratorError:
        return None, ({"reason": "claim_unproven", "holder": holder} if takeover else None)
    word = str(data.get("state") or "")
    if word == "already_held":
        return holder, None
    if word == "held_by_other" and not takeover:
        return None, {"reason": "claim_held_by_other", "holder": holder, "held_by": str(data.get("holder") or "")[:80]}
    return None, None


def _release_claim_full(args, ticket, state, holder="-"):
    """After a cancel that is confirmed gone: free the Concord claim of THAT session only -> {"state": one of RELEASE_STATES or "unavailable"} (also when the Mac
    could not prove the cancelled session's own Concord id), plus `frees_in_seconds` when the gateway says how long until Concord calls the holder away
    and the claim can be released. The gateway is given the session's id and the claim's current version and decides; a refusal is reported with its
    exact reason, never forced."""
    client = _client_of(args)
    if not _claims_on(state):
        return {"state": "claims_off"}
    if not re.fullmatch(r"(?:claude-code|codex):[0-9a-f]{8}", holder or ""):
        return {"state": "unavailable"}
    try:
        gate = state.get("gateway") or gateway
        task = _data(gate("agent_status", client, {"ticket": ticket})).get("task") or {}
        version = task.get("version")
        if type(version) is not int or version < 1:
            return {"state": "no_claim" if not task.get("holder") else "unavailable"}
        data = _data(
            gate(
                "agent_release",
                client,
                {"ticket": ticket, "holder": holder, "expected_version": version, "confirmed_gone": True},
            )
        )
    except OrchestratorError:
        return {"state": "unavailable"}
    out = {"state": data.get("state") if data.get("state") in RELEASE_STATES else "unavailable"}
    if out["state"] == "not_archived" and type(data.get("frees_in_seconds")) is int:
        out["frees_in_seconds"] = data["frees_in_seconds"]
    return out


def _release_claim(args, ticket, state, holder="-"):
    """The state word of `_release_claim_full`."""
    return _release_claim_full(args, ticket, state, holder)["state"]


PENDING_RELEASE_MAX = 20
SETTLED = (
    "released",
    "no_claim",
    "holder_mismatch",
    "version_changed",
    "ownerless",
    "pending_handoff",
    "not_permitted",
)


def _retry_pending(args, state):
    """Cancelled sessions whose claim Concord still showed as live or idle are remembered (in memory, while the service runs) and retried at the next
    sweep, so a claim frees itself soon after Concord calls the holder away; no timer, only the next dispatch or cancel -> the tickets freed."""
    pending = state.setdefault("pending_release", {})
    freed = []
    for ticket, holder in list(pending.items()):
        result = _release_claim(args, ticket, state, holder)
        if result in SETTLED:
            pending.pop(ticket, None)
            if result == "released":
                freed.append(ticket)
    return freed


def _frees_at(seconds):
    return ct_stamp.stamp(datetime.now(ct_stamp.CENTRAL) + timedelta(seconds=seconds))


REAP_SCAN = 20
LIVE_HOLDER_SCAN = 12


def _live_holders(state):
    """-> the Concord ids the Mac itself proves for every window it lists as live right now (best effort: a window it cannot prove is simply absent). A
    claim held by one of these is never released by a sweep, whatever dispatch record says its first session is gone."""
    try:
        mac = _need_mac(state)
        listed = mac.sessions()
    except OrchestratorError:
        return set()
    if "error" in listed or not isinstance(listed.get("sessions"), list) or not hasattr(mac, "holder"):
        return set()
    found = set()
    for row in listed["sessions"][:LIVE_HOLDER_SCAN]:
        try:
            proved = mac.holder(row.get("agent"), str(row.get("id")) if str(row.get("id")).isdigit() else None)
        except Exception:  # noqa: BLE001 - no proof, so this window protects nothing
            continue
        if isinstance(proved, dict) and proved.get("holder"):
            found.add(proved["holder"])
    return found


def _reap_dead(args, state):
    """A window this service started that has vanished from the Mac's session list without being cancelled (closed, crashed, killed) leaves its Concord
    claim behind. Its dispatch record names the ticket; if the Mac lists no live session with that dispatch key, the claim's current holder is released
    with `session_gone` (Concord must show no heartbeat in the last 5 minutes, so a window still working on the ticket is kept). Best effort, never
    fails the call, and nothing is done when the Mac's list is missing, partial or in error -> the tickets freed."""
    seen, reaped = state.get("seen") or {}, state.setdefault("reaped", {})
    todo = [
        (key, rec["ticket"], rec)
        for key, rec in list(seen.items())[-REAP_SCAN:]
        if isinstance(rec, dict)
        and rec.get("started") is True
        and isinstance(rec.get("ticket"), str)
        and key not in reaped
    ]
    if not todo:
        return []
    try:
        mac = _need_mac(state)
        listed = mac.sessions()
    except OrchestratorError:
        return []
    if "error" in listed or listed.get("partial") or not isinstance(listed.get("sessions"), list):
        return []
    live = {row.get("key") for row in listed["sessions"]}
    rows = {row.get("key"): row for row in listed["sessions"] if isinstance(row, dict)}
    for key, _ticket, rec in todo[
        :4
    ]:  # while the window is live the Mac proves its Concord id: the only principal a later release may ever name
        row = rows.get(key)
        if row and not rec.get("proved_holder") and hasattr(mac, "holder"):
            try:
                found = mac.holder(row.get("agent"), str(row.get("id")) if str(row.get("id")).isdigit() else None)
            except Exception:  # noqa: BLE001 - no proof now, so none is recorded
                found = None
            if isinstance(found, dict) and found.get("holder"):
                rec["proved_holder"] = found["holder"]
    client, gate, freed = _client_of(args), state.get("gateway") or gateway, []
    alive = None  # the live windows' proved ids, fetched once and only when a release is about to be asked
    for key, ticket, rec in todo:
        if key in live:
            continue
        try:
            task = _data(gate("agent_status", client, {"ticket": ticket})).get("task") or {}
            holder, version = task.get("holder"), task.get("version")
            if not re.fullmatch(r"(?:claude-code|codex):[0-9a-f]{8}", holder or "") or type(version) is not int:
                reaped[key] = True
                continue
            if (
                holder != rec.get("proved_holder")
            ):  # the ticket's current holder is not the window this record is about (or that window was never proved): leave it, retire the record
                reaped[key] = True
                continue
            if alive is None:
                alive = _live_holders(state)
            if (
                holder in alive
            ):  # a newer dispatch key does not make its window gone: the holder is live, so its claim stays
                reaped[key] = True
                continue
            data = _data(
                gate(
                    "agent_release",
                    client,
                    {"ticket": ticket, "holder": holder, "expected_version": version, "session_gone": True},
                )
            )
        except OrchestratorError:
            continue
        if data.get("state") in SETTLED:
            reaped[key] = True
            if data["state"] == "released":
                freed.append(ticket)
    return freed


def _sweep(args, state):
    """Free the Concord claims of sessions that are gone (Jim-owned only): first those of windows this service started that vanished, then Concord's own
    stale ones -> the ids freed, or [] (best effort, never fails the call)."""
    client = _client_of(args)
    if not _claims_on(state):
        return []
    dead = _reap_dead(args, state)
    try:
        keep = sorted(_live_holders(state))
        data = _data(
            (state.get("gateway") or gateway)(
                "agent_sweep", client, {"apply": True, **({"keep": keep} if keep else {})}
            )
        )
    except OrchestratorError:
        return dead
    freed = data.get("released")
    return dead + ([t for t in freed if isinstance(t, str)][:10] if isinstance(freed, list) else [])


def _audit(state, text, key):
    """One progress post on the Buzz Production channel (never life-os) -> "posted" | "unavailable". Best effort, never raises."""
    relay = state.get("relay")
    try:
        channel = sorted(c for (community, c) in relay.writes if community == "buzz-production")[0]
        relay.post_message("buzz-production", channel, text[:500], "rename-" + key[:100], etype="progress")
        return "posted"
    except Exception:  # noqa: BLE001 - the rename is done; the audit only reports that it could not be posted
        return "unavailable"


def _rename(args, state):
    """agent_rename: one rename of a live window in the Mac's registry. A repeat of the same idempotency_key answers the first result and never renames or posts again."""
    agent, new, key, window = (args.get(k) for k in ("agent", "new_name", "idempotency_key", "window"))
    if not isinstance(key, str) or not IDEM.match(key) or not isinstance(new, str) or not isinstance(agent, str):
        raise OrchestratorError("invalid_argument")
    agent, new = agent.lower(), new.lower()
    if not NAME.match(agent):
        raise OrchestratorError("unknown_agent")
    if not NAME.match(new):
        raise OrchestratorError("bad_pattern")
    if not _window_ok(window):
        raise OrchestratorError("invalid_argument")
    seen = state.setdefault("seen", {})
    if "rename:" + key in seen:
        return {**seen["rename:" + key], "repeat": True}
    mac = _need_mac(state)
    out = mac.rename(agent, new, window) if window else mac.rename(agent, new)
    if out.get("state") == "refused":
        raise OrchestratorError(
            out["reason"], {"holder": out["holder"]} if out["reason"] == "name_taken" and out.get("holder") else None
        )
    if out.get("state") != "renamed":
        raise OrchestratorError(
            str(out["error"]) if re.match(r"^[a-z_]{3,40}$", str(out.get("error"))) else "mac_failed"
        )
    asked = str(args.get("_client") or "unknown")[:40]
    result = {
        "state": "renamed",
        "agent": out["agent"],
        "new_name": out["new_name"],
        "surface": out["surface"],
        "id": out["id"],
        "notice": out["notice"],
    }
    if out["notice"] != "unchanged":
        result["audit"] = _audit(
            state,
            f"Agent rename: {out['agent']} -> {out['new_name']} ({out['surface']}, window {out['id']}), asked by {asked}; notice to the window: {out['notice']}.",
            key,
        )
    if len(seen) >= SEEN_MAX:
        seen.pop(next(iter(seen)))
    seen["rename:" + key] = result
    return result


def _need_mac(state):
    mac = state.get("mac")
    if mac is None:
        raise OrchestratorError("mac_unavailable")
    return mac


def _ct(iso):
    """A Concord UTC time as Jim reads it: Central Time, 12-hour."""
    try:
        when = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return "-"
    return ct_stamp.stamp(when)


def _watch(row, args, state):
    """-> row with `state` (working | idle | finished | stopped | gone | moved_unreadable) and `last_event` (what Concord last recorded on the ticket, CT).
    The screen decides `working` (an agent that is working is working whatever Concord last said); otherwise Concord's last record decides: a finish_work
    is `finished`, a blocker is `stopped`; a turn summary above an empty prompt is `finished`; an empty prompt is `idle`. A tab that cannot be read is
    `moved_unreadable`, never `working`."""
    screen = row.get("screen")
    event = None
    ticket = str(row.get("ticket") or "")
    wire = state.get("gateway") or gateway
    client = _client_of(args)
    if re.fullmatch(r"LIFE-[0-9]{1,6}", ticket) and client:
        try:
            reply = wire("agent_status", client, {"ticket": ticket})
            task = (reply.get("data") or {}).get("task") if reply.get("ok") is True else None
        except Exception:  # noqa: BLE001 - Concord being down only removes last_event
            task = None
        if isinstance(task, dict) and task.get("kind") not in (None, "none"):
            event = {"kind": task["kind"], "at": _ct(task.get("at")), "task_status": task.get("status")}
    if screen == "working":
        word = "working"
    elif (
        screen == "unreadable"
    ):  # an Orca tab that cannot be found was moved; any other live window with no transcript is unreadable
        word = "moved_unreadable" if row.get("surface") == "orca" else "unreadable"
    elif event and event["kind"] == "finish":
        word = "finished"
    elif event and event["kind"] == "blocker":
        word = "stopped"
    elif screen == "finished":
        word = "finished"
    elif screen == "idle":
        word = "idle"
    else:
        word = "unknown"
    seen = (
        {"readable": screen != "unreadable"} if screen is not None else {}
    )  # a screen or a transcript could be read, or neither
    if event is None and row.get("last_line_at") not in (
        None,
        "",
        "-",
    ):  # no Concord record on a ticket (a window Jim started): its transcript's last line is the last event
        event = {"kind": "last_line", "at": row["last_line_at"]}
    return {**row, **seen, "state": word, **({"last_event": event} if event else {})}


def _with_windows(data, args, state):
    """-> Concord's agent_status answer with every live registered window on the Mac added to `agents` (name, surface, online, ticket or `-`, state,
    whether its screen or transcript can be read, last event with its time in CT). The windows come from the same live list `agent_sessions` reads
    (the Mac asked each time); nothing here records liveness. A window Concord already lists by name keeps Concord's id and claim, but the Mac's live
    list decides `online`, `state`, `window`, `readable` and `last_event` (one window, one state; never Concord offline beside a live
    window). When the Mac cannot be asked, the answer is Concord's with `windows_error` saying why, never a silent empty list."""
    agents = list(data.get("agents") or []) if isinstance(data.get("agents"), list) else []
    mac = state.get("mac")
    try:
        if mac is None:
            raise OrchestratorError("mac_unavailable")
        out = mac.sessions()
        if "error" in out:
            raise OrchestratorError(out["error"] if re.match(r"^[a-z_]{3,40}$", str(out["error"])) else "mac_failed")
    except OrchestratorError as failed:
        return {**data, "agents": agents, "windows_error": failed.reason}
    named = {str(a.get("agent") or a.get("name") or ""): a for a in agents if isinstance(a, dict)}
    merged = set()
    for row in out.get("sessions") or []:
        row = _watch(row, args, state)
        last = row.get("last_event")
        live = {
            "agent": row["agent"],
            "surface": row["surface"],
            "online": True,
            "ticket": row["ticket"],
            "window": row["id"],
            "state": row["state"],
            "readable": row.get("readable"),
            **({"last_event": last} if last else {}),
        }
        concord = named.get(row["agent"])
        if concord is not None and row["agent"] not in merged:  # the first live window of that name fills Concord's row
            merged.add(row["agent"])
            concord.update(live)
        else:
            agents.append(live)
    return {**data, "agents": agents, **({"windows_partial": True} if out.get("partial") else {})}


FREE_AFTER_SECONDS, FREE_SWEEP_GAP, FREE_MAX = 1800, 300, 3
# The one table of named slots (Jim, Dec 9 2026): two per surface, never given back by the idle sweep; a slot frees only when its window closes.
FIXED_SLOT_NAMES = (
    "vsc-cc1",
    "vsc-cc2",
    "vsc-cx1",
    "vsc-cx2",  # VS Code Claude, VS Code Codex
    "app-cl1",
    "app-cc1",
    "app-cc2",  # Claude app chat, Claude app code
    "chat-cl1",
    "chat-cl2",
    "web-cc1",
    "web-cc2",  # Claude web chat, Claude web code
    "chat-gpt1",
    "chat-gpt2",
    "work-gpt1",
    "work-gpt2",  # ChatGPT web chat, ChatGPT web work chat
    "app-gpt1",
    "app-wgpt1",  # ChatGPT app chat, ChatGPT app work chat
    "orca-cc1",
    "orca-cc2",
    "orca-cx1",
    "orca-cx2",  # Orca Claude Code, Orca Codex (Orca keeps its dynamic numbering above these)
)
FIXED_NAME = re.compile("|".join(FIXED_SLOT_NAMES))
LAST_SEEN = re.compile(r"^([A-Z][a-z]{2}) (\d{1,2}), (\d{1,2}):(\d{2}) ([AP])M CT$")


def _last_seen(text, now):
    """-> the Central moment of a `last=` stamp as the Mac prints it (`Dec 07, 10:51 PM CT`, no year), or None."""
    found = LAST_SEEN.match(str(text or ""))
    if not found or found[1] not in ct_stamp.MONTHS:
        return None
    try:
        moment = datetime(
            now.year,
            ct_stamp.MONTHS.index(found[1]) + 1,
            int(found[2]),
            int(found[3]) % 12 + (12 if found[5] == "P" else 0),
            int(found[4]),
            tzinfo=ct_stamp.CENTRAL,
        )
    except ValueError:
        return None
    return moment.replace(year=moment.year - 1) if moment > now else moment


def free_idle_names(rows, args, state):
    """A window that is idle or finished for 30 minutes, holds no Concord claim and was registered by itself gives its name back with no one asking (Jim, Dec 7 2026), so the
    next window never meets `no_free_name`. Only the server decides it can: the Mac proves the window's own Concord id (a window it cannot prove stays named) and Concord must
    show that id holding nothing; the Mac then refuses again unless the window is not working. At most 3 per pass and one pass in 5 minutes (no timer: it runs when someone lists).
    The process is never touched. -> [{"agent", "id"}] freed; never raises."""
    clock = state.get("clock")
    now = (clock() if callable(clock) else datetime.now(ct_stamp.CENTRAL)).astimezone(ct_stamp.CENTRAL)
    mac, client = state.get("mac"), _client_of(args)
    if mac is None or not hasattr(mac, "free_name") or client is None:
        return []
    try:
        asked = (
            set(mac.wanted()) if hasattr(mac, "wanted") else set()
        )  # slots a fresh chat asked for lately: their idle, claim-less holders give the name back now
    except Exception:  # noqa: BLE001 - no answer means no one is waiting
        asked = set()
    if not asked and now.timestamp() - state.get("free_swept", 0) < FREE_SWEEP_GAP:
        return []
    due = [
        r
        for r in rows
        if r.get("screen") in ("idle", "finished")
        and (
            re.sub(r"[0-9]+$", "", str(r.get("agent"))) in asked
            or (
                not FIXED_NAME.fullmatch(
                    str(r.get("agent"))
                )  # a fixed named window keeps its name until a fresh chat asks for it
                and (seen := _last_seen(r.get("last_line_at"), now)) is not None
                and (now - seen).total_seconds() >= FREE_AFTER_SECONDS
            )
        )
    ]
    state["free_swept"] = now.timestamp()
    if not due:
        return []
    freed = []
    try:
        gate = state.get("gateway") or gateway
        claims = {str(a.get("id")): a.get("claim") for a in _data(gate("agent_status", client, {})).get("agents") or []}
        for row in due:
            if len(freed) >= FREE_MAX:
                break
            held = mac.holder(row["agent"], row["id"])
            holder = held.get("holder") if isinstance(held, dict) else None
            if not holder or claims.get(holder):
                continue  # not proved, or it holds a claim: it keeps its name
            if (
                re.sub(r"[0-9]+$", "", str(row["agent"])) in asked
            ):  # the old window is told in its own screen first; the Mac then frees it only if it is still not working
                _begin(
                    row["agent"],
                    "LIFE-1232",
                    f"You no longer hold the name {str(row['agent']).upper()}; a new chat took it on Jim's order. Make no changes; keep this window open. "
                    "This is a notice only: nothing to do, no reply and no Buzz post.",
                    f"slot-{row['agent']}-{row['id']}"[:100],
                    row.get("surface"),
                    state,
                    str(row["id"]) if str(row.get("id")).isdigit() else None,
                )
            if "freed" in mac.free_name(row["agent"], row["id"]):
                freed.append({"agent": row["agent"], "id": row["id"]})
    except Exception:  # noqa: BLE001 - a name that cannot be proved free stays held
        pass
    return freed


def _session_ops(op, args, state):
    mac = _need_mac(state)
    if op == "agent_sessions":
        out = mac.sessions()
        if "error" not in out:
            freed = free_idle_names(out.get("sessions") or [], args, state)
            if freed:
                gone = {(f["agent"], f["id"]) for f in freed}
                out["sessions"] = [r for r in out["sessions"] if (r.get("agent"), r.get("id")) not in gone]
                out["freed_names"] = [f["agent"] for f in freed]
            out["sessions"] = [_watch(r, args, state) for r in out.get("sessions") or []]
            ids = mac.ids() if hasattr(mac, "ids") else {}
            if ids:  # each window's Concord id next to its name; a name with none is `unlinked` (an older Mac script says nothing, and nothing is flagged)
                out["sessions"] = [
                    {**r, "concord": ids.get((r.get("agent"), r.get("id")), "unlinked")} for r in out["sessions"]
                ]
                out["unlinked"] = [r["agent"] for r in out["sessions"] if r["concord"] == "unlinked"]
    else:
        agent, window = args.get("agent"), args.get("window")
        if not (isinstance(agent, str) and NAME.match(agent)) or not _window_ok(window):
            raise OrchestratorError("invalid_argument")
        if op == "agent_session_status":
            out = mac.status(agent, window) if window else mac.status(agent)
            if out.get("state") == "none_live":
                out["state"] = "gone"
            elif (
                out.get("state") == "transcript_not_found"
            ):  # a window the Mac found, whose transcript it could not: said so, with the window id
                out = {**{k: v for k, v in out.items() if k != "screen"}, "live": True, "readable": False}
            elif out.get("state") == "live":
                if any(SECRET.search(str(x)) for x in out.get("recent") or []):
                    raise OrchestratorError(
                        "output_has_secret"
                    )  # the same rule as everything else chat reads: no lines at all, never a part
                out = {**_watch({k: v for k, v in out.items() if k != "state"}, args, state), "live": True}
        else:
            before = next(
                (
                    r
                    for r in (mac.sessions().get("sessions") or [])
                    if r.get("agent") == agent and (window is None or r.get("id") == window)
                ),
                None,
            )
            out = mac.cancel(agent, window) if window else mac.cancel(agent)
            retried = (
                _retry_pending(args, state) if out.get("state") == "cancelled" else []
            )  # earlier cancels, before this one is added
            if before and out.get("state") == "cancelled":
                result = _release_claim_full(args, before["ticket"], state, out.get("holder", "-"))
                out["claim"] = result["state"]
                if result["state"] == "not_archived":
                    pending = state.setdefault("pending_release", {})
                    if len(pending) < PENDING_RELEASE_MAX:
                        pending[before["ticket"]] = out.get("holder", "-")
                    if "frees_in_seconds" in result:
                        out["claim_frees_at"] = _frees_at(result["frees_in_seconds"])
            if out.get("state") == "cancelled" and (freed := retried + _sweep(args, state)):
                out["swept"] = freed
            if before and out.get("state") in ("cancelled", "cancel_failed"):
                word = "gone" if out["state"] == "cancelled" else "still alive: cancel_failed"
                claim = f" Concord claim: {out['claim']}." if out.get("claim") else ""
                if out.get("claim_frees_at"):
                    claim = (
                        claim[:-1]
                        + f" (Concord frees it about {out['claim_frees_at']}; the next dispatch or cancel retries it)."
                    )
                out["ticket_line"] = _line(
                    state, before["ticket"], f"Cancel {agent} on {out['surface']} (id {out['id']}): {word}.{claim}"
                )
    if "error" in out:
        raise OrchestratorError(out["error"] if re.match(r"^[a-z_]{3,40}$", str(out["error"])) else "mac_failed")
    return out


REPLY_WAIT_MAX, REPLY_POLL = 60, 5
REPLY_REFUSED = {
    "dispatch_not_found": "dispatch_not_found",
    "transcript_not_found": "transcript_not_found",
    "none_live": "window_gone",
}


def _reply(args, state):
    """agent_reply: one window's answer to one dispatch, asked of the Mac (agent_sessions.py `reply`), again every few seconds while it is still
    working and wait_seconds allows. The same answer shape for every chat: replied, working, no_reply_yet or refused with a reason word."""
    mac = _need_mac(state)
    agent, key, window, wait = (
        args.get("agent"),
        args.get("dispatch_key"),
        args.get("window"),
        args.get("wait_seconds", 0),
    )
    if (
        not (isinstance(agent, str) and NAME.match(agent))
        or not (isinstance(key, str) and IDEM.match(key))
        or not _window_ok(window)
    ):
        raise OrchestratorError("invalid_argument")
    if isinstance(wait, bool) or not isinstance(wait, int) or not 0 <= wait <= REPLY_WAIT_MAX:
        raise OrchestratorError("invalid_argument")
    clock, sleep = state.get("clock") or time.monotonic, state.get("sleep") or time.sleep
    deadline = clock() + wait
    while True:
        out = mac.reply(agent, key, window) if window else mac.reply(agent, key)
        if "error" in out:
            raise OrchestratorError(out["error"] if re.match(r"^[a-z_]{3,40}$", str(out["error"])) else "mac_failed")
        if out.get("state") not in ("working", "no_reply_yet") or clock() + REPLY_POLL > deadline:
            break
        sleep(REPLY_POLL)
    said = str(out.get("state") or "")
    answer = {"agent": agent, "dispatch_key": key}
    if out.get("id"):
        answer["window"] = out["id"]
    if said in REPLY_REFUSED:
        return {**answer, "state": "refused", "reason": REPLY_REFUSED[said]}
    if said == "held":
        return {**answer, "state": "held_until_idle"}
    if said.startswith("failed_"):
        return {
            **answer,
            "state": "failed",
            "reason": said[7:],
        }  # a held message that could not be delivered ends here, with its reason
    if said == "replied":
        if SECRET.search(str(out.get("text") or "")):
            return {**answer, "state": "refused", "reason": "output_has_secret"}  # no part of it, as for status lines
        return {**answer, "state": "replied", "text": str(out.get("text") or ""), "at": out.get("at") or "-"}
    if said in ("working", "no_reply_yet"):
        return {**answer, "state": said}
    raise OrchestratorError("mac_failed")


def _web(op, args, state, client, wire):
    """The web Claude Code slot (Jim, Dec 8 2026, "yes WEB-CC1 key"): the credential `claude-code-web` claims and releases for the ONE session whose own id it names, as that
    session's `claude-code:<8 hex>` principal. Nothing else: no takeover, no dispatch, no other holder. One web session holds claims at a time; a second is refused
    `web_slot_held` while the first still holds one (the slot is read back from Concord before it refuses)."""
    ticket, session = args.get("ticket"), args.get("session")
    if not (isinstance(ticket, str) and TICKET.match(ticket)) or not (
        isinstance(session, str) and SESSION_UUID.match(session)
    ):
        raise OrchestratorError("invalid_argument")
    holder = "claude-code:" + hashlib.sha256(session.encode()).hexdigest()[:8]
    slot = state.setdefault("web_slot", {"holder": None, "tickets": set()})
    if op == "agent_web_release":
        task = _data(wire("agent_status", client, {"ticket": ticket})).get("task") or {}
        version = task.get("version")
        if task.get("holder") != holder or type(version) is not int or version < 1:
            return {"state": "holder_mismatch", "ticket": ticket, "window": WEB_SLOT}
        data = _data(
            wire(
                "agent_release",
                client,
                {"ticket": ticket, "holder": holder, "expected_version": version, "confirmed_gone": True},
            )
        )
        if data.get("state") == "released":
            slot["tickets"].discard(ticket)
        return {"state": str(data.get("state") or "unavailable")[:30], "ticket": ticket, "window": WEB_SLOT}
    if slot["holder"] and slot["holder"] != holder:
        for held in list(slot["tickets"]):
            task = _data(wire("agent_status", client, {"ticket": held})).get("task") or {}
            if task.get("holder") != slot["holder"]:
                slot["tickets"].discard(held)
        if slot["tickets"]:
            return {"state": "web_slot_held", "ticket": ticket, "window": WEB_SLOT, "held_by": slot["holder"]}
    data = _data(wire("agent_act", client, {"ticket": ticket, "holder": holder, "key": f"web-{holder[-8:]}-{ticket}"}))
    word = str(data.get("state") or "unavailable")[:30]
    if word in ("claimed", "already_held"):
        slot["holder"] = holder
        slot["tickets"].add(ticket)
    return {
        "state": word,
        "ticket": ticket,
        "window": WEB_SLOT,
        "holder": holder,
        **{k: data[k] for k in ("version", "note") if k in data},
    }


def run(op, args, state):
    client = _client_of(args)
    if client is None or (op in WEB_OPS) != (client == "claude-code-web"):
        raise OrchestratorError("client_not_allowed")
    wire = state.get("gateway") or gateway
    if op in WEB_OPS:
        return _web(op, args, state, client, wire)
    if op == "agent_status":
        reply = wire("agent_status", client, {})
        return _with_windows(_data(reply), args, state)
    if op == "agent_messages":
        extra = {k: args[k] for k in ("limit", "cursor") if k in args}
        return _data(wire("agent_messages", client, extra))
    if op == "agent_rename":
        return _rename(args, state)
    if op == "agent_reply":
        return _reply(args, state)
    if op in ("agent_sessions", "agent_session_status", "agent_cancel"):
        return _session_ops(op, args, state)
    if op != "agent_dispatch":
        raise OrchestratorError("unknown_operation")
    agent, ticket, text, key, mode = _check_dispatch(args, state)
    if args.get("takeover") not in (None, "true", "false", True, False):
        raise OrchestratorError("invalid_argument")
    takeover = args.get("takeover") in ("true", True)
    if takeover and (client not in CHAT_CLIENTS or args.get("_client") in ("mac-claude-code", "oracle-claude-code")):
        raise OrchestratorError(
            "takeover_not_allowed"
        )  # Jim's chats only: a window can never take a claim from another
    if takeover and (agent in PROGRAMS or mode != "normal"):
        raise OrchestratorError("invalid_argument")
    seen = state.setdefault("seen", {})
    if key in seen:
        return {**seen[key], "repeat": True}
    if mode != "dry_run" and (
        needed := _watch_needed(args, ticket)
    ):  # no dispatch from a watching chat unless a mounted panel carries its ticket
        case, why = needed
        raise OrchestratorError(
            "watch_required", {"case": case, "why": why, "next": _WATCH_NEXT[why].format(case=case)}
        )
    # A program starts a window nobody has a record for. The preface (tier order, own tools) shares the 4,000 characters the Mac
    # and Concord carry, so it never clips the task.
    rows = [] if agent in PROGRAMS else native_first.window_rows(state)
    text = native_first.dispatch_preface(agent, rows) + text
    if len(text) > 4000:
        raise OrchestratorError("invalid_argument")
    # A window name never starts a new window: the Mac delivers into it when it is idle or finished, or on this ticket,
    # and refuses `window_busy` when it is still working on another ticket. Only a program (claude, codex) may start one.
    dispatch_args = {"agent": agent, "ticket": ticket, "text": text, "idempotency_key": key}
    if mode != "normal":
        dispatch_args["mode"] = mode
    claimed_for = taken = None
    if agent not in PROGRAMS and mode == "normal":
        claimed_for, refused = _take_claim(agent, ticket, args, state, client, wire, takeover)
        taken = None
        if (
            takeover and not refused and not claimed_for
        ):  # the claim moves first: the new window never starts beside the old holder
            taken = _act(agent, ticket, key, args, state, client, wire, True)
            if taken["state"] not in ("taken_over", "claimed"):
                refused = {"reason": "claim_takeover_" + taken["state"], "holder": taken.get("holder", "")}
            elif taken["state"] == "taken_over":
                taken["stop_delivered"] = _stop_line(taken, agent, ticket, key, state)
        if refused:  # a claim another window holds, or one that cannot be taken, delivers nothing
            out = _one_state(
                {
                    "agent": agent,
                    "ticket": ticket,
                    "state": "failed",
                    "reason": refused["reason"],
                    "delivered": False,
                    "not_delivered": refused["reason"],
                    "claim": refused["reason"][len("claim_") :],
                    **{k: v for k, v in refused.items() if k in ("holder", "held_by")},
                }
            )
            seen[key] = out
            return out
        if claimed_for:
            dispatch_args["holder"] = claimed_for
    live = None if agent in PROGRAMS or mode != "normal" else _live_row(agent, args.get("window"), state)
    if live:  # a live window: its own message route is the only route, Concord's queue is never the answer
        out = _live_dispatch(agent, ticket, text, key, args, state, live, claimed_for)
        if taken:
            out["claim"], out["claim_holder"] = taken["state"], taken.get("holder")
        elif out["state"] == "started" and not claimed_for:
            try:
                done = _act(agent, ticket, key, args, state, client, wire)
            except Exception as error:  # noqa: BLE001 - the dispatch already started; the reason is said
                done = {"state": "act_error:" + type(error).__name__[:20]}
            if done["state"] in ("claimed", "already_held"):
                out["claim"], out["claim_holder"] = done["state"], done.get("holder")
            else:
                out["claim_not_taken"] = done["state"]
        if len(seen) >= SEEN_MAX:
            seen.pop(next(iter(seen)))
        seen[key] = out
        return out
    if agent in PROGRAMS:  # a new window: nobody has the name yet, so Concord has no one to hand it to
        reply = {"ok": True, "data": {"state": "not_delivered", "reason": "agent_offline"}}
    else:
        reply = wire("agent_dispatch", client, dispatch_args)
    concord_failed = None
    if reply.get("ok") is not True and str(reply.get("reason") or "") in CONCORD_HANDOFF_FAILED:
        # Concord could not take the task over: what is really running on the Mac decides, not Concord's failure
        concord_failed = str(reply["reason"])
        reply = {"ok": True, "data": {"state": "not_delivered", "reason": "agent_offline"}}
    data = _data(reply)
    pulled = _concord_cannot_wake(agent, data, args.get("window"), state)
    prebegan = None
    if pulled and data.get("delivered") is True:
        # Concord's message reaches an idle window only on its next turn: try the Mac first, and keep Concord's own answer when the Mac cannot deliver
        prebegan = _begin(agent, ticket, text, key, args.get("surface"), state, args.get("window"))
        pulled = bool(prebegan and prebegan["state"] == "delivered")
    if pulled:  # present but idle: Concord only stored the prompt, so the Mac delivers it into the window now (one dispatch key, so one typing)
        data = {"state": "not_delivered", "reason": "agent_offline"}
    out = {"agent": agent, "ticket": ticket, "state": data.get("state", "unknown")}
    if claimed_for:
        out["claim_holder"] = claimed_for  # Concord already shows this window holding the ticket
    if concord_failed:
        out["concord_failed"] = concord_failed
    if data.get("delivered") is True:
        out["delivered"] = True
        out["acknowledged"] = data.get("state") == "acknowledged"
    else:
        out["delivered"] = False
        out["not_delivered"] = str(data.get("reason") or "delivery_unknown")[:40]
        if out["not_delivered"] == "agent_offline":
            if not pulled and (freed := _retry_pending(args, state) + _sweep(args, state)):
                out["swept"] = freed
            began = prebegan or _begin(agent, ticket, text, key, args.get("surface"), state, args.get("window"))
            if began and began["state"] == "failed" and began.get("reason") == "ssh_timeout":
                began = _after_timeout(ticket, key, state, None if agent in PROGRAMS else agent)
            if began and began["state"] == "started" and agent not in PROGRAMS:
                began = {"state": "unconfirmed"}  # a window name never starts a window: say so, never "opened"
            if began and began["state"] == "unconfirmed":
                out["start_unconfirmed"] = out["window"] = agent
                out["ticket_line"] = _line(
                    state, ticket, f"Start of {agent} not confirmed (the Mac did not answer in time), dispatch {key}."
                )
            elif began and began["state"] == "started":
                out["started"] = True
                out["surface"] = began["surface"]
                named = began.get("agent") or agent
                out["window"] = named
                if _live_and_readable(named, ticket, state):
                    out["ticket_line"] = _line(
                        state,
                        ticket,
                        f"Opened {_where(began['surface'])} for {named}, dispatch {key}. Not yet confirmed working: "
                        f"that window's own 'Started by orchestrator' comment is the proof.",
                    )
                else:  # the Mac said started, but the live list does not show a readable window: never `started` without it (one ask, no retry)
                    out["start_unconfirmed"] = named
                    out["ticket_line"] = _line(
                        state,
                        ticket,
                        f"Start of {named} on {began['surface']} not confirmed live (start_unconfirmed), dispatch {key}.",
                    )
            elif began and began["state"] == "delivered":
                out["delivered_to_live_session"] = True
                out["surface"] = began["surface"]
                out["via"] = began["via"]
                out["confirmed"] = began["confirmed"]
                out["delivered"] = bool(
                    began["confirmed"]
                )  # delivered only when the text shows on the window's screen or transcript
                out["ticket_line"] = _line(
                    state,
                    ticket,
                    f"Sent the task to {agent}'s live session on {began['surface']} (id {began['id']}, via {began['via']}, "
                    f"{'seen there' if began['confirmed'] else 'not yet seen there'}), dispatch {key}.",
                )
            elif began and began["state"] == "waiting_for_jim":
                out["waiting_for_jim"] = f"{began['app']}: {began['click']}"
                out["surface"] = began["surface"]
                if began.get("agent"):
                    out["window"] = began["agent"]
                out["ticket_line"] = _line(
                    state,
                    ticket,
                    f"waiting_for_jim: {began.get('agent') or agent} on {began['app']}, dispatch {key}. Jim: {began['click']}.",
                )
            elif began and began["state"] == "refused":
                out["start_refused"] = began["reason"]
                if began.get("where"):
                    out["live_session"] = began["where"]
            else:
                if began:
                    out["start_failed"] = began.get("reason", "unknown")
                if agent not in PROGRAMS and out.get("start_failed") == "none_live_window":
                    out["not_live"] = (
                        agent  # a name that is not live is refused, never started, and no inbox item asks for it
                    )
                else:
                    out["start_item"] = _fallback(agent, ticket, state, out.get("start_failed"))
    if taken:
        out["claim"] = taken["state"]
        out["claim_holder"] = taken.get("holder")
        if taken["state"] == "taken_over":
            out["takeover"] = {
                k: taken.get(k) for k in ("from", "from_version", "holder", "version", "stop_sent", "stop_delivered")
            }
            out["takeover_line"] = _line(
                state,
                ticket,
                f"Owner-directed takeover at {ct_stamp.stamp()}: {taken.get('from')} (version {taken.get('from_version')}) "
                f"-> {agent} ({taken.get('holder')}), dispatch {key}. The old holder was told to stop and keeps its window.",
            )
    elif (
        (out.get("delivered") is True or out.get("delivered_to_live_session") is True)
        and agent not in PROGRAMS
        and mode == "normal"
        and not claimed_for
        and "claim" not in out
    ):  # the window the task was just delivered to takes its claim through the act-as grant; any refusal leaves it to claim for itself
        try:
            done = _act(agent, ticket, key, args, state, client, wire)
        except Exception as error:  # noqa: BLE001 - the dispatch is already delivered; the reason is said, never dropped
            done = {"state": "act_error:" + type(error).__name__[:20]}
        if done["state"] in ("claimed", "already_held"):
            out["claim"] = done["state"]
            out["claim_holder"] = done.get("holder")
        else:
            out["claim_not_taken"] = done[
                "state"
            ]  # the gateway's or the Mac proof's own word: the window then claims for itself
    out = _one_state(out)
    if len(seen) >= SEEN_MAX:
        seen.pop(next(iter(seen)))
    seen[key] = out
    return out


def _one_state(out):
    """One truthful answer, the same for every caller (Claude chat, ChatGPT, a coding agent): `answer` is exactly one of `delivered` (the task is in
    a window that already existed and its screen or transcript shows it), `started_new_window` (only when a program was asked for, never a window
    name; `waiting_for_jim` says when that window still needs Jim's Enter) or `refused <reason>`. `state` stays as before."""
    out = _state_of(out)
    if out["state"] == "failed":
        out["answer"] = "refused " + out["reason"]
    elif out.get("delivered_to_live_session") or (out.get("delivered") is True and not out.get("started")):
        out["answer"] = "delivered"
    elif out["state"] == "start_unconfirmed":
        out["answer"] = "refused start_unconfirmed"
    elif out.get("agent") not in (None, *PROGRAMS):  # a window name never says it opened a window
        out["state"], out["reason"], out["delivered"] = "failed", "start_unconfirmed", False
        out.pop("started", None)
        out["answer"] = "refused start_unconfirmed"
    else:
        out["answer"] = "started_new_window"
    out["say"] = _say(out)
    return out


def _where(surface):
    """-> what a start really opens on that surface: Orca gets a terminal tab, never a chat (a chat start loses the permission and ssh guards)."""
    return {
        "orca": "an Orca terminal tab (not a chat)",
        "vscode": "a VS Code Claude tab",
        "claude-app": "a Claude app session",
    }.get(str(surface), "a window on " + str(surface))


def _say(out):
    """-> the one sentence every caller repeats to Jim, word for word: what happened, never more (Dec 3 2026: ChatGPT reported 'started an
    Orca chat' three times for terminal tabs that stopped within minutes)."""
    who = str(out.get("window") or out.get("agent") or "the agent").upper()
    ticket = out.get("ticket") or "the ticket"
    if out["answer"].startswith("refused"):
        return f"Not started: {out['answer'][len('refused ') :]}. Nothing is running for {ticket}."
    if out["answer"] == "delivered":
        return f"Delivered to {who}'s existing window for {ticket}. Working once it replies on the ticket."
    if out.get("waiting_for_jim") and who.startswith("VSC-CX"):
        # a Codex thread in VS Code gets its task through Codex's own IPC once VS Code opens it: no Enter to press
        return (
            f"Opening a Codex thread in VS Code for {who} on {ticket}; it takes the task once VS Code shows it (bring VS Code to the "
            f"front if it does not open within a few minutes). Working once {who}'s own 'Started by orchestrator' comment is on the ticket."
        )
    if out.get("waiting_for_jim"):
        return f"Opened {_where(out.get('surface'))} for {who} with the prompt filled in. It starts only when Jim presses Enter."
    return (
        f"Opened {_where(out.get('surface'))} for {who} on {ticket}. Not yet confirmed working: the proof is {who}'s own Jira "
        f"comment starting 'Started by orchestrator'."
    )


def _state_of(out):
    """state is started, waiting_for_jim or failed (with reason), never a mix such as delivered
    with not_delivered. The detail keys stay; the contradicting ones go."""
    seen_on_window = out.get("delivered_to_live_session") and out.get("confirmed")
    if out.get("start_unconfirmed"):
        out["state"], out["delivered"] = "start_unconfirmed", False
        out.pop("started", None)
        for contradicted in ("not_delivered", "start_item"):
            out.pop(contradicted, None)
        return out
    if out.get("waiting_for_jim"):
        state, reason = "waiting_for_jim", None
    elif out.get("started") or out.get("delivered") is True or seen_on_window:
        state, reason = "started", None
    else:
        reason = (
            out.get("start_refused")
            or out.get("start_failed")
            or ("not_live" if out.get("not_live") else None)
            or ("not_seen_on_window" if out.get("delivered_to_live_session") else None)
            or out.get("not_delivered")
            or "delivery_unknown"
        )
        state = "failed"
    out["state"] = state
    if state == "failed":
        out["reason"], out["delivered"] = str(reason)[:40], False
        out.pop("started", None)
        if (
            out.get("not_delivered") != out["reason"]
        ):  # Concord's `agent_offline` never stands beside the Mac's live refusal
            out.pop("not_delivered", None)
    else:
        for contradicted in ("not_delivered", "start_item"):
            out.pop(contradicted, None)
    return out


CONCORD_HANDOFF_FAILED = ("child_start_failed", "handoff_unavailable", "handoff_offer_failed", "agent_ambiguous")


def _data(reply):
    if reply.get("ok") is not True:
        reason = str(reply.get("reason") or "")
        raise OrchestratorError(reason if re.match(r"^[a-z_]{3,40}$", reason) else "gateway_failed")
    data = reply.get("data")
    if not isinstance(data, dict):
        raise OrchestratorError("gateway_bad_reply")
    return data
