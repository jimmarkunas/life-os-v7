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
MARKER = re.compile(r"lifeos-agent=(" + NAME + r"):(LIFE-[0-9]{1,6}):([A-Za-z0-9_.:@-]{1,128})")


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


def codex_thread_ids(pid):
    """-> the Codex thread ids process `pid` holds a writer lock open for (Codex's own `thread-writer-locks/<thread id>.lock`), read from the process's own open files."""
    out = run([LSOF, "-a", "-p", str(pid), "-Fn"])
    return {m.group(1) for x in (out or "").splitlines() if x.startswith("n") for m in [CODEX_LOCK.search(x)] if m}
