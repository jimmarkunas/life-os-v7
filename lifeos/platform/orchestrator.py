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
import re
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

from lifeos.platform import agent_start, ct_stamp, native_first
from lifeos.platform.buzz import buzz_production
from lifeos.platform.inbox import inbox_send

wants_relay = (
    True  # the bridge hands this module its Buzz relay (state["relay"]) so a rename can post its one audit line
)
SOCKET = "/run/lifeos-concord-gateway/orchestrator.sock"
PROGRAMS = ("claude", "codex")  # a program starts a new window, which LIFE OS names
CHECK = "Not confirmed: {} may have the task for {}. Check agent_sessions before sending it again."
PROVIDER_WORDS = PROGRAMS + (
    "claude-code",
    "claude-code-web",
    "chatgpt",
    "gpt",
    "openai",
    "anthropic",
    "hermes",
    "openclaw",
)  # a provider word is never a window and never a dispatch target


class _Label:
    """A window name: any plain label (orca-cc1, vsc-cx1, proof-label) that is not a provider word or an orchestrator id."""

    @staticmethod
    def match(value):
        return bool(
            isinstance(value, str)
            and re.match(r"^[a-z0-9][a-z0-9_.-]{0,39}$", value)
            and value not in PROVIDER_WORDS
            and not value.startswith("orchestrator-")
        )


NAME = _Label()
LABEL = re.compile(
    r"^[a-z][a-z0-9-]{1,30}[a-z0-9]$"
)  # a name a window may be given: any plain label; it addresses a window and signs its posts, nothing more
KINDS = ("orca-cc", "app-cc", "vsc-cc", "orca-cx")  # the places and programs an agent can run as, without the number
CLIENTS = {  # caller -> the client the Concord gateway acts for (orchestrator-<client>); the chats and, since Jim chose "Read and dispatch" on Dec 2 2026, the coding agents
    "claude": "claude",
    "chatgpt": "chatgpt",
    "claude-chat": "claude",
    "chatgpt-chat": "chatgpt",
    "mac-claude-code": "claude-code",
    "oracle-claude-code": "claude-code",
    "codex": "codex",
}


def _client_of(args):  # the gateway client of the verified caller, None when it may not use these operations
    return CLIENTS.get(str(args.get("_client") or ""))


