#!/usr/bin/python3 -I
"""Mac stdio wrapper for the Concord server on Oracle.

  python3 -I ~/.lifeos/bin/lifeos_concord_stdio.py

Runs the ssh command every window ran before (opc@lifeos-edge-01, sudo -u concord, concord-mcp) and passes every JSON-RPC line through in both
directions, with one addition (LIFE-1294): a start_work, update_work, transfer_work or finish_work that carries no `agent_id` gets this window's own plain name
from the Mac registry (`agent_sessions.py whoami`), or `window-<pid>` when the window has no name, so Concord can tell windows apart and warn on file overlap.
An `agent_id` the caller passes is kept; nothing is ever refused. Stdlib only."""

import json
import os
import re
import subprocess
import sys
import threading

HELPER = os.path.join(os.path.expanduser("~"), ".lifeos", "bin", "agent_sessions.py")
WRITERS = ("start_work", "update_work", "transfer_work", "finish_work")
SSH = "/usr/bin/ssh"
REMOTE = [
    "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=2",
    "opc@lifeos-edge-01", "sudo", "-u", "concord", "env", "HOME=/home/concord", "CONCORD_REPO_ROOT=/home/concord/life-os-v7",
    "CONCORD_TELEMETRY_DISABLED=1", "DO_NOT_TRACK=1", "/home/concord/.npm-global/bin/concord-mcp",
]  # fmt: skip


UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
THREAD_KEYS = ("thread_id", "threadid", "session_id", "sessionid")


def thread_in(value, depth=0):
    """A Codex chat id found in a call's `_meta` (Codex tells an MCP server which chat a call is from there; the server's own environment has none), else ''."""
    if depth > 4:
        return ""
    if isinstance(value, str) and value[:1] == "{":
        try:
            value = json.loads(value)
        except ValueError:
            return ""
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(item, str) and key.lower() in THREAD_KEYS and UUID.fullmatch(item):
                return item
        for item in value.values():
            found = thread_in(item, depth + 1)
            if found:
                return found
    return ""


def own_name(thread=""):
    """This window's registry name (asked at each write, so a window named later is found), else window-<pid of its parent>. A Codex chat is named by its
    chat id: from the call's `_meta` (`thread`), else the environment."""
    pids, pid = [], os.getpid()
    while pid > 1 and len(pids) < 25:
        pids.append(str(pid))
        pid = int(
            subprocess.run(["/bin/ps", "-o", "ppid=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
            or 0
        )
    try:
        run = subprocess.run(
            ["/usr/bin/python3", "-I", HELPER, "whoami", ",".join(pids), thread or os.environ.get("CODEX_THREAD_ID", "")],
            capture_output=True, text=True, timeout=10,
        )  # fmt: skip
        name = run.stdout.strip().lower()
    except (OSError, subprocess.TimeoutExpired):
        name = ""
    return name or "window-" + str(os.getppid())


def with_id(raw):
    """One client line -> the same line, with this window's name as agent_id when it is a writer call that passes none."""
    try:
        message = json.loads(raw)
        params = message["params"]
        args = params.get("arguments") or {}
        if message["method"] != "tools/call" or params["name"] not in WRITERS or args.get("agent_id"):
            return raw
        params["arguments"] = {**args, "agent_id": own_name(thread_in(params.get("_meta")))}
        return (json.dumps(message) + "\n").encode()
    except (ValueError, KeyError, TypeError, AttributeError, OSError):
        return raw


def main():
    child = subprocess.Popen([SSH, *REMOTE], stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0)

    def pump():
        for line in child.stdout:
            sys.stdout.buffer.write(line)
            sys.stdout.buffer.flush()

    pumper = threading.Thread(target=pump, daemon=True)
    pumper.start()
    try:
        for raw in sys.stdin.buffer:
            child.stdin.write(with_id(raw))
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
