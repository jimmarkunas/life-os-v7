"""Settings and the small system calls every job shares. A caller that points elsewhere (main's options, a test) sets them here."""

import datetime
import glob
import os
import re
import subprocess
import zoneinfo

PLACES, PROGS = ("orca", "app", "vsc"), ("cc", "cx")
NAME = r"[a-z0-9][a-z0-9_.-]{0,39}"  # a window name is a plain label: any short lowercase word
NAME_RE = re.compile(r"^(orca|app|vsc)-(cc|cx)([0-9]{1,2})$")  # the shape LIFE OS numbers by itself
KEY = r"(?:LIFE|LOS8)-[0-9]{1,6}"  # a ticket key a window can be dispatched on: LIFE (project life-os-v7) or LOS8 (project life-os-v8)
MARKER = re.compile(r"lifeos-agent=(" + NAME + r"):(" + KEY + r"):([A-Za-z0-9_.:@-]{1,128})")
V8 = "life-os-v8"


def valid_name(name):
    """True for a label a window can carry. Names are labels, not permissions: nothing else is checked."""
    return bool(re.fullmatch(NAME, name or ""))


SURFACE = re.compile(r"lifeos-surface=(orca|vscode|claude-app)")
HOME = os.path.expanduser("~")
ORCA = "/usr/local/bin/orca"
CLAUDE = os.path.join(HOME, ".local", "bin", "claude")
PROJECTS = os.path.join(HOME, ".claude", "projects")
CODEX = os.path.join(
    HOME, ".codex"
)  # Jim's own Codex home: a Codex window he started writes its rollouts under sessions/ here
LSOF = "/usr/sbin/lsof"
TAIL = 20
POLL = 1.0  # seconds between looks for the one-time tag
WAIT = 20
REGISTRY = os.path.join(
    HOME, ".lifeos", "agent-start", "registered"
)  # one small file per window Jim started himself: name, process start time, surface
STATE = os.path.join(HOME, ".lifeos", "agent-start")


def roster():
    """-> {name: {"agent", "surface", "commit"}} from the copy of the Agent Directory's window rows (`python3 -m lifeos.platform.agent_roster sync` writes it); {} when it is missing or unreadable."""
    import json

    try:
        with open(os.path.join(STATE, "roster.json"), encoding="utf-8") as f:
            return {a["agent"]: a for a in json.load(f)["agents"]}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


HANDLES = os.path.join(
    HOME, ".lifeos", "agent-start", "handles"
)  # start-agent writes the Orca handle of a tab it created: Codex renames its own tab, so the title marker is soon gone. A hint only: it counts when the live terminal list still has that handle.
SURFACES = ("orca", "vscode", "claude-app", "other")
SESSIONS = os.path.join(
    HOME, ".claude", "sessions"
)  # Claude Code's own registry: one json (socket path, session id) and one auth key per running session
PROFILES = os.path.join(
    HOME, "Library", "Application Support", "orca", "claude-profiles"
)  # one folder per Orca Claude profile: a window Orca runs uses `<profile>/home` as its CLAUDE_CONFIG_DIR, so Claude's own list and session registry for it live there, not in ~/.claude
VIA = []  # the desktop-session prefix (launchctl asuser <uid>): only a fallback, it needs root to enter another session


def run(argv):
    for command in (argv, VIA + argv if VIA else None):
        if command is None:
            break
        try:
            done = subprocess.run(command, capture_output=True, timeout=WAIT, check=False)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if done.returncode == 0:
            return done.stdout.decode("utf-8", "replace")
    return None


def when(ms):
    """Jim reads times in Central Time, 12-hour."""
    try:
        return datetime.datetime.fromtimestamp(int(ms) / 1000, zoneinfo.ZoneInfo("America/Chicago")).strftime(
            "%b %d, %I:%M %p CT"
        )
    except (TypeError, ValueError, OverflowError, OSError, KeyError):
        return "-"


PS = "/bin/ps"


def transcript_path(session_id):
    """-> the path of a Claude session's own transcript (`~/.claude/projects/<project>/<sessionId>.jsonl`), or None when there is none."""
    if not re.fullmatch(r"[0-9a-fA-F-]{8,64}", session_id or ""):
        return None
    for path in glob.glob(os.path.join(PROJECTS, "*", session_id + ".jsonl")):
        if os.path.isfile(path):
            return path
    return None


CODEX_LOCK = re.compile(r"/thread-writer-locks/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\.lock$")


def is_codex(path):
    """True when a transcript is a Codex rollout (read and stated differently from a Claude transcript)."""
    return bool(path) and os.path.basename(str(path)).startswith("rollout-") and str(path).startswith(CODEX + os.sep)


def profile_homes():
    """The Orca Claude profile folders that exist (each one a CLAUDE_CONFIG_DIR)."""
    return sorted(p for p in glob.glob(os.path.join(PROFILES, "*", "home")) if os.path.isdir(p))