RELEASED = ("Agent Go", "In Progress")
TICKET = re.compile(r"^(?:LIFE|LOS8)-[0-9]{1,6}$")  # a dispatch key: LIFE (this project) or LOS8 (project life-os-v8)
LIFE_TICKET = re.compile(r"^LIFE-[0-9]{1,6}$")  # status reads stay LIFE only
V8_TICKET = re.compile(r"^LOS8-[0-9]{1,6}$")
V8_PROJECT = "life-os-v8"  # the `project` a window's registry row carries when the window is bound to V8; no row carries one unless the registry says so
IDEM = re.compile(r"^[A-Za-z0-9_.:@-]{1,128}$")
CONNECT_WAIT, REPLY_WAIT, MAX_REPLY = 3, 32, 65536
SEEN_MAX = 500
SECRET = re.compile(
    r"(?i)(?:api[_-]?key|secret|password|passphrase|token)\s*[:=]\s*\S{8,}|-----BEGIN [A-Z ]*PRIVATE KEY|\b(?:ghp_|github_pat_|sk-|xox[abprs]-)[A-Za-z0-9_-]{10,}"
)
_NEG = "do not|does not|must not|should not|will not|never|don['\u2019]t|dont|cannot|can['\u2019]t|won['\u2019]t"
_NOT = "".join(f"(?<!\\b{n} )" for n in _NEG.split("|"))
ASKS = tuple(
    re.compile(_NOT + p, re.I)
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
    "mode": "optional: dry_run only for needs-dry-run tickets not Done or Cancelled; check runs every check a normal dispatch runs (released ticket, text) and answers at once with state checked: nothing is sent to any window, so a proof never comes back as a task",
    "surface": "optional: orca, vscode, claude-app or cloud; the default is orca for every agent (the Claude app only fills the prompt and waits for Jim's Enter). A program (claude, codex) on vscode is refused vscode_new_window_refused: no new VS Code window is ever opened; a window name (vsc-cc1) gets its task in that window only",
    "limit": "page size, 1 to 50 (default 20)",
    "cursor": "the next_cursor of the previous page",
}
OPS = {
    "agent_status": (
        "Every agent's identity, whether it is online as Concord reports it and its last status, with the time (Concord/Orca gateway; read-only). With ticket (LIFE-nnn) it also returns `task` (that ticket's last Concord event) and `claims` (the tasks Concord shows for it, their file overlaps and the registered agents; read-only, nothing is held or refused).",
        {"ticket": ("str", False)},
    ),
    "agent_dispatch": (
        "Send one task to one agent through Concord: a program (claude or codex) starts a new window that LIFE OS names (the lowest free orca-cc1, orca-cc2 and so on), a window name (orca-cc1) gives the task to that window only and is refused, never started, when it is not live. mode check runs every check and sends nothing (state checked), for a proof. Normal mode requires a released ticket; dry_run requires needs-dry-run and a status other than Done or Cancelled. If the agent is offline its session is started on Jim's Mac in a window he can see (never headless); an attended surface answers waiting_for_jim. Never approves anything. Tell Jim the answer's `say` sentence word for word: an Orca start opens an Orca chat and proves only that the chat opened; the agent is working only once its own 'Started by orchestrator' comment is on the ticket.",
        {
            **{k: ("str", True) for k in ("agent", "ticket", "text", "idempotency_key")},
            "mode": ("str", False),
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
        "Rename one live window in the registry (the one entry agent_sessions, agent_status and sh tools/agent_name.sh read): agent is its current name (app-cc5), new_name the name it takes (any plain label). A name another live window holds moves to this window and that window is relabeled with the next free number; nothing is refused for a name. unknown_agent only when no live window has that name (several hold it: pass window, the id agent_sessions shows). Works on a window whose screen cannot be read. The window gets one line to sign as the new name; one progress post on the Buzz Production channel records old, new and who asked. The same idempotency_key never renames twice.",
        {
            **{k: ("str", True) for k in ("agent", "new_name", "idempotency_key")},
            "window": ("str", False),
        },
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
    state["mac"] = agent_start.make(environ)
    if base.startswith("https://") and email and token and "\n" not in base + email + token:
        state["ticket_state"], state["note"] = jira_status(base, email, token), jira_note(base, email, token)


# "No config/credential/grant/spend": a negated slash list names what is excluded, so its words are not requests.
NO_LIST = re.compile(r"(?i)\b(?:no|without)\s+[\w-]+(?:/[\w-]+)+")


def _refuse_text(text):
    if SECRET.search(text) or any(p.search(NO_LIST.sub(" ", text)) for p in ASKS):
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
    from lifeos.platform.buzz import buzz_watch  # lazy: the watch is optional and pulls in the Buzz relay modules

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
        or mode not in ("normal", "dry_run", "check")
        or args.get("surface") not in (None, *agent_start.SURFACES)
        or not _window_ok(args.get("window"))
    ):
        raise OrchestratorError("invalid_argument")
    if agent in PROGRAMS and args.get("surface") == "vscode":
        # Jim, Dec 15 2026: never open a new VS Code window, test or not. Refused before anything is named or started;
        # a window name (vsc-cc1) still gets its task in that window only.
        raise OrchestratorError("vscode_new_window_refused", {"next": _VSCODE_NEXT})
    _refuse_text(text)
    if V8_TICKET.match(ticket):
        _v8_gate(agent, args, state)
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
    if not V8_TICKET.match(ticket):
        _life_gate(agent, args, state)
    return agent, ticket, text, key, mode


def _peer_return(args, agent, ticket, key, state):
    """Bind an authenticated V8 window dispatch to one signed, replay-safe peer return."""
    origin = args.get("_peer_origin")
    if not V8_TICKET.match(ticket):
        return None
    if _client_of(args) in ("claude-code", "codex") and not isinstance(origin, dict):
        raise OrchestratorError("peer_origin_unverified")
    if not isinstance(origin, dict):
        return None
    store, channel = state.get("peer_store"), state.get("peer_channel")
    if store is None or not isinstance(channel, str):
        raise OrchestratorError("peer_return_unavailable", {"why": "durable_store_or_unique_channel_unavailable"})
    source = [
        row
        for row in _rows(state)
        if isinstance(row, dict)
        and row.get("agent") == origin.get("agent")
        and str(row.get("id")) == str(origin.get("window"))
        and row.get("project") == V8_PROJECT
        and row.get("screen") != "unreadable"
        and row.get("readable") is not False
    ]
    client = "codex" if re.search(r"-cx[0-9]+$", agent) else "claude-code"
    actors = state.get("peer_actors") or {}
    origin_client = "codex" if re.search(r"-cx[0-9]+$", origin.get("agent", "")) else "claude-code"
    windows = state.get("peer_windows") or {}
    origin_pk = windows.get(origin_client, {}).get(origin.get("agent"))
    target_pk = windows.get(client, {}).get(agent)
    targets = [
        row
        for row in _rows(state)
        if isinstance(row, dict)
        and row.get("agent") == agent
        and row.get("project") == V8_PROJECT
        and (not args.get("window") or str(row.get("id")) == str(args["window"]))
        and row.get("screen") != "unreadable"
        and row.get("readable") is not False
    ]
    if len(source) != 1 or not isinstance(origin.get("agent"), str) or not isinstance(origin.get("window"), str):
        raise OrchestratorError("peer_origin_unverified")
    if len(key) > 121:
        raise OrchestratorError("peer_key_too_long")
    if len(targets) != 1 or not actors.get(client) or not origin_pk or not target_pk:
        raise OrchestratorError("peer_target_unverified")
    target = targets[0]
    if origin["agent"] == agent and str(origin["window"]) == str(target.get("id")):
        raise OrchestratorError("peer_self_dispatch")
    args["window"] = str(target["id"])
    continuation = "peer-return-" + hashlib.sha256(key.encode()).hexdigest()[:32]
    tags = [hashlib.sha256(f"{buzz_production.COMMUNITY}|{actors[client]}|{key}-turn-1".encode()).hexdigest()[:32]]
    row = {
        "state": "waiting",
        "case": ticket,
        "community": buzz_production.COMMUNITY,
        "channel": channel,
        "origin": origin["agent"],
        "origin_client": "mac-codex" if origin_client == "codex" else "mac-claude-code",
        "origin_pubkey": origin_pk,
        "origin_window": str(origin["window"]),
        "target": agent,
        "target_client": client,
        "target_pubkey": target_pk,
        "target_window": str(target["id"]),
        "completion_tags": tags,
        "continuation_key": continuation,
    }
    return (
        f"\n\nCorrelated peer return: after this task, post exactly one signed Buzz completion or blocker on channel {channel}, "
        f"case {ticket}, addressed to {origin['agent']}, with idempotency_key {key}-turn-1. The signed post is the return receipt; "
        "it reports this task's result and grants no additional scope.",
        row,
    )


_VSCODE_NEXT = (
    "No new VS Code window is ever opened (Jim, Dec 15 2026). Send the task to a live window by its name (vsc-cc1), "
    "or start a new one in Orca (surface orca, the default)."
)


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


def _rows(state):
    """-> the Mac's live list, asked now; empty when there is no Mac or the list cannot be read, which never proves anything."""
    mac = state.get("mac")
    try:
        return (mac.sessions().get("sessions") or []) if mac is not None else []
    except Exception:  # noqa: BLE001
        return []


def _live_and_readable(agent, ticket, state):
    """True when the receiver's live state is working or finished on this ticket, read up to three times while it loads."""
    for pause in (0, 3, 3):
        (state.get("sleep") or time.sleep)(pause)
        if any(
            str(r.get("agent") or "").casefold() == agent.casefold()
            and r.get("ticket") == ticket
            and r.get("screen") in ("working", "finished")
            for r in _rows(state)
        ):
            return True
    return False


def _idle_window(agent, window, state):
    """True when the Mac's live list (asked now) has the window `agent` (the one with id `window`, when given) idle or finished: nothing is running, so
    nothing it is told in Concord will be read until someone types in it."""
    return any(
        r.get("agent") == agent
        and (not window or str(r.get("id")) == str(window))
        and r.get("screen") in ("idle", "finished")
        for r in _rows(state)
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
    for r in _rows(state):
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


def _rerouted(agent, began, out):
    """The Mac gave the task to another live window because `agent` had no checkout for the ticket -> (window, its id) that took it."""
    took = began.get("agent") or agent
    if out is not None and took != agent:
        out["window"], out["rerouted_from"] = took, agent
        out["reroute_why"] = began.get("reroute_why") or "no_checkout"
    return took, (str(began.get("id")) if took != agent else None)


def _deliver_live(agent, ticket, text, key, args, state, window, out=None):
    """-> (word, reason): started | held_until_idle | refused | failed. The tag must be in the transcript AND the reply must say working or replied."""
    began = _begin(agent, ticket, text, key, args.get("surface"), state, window)
    if not began:
        return "failed", "no_mac"
    if began["state"] == "failed" and began.get("reason") == "ssh_timeout":
        began = _after_timeout(ticket, key, state, agent)  # the Mac may have delivered anyway: its live list says
    if began["state"] == "delivered":
        took, moved = _rerouted(agent, began, out)
        if began.get("confirmed") and _confirmed(took, key, moved or window, state):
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
    who = str(out.get("window") or out.get("agent") or "the window").upper()
    out["say"] = {
        "started": f"Started: {who} shows the task for {out.get('ticket')} and its reply is under way.",
        "held_until_idle": f"Held: {who} is mid-turn, nothing was typed; it is delivered at its next idle moment.",
        "not_confirmed": CHECK.format(who, out.get("ticket")),
        "no_checkout": f"Not started: {str(out.get('agent')).upper()} has no checkout for {out.get('ticket')} and none could be made, and no live window has one.",
    }.get(reason or word, f"Not started: {reason}. Nothing is running for {out.get('ticket')}.")
    if out.get("rerouted_from"):  # the named window could not have a checkout, so one that has it took the task
        out["say"] += (
            f" Rerouted from {out['rerouted_from'].upper()}: it had no checkout for the ticket ({out.get('reroute_why')})."
        )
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
            word, reason = _deliver_live(agent, ticket, text, key, args, state, window, out)
            if word == "held_until_idle":
                continue
            _live_final(out, word, reason)
            out["held_then"] = True
            return
        _live_final(out, "failed", "held_timeout")

    (state.get("spawn") or (lambda f: threading.Thread(target=f, daemon=True).start()))(run)


WINDOW_NAME = re.compile(r"^(?P<program>(?:orca|app|vsc)-c[cx])(?P<n>[0-9]+)$")
FALLBACK_WHY = ("window_busy", "window_not_promptable", "window_not_live")


def _v8_gate(agent, args, state):
    """An LOS8 key goes only to a live window the registry binds to life-os-v8 (Jim, Dec 21 2026): never a program (it would start a V7 window),
    never a V7 or v7-retired-* window, never a name that is not live, and no fallback to another window. Refused before the ticket or any window is touched."""
    detail = {
        "next": "an LOS8 ticket goes only to a live window bound to project life-os-v8; name one, or have that window registered first"
    }
    if agent in PROGRAMS:
        raise OrchestratorError("no_v8_window", {**detail, "why": "program_starts_v7_window"})
    window = args.get("window")
    rows = [r for r in _rows(state) if isinstance(r, dict) and r.get("agent") == agent]
    if not rows:
        raise OrchestratorError("no_v8_window", {**detail, "why": "window_not_live"})
    for r in rows:
        if (
            r.get("project") == V8_PROJECT
            and (not window or str(r.get("id")) == str(window))
            and r.get("screen") != "unreadable"
            and r.get("readable") is not False
        ):
            return
    raise OrchestratorError("no_v8_window", {**detail, "why": "window_not_bound_to_v8"})


def _life_gate(agent, args, state):
    """A LIFE key never goes to a window bound to life-os-v8: the named window (the one with `window` when given) must not be one."""
    if agent in PROGRAMS:
        return
    window = args.get("window")
    for r in _rows(state):
        if (
            isinstance(r, dict)
            and r.get("agent") == agent
            and (not window or str(r.get("id")) == str(window))
            and r.get("project") == V8_PROJECT
        ):
            raise OrchestratorError(
                "v8_window_for_life_key",
                {"next": "a LIFE ticket never goes to a window bound to project life-os-v8; name a V7 window"},
            )


def _next_idle(agent, state, project=None):
    """-> the live, readable, idle or finished windows of the same surface and program as the window name `agent` (never `agent` itself), by number.
    The program is the name without its number (orca-cx, app-cc, vsc-cc); the set is only what the Mac already lists, so no window is ever created."""
    found = WINDOW_NAME.match(agent)
    if not found:
        return []
    same = []
    for r in _rows(state):
        other = WINDOW_NAME.match(str(r.get("agent") or ""))
        if (
            isinstance(r, dict)
            and other
            and other.group("program") == found.group("program")
            and r.get("agent") != agent
            and ((r.get("project") == V8_PROJECT) == (project == V8_PROJECT))
            and r.get("surface") in ("orca", *LIVE_SURFACES)
            and r.get("screen") in ("idle", "finished")
            and r.get("screen") != "unreadable"
            and r.get("readable") is not False
        ):
            same.append((int(other.group("n")), r))
    return [r for _, r in sorted(same, key=lambda x: x[0])]


def _held_work(ticket, state):
    """-> (owning window, "uncommitted" or "unmerged") when a checkout registered for the ticket holds work that is not on main, else None. Read from the
    Mac's list; an unreadable list proves nothing."""
    mac = state.get("mac")
    try:
        held = (mac.sessions().get("ticket_work") or []) if mac is not None else []
    except Exception:  # noqa: BLE001
        return None
    for entry in held:
        if isinstance(entry, dict) and entry.get("ticket") == ticket and entry.get("agent"):
            return str(entry["agent"]), str(entry.get("why") or "unmerged")
    return None


def _fall_back(agent, ticket, text, key, args, state, why):
    """The named window answered `why` (window_busy, window_not_promptable or window_not_live): -> the answer from the next idle, promptable window of the same
    surface and program, naming which window took the task. None when `why` is window_not_live and no such window exists (the old path decides);
    otherwise a refusal with the reason. Never a new window. A ticket whose branch holds uncommitted work or an unmerged branch is never moved: the answer
    refuses and names the window that owns it."""
    held = _held_work(ticket, state)
    if held:
        owner, what = held
        out = {"agent": agent, "ticket": ticket, "window": owner, "fell_back_from": agent, "fallback_why": why}
        _live_final(out, "refused", "ticket_work_held")
        out["say"] = (
            f"Not started: {agent.upper()} answered {why}, but {owner.upper()} owns {ticket} and its branch holds {what} work. "
            f"The task was not sent to another window. Send it to {owner.upper()}, or have {owner.upper()} commit and push first."
        )
        return out
    for row in _next_idle(agent, state, V8_PROJECT if V8_TICKET.match(ticket) else None):
        out = {"agent": agent, "ticket": ticket, "window": row["agent"], "fell_back_from": agent, "fallback_why": why}
        word, reason = _deliver_live(
            row["agent"], ticket, text, key, args, state, str(row.get("id") or "") or None, out
        )
        if word == "refused" and reason in FALLBACK_WHY:
            continue  # this one cannot take it either: the next idle window
        _live_final(out, word, reason)
        out["agent"], out["window"] = agent, out.get("window") or row["agent"]
        if word == "started":
            out["say"] = (
                f"Started: {out['window'].upper()} took it because {agent.upper()} answered {why}. " + out["say"]
            )
        return out
    if why == "window_not_live":
        return None
    out = {"agent": agent, "ticket": ticket, "fell_back_from": agent, "fallback_why": why}
    _live_final(out, "refused", why)
    out["say"] += (
        " No other idle, promptable window of the same surface and program could take it, and no new window is opened."
    )
    return out


def _live_dispatch(agent, ticket, text, key, args, state, row, hold=True):
    out = {"agent": agent, "ticket": ticket}
    window = str(row.get("id") or "") or None
    word, reason = (
        ("held_until_idle", None)
        if _working(row)
        else _deliver_live(agent, ticket, text, key, args, state, window, out)
    )
    _live_final(out, word, reason)
    if word == "held_until_idle" and hold:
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
    row = next(
        (
            r
            for r in _rows(state)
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
    if not LABEL.match(new):
        raise OrchestratorError("invalid_argument")
    if not _window_ok(window):
        raise OrchestratorError("invalid_argument")
    seen = state.setdefault("seen", {})
    if "rename:" + key in seen:
        return {**seen["rename:" + key], "repeat": True}
    mac = _need_mac(state)
    out = mac.rename(agent, new, window) if window else mac.rename(agent, new)
    if out.get("state") == "refused":
        raise OrchestratorError(out["reason"])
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
    """-> row with `state` (working | idle | finished | stopped | gone | moved_unreadable) and `last_event` (Concord's last record on the ticket, CT). The screen decides
    `working`; then Concord's finish_work is `finished`, a blocker `stopped`; a turn summary above an empty prompt is `finished`, an empty prompt `idle`; an unreadable tab never `working`."""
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
    """-> Concord's agent_status answer with every live registered window on the Mac added to `agents` (name, surface, online, ticket or `-`, dispatch key, state, readable,
    last event in CT), asked of the Mac each time; the Mac's live list decides `online`, `state`, `window`, `readable` and `last_event`. An unreachable Mac gives `windows_error`."""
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
            "key": row.get("key"),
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


def _listed(row):
    """The window's row with what the Agent Directory says about it: `directory` is "listed" or "not_listed", and `commit_right` its Commit Right. The directory is the one list of names; nothing here types one."""
    from lifeos.platform import agent_roster

    try:
        entry = agent_roster.load().get(str(row.get("agent") or "").lower())
    except (OSError, ValueError, KeyError, TypeError):
        return {**row, "directory": "unreadable"}
    return {
        **row,
        "directory": "listed" if entry else "not_listed",
        **({"commit_right": entry["commit"]} if entry else {}),
    }


def _session_ops(op, args, state):
    mac = _need_mac(state)
    if op == "agent_sessions":
        out = mac.sessions()
        if "error" not in out:
            out["sessions"] = [_listed(_watch(r, args, state)) for r in out.get("sessions") or []]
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
            out = mac.cancel(agent, window) if window else mac.cancel(agent)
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


def run(op, args, state):
    client = _client_of(args)
    if client is None:
        raise OrchestratorError("client_not_allowed")
    wire = state.get("gateway") or gateway
    if op == "agent_status":
        ticket = args.get("ticket")
        if ticket is not None and not (isinstance(ticket, str) and LIFE_TICKET.match(ticket)):
            raise OrchestratorError("invalid_argument")
        reply = wire("agent_status", client, {"ticket": ticket} if ticket else {})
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
    if mode == "check":  # a proof: every check passed, nothing is sent, nothing is held for later
        return {
            "agent": agent,
            "ticket": ticket,
            "state": "checked",
            "delivered": False,
            "say": "Checked: the ticket and the text pass. Nothing was sent to any window.",
        }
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
    # A program starts a window nobody has a record for. The native-tool order preface goes before the task.
    rows = [] if agent in PROGRAMS else native_first.window_rows(state)
    if not V8_TICKET.match(
        ticket
    ):  # the preface names V7 paths (tools/preflight.sh, tools/agent_name.sh): a V8 window never gets it
        text = native_first.dispatch_preface(agent, rows) + text
    peer_record = None
    if mode == "normal":
        peer = _peer_return(args, agent, ticket, key, state)
        if peer:
            text, peer_record = text + peer[0], peer[1]
    if len(text) > agent_start.DISPATCH_TEXT_MAX:
        raise OrchestratorError("invalid_argument")
    if peer_record is not None:
        try:
            state["peer_store"].peer_register(key, peer_record)
        except ValueError as failed:
            reason = str(failed)
            raise OrchestratorError(
                reason if reason in ("peer_dispatch_conflict", "peer_store_full") else "peer_store_unavailable"
            ) from None
    # A window name never starts a new window: the Mac delivers into it when it is idle or finished, or on this ticket,
    # and refuses `window_busy` when it is still working on another ticket. Only a program (claude, codex) may start one.
    dispatch_args = {"agent": agent, "ticket": ticket, "text": text, "idempotency_key": key}
    if args.get("window"):
        dispatch_args["window"] = args["window"]
    if mode != "normal":
        dispatch_args["mode"] = mode
    live = None if agent in PROGRAMS or mode != "normal" else _live_row(agent, args.get("window"), state)
    named = agent not in PROGRAMS and mode == "normal" and bool(WINDOW_NAME.match(agent))
    if named and live is None:  # the named window is not live: the next idle window of its surface and program takes it
        fell = _fall_back(agent, ticket, text, key, args, state, "window_not_live")
        if fell is not None:
            if len(seen) >= SEEN_MAX:
                seen.pop(next(iter(seen)))
            seen[key] = fell
            return fell
    if live:  # a live window: its own message route is the only route, Concord's queue is never the answer
        if (
            _working(live) and named and not args.get("_peer_continuation")
        ):  # busy: another idle window of the same kind, else a refusal (never a wait, never a new window)
            out = _fall_back(agent, ticket, text, key, args, state, "window_busy")
        else:
            out = _live_dispatch(agent, ticket, text, key, args, state, live, hold=not named)
            why = "window_busy" if out.get("state") == "held_until_idle" else out.get("reason")
            if (
                named
                and not args.get("_peer_continuation")
                and out.get("state") in ("refused", "held_until_idle")
                and why in FALLBACK_WHY
            ):
                out = _fall_back(agent, ticket, text, key, args, state, why) or out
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
    if concord_failed:
        out["concord_failed"] = concord_failed
    if data.get("delivered") is True:
        out["delivered"] = True
        out["acknowledged"] = data.get("state") == "acknowledged"
    else:
        out["delivered"] = False
        out["not_delivered"] = str(data.get("reason") or "delivery_unknown")[:40]
        if out["not_delivered"] == "agent_offline":
            began = prebegan or _begin(agent, ticket, text, key, args.get("surface"), state, args.get("window"))
            if began and began["state"] == "failed" and began.get("reason") == "ssh_timeout":
                began = _after_timeout(ticket, key, state, None if agent in PROGRAMS else agent)
            if began and began["state"] == "started" and agent not in PROGRAMS:
                began = {"state": "unconfirmed"}  # a window name never starts a window: say so, never "opened"
            if began and began["state"] == "unconfirmed":
                out["start_unconfirmed"] = out["window"] = agent
            elif began and began["state"] == "started":
                out["started"] = True
                out["surface"] = began["surface"]
                named = began.get("agent") or agent
                out["window"] = named
                if not _live_and_readable(named, ticket, state):
                    # the Mac said started, but the live list does not show a readable window: never `started` without it (one ask, no retry)
                    out["start_unconfirmed"] = named
            elif began and began["state"] == "delivered":
                _rerouted(agent, began, out)
                out["delivered_to_live_session"] = True
                out["surface"] = began["surface"]
                out["via"] = began["via"]
                out["confirmed"] = began["confirmed"]
                out["delivered"] = bool(
                    began["confirmed"]
                )  # delivered only when the text shows on the window's screen or transcript
            elif began and began["state"] == "waiting_for_jim":
                out["waiting_for_jim"] = f"{began['app']}: {began['click']}"
                out["surface"] = began["surface"]
                if began.get("agent"):
                    out["window"] = began["agent"]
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
    """-> what a start really opens on that surface: Orca gets a chat (Jim, Dec 11 2026)."""
    return {
        "orca": "an Orca chat",
        "vscode": "a VS Code Claude tab",
        "claude-app": "a Claude app session",
    }.get(str(surface), "a window on " + str(surface))


def _say(out):
    """-> the one sentence every caller repeats to Jim, word for word: what happened, never more (Dec 3 2026: ChatGPT reported 'started an
    Orca chat' three times for terminal tabs that stopped within minutes)."""
    who = str(out.get("window") or out.get("agent") or "").upper() or "the agent"
    ticket = out.get("ticket") or "the ticket"
    if out["answer"] == "refused start_unconfirmed":
        return CHECK.format(who, ticket)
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
    return f"Opened {_where(out.get('surface'))} for {who} on {ticket}. Receiver proof: its working state."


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


CONCORD_HANDOFF_FAILED = ("agent_ambiguous", "concord_refused")


def _data(reply):
    if reply.get("ok") is not True:
        reason = str(reply.get("reason") or "")
        raise OrchestratorError(reason if re.match(r"^[a-z_]{3,40}$", reason) else "gateway_failed")
    data = reply.get("data")
    if not isinstance(data, dict):
        raise OrchestratorError("gateway_bad_reply")
    return data
