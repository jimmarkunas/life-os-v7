#!/usr/bin/python3 -I
"""Keep the Honcho memory token alive. The Oracle MCP reads HONCHO_MEMORY_TOKEN (a Honcho JWT for the `personal`
workspace) from /etc/lifeos-buzz-mcp/config.env. Run daily (3:45 AM CT): with 30 days or fewer left it mints a 60-day
token, proves it on the live API, swaps only that config.env line atomically (mode 0600), restarts the MCP and checks
it answers 401 without credentials; if a step after the swap fails the old line is restored. Any failure sends one
Agent Inbox alert and exits non-zero. The token is never printed, logged or alerted. Stdlib only.
"""

import base64
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

CONFIG = "/etc/lifeos-buzz-mcp/config.env"
KEY = "HONCHO_MEMORY_TOKEN"
WORKSPACE = "personal"
PEER = "lifeos-memory"
LIFETIME = "60d"
# renew when this much or less is left: the token always has at least 30 days, so it never reaches its end
RENEW_WITHIN = 30 * 86400
MIN_NEW = 50 * 86400  # a freshly minted token must be good for at least this long
API = "http://127.0.0.1:8000"
MCP = "http://127.0.0.1:8787/mcp"
MCP_READY_TIMEOUT = 30
MCP_POLL_INTERVAL = 1
ALERT = "/opt/lifeos-buzz-mcp/current/bin/honcho-alert"
SERVICE = "lifeos-buzz-mcp"
MINT = [
    "docker",
    "exec",
    "honcho-api-1",
    "/app/.venv/bin/python",
    "scripts/generate_jwt.py",
    "--workspace",
    WORKSPACE,
    "--expires",
    LIFETIME,
    "--print-only",
]


def claims(token):
    try:
        part = token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except (IndexError, ValueError, AttributeError):
        return None


def read_token(path=CONFIG):
    with open(path) as handle:
        for line in handle:
            if line.startswith(KEY + "="):
                return line.split("=", 1)[1].strip().strip("\"'")
    return ""


def write_token(token, path=CONFIG):
    with open(path) as handle:
        lines = handle.read().splitlines()
    out, done = [], False
    for line in lines:
        if line.startswith(KEY + "="):
            out.append(f"{KEY}={token}")
            done = True
        else:
            out.append(line)
    if not done:
        out.append(f"{KEY}={token}")
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, os.stat(path).st_mode & 0o777)
    with os.fdopen(fd, "w") as handle:
        handle.write("\n".join(out) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)


def mint(run=subprocess.run):
    out = run(MINT, capture_output=True, text=True, timeout=60)
    token = (
        (out.stdout or "").strip().splitlines()[-1].strip()
        if out.returncode == 0 and (out.stdout or "").strip()
        else ""
    )
    c = claims(token)
    return token if c and c.get("w") == WORKSPACE and "exp" in c else ""


def answers(token, opener=urllib.request.urlopen):
    request = urllib.request.Request(
        f"{API}/v3/workspaces/{WORKSPACE}/conclusions/list?page=1&size=1",
        data=json.dumps({"filters": {"observer_id": PEER}}).encode(),
        method="POST",
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"},
    )
    try:
        with opener(request, timeout=20) as reply:
            return reply.status == 200
    except (urllib.error.URLError, OSError, ValueError):
        return False


def mcp_ok(run=subprocess.run, opener=urllib.request.urlopen, sleep=time.sleep, monotonic=time.monotonic):
    deadline = monotonic() + MCP_READY_TIMEOUT
    while True:
        remaining = deadline - monotonic()
        if remaining <= 0:
            return False
        try:
            active = run(["systemctl", "is-active", "--quiet", SERVICE], timeout=min(5, remaining)).returncode == 0
        except (OSError, subprocess.SubprocessError):
            active = False
        if active:
            remaining = deadline - monotonic()
            if remaining <= 0:
                return False
            try:
                request = urllib.request.Request(
                    MCP,
                    data=b'{"jsonrpc":"2.0","id":1,"method":"tools/list"}',
                    method="POST",
                    headers={"Content-Type": "application/json"},
                )
                opener(request, timeout=min(5, remaining))
                return False
            except urllib.error.HTTPError as err:
                if err.code == 401:
                    return True
            except (urllib.error.URLError, OSError):
                pass
        remaining = deadline - monotonic()
        if remaining <= 0:
            return False
        sleep(min(MCP_POLL_INTERVAL, remaining))


def invocation_id(run=subprocess.run):
    try:
        result = run(
            ["systemctl", "show", "--property=InvocationID", "--value", SERVICE],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    value = (result.stdout or "").strip()
    return value if result.returncode == 0 and value and value != "0" * 32 else ""


def restart_service(run=subprocess.run):
    try:
        return run(["systemctl", "restart", SERVICE], timeout=60).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def alert(why, run=subprocess.run):
    try:
        run(
            [
                ALERT,
                "send",
                "Honcho memory token renewal failed",
                why + " The current token keeps working until it ends; memory is untouched.",
                "--urgency",
                "Today",
            ],
            timeout=90,  # the alert command waits up to 60 s for the Inbox, so the caller waits longer
        )
    except (OSError, subprocess.SubprocessError):
        pass


def renew(
    now=None,
    path=CONFIG,
    run=subprocess.run,
    opener=urllib.request.urlopen,
    sleep=time.sleep,
    out=print,
    monotonic=time.monotonic,
):
    """-> 0 ok (renewed or not yet due), 1 failed (alert sent, old token in place)."""
    now = now if now is not None else time.time()
    old = read_token(path)
    c = claims(old)
    if not c or "exp" not in c:
        alert("The configured memory token is missing or unreadable.", run)
        out("token missing or unreadable")
        return 1
    left = int(c["exp"] - now)
    out(f"token days left: {left // 86400}")
    if left > RENEW_WITHIN:
        out("not due")
        return 0
    new = mint(run)
    nc = claims(new)
    if not new or nc["exp"] - now < MIN_NEW:
        alert("A new token could not be issued.", run)
        out("mint failed")
        return 1
    if not answers(new, opener):
        alert("The new token was not accepted by Honcho.", run)
        out("new token not accepted")
        return 1
    old_invocation = invocation_id(run)
    if not old_invocation:
        alert("The MCP restart identity could not be read; the token was not changed.", run)
        out("restart identity unavailable")
        return 1
    write_token(new, path)
    restarted = restart_service(run)
    new_invocation = invocation_id(run) if restarted else ""
    if (
        not restarted
        or not new_invocation
        or new_invocation == old_invocation
        or not mcp_ok(run, opener, sleep, monotonic)
    ):
        write_token(old, path)
        restored = restart_service(run)
        mcp_ok(run, opener, sleep, monotonic)  # the alert goes through the MCP: wait until it answers, then send anyway
        alert("The MCP restart was not verified with the new token; the old token was put back.", run)
        out("rolled back" if restored else "rolled back; service restart failed")
        return 1
    out(f"renewed: new token days left: {int(nc['exp'] - now) // 86400}")
    return 0


if __name__ == "__main__":
    sys.exit(renew())
