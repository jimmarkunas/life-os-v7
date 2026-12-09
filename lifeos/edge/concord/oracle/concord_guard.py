#!/usr/bin/python3 -I
"""Concord id guard on Oracle: installed as `concord-mcp` in front of the real binary
(`concord-mcp.real`). Every window reaches Concord by running that command over ssh, so this is the one place a claim-changing call
can be refused. It passes every JSON-RPC line through unchanged except a `tools/call` of start_work, update_work, transfer_work or
finish_work whose `agent_id` is missing or is not a session's own Concord id (`claude-code:<8 hex>` or `codex:<8 hex>`), an orchestrator
identity (`orchestrator-<name>`) or `human:jim`: that call is answered here with an error naming the fix and never reaches Concord.
A server-side caller that sets CONCORD_AGENT_ID (the gateway, the Orca room) is held to the same list, once, at start.
Stdlib only; one child; exits with it."""

import json
import os
import re
import subprocess
import sys
import threading

REAL = os.environ.get("CONCORD_REAL", "/home/concord/.npm-global/bin/concord-mcp.real")
WRITERS = ("start_work", "update_work", "transfer_work", "finish_work")
ALLOWED = re.compile(r"^(?:(?:claude-code|codex):[0-9a-f]{8}|orchestrator-[a-z][a-z-]*|human:jim)$")
FIX = (
    "Concord refuses this call: agent_id must be your session's own Concord id (claude-code:<8 hex> or codex:<8 hex>), "
    "never a window name and never missing. Run `sh tools/agent_name.sh --concord-id` for it; a window started with the "
    "LIFE OS Concord wrapper (lifeos_concord_stdio.py) fills it in for you."
)


def refusal(message):
    """-> the error reply for a tools/call, or None when it passes. A refused call never reaches Concord."""
    if message.get("method") != "tools/call":
        return None
    params = message.get("params") or {}
    if params.get("name") not in WRITERS:
        return None
    given = (params.get("arguments") or {}).get("agent_id")
    if isinstance(given, str) and ALLOWED.fullmatch(given):
        return None
    why = "agent_id is missing" if not given else f"agent_id {given!r} is not a session id"
    return {
        "jsonrpc": "2.0",
        "id": message.get("id"),
        "result": {"content": [{"type": "text", "text": f"{why}. {FIX}"}], "isError": True},
    }


def main():
    env_id = os.environ.get("CONCORD_AGENT_ID")
    if env_id is not None and not ALLOWED.fullmatch(env_id):
        sys.stderr.write(f"concord_guard: CONCORD_AGENT_ID {env_id!r} is not a session id\n")
        return 2
    child = subprocess.Popen([REAL], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=sys.stderr, bufsize=0)
    out_lock = threading.Lock()

    def emit(raw):
        with out_lock:
            sys.stdout.buffer.write(raw)
            sys.stdout.buffer.flush()

    def pump():
        for line in child.stdout:
            emit(line)

    pumper = threading.Thread(target=pump, daemon=True)
    pumper.start()

    def reply(doc):
        emit((json.dumps(doc) + "\n").encode())

    try:
        for raw in sys.stdin.buffer:
            try:
                message = json.loads(raw)
            except ValueError:
                message = None
            refused = refusal(message) if isinstance(message, dict) and env_id is None else None
            if refused:
                reply(refused)
                continue
            child.stdin.write(raw)
    except (BrokenPipeError, OSError):
        pass
    finally:
        try:
            child.stdin.close()
        except OSError:
            pass
    code = child.wait()
    pumper.join(5)
    return code


if __name__ == "__main__":
    sys.exit(main())
