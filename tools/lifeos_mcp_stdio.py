"""stdio MCP bridge from a Mac client (Codex) to the Oracle LIFE OS MCP.

  python3 tools/lifeos_mcp_stdio.py --credential codex

At start it reads the client's scoped credential from the Mac Keychain (service `lifeos-mcp-<id>`, account
`lifeos-mcp`). Each newline-delimited JSON-RPC message from stdin is posted to the service on Oracle's loopback
(`127.0.0.1:8787/mcp`) by running curl on the host over ssh, because the `opc` key refuses port forwarding
(`no-port-forwarding`), so an `ssh -L` tunnel is not available. One multiplexed ssh connection is reused. The bearer
header travels on stdin and reaches curl through a file descriptor, so the credential is never on a command line on
either machine, never printed and never logged. Each reply is written as one line to stdout; notifications (no id)
get no reply. Stdlib only."""

import argparse
import base64
import hashlib
import hmac
import json
import os
import secrets
import shlex
import subprocess
import sys
import time

HOST = "opc@lifeos-edge-01"
URL = "http://127.0.0.1:8787/mcp"
# Remote side: the header lines come first on stdin, up to an empty line; the rest is the body. The headers reach curl on fd 3 (not argv).
REMOTE = (
    'H=; while IFS= read -r L && [ -n "$L" ]; do H="${H:+$H\n}$L"; done; exec 3<<HDR\n$H\nHDR\n'
    f"curl -s -X POST {URL} -H @/dev/fd/3 -H 'Content-Type: application/json' "
    "-H 'Accept: application/json, text/event-stream' --data-binary @-"
)


# A signed window claim. Each tools/call carries params._meta.lifeos_window: this process's id and start time, a time, a nonce and an HMAC
# over them and the request, keyed by the bearer credential this client already holds. The gateway checks it with that same credential; which window this is
# is decided later by the Mac's own process table, never by anything written here. Same canonical form as lifeos/platform/window_assertion.py (a test keeps them equal).
WINDOW_KEY = "lifeos_window"


def _canonical(message):
    body = json.loads(json.dumps(message))
    meta = (body.get("params") or {}).get("_meta")
    if isinstance(meta, dict):
        meta.pop(WINDOW_KEY, None)
        if not meta:
            body["params"].pop("_meta")
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def process_start(pid, run=subprocess.run):
    """-> this process's start time as ps prints it, spaces as underscores, or None."""
    try:
        out = run(["/bin/ps", "-o", "lstart=", "-p", str(pid)], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return None
    text = "_".join(out.stdout.split()) if out.returncode == 0 else ""
    return text or None


def make_signer(token, credential, pid, start, clock=time.time, nonce=lambda: secrets.token_hex(16)):
    """-> sign(message) -> the assertion for that message (the message is hashed without any assertion on it)."""

    def sign(message):
        ts, n = int(clock()), nonce()
        digest = hashlib.sha256(_canonical(message).encode()).hexdigest()
        text = "\n".join(("lifeos-window-v1", credential, str(pid), start, str(ts), n, digest))
        sig = hmac.new(token.encode(), text.encode(), hashlib.sha256).hexdigest()
        return {"v": 1, "pid": pid, "start": start, "ts": ts, "nonce": n, "sig": sig}

    return sign


def keychain_secret(credential, run=subprocess.run):
    out = run(
        ["security", "find-generic-password", "-s", f"lifeos-mcp-{credential}", "-a", "lifeos-mcp", "-w"],
        capture_output=True,
        text=True,
    )
    if out.returncode != 0 or not out.stdout.strip():
        raise SystemExit(f"no Keychain item lifeos-mcp-{credential}")
    secret = out.stdout.strip()
    return secret if secret.startswith("lm1.") else f"lm1.{credential}.{secret}"


def protocol_headers(msg):
    """-> the header lines a newer MCP client's HTTP transport would send for this message. Such a client names its protocol version inside each request
    (`params._meta`), and the server wants the same version, the method and the tool name as headers; stdio has no headers, so they are made here
    from the message, whatever version it names. An older client names none and gets none."""
    params = msg.get("params") if isinstance(msg, dict) else None
    meta = params.get("_meta") if isinstance(params, dict) else None
    version = meta.get("io.modelcontextprotocol/protocolVersion") if isinstance(meta, dict) else None
    if not isinstance(version, str):
        return []

    def safe(text):  # one header line whatever the text holds: plain visible ASCII, else the protocol's own base64 form
        if text and text == text.strip() and all(" " <= c <= "~" for c in text) and not text.startswith("=?"):
            return text
        return "=?base64?" + base64.b64encode(text.encode()).decode() + "?="

    named = [("MCP-Protocol-Version", version), ("Mcp-Method", msg.get("method")), ("Mcp-Name", params.get("name"))]
    return [f"{key}: {safe(value)}" for key, value in named if isinstance(value, str)]


def ssh_argv(control_path):
    return [
        "/usr/bin/ssh",  # by path: a Codex window puts the guarded `ssh` shim first on PATH, which refuses the connection-sharing options below
        "-o",
        "BatchMode=yes",
        "-o",
        "ControlMaster=auto",
        "-o",
        f"ControlPath={control_path}",
        "-o",
        "ControlPersist=120",
        HOST,
        "bash -c " + shlex.quote(REMOTE),
    ]


def relay_line(line, token, control_path, run=subprocess.run, signer=None):
    """-> the reply line for one JSON-RPC message, or None for a notification or a blank line."""
    line = line.strip()
    if not line:
        return None
    try:
        msg = json.loads(line)
    except ValueError:
        return json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}})
    if signer is not None and msg.get("method") == "tools/call" and isinstance(msg.get("params"), dict):
        signed = json.loads(line)
        signed["params"].setdefault("_meta", {})[WINDOW_KEY] = signer(msg)
        line = json.dumps(signed)
    try:
        out = run(
            ssh_argv(control_path),
            input="\n".join([f"Authorization: Bearer {token}", *protocol_headers(msg), "", line]),
            capture_output=True,
            text=True,
            timeout=90,
        )
        body = out.stdout.strip() if out.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        body = ""
    if "id" not in msg:
        return None
    if not body:
        return json.dumps(
            {"jsonrpc": "2.0", "id": msg.get("id"), "error": {"code": -32000, "message": "lifeos_mcp_unreachable"}}
        )
    try:
        json.loads(body)
    except ValueError:
        return json.dumps({"jsonrpc": "2.0", "id": msg.get("id"), "error": {"code": -32000, "message": body[:200]}})
    return body.replace("\n", " ")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--credential", required=True)
    args = ap.parse_args(argv)
    token = keychain_secret(args.credential)
    start = process_start(os.getpid())
    signer = (
        make_signer(token, args.credential, os.getpid(), start) if start else None
    )  # no start time: no claim, nothing else changes
    control = f"/tmp/lm-{args.credential}-%C"  # short: a unix socket path is capped at 104 bytes on macOS
    for line in sys.stdin:
        reply = relay_line(line, token, control, signer=signer)
        if reply is not None:
            sys.stdout.write(reply + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
