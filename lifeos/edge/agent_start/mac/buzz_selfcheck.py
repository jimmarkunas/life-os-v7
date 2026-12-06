"""Start-of-session Buzz self-check: prints ONE line, OK or MISSING <the exact thing>. It reads the capabilities of the client's own
credential through the same Mac bridge the MCP server uses and posts nothing. Stdlib only; the secret never leaves the bridge's Keychain read.

  python3 -I buzz_selfcheck.py [--credential mac-claude-code|codex]    (default: mac-claude-code)
"""

import argparse
import importlib.util
import json
import os
import pathlib
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
COMMUNITY = "buzz-production"
OLD = "pilot"  # LIFE-1238: a gateway release that predates the rename still says this
CALL = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "buzz_capabilities", "arguments": {}}}


def load_bridge():
    """The stdio bridge installed beside this file (or, in a checkout, tools/)."""
    for path in (HERE / "lifeos_mcp_stdio.py", HERE.parents[3] / "tools" / "lifeos_mcp_stdio.py"):
        if path.is_file():
            spec = importlib.util.spec_from_file_location("lifeos_mcp_stdio", path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            return module
    return None


def capabilities(bridge, credential, run=subprocess.run):
    """-> (data, None) or (None, the exact missing item)."""
    if bridge is None:
        return (
            None,
            "lifeos_mcp_stdio.py next to buzz_selfcheck.py (sh tools/install_agent_start.sh, then the stdio bridge install)",
        )
    try:
        token = bridge.keychain_secret(credential)
    except SystemExit:
        return None, f"Keychain item lifeos-mcp-{credential} (service lifeos-mcp-{credential}, account lifeos-mcp)"

    def bounded(*args, **kwargs):
        return run(*args, **{**kwargs, "timeout": 20})

    reply = bridge.relay_line(json.dumps(CALL), token, f"/tmp/lm-selfcheck-{os.getuid()}-%C", run=bounded)
    try:
        body = json.loads(reply or "")
        if "error" in body:
            return None, "the Oracle Buzz MCP (ssh opc@lifeos-edge-01 to 127.0.0.1:8787) did not answer"
        text = json.loads(body["result"]["content"][0]["text"])
        if body["result"].get("isError") or text.get("ok") is not True:
            return None, f"buzz_capabilities refused: {str(text.get('error') or 'unknown')[:40]}"
        return text["data"], None
    except (ValueError, KeyError, IndexError, TypeError):
        return None, "a readable buzz_capabilities answer"


def verdict(data, credential):
    held = sorted((data.get("identity") or {}).get("communities") or {})
    community = OLD if COMMUNITY not in held and OLD in held else COMMUNITY
    if community not in held:
        return f"MISSING community {community} for credential {credential} (it holds: {', '.join(held) or 'none'})"
    message = (data.get("publish") or {}).get("message") or {}
    if not message.get("available"):
        return f"MISSING write on {community}: {message.get('reason') or 'operation message unavailable'}"
    channels = (data.get("writable_channels") or {}).get(community) or []
    if not channels:
        return f"MISSING a writable {community} channel for credential {credential}"
    return f"OK Buzz {community} writable as {(data.get('identity') or {}).get('client')} ({len(channels)} channels): post with buzz_publish, operation message, community {community}"


def main(argv=None, bridge=None, out=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--credential", default="mac-claude-code")
    args = ap.parse_args(argv)
    data, missing = capabilities(bridge or load_bridge(), args.credential)
    (out or sys.stdout).write((f"MISSING {missing}" if missing else verdict(data, args.credential)) + "\n")
    return 1 if missing or not verdict(data, args.credential).startswith("OK") else 0


if __name__ == "__main__":
    sys.exit(main())
