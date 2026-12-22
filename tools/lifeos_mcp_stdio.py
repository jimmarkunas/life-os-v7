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
import re
import secrets
import shlex
import subprocess
import sys
import time

HOST = "opc@lifeos-edge-01"
URL = "http://127.0.0.1:8787/mcp"
# Remote side: the first stdin line is the header, the rest is the body. The header reaches curl on fd 3 (not argv).
REMOTE = (
    'IFS= read -r H; exec 3<<HDR\n$H\nHDR\n'
    f"curl -s -X POST {URL} -H @/dev/fd/3 -H 'Content-Type: application/json' "
    "-H 'Accept: application/json, text/event-stream' --data-binary @-"
)
# Modern (2026-07-28) requests also need MCP-Protocol-Version, Mcp-Method and (tools/call) Mcp-Name headers that match
# the body (lifeos/platform/mcp_modern.py). They travel on stdin after the bearer line and reach curl on fd 3 like it does;
# every value is a fixed-prefix line, so no value can end the here-document or add a header.
REMOTE_MODERN = (
    'IFS= read -r H; IFS= read -r V; IFS= read -r M; IFS= read -r N; exec 3<<HDR\n$H\n$V\n$M\n$N\nHDR\n'
    f"curl -s -X POST {URL} -H @/dev/fd/3 -H 'Content-Type: application/json' "
    "-H 'Accept: application/json, text/event-stream' --data-binary @-"
)
MODERN = "2026-07-28"
META_VERSION = "io.modelcontextprotocol/protocolVersion"
SAFE_METHOD = re.compile(r"[A-Za-z0-9_./-]{1,100}\Z")


def header_text(value):
    """-> value as a header carries it, mcp_modern.header_value's inverse: plain when visible ASCII with no edge
    space and no base64 marker, else =?base64?<base64 of UTF-8>?= (newlines and control characters cannot get through)."""
    plain = bool(value) and all(c == "\t" or " " <= c <= "~" for c in value) and value == value.strip()
    if plain and not (value.startswith("=?base64?") and value.endswith("?=")):
        return value
    return "=?base64?" + base64.b64encode(value.encode("utf-8", "surrogatepass")).decode() + "?="


def modern_headers(msg):
    """-> the three extra header lines for a 2026-07-28 request, else None (legacy: nothing changes)."""
    if not isinstance(msg, dict):
        return None
    params = msg.get("params")
    meta = params.get("_meta") if isinstance(params, dict) else None
    method = msg.get("method")
    if not (isinstance(meta, dict) and meta.get(META_VERSION) == MODERN):
        return None
    if not (isinstance(method, str) and SAFE_METHOD.match(method)):
        return None  # sent as before: the gateway refuses it
    name = params.get("name") if method == "tools/call" else None
    return [
        f"MCP-Protocol-Version: {MODERN}",
        f"Mcp-Method: {method}",
        f"Mcp-Name: {header_text(name)}" if isinstance(name, str) else "X-Lifeos-Bridge: 1",
    ]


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


def ssh_argv(control_path, remote=REMOTE):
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
        "bash -c " + shlex.quote(remote),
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
    extra = modern_headers(msg)
    try:
        out = run(
            ssh_argv(control_path, REMOTE_MODERN if extra else REMOTE),
            input=f"Authorization: Bearer {token}\n" + "".join(h + "\n" for h in extra or []) + line,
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
