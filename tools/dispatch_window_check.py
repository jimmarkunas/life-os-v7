"""LIFE-1333 (Jim, Dec 16 2026, Jira comment 19146): the dispatch check. Sends ONE read-only task to every live Orca and VS Code window through the
real gateway (agent_dispatch as this Mac's mac-claude-code credential, the same route Chat uses) and passes only if each window starts work:
the dispatch answers started, or a held task's window later answers working or replied for that dispatch key (agent_reply). Prints one line per
window and a verdict; exit 0 only when every window started.

  python3 tools/dispatch_window_check.py --ticket LIFE-1333 [--list] [--hold-minutes 25] [--requester chat-cl1]

--list prints the windows it would send to and sends nothing. Every call goes through the stdio bridge (tools/lifeos_mcp_stdio.py, or the copy
in ~/.lifeos/bin), whose secret stays in the Keychain. Canon citations are read live with source_read, never written here.
"""

import argparse
import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
SURFACES = ("orca", "vscode")
TEXT = (
    "Dispatch check for {ticket} (Jim's approval: Jira comment 19146). Read-only: change no file, make no commit, push, PR, Jira comment, grant or "
    "release. Do exactly this: run `sh tools/agent_name.sh` and `git branch --show-current` in the checkout this message names (or your current "
    "folder if it names none), then answer in one line: your window name, that checkout's path and its branch. The requester is {requester}. Then stop."
)


def load_bridge():
    for path in (pathlib.Path.home() / ".lifeos" / "bin" / "lifeos_mcp_stdio.py", HERE / "lifeos_mcp_stdio.py"):
        if path.is_file():
            spec = importlib.util.spec_from_file_location("lifeos_mcp_stdio", path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            return module
    raise SystemExit("no stdio bridge (tools/lifeos_mcp_stdio.py)")


class Gateway:
    def __init__(self, bridge, credential):
        self.bridge, self.token, self.n = bridge, bridge.keychain_secret(credential), 0

    def call(self, tool, operation, arguments, wait=120):
        """-> (ok, data or error dict) from one buzz_read / buzz_publish call."""
        self.n += 1
        line = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": self.n,
                "method": "tools/call",
                "params": {"name": tool, "arguments": {"operation": operation, "arguments": arguments}},
            }
        )

        def bounded(*args, **kwargs):
            return subprocess.run(*args, **{**kwargs, "timeout": wait})

        reply = self.bridge.relay_line(line, self.token, f"/tmp/lm-wcheck-{os.getuid()}-%C", run=bounded)
        try:
            body = json.loads(reply or "")
            text = json.loads(body["result"]["content"][0]["text"])
        except (ValueError, KeyError, IndexError, TypeError):
            return False, {"error": "unreadable_answer"}
        return (text.get("ok") is True, text.get("data") if text.get("ok") is True else text)


def windows(gw):
    ok, data = gw.call("buzz_read", "agent_sessions", {})
    if not ok:
        raise SystemExit(f"agent_sessions refused: {data.get('error')}")
    return [r for r in data.get("sessions") or [] if r.get("surface") in SURFACES]


def read_for(row):
    """-> (source_read arguments, the revision field to cite) for one required citation row."""
    url = row.get("url") or ""
    if "github.com/" in url and "/blob/" in url:
        return {"source": "github", "path": url.split("/blob/", 1)[1].split("/", 1)[1], "max_chars": 200}, "blob_sha"
    if "github.com/" in url:  # the repository itself: its commit
        return {"source": "github", "path": "README.md", "max_chars": 200}, "commit_sha"
    return {"source": "notion", "page_id": row["source"], "max_chars": 200}, "last_edited_time"


def citations_for(gw, required):
    out = []
    for row in required:
        args, field = read_for(row)
        ok, data = gw.call("buzz_read", "source_read", args)
        rev = ((data or {}).get("revision") or {}).get(field) if ok else None
        if not rev:
            raise SystemExit(f"source_read {row['source']}: {data.get('error') if not ok else 'no ' + field}")
        out.append({"source": row["source"], "revision": rev})
    return out


def dispatch(gw, row, ticket, requester, stamp, cites):
    args = {
        "agent": row["agent"],
        "ticket": ticket,
        "text": TEXT.format(ticket=ticket, requester=requester),
        "idempotency_key": f"{ticket.lower()}-window-check-{row['agent']}-{stamp}",
        "window": str(row["id"]),
    }
    for _ in range(2):
        ok, data = gw.call(
            "buzz_read",
            "agent_dispatch",
            {**args, **({"canon_citations": json.dumps(cites)} if cites else {})},
            wait=240,
        )
        detail = (data or {}).get("detail") or data or {}  # the refusal carries required at its top level
        if (
            not ok
            and data.get("error") in ("canon_citations_missing", "canon_citations_incomplete")
            and detail.get("required")
        ):
            cites[:] = citations_for(gw, detail["required"])
            continue
        return args["idempotency_key"], ok, data
    return args["idempotency_key"], ok, data


def started_later(gw, agent, key, window, minutes):
    """A held task: ask the window's own transcript until it answers working or replied for this key, or the time runs out."""
    deadline = time.time() + minutes * 60
    while time.time() < deadline:
        ok, data = gw.call(
            "buzz_read",
            "agent_reply",
            {"agent": agent, "dispatch_key": key, "window": window, "wait_seconds": 60},
            wait=120,
        )
        if ok and data.get("state") in ("working", "replied"):
            return data["state"]
        if ok and data.get("state") == "refused" and data.get("reason") == "window_gone":
            return None
        time.sleep(15)
    return None


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--ticket", required=True)
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--hold-minutes", type=float, default=25)
    ap.add_argument("--requester", default="chat-cl1")
    ap.add_argument("--credential", default="mac-claude-code")
    a = ap.parse_args(argv)
    gw = Gateway(load_bridge(), a.credential)
    rows = windows(gw)
    if not rows:
        print("FAIL no live Orca or VS Code window")
        return 1
    if a.list:
        for r in rows:
            print(f"{r['agent']} {r['surface']} {r['id']} ticket={r.get('ticket')} screen={r.get('screen')}")
        return 0
    stamp, cites, results = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()), [], []
    for r in rows:
        key, ok, data = dispatch(gw, r, a.ticket, a.requester, stamp, cites)
        took = (data or {}).get("window") or r["agent"]
        state = (data or {}).get("state") if ok else f"refused {data.get('error')}"
        result = "PASS" if ok and state == "started" else None
        if ok and state == "held_until_idle":
            later = started_later(gw, took, key, None if took != r["agent"] else str(r["id"]), a.hold_minutes)
            state, result = f"held, then {later or 'no start'}", "PASS" if later else None
        reroute = f" rerouted_from={data['rerouted_from']}" if ok and data.get("rerouted_from") else ""
        results.append(result == "PASS")
        print(f"{result or 'FAIL'} {r['agent']} {r['surface']} {r['id']} took={took}{reroute} state={state} key={key}")
    print(f"{'PASS' if all(results) else 'FAIL'} {sum(results)} of {len(results)} windows started work")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