def started_of(pid):
    out = run([PS, "-o", "lstart=", "-p", str(pid)])
    return " ".join(out.split()) if out else None


def pid_exists(pid):
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except (PermissionError, ValueError, OverflowError):
        return True
    return True


CHAT = "orca_session_id:"  # what a handle file holds for an agent started as an Orca chat
CODEX_BIN = os.path.join(HOME, ".local", "bin", "codex")
OPEN = "/usr/bin/open"
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def program_is_claude(pid, program="claude"):
    """Is process `pid` this program (claude, or codex for a Codex window)? Tested by the first three words of its command line."""
    out = run([PS, "-o", "command=", "-p", str(pid)])
    return bool(out) and any(os.path.basename(w) == program for w in out.split()[:3])


def is_vscode_claude_process(pid):
    """True only when a live Claude process descends from VS Code's plugin host."""
    if not str(pid).isdigit() or not program_is_claude(pid):
        return False
    child = str(pid)
    for _ in range(25):
        parent = (run([PS, "-o", "ppid=", "-p", child]) or "").strip()
        if not parent.isdigit() or int(parent) <= 1:
            return False
        command = run([PS, "-o", "command=", "-p", parent])
        if not command:
            return False
        if "Visual Studio Code.app" in command and "Code Helper (Plugin)" in command:
            return True
        child = parent
    return False


def codex_thread_ids(pid):
    """-> the Codex thread ids process `pid` holds a writer lock open for (Codex's own `thread-writer-locks/<thread id>.lock`), read from the process's own open files."""
    out = run([LSOF, "-a", "-p", str(pid), "-Fn"])
    return {m.group(1) for x in (out or "").splitlines() if x.startswith("n") for m in [CODEX_LOCK.search(x)] if m}


def codex_open():
    """-> {thread id: process id} of every Codex chat open now, or None when that cannot be read. An open chat's process holds the chat's own
    writer lock, so this asks the Mac which locks are held; it uses nothing private to the VS Code extension, whose updates may change it.
    "Nothing is open" is believed only with proof of sight: `ps` answers for process 1, and lsof shows the handle this program holds itself. A sandbox
    that hides other processes gives None, never an empty answer."""
    folder = os.path.join(CODEX, "thread-writer-locks")
    if not os.path.isdir(folder) or not (run([PS, "-o", "pid=", "-p", "1"]) or "").strip():
        return None
    try:
        own = os.open(folder, os.O_RDONLY)
    except OSError:
        return None
    try:  # lsof can end 1 beside a good answer, so its text decides, not its code
        done = subprocess.run([LSOF, "-w", "-Fpn", "+d", folder], capture_output=True, timeout=WAIT, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    finally:
        os.close(own)
    held, pid, seen = {}, "", False
    for entry in done.stdout.decode("utf-8", "replace").splitlines():
        found = CODEX_LOCK.search(entry) if entry.startswith("n") else None
        if entry.startswith("p"):
            pid = entry[1:]
            seen = seen or pid == str(os.getpid())
        elif found and pid.isdigit():
            held[found.group(1)] = pid
    return held if seen else None


GIT = "/usr/bin/git"
_REMOTES = {}


def project_of_path(path):
    """-> the project a folder belongs to, read from the folder's own git remote (`life-os-v7` or `life-os-v8`), or None. Evidence only: nothing a message says counts."""
    path = os.path.realpath(path) if isinstance(path, str) and path.startswith("/") else None
    if not path or not os.path.isdir(path):
        return None
    if path not in _REMOTES:
        url = (run([GIT, "-C", path, "remote", "get-url", "origin"]) or "").strip()
        found = re.search(r"[:/]jimmarkunas/(life-os-v[0-9]+)(?:\.git)?/?$", url)
        _REMOTES[path] = found.group(1) if found else None
    return _REMOTES[path]


def process_cwd(pid):
    """-> the working directory of a running process of this user (from the process itself), or None."""
    if not str(pid).isdigit():
        return None
    out = run([LSOF, "-a", "-p", str(pid), "-d", "cwd", "-Fn"]) or ""
    return next((x[1:] for x in out.splitlines() if x.startswith("n/")), None)


def rollout_cwd(path):
    """-> the folder a Codex thread runs in, from the first line of its own rollout (`payload.cwd`), or None."""
    import json

    try:
        with open(path, "rb") as f:
            payload = json.loads(f.readline(262144).decode("utf-8", "replace")).get("payload")
        cwd = payload.get("cwd") if isinstance(payload, dict) else None
    except (OSError, ValueError, AttributeError):
        return None
    return cwd if isinstance(cwd, str) else None


def project_allows(ticket, project):
    """The project rule at delivery: an LOS8 key goes only to a window of project life-os-v8; a LIFE key never goes to one. No ticket (`-`) is no rule."""
    if ticket and ticket.startswith("LOS8-"):
        return project == V8
    return not (ticket and ticket.startswith("LIFE-") and project == V8)
