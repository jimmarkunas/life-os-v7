"""Start an offline agent's session on Jim's Mac with ONE fixed ssh call (stdlib only).

The gateway holds one restricted key; the Mac's `authorized_keys` line forces the command `start-agent`, so the key can run nothing else and
the three words sent here (agent, ticket, dispatch key) are the whole request. The dispatch text travels on stdin as untrusted data. The host
key is pinned in a known-hosts file, never learned. Nothing here retries, schedules or polls; every answer is a fixed word."""

import re
import subprocess

AGENTS = ("oc", "mc01", "mc02", "codex")
TICKET = re.compile(r"^LIFE-[0-9]{1,6}$")
KEY = re.compile(r"^[A-Za-z0-9_.:@-]{1,128}$")
HOST = re.compile(r"^[A-Za-z0-9.-]{1,80}$")
USER = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")
SSH = "/usr/bin/ssh"
WAIT = 12
REFUSED = {3: "session_live"}
FAILED = {4: "start_disabled", 5: "no_sign_in", 6: "session_exited"}  # not started: the inbox item follows


def make(environ, run=subprocess.run):
    """-> starter(agent, ticket, key, text) -> {"state": "started" | "refused" | "failed", "reason"?}, or None when the host, user, key or pinned host key is not placed."""
    host = str(environ.get("AGENT_START_HOST") or "").strip()
    user = str(environ.get("AGENT_START_USER") or "").strip()
    known = str(environ.get("AGENT_START_KNOWN_HOSTS") or "").strip()
    directory = str(environ.get("CREDENTIALS_DIRECTORY") or "").strip()
    if not (HOST.match(host) and USER.match(user) and known.startswith("/") and directory.startswith("/")):
        return None
    identity = directory.rstrip("/") + "/agent_start_key"

    def starter(agent, ticket, key, text):
        if agent not in AGENTS or not TICKET.match(ticket) or not KEY.match(key):
            return {"state": "failed", "reason": "invalid_argument"}
        argv = [
            SSH,
            "-F",
            "/dev/null",
            "-i",
            identity,
            "-o",
            "IdentitiesOnly=yes",
            "-o",
            "BatchMode=yes",
            "-o",
            "StrictHostKeyChecking=yes",
            "-o",
            "UserKnownHostsFile=" + known,
            "-o",
            "ConnectTimeout=6",
            "-o",
            "LogLevel=ERROR",
            f"{user}@{host}",
            f"{agent} {ticket} {key}",
        ]
        try:
            done = run(argv, input=str(text or "")[:4000].encode(), capture_output=True, timeout=WAIT, check=False)
        except subprocess.TimeoutExpired:
            return {"state": "failed", "reason": "ssh_timeout"}
        except OSError:
            return {"state": "failed", "reason": "ssh_unavailable"}
        if done.returncode == 0:
            return {"state": "started"}
        if done.returncode in REFUSED:
            return {"state": "refused", "reason": REFUSED[done.returncode]}
        return {"state": "failed", "reason": FAILED.get(done.returncode, "ssh_failed")}

    return starter
