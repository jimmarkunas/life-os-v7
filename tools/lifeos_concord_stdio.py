#!/usr/bin/python3 -I
"""Mac stdio wrapper for the Concord server on Oracle.

  python3 -I ~/.lifeos/bin/lifeos_concord_stdio.py

Runs the same ssh command every window ran before (opc@lifeos-edge-01, sudo -u concord, concord-mcp, now the Oracle guard in front of it) and passes
every JSON-RPC line through, except a `tools/call` of start_work, update_work, transfer_work or finish_work: its `agent_id` is set to THIS window's
own Concord id, which the Mac derives from its own process table (`agent_sessions.py concord-self`, never typed and never taken from the call). A window
passes nothing; an `agent_id` it does pass that differs from its own id is refused here and never sent. When the id cannot be derived the writers are
refused with the reason, and the reads (inspect_work) still work. Stdlib only."""

import hashlib
import json
import os
import re
import subprocess
import sys
import threading

HOME = os.path.expanduser("~")
HELPER = os.path.join(HOME, ".lifeos", "bin", "agent_sessions.py")
SSH = "/usr/bin/ssh"
REMOTE = [
    "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=2",
    "opc@lifeos-edge-01", "sudo", "-u", "concord", "env", "HOME=/home/concord", "CONCORD_REPO_ROOT=/home/concord/life-os-v7",
    "CONCORD_TELEMETRY_DISABLED=1", "DO_NOT_TRACK=1", "/home/concord/.npm-global/bin/concord-mcp",
]  # fmt: skip
WRITERS = ("start_work", "update_work", "transfer_work", "finish_work")
OWN_ID = re.compile(r"^(?:claude-code|codex):[0-9a-f]{8}$")


def own_id(run=subprocess.run, pid=None, env=None):
    """-> (id, reason): this client's window's Concord id from the Mac's process table, else a Codex caller's own CODEX_THREAD_ID
    (a Codex app-server hosts several threads, so its process table cannot say which). (None, why) when neither says."""
    pid = pid or os.getpid()
    env = os.environ if env is None else env
    why = "no registered window owns this process"
    try:
        out = run(
            ["/usr/bin/python3", "-I", HELPER, "concord-self", str(pid)], capture_output=True, text=True, timeout=10
        ).stdout.strip()
        if OWN_ID.fullmatch(out):
            return out, ""
        why = out or why
    except (OSError, subprocess.TimeoutExpired):
        why = "the Mac helper did not answer"
    sid = (
        env.get("CODEX_THREAD_ID") or ""
    ).strip()  # a Claude window's own session id can be stale (inherited), so only the process table names one
    if sid:
        return "codex:" + hashlib.sha256(sid.encode()).hexdigest()[:8], ""
    return None, why


def rewrite(message, mine):
    """-> (message to send or None, error reply or None) for one client line."""
    if not isinstance(message, dict) or message.get("method") != "tools/call":
        return message, None
    params = message.get("params") or {}
    if params.get("name") not in WRITERS:
        return message, None
    args = dict(params.get("arguments") or {})
    given = args.get("agent_id")

    def error(text):
        return None, {
            "jsonrpc": "2.0",
            "id": message.get("id"),
            "result": {"content": [{"type": "text", "text": text}], "isError": True},
        }

    if mine[0] is None:
        return error(
            f"Concord cannot tell which session this window is ({mine[1]}); run `sh tools/agent_name.sh --register`, then reconnect."
        )
    if given not in (None, "", mine[0]):
        return error(
            f"agent_id {given!r} is not this window's own Concord id ({mine[0]}); pass nothing and the wrapper fills it in."
        )
    args["agent_id"] = mine[0]
    return {**message, "params": {**params, "arguments": args}}, None


def refreshed(mine, message, ask=None):
    """-> this window's id: a wrapper that started before its window was named (a restart) asks again at the next write, so no /mcp reconnect is needed."""
    if mine[0] is None and (message.get("params") or {}).get("name") in WRITERS:
        return (ask or own_id)()
    return mine


def main():
    mine = own_id()
    child = subprocess.Popen([SSH, *REMOTE], stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0)
    lock = threading.Lock()

    def emit(raw):
        with lock:
            sys.stdout.buffer.write(raw)
            sys.stdout.buffer.flush()

    def pump():
        for line in child.stdout:
            emit(line)

    t = threading.Thread(target=pump, daemon=True)
    t.start()
    try:
        for raw in sys.stdin.buffer:
            try:
                message = json.loads(raw)
            except ValueError:
                message = None
            if isinstance(message, dict):
                mine = refreshed(mine, message)
                sent, err = rewrite(message, mine)
                if err:
                    emit((json.dumps(err) + "\n").encode())
                    continue
                raw = (json.dumps(sent) + "\n").encode()
            child.stdin.write(raw)
    except (BrokenPipeError, OSError):
        pass
    finally:
        try:
            child.stdin.close()
        except OSError:
            pass
    code = child.wait()
    t.join(5)
    return code


if __name__ == "__main__":
    sys.exit(main())
