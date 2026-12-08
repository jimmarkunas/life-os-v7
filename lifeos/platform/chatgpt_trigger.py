"""The governed chatgpt_trigger operation: an agent starts or continues a ChatGPT Workspace Agent conversation.

One POST to the Workspace Agents trigger endpoint (`POST /v1/workspace_agents/{id}/trigger`, bearer access token). The
`case` (a ticket key) becomes the `conversation_key`, so every message for one case continues one ChatGPT conversation.
The sender is taken ONLY from the server (`_client`), never from a field. Fixed reasons only: the token and the agent id
are never logged, returned or put in an error. The endpoint spends the workspace's credits, so a rolling cap stops a
looping agent. The answer of the ChatGPT agent is not readable through the API; it replies through Buzz or agent_dispatch.
Off until both the token and the agent id are placed."""

import json
import re
import time
import urllib.error
import urllib.request
from urllib.parse import urlparse

from lifeos.platform.agent_directory import SECRET

HOST = "https://api.chatgpt.com"
CASE = re.compile(r"^[A-Za-z][A-Za-z0-9_.:-]{1,63}$")
KEY = re.compile(r"^[A-Za-z0-9_.:-]{8,64}$")
AGENT = re.compile(r"^agtch_[A-Za-z0-9_-]{4,80}$")
TOKEN = re.compile(r"^[A-Za-z0-9._~+/=-]{16,600}$")
MAX_TEXT, TIMEOUT, CAP, WINDOW = 4000, 15, 20, 3600
REASONS = {
    401: "chatgpt_auth_refused",
    403: "chatgpt_auth_refused",
    404: "chatgpt_agent_not_found",
    409: "chatgpt_conflict",
}
OPS = {
    "chatgpt_trigger": (
        "Start or continue the ChatGPT Workspace Agent conversation for one case: case (a ticket key; the same case always continues the same conversation), text (4,000 characters at most, never a secret) and idempotency_key (a retry with the same key never triggers twice). The sender is your verified client. Returns the conversation link and a run id. The agent's answer cannot be read here: it replies through Buzz (recipient claude-code, your case) or agent_dispatch. Each call spends workspace credits and the service allows 20 an hour.",
        {"case": ("str", True), "text": ("str", True), "idempotency_key": ("str", True)},
    )
}


class TriggerError(ValueError):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


class _Straight(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # the bearer token never follows a redirect


def post(url, headers, body, timeout=TIMEOUT):
    """-> (status, parsed JSON or {}); a network failure is status 0."""
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.build_opener(_Straight).open(request, timeout=timeout) as reply:
            status, raw = reply.status, reply.read(65536)
    except urllib.error.HTTPError as error:
        status, raw = error.code, b""
    except (urllib.error.URLError, OSError, ValueError):
        return 0, {}
    try:
        data = json.loads(raw) if raw else {}
    except ValueError:
        data = {}
    return status, data if isinstance(data, dict) else {}


def _under_cap(state, now):
    sent = [t for t in state.setdefault("sent", []) if now - t < WINDOW]
    state["sent"] = sent
    return len(sent) < CAP


def _link(value):
    if isinstance(value, str):
        parts = urlparse(value)
        if parts.scheme == "https" and parts.hostname in ("chatgpt.com", "www.chatgpt.com") and len(value) <= 300:
            return value
    return None


def run(op, args, state):
    config = state.get("config")
    if not config:
        raise TriggerError("not_configured")
    case, text, key = args.get("case"), args.get("text"), args.get("idempotency_key")
    if not (isinstance(case, str) and CASE.match(case) and isinstance(key, str) and KEY.match(key)):
        raise TriggerError("bad_argument")
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT:
        raise TriggerError("bad_argument")
    if SECRET.search(text):
        raise TriggerError("content_has_secret")
    now = (state.get("clock") or time.time)()
    if not _under_cap(state, now):
        raise TriggerError("rate_limited")
    sender = str(args.get("_client") or "unknown")[:40]
    body = json.dumps({"input": f"[{case}] from {sender}: {text.strip()}", "conversation_key": case}).encode()
    headers = {
        "Authorization": f"Bearer {config['token']}",
        "Content-Type": "application/json",
        "Idempotency-Key": key,
        "OpenAI-Beta": "workspace_agent_runs=v1",
    }
    state["sent"].append(now)
    status, data = (state.get("post") or post)(f"{HOST}/v1/workspace_agents/{config['agent']}/trigger", headers, body)
    if status != 202:
        raise TriggerError(REASONS.get(status, "rate_limited" if status == 429 else "chatgpt_unavailable"))
    run_id = data.get("agent_trigger_run_id")
    return {
        "service": "chatgpt",
        "outcome": "triggered",
        "case": case,
        "conversation_url": _link(data.get("conversation_url")),
        "run_id": run_id if isinstance(run_id, str) and re.match(r"^[A-Za-z0-9_-]{1,80}$", run_id) else None,
    }


def route(op, args, tenant):
    return "personal", "write", "chatgpt-trigger", "buzz"  # agent-to-agent traffic: the policy service Buzz


def wire(environ, state):
    """Unset until both CHATGPT_AGENT_TOKEN and CHATGPT_AGENT_TRIGGER_ID are placed."""
    token, agent = (
        (environ.get("CHATGPT_AGENT_TOKEN") or "").strip(),
        (environ.get("CHATGPT_AGENT_TRIGGER_ID") or "").strip(),
    )
    state["config"] = {"token": token, "agent": agent} if TOKEN.match(token) and AGENT.match(agent) else None
