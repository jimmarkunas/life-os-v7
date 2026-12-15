"""The window roster: the agent windows (name, surface, commit right) that the LIFE OS Agent Directory in Notion lists.

The directory is the one source (docs/platform/agent-directory-discovery.md). `lifeos/platform/agent_roster.json` is only a copy of its
`Agent Session` rows, produced by one command and read by the gateway session list, the Buzz window keys, the Mac identity helper and the
guarded commit wrapper. Nobody types a name into it.

  python3 -m lifeos.platform.agent_roster sync       read the directory through the gateway, rewrite the copy, install it for the Mac scripts
  python3 -m lifeos.platform.agent_roster check      CI: the copy is well formed (it cannot read Notion)
  python3 -m lifeos.platform.agent_roster register <worktree> <agent> <ticket> <key>
                                                     the commit registry row for a window: written only for a window the directory lists with Commit Right = Yes

Stdlib only: the Mac scripts read the JSON file, not this module.
"""

import json
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
COPY = os.path.join(HERE, "agent_roster.json")
STATE = os.path.join(os.path.expanduser("~"), ".lifeos", "agent-start")
INSTALLED = os.path.join(STATE, "roster.json")
SURFACE = {
    "Mac App": "claude-app",
    "VS Code": "vscode",
    "Orca": "orca",
}  # Interface (directory) -> surface (the Mac scripts)
NAME = re.compile(r"^[a-z][a-z0-9-]{2,30}$")
BRIDGE = os.path.join(os.path.dirname(os.path.dirname(HERE)), "tools", "lifeos_mcp_stdio.py")


def from_rows(rows):
    """Directory rows (the gateway's `notion_rows` answer) -> the copy: live `Agent Session` windows, sorted by name."""
    agents = {}
    for row in rows:
        name = str(row.get("Agent ID") or "").strip()
        if row.get("Record Type") != "Agent Session" or row.get("Discovery State") == "Retired" or not NAME.match(name):
            continue
        surface = SURFACE.get(row.get("Interface") or "")
        if surface:
            agents[name] = {"agent": name, "surface": surface, "commit": row.get("Commit Right") == "Yes"}
    return {
        "source": "LIFE OS Agent Directory (Notion), Record Type = Agent Session",
        "agents": [agents[n] for n in sorted(agents)],
    }


def load(path=COPY):
    with open(path, encoding="utf-8") as f:
        return {a["agent"]: a for a in json.load(f)["agents"]}


def names(path=COPY):
    return tuple(load(path))


def commit_right(agent, path=COPY):
    return bool(load(path).get(str(agent).lower(), {}).get("commit"))


def problems(path=COPY):
    """-> a list of what is wrong with the copy (empty when it is well formed)."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        agents = data["agents"]
    except (OSError, ValueError, KeyError, TypeError) as error:
        return [f"unreadable: {type(error).__name__}"]
    found, out = [], []
    for a in agents:
        ok = isinstance(a, dict) and set(a) == {"agent", "surface", "commit"} and NAME.match(str(a["agent"]))
        if not ok or a["surface"] not in SURFACE.values() or not isinstance(a["commit"], bool):
            out.append(f"bad row {a!r}")
        else:
            found.append(a["agent"])
    if found != sorted(set(found)):
        out.append("names are not sorted and unique")
    if not found:
        out.append("no windows")
    return out


def fetch_rows(run=subprocess.run):
    """The directory's rows, read through the gateway with this Mac's own scoped credential (the stdio bridge `tools/lifeos_mcp_stdio.py`)."""
    call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "buzz_read", "arguments": {"operation": "notion_rows", "arguments": {"source": "agent-directory", "limit": 100}}}}  # fmt: skip
    done = run([sys.executable, BRIDGE, "--credential", "mac-claude-code"], input=json.dumps(call) + "\n", capture_output=True, text=True, timeout=90)  # fmt: skip
    reply = json.loads(json.loads(done.stdout.splitlines()[0])["result"]["content"][0]["text"])
    if not reply.get("ok"):
        raise SystemExit(f"agent_roster: the gateway refused: {reply.get('error')}")
    return reply["data"]["rows"]


def sync(fetch=fetch_rows, path=COPY, installed=INSTALLED):
    text = json.dumps(from_rows(fetch()), indent=1) + "\n"
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    if os.path.isdir(os.path.dirname(installed)):
        shutil.copyfile(path, installed)  # the Mac scripts read this copy
    return text


def register(worktree, agent, ticket, key, path=COPY, state=STATE):
    """Write the commit registry row for `agent`'s worktree. Refused for a window the directory does not list with Commit Right = Yes."""
    agent = agent.lower()
    if not commit_right(agent, path):
        raise SystemExit(f"agent_roster: refused {agent}: not in the Agent Directory with Commit Right = Yes")
    top = os.path.realpath(worktree)
    branch = subprocess.run(
        ["/usr/bin/git", "-C", top, "branch", "--show-current"], capture_output=True, text=True
    ).stdout.strip()
    if not re.fullmatch(r"life/LIFE-[0-9]+/[a-z][a-z0-9-]*", branch) or not branch.startswith(f"life/{ticket}/"):
        raise SystemExit(f"agent_roster: refused branch {branch!r} for {ticket}")
    os.makedirs(os.path.join(state, "worktrees"), mode=0o700, exist_ok=True)
    row = os.path.join(state, "worktrees", os.path.basename(top))
    with open(row, "w", encoding="utf-8") as f:
        f.write(f"path={top}\nbranch={branch}\nagent={agent}\nticket={ticket}\nkey={key}\n")
    os.chmod(row, 0o600)
    return row


def main(argv):
    if argv[1:2] == ["sync"] and len(argv) == 2:
        sys.stdout.write(sync())
    elif argv[1:2] == ["check"] and len(argv) == 2:
        bad = problems()
        print("\n".join(bad) if bad else f"agent_roster: ok ({len(names())} windows)")
        return 1 if bad else 0
    elif argv[1:2] == ["register"] and len(argv) == 6:
        print(register(*argv[2:]))
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
