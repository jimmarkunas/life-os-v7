"""What is running, asked of the real system each time: Orca's tab list and Claude's own session list. Nothing here records liveness.

Run by start-agent as `/usr/bin/python3 -I agent_sessions.py [--home H] [--orca P] [--claude P] [--projects D] [--ps P] [--via PREFIX] <verb> ...` (the Mac's own Python 3.9,
standard library only; the options only point at other places in tests):
  live <name>               one line per live session of that window name, or nothing
  list                      one line per live session: agent ticket surface key id started
  status <name> [id]        that session's line (or the window with that id), then its last 20 lines of output (a window read from its transcript: first a
                            `last_line_at=<CT>` line; a transcript that cannot be found: the one line `transcript_not_found <id>`). Every line of `list` and
                            `status` ends with `state=<working|idle|finished|unknown|unreadable>`, read from the session's own screen or transcript, never
                            guessed, and `last=<CT>` after it when the window is read from its transcript
  reply <name> <key> [id]   that session's line, then its answer to the dispatch with that key, read from its own transcript (Claude or Codex): the
                            line `reply_state=<replied|working|no_reply_yet|dispatch_not_found>`, and after `replied` the line `at=<CT>` and the reply text;
                            a transcript that cannot be found: `transcript_not_found <id>` (a window started for that dispatch in the last 5 minutes:
                            `reply_state=working`). Of several live windows with that name, the one holding the dispatch answers. A window started from
                            here under that name that held it and has exited (its own end_session) is read from its transcript of the last 3 days,
                            its line has id `ended` and `state=finished`. Read-only, like status
  cancel <name> [id]        stop it (or the window with that id) on its own surface, rescan, say `cancelled ... gone` only when it is truly gone
  link <vscode|claude-app> <prompt-file> <folder>   the deep link that opens the session with the prompt filled in
  deliver <name> <text-file> [ticket]  give a new task to the named window (for that ticket (or a window Jim started himself; never a
                            session the orchestrator started for another ticket, which start-agent leaves alone and starts a fresh window beside): typed into its Orca tab with Orca's own send (one replay of the same request,
                            one re-find of a recreated tab), sent to an app window's own message socket, or (a Codex window in VS Code) handed to the
                            window that owns its thread through Codex's own IPC socket; either way the answer says whether the one-time tag was then
                            seen in the tab or the window's transcript. A window on another ticket takes the task only when it is idle or finished
                            one still working is refused `window_busy`
  tidy                      close the Orca tab of every window started from here whose agent has ended (its own end_session or exit), then one line
                            per closed tab (`orca_tab closed <handle> <name> <ticket>`) and per tab nobody here knows (`orca_tab unknown <handle> <age> <title>`),
                            which is never closed from here. `list` runs it first
  vscode-start <vsc-cxN> <ticket> <key> <prompt-file> <folder>   start a Codex window in VS Code for that dispatch: a short read-only seed
                            turn makes the thread (its first prompt carries the start marker), the Codex extension's own link opens it in VS Code, and
                            the start prompt goes to it through Codex's IPC once a VS Code window has it open (up to 5 minutes); answers
                            `delivered <name> vscode <id> codex_ipc confirmed|unconfirmed` or `refused <reason>`. Such a thread is listed as its own
                            window, with an 8-digit id made from its thread id, while a VS Code window has it open; it is never cancelled from here
  reusable <orca> <cc|cx>   the name and id of a live window started from here at that place and program that is idle or finished, or nothing
  whoami <pid,pid,...>      the agent name of the session that owns the closest of these process ids (a session asks with its own ancestors), or nothing
  next <orca|app|vsc> <cc|cx>   the lowest free name at that place and program, for example `orca-cc2` (nothing is free past 99)
  register <orca|app|vsc> <cc|cx> <surface> <pid,pid,...>   a session Jim started himself asks for its name: it takes the lowest free one at its place and is then listed (key `registered`) but never cancelled from here
  attest <credential> <pid> <start>   read-only: is process <pid> (started <start>, ps lstart with underscores) a stdio client of <credential>, and which registered window
                            is its closest ancestor? `attested <name> <id> <surface> <window start>` or `refused <reason>`; the Mac asks its own process table, nothing the caller says is trusted
  free-name <name> <id>     give back the name of one registered window (or Codex thread named here) that is idle or finished: its record moves to a `retired` folder and the process keeps running unnamed; `freed <name> <id>` or `refused none_live|not_idle|not_registered|free_failed|bad_request`
  holder <name> [id]        the Concord agent id of the one live window of that name (or window id), proved from the Mac's own records, never typed: `claude-code:<8 hex>` or `codex:<8 hex>`, or `refused none_live|ambiguous_window|no_identity|wrong_slot` (the orchestrator claims on this id before it delivers)
  concord-link <name> <id>  link one live window in Concord: start_work as the window's own proved id with owner Jim, move the claims its slot's earlier id held to it (recorded as a takeover), and record the id in its registry entry; `linked <name> <concord id> moved=<n>` or `refused <reason>`
  ids                       one line per live named window: `<name> <window id> <concord id|unlinked>` (a window is linked once `link` recorded its id)
  concord-self <pid>        the Concord id of the registered window that owns this stdio client, from the process table
  concord-id                the Concord agent id of the session this process runs in, derived from CODEX_THREAD_ID or CLAUDE_CODE_SESSION_ID (nothing typed or recorded)
  natives                   one json line {name: {category: {state, confirmed}}} of what each live window says it can do with its own tools
  native <pid,pid,...> <cat=state,...>   a window records its own native tools (notion, jira, github, google, todoist, buzz = native | native_denied | none) in its registry entry, with the time confirmed
  rename <old> <new> [id]   change the name of a live window in the registry (the one entry the other verbs and tools/agent_name.sh read), then tell the window in one line
A window is named `<place>-<program><N>` (orca, app or vsc; cc or cx; N 1 to 99, assigned here and never picked by hand, for example `orca-cc1`). A session is found by the marker `lifeos-agent=<name>:<ticket>:<key>` (Orca: the tab title; Claude sessions: the first prompt in the session's own
transcript, which also holds `lifeos-surface=<surface>`). Answers are fixed words; no session text is ever turned into a command."""

import datetime
import fcntl
import hashlib
import glob
import json
import os
import re
import signal
import socket
import stat
import struct
import subprocess
import sys
import time
import uuid
import urllib.parse
import zoneinfo

PLACES, PROGS = ("orca", "app", "vsc"), ("cc", "cx")
PLACE_OF = {
    "orca": "orca",
    "vscode": "vsc",
    "claude-app": "app",
}  # the place a window runs in, by its surface (a surface `other` may take any)
NAME = r"(?:orca|app|vsc)-(?:cc|cx)[0-9]{1,2}"
NAME_RE = re.compile(r"^(orca|app|vsc)-(cc|cx)([0-9]{1,2})$")
MARKER = re.compile(r"lifeos-agent=(" + NAME + r"):(LIFE-[0-9]{1,6}):([A-Za-z0-9_.:@-]{1,128})")


# Jim's binding slot correction: VS Code and the Claude app have fixed, reusable slots, not ever-increasing numbers. Orca keeps its
# own dynamic numbering. A name outside these is never a live routing target (it stays readable as audit history only).
FIXED_SLOTS = {("vsc", "cc"): (1, 2), ("vsc", "cx"): (1, 2), ("app", "cc"): (1, 2), ("app", "cx"): ()}


def slots_of(place, prog):
    """-> the numbers a new window at this place and program may take, in the order they are given out."""
    return tuple(range(1, 100)) if place == "orca" else FIXED_SLOTS.get((place, prog), ())


def valid_name(name):
    """True for a window name `<place>-<program><N>` that is a permitted slot: N from 1 to 99 and no leading zero for Orca, only the fixed slots
    (vsc-cc1, vsc-cx1, app-cc1, app-cc2) for VS Code and the Claude app."""
    found = NAME_RE.match(name or "")
    if not found or found.group(3).startswith("0"):
        return False
    return int(found.group(3)) in slots_of(found.group(1), found.group(2))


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
AGENT_PROGRAMS = ("claude", "codex")


def process_rows():
    """The agents running in Orca tabs, from the process table: their command line carries the whole prompt, so the marker is in it. This is the
    truth about liveness (Orca renames tabs and may stop reporting a title), the tab list only tells which tab to close."""
    out = run([PS, "-axo", "pid=,command="])
    if out is None:
        return None
    rows, seen = [], set()
    for text in out.splitlines():
        found = MARKER.search(text)
        surface = SURFACE.search(text)
        words = text.split()
        if not found or not surface or surface.group(1) != "orca" or len(words) < 2:
            continue
        if not any(
            os.path.basename(w) in AGENT_PROGRAMS for w in words[1:3]
        ):  # the agent itself, not a shell or a search that mentions it
            continue
        key = found.groups()
        if key in seen:
            continue
        seen.add(key)
        rows.append(
            {
                "agent": key[0],
                "ticket": key[1],
                "key": key[2],
                "surface": "orca",
                "id": words[0],
                "started": "-",
            }
        )
    return rows


def tab_of(row):
    """The Orca tab that holds this agent, found by the marker in its title (Claude is started with a name that carries it); None if not found."""
    out = run([ORCA, "terminal", "list", "--json"])
    try:
        terminals = json.loads(out)["result"]["terminals"] if out else []
    except (ValueError, KeyError, TypeError):
        return None
    mark = "lifeos-agent=%s:%s:%s" % (row["agent"], row["ticket"], row["key"])
    for t in terminals:
        if mark in str(t.get("title") or "") or mark in str(t.get("paneTitle") or ""):
            return t
    try:
        with open(os.path.join(HANDLES, "%s.%s.%s" % (row["agent"], row["ticket"], row["key"]))) as f:
            handle = f.read().strip()
    except (OSError, KeyError):
        return None
    return next((t for t in terminals if handle and t.get("handle") == handle), None)


def orca_rows():
    rows = process_rows()
    if rows is None:
        return None
    for r in rows:
        tab = tab_of(r)
        r["handle"] = str(tab.get("handle")) if tab else None
        r["started"] = when(tab.get("lastOutputAt")) if tab else "-"
    return rows


def transcript_path(session_id):
    """-> the path of a Claude session's own transcript (`~/.claude/projects/<project>/<sessionId>.jsonl`), or None when there is none."""
    if not re.fullmatch(r"[0-9a-fA-F-]{8,64}", session_id or ""):
        return None
    for path in glob.glob(os.path.join(PROJECTS, "*", session_id + ".jsonl")):
        if os.path.isfile(path):
            return path
    return None


def transcript_head(session_id):
    path = transcript_path(session_id)
    if path is None:
        return "", None
    try:
        with open(path, "rb") as f:
            return f.read(65536).decode("utf-8", "replace"), path
    except OSError:
        return "", None


def session_transcript(pid):
    """-> the transcript path of the Claude Code session running as process `pid`, from Claude's own registry `~/.claude/sessions/<pid>.json` (its
    `sessionId`); the auth key file beside it is never opened. None when the session file or the transcript is not there."""
    if not str(pid).isdigit():
        return None
    for folder in [SESSIONS] + [os.path.join(h, "sessions") for h in profile_homes()]:
        try:
            with open(os.path.join(folder, str(pid) + ".json"), "rb") as f:
                doc = json.loads(f.read(65536).decode("utf-8", "replace"))
        except (OSError, ValueError):
            continue
        if isinstance(doc, dict) and (doc.get("pid") is None or str(doc.get("pid")) == str(pid)):
            found = transcript_path(str(doc.get("sessionId") or ""))
            if found:
                return found
    return None


CODEX_LOCK = re.compile(r"/thread-writer-locks/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\.lock$")


def codex_transcript(pid):
    """-> the rollout file of the Codex thread that process `pid` is writing, or None. A Codex window holds
    `~/.codex/thread-writer-locks/<thread id>.lock` open while it writes `~/.codex/sessions/YYYY/MM/DD/rollout-<time>-<thread id>.jsonl`,
    so the process's own open files tie the window to its transcript: nothing is guessed from folder or timing. Of several threads it holds,
    the newest-written one that is not a subagent's, not one started from here in VS Code (its own window), and not one seeded by
    `codex exec` (a probe or seed only opened in that panel), is the window's own. Read-only: only the first line of each candidate is opened."""
    if not str(pid).isdigit():
        return None
    out = run([LSOF, "-a", "-p", str(pid), "-Fn"])
    ids = {m.group(1) for x in (out or "").splitlines() if x.startswith("n") for m in [CODEX_LOCK.search(x)] if m}
    found = []
    homes = (
        CODEX,
        os.path.join(STATE, "codex-home"),
    )  # Jim's own Codex home, and the one a window started from here in Orca uses
    ids -= {
        str(r.get("thread")) for r in thread_records()
    }  # a thread started from here in VS Code is its own window, never this one
    for thread in ids:
        for path in (
            p
            for h in homes
            for p in glob.glob(os.path.join(h, "sessions", "*", "*", "*", "rollout-*-" + thread + ".jsonl"))
        ):
            try:
                with open(path, "rb") as f:
                    head = f.readline(65536).decode("utf-8", "replace")
                if '"source":"exec"' in head:
                    continue  # seeded by `codex exec` and only opened in VS Code: never the window's own thread
                found.append(('"subagent"' not in head, os.path.getmtime(path), path))
            except OSError:
                continue
    return max(found)[2] if found else None


def is_codex(path):
    """True when a transcript is a Codex rollout (read and stated differently from a Claude transcript)."""
    return bool(path) and os.path.basename(str(path)).startswith("rollout-") and str(path).startswith(CODEX + os.sep)


def profile_homes():
    """The Orca Claude profile folders that exist (each one a CLAUDE_CONFIG_DIR)."""
    return sorted(p for p in glob.glob(os.path.join(PROFILES, "*", "home")) if os.path.isdir(p))


def agents_json(config_dir=None):
    """-> Claude's own list of running sessions for one config dir (the default one, or an Orca profile's), [] when it says none, None when it cannot be read."""
    out = run(
        [CLAUDE, "agents", "--json"]
        if config_dir is None
        else ["/usr/bin/env", "CLAUDE_CONFIG_DIR=" + config_dir, CLAUDE, "agents", "--json"]
    )
    try:
        sessions = json.loads(out) if out else []
    except ValueError:
        return None
    return sessions if isinstance(sessions, list) else []


def claude_rows():
    sessions = agents_json()
    if sessions is None:
        return None
    seen = {s.get("pid") for s in sessions if isinstance(s, dict)}
    for home in (
        profile_homes()
    ):  # a window Orca runs lists itself in its profile's config dir, which a caller without that variable cannot see
        for s in agents_json(home) or []:
            if isinstance(s, dict) and s.get("pid") not in seen:
                seen.add(s.get("pid"))
                sessions.append(s)
    rows = []
    for s in sessions:
        head, path = transcript_head(str(s.get("sessionId") or ""))
        found, surface = MARKER.search(head), SURFACE.search(head)
        if not found or not surface:
            continue
        # An Orca terminal session is listed from the process table; once Jim moves it to Orca's chat view (Nov 30 2026) Orca resumes it as a
        # stream-json process with no marker on its command line, so it is listed here from its transcript instead (sessions() drops a duplicate).
        if s.get("kind") != "interactive" and surface.group(1) != "orca":
            continue
        rows.append(
            {
                "agent": found.group(1),
                "ticket": found.group(2),
                "key": found.group(3),
                "surface": surface.group(1),
                "id": str(s.get("pid")),
                "started": when(s.get("startedAt")),
                "path": path,
            }
        )
    return rows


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


def registered():
    """-> {pid: (agent, surface, renamed)} for the windows that said who they are (or were renamed) and are still the same process (its start time still matches).
    `renamed` is true for a window started from here that was later given another name (its marker still carries the first one)."""
    found = {}
    try:
        names = os.listdir(REGISTRY)
    except OSError:
        return found
    for name in names:
        path = os.path.join(REGISTRY, name)
        try:
            agent, began, surface, *rest = open(path).read().split("\n")[:20]
        except (OSError, ValueError):
            continue
        if name.isdigit() and valid_name(agent) and surface in SURFACES and started_of(name) == began:
            found[name] = (agent, surface, "renamed" in rest)
        elif name.isdigit():
            now = started_of(name)
            if (
                now != began and (now or not pid_exists(name))
            ):  # a `ps` that answered nothing for a process that still exists is a failed read, not an ended window: keep the entry
                try:
                    os.remove(path)
                except OSError:
                    pass
    return found


NATIVE_CATEGORIES = ("notion", "jira", "github", "google", "todoist", "buzz")
NATIVE_STATES = ("native", "native_denied", "none")
NATIVE_LINE = re.compile(
    r"^native (notion|jira|github|google|todoist|buzz) (native|native_denied|none) ([0-9T:Z-]{20})$"
)


def _read_lines(path):
    try:
        return open(path).read().split("\n")[3:40]
    except OSError:
        return []


def native_lines(path):
    """-> the `native <category> <state> <time>` lines of one registry entry, in order, one per category (the last wins)."""
    try:
        text = open(path).read().split("\n")[3:40]
    except OSError:
        return []
    found = {}
    for entry in text:
        m = NATIVE_LINE.match(entry)
        if m:
            found[m.group(1)] = entry
    return list(found.values())


def natives():
    """-> {agent: {category: {"state", "confirmed"}}} from the registry entries of the windows still alive."""
    out = {}
    for pid, (agent, _surface, _renamed) in registered().items():
        for entry in native_lines(os.path.join(REGISTRY, pid)):
            if not entry.startswith("native "):
                continue
            _, category, state, when_ = entry.split(" ")
            out.setdefault(agent, {})[category] = {"state": state, "confirmed": when_}
    return out


def set_native(pids, pairs):
    """-> (answer, code): the closest live window among these process ids records what it can do natively. The entry keeps its name, start time,
    surface and `renamed` mark; each category given is replaced, the others stay. A window never recorded before gets an entry now (event-driven: nothing polls)."""
    wanted = {}
    for pair in pairs.split(","):
        category, _, state = pair.partition("=")
        if category not in NATIVE_CATEGORIES or state not in NATIVE_STATES:
            return "refused bad_request", 2
        wanted[category] = state
    rows, _ = sessions()
    row = next((r for p in pids for r in rows if r["id"] == p and valid_name(r["agent"])), None)
    if row is None or not wanted:
        return "refused unknown_agent", 11
    began = started_of(row["id"])
    if not began:
        return f"refused native_failed {row['agent']}", 15
    path = os.path.join(REGISTRY, row["id"])
    try:
        lines = open(path).read().split("\n")[:20]
    except OSError:
        lines = []
    renamed = "renamed" in lines[3:]
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    kept = {m.group(1): e for e in native_lines(path) for m in [NATIVE_LINE.match(e)] if m}
    for category, state in wanted.items():
        kept[category] = f"native {category} {state} {now}"
    surface = row["surface"] if row["surface"] in SURFACES else "other"
    try:
        os.makedirs(REGISTRY, mode=0o700, exist_ok=True)
        with open(path + ".tmp", "w") as f:
            f.write(
                f"{row['agent']}\n{began}\n{surface}\n"
                + ("renamed\n" if renamed else "")
                + "".join(e + "\n" for e in kept.values())
                + "".join(l + "\n" for l in lines[3:] if CONCORD_LINE.match(l))
            )
        os.replace(path + ".tmp", path)
    except OSError:
        return f"refused native_failed {row['agent']}", 15
    return f"native {row['agent']} {row['id']} " + " ".join(f"{c}={s}" for c, s in wanted.items()), 0


def sessions():
    """-> (rows, unreadable): every live session found, and whether a source could not be read. A window that registered under another name than the
    marker it was started with, or that was never started from here, is listed as `registered`: seen, never stopped from here."""
    a, b = orca_rows(), claude_rows()
    seen = {r["id"] for r in a or []}
    rows = (a or []) + [r for r in b or [] if not (r["surface"] == "orca" and r["id"] in seen)]
    rows += vscode_threads()  # Codex threads started from here in VS Code, each its own window
    for pid, (agent, surface, renamed) in registered().items():
        row = next((r for r in rows if r["id"] == pid), None)
        if row is None:
            rows.append(
                {
                    "agent": agent,
                    "ticket": "-",
                    "surface": surface,
                    "key": "registered",
                    "id": pid,
                    "started": "-",
                    "registered": True,
                    "path": session_transcript(pid) or codex_transcript(pid),
                }
            )
        elif (
            row["agent"] != agent and renamed
        ):  # started from here, renamed since: still readable and stoppable, only the name changed
            row["agent"] = agent
        elif row["agent"] != agent:
            row.update(agent=agent, key="registered", registered=True, marker_key=row["key"])
            if not row.get("path"):
                row["path"] = session_transcript(pid) or codex_transcript(pid)
    named = {r["agent"] for r in rows if r.get("thread")}
    rows = [r for r in rows if not duplicate_host(r, named)]
    overlay_attribution(rows)
    return rows, a is None or b is None


def read_tail(handle):
    out = run([ORCA, "terminal", "read", "--terminal", handle, "--json"])
    try:
        return [str(x) for x in json.loads(out)["result"]["terminal"]["tail"]]
    except (ValueError, KeyError, TypeError):
        return []


def line(row, with_state=True):
    base = " ".join(row[k] for k in ("agent", "ticket", "surface", "key", "id", "started"))
    if not with_state:
        return base
    last = transcript_last(row["path"]) if read_by_transcript(row) else None
    return base + " state=" + state_of(row) + (" last=" + last if last else "")


EMPTY_PROMPT = re.compile(r"^\s*[\u203a\u276f>]\s*(?:Ask Codex to do anything)?\s*$")
WORKING = re.compile(r"esc to interrupt", re.I)
FINISHED = re.compile(r"Worked for \d|\bfor \d+[smh][^\n]*\u00b7 done \d", re.I)


def screen_state(lines):
    """-> working | finished | idle | unknown, from the last lines of an Orca tab. `working`: the agent says it can be interrupted. `finished`: a turn summary
    (`Worked for 14m 41s`, `Crunched for 1m 30s . done 3:50 PM`) above an empty prompt. `idle`: an empty prompt and nothing else. Anything else is unknown, never a guess."""
    tail = [str(x) for x in lines][-14:]
    if any(WORKING.search(x) for x in tail):
        return "working"
    if not any(EMPTY_PROMPT.match(x) for x in tail):
        return "unknown"
    return "finished" if any(FINISHED.search(x) for x in tail) else "idle"


def transcript_state(path):
    """-> working | idle | unknown for a Claude session without a screen here (VS Code, the app): the last message of its own transcript. An assistant message that
    ended its turn is idle; a tool call or a user message the assistant has not answered is working."""
    if is_codex(path):
        return fresh(path, codex_state(path))
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 262144))
            raw = f.read().decode("utf-8", "replace").splitlines()
    except (OSError, TypeError):
        return "unknown"
    for entry in reversed(raw):
        try:
            doc = json.loads(entry)
        except ValueError:
            continue
        message = doc.get("message") if isinstance(doc, dict) and doc.get("type") in ("user", "assistant") else None
        if not isinstance(message, dict) or message.get("role") not in ("assistant", "user"):
            continue
        if message["role"] == "user":
            return "idle" if INTERRUPTED in json.dumps(message.get("content")) else fresh(path, "working")
        content = message.get("content")
        if message.get("stop_reason") == "end_turn" and not (
            isinstance(content, list) and any(isinstance(p, dict) and p.get("type") == "tool_use" for p in content)
        ):
            return "idle"
        return fresh(path, "working")
    return "unknown"


INTERRUPTED = "[Request interrupted by user"
STALE_SECONDS = 600  # a transcript that has written nothing for ten minutes shows no turn in progress (an interrupted or abandoned one never says so itself)


def fresh(path, word):
    """-> `working` only while the transcript is still being written; an old last line of a turn that never ended is `idle`, never a window nobody can reach."""
    if word != "working":
        return word
    try:
        return "working" if time.time() - os.path.getmtime(path) <= STALE_SECONDS else "idle"
    except OSError:
        return "unknown"


def codex_tail(path, size):
    """-> the parsed entries of the last `size` bytes of a Codex rollout (it grows past 60 MB: never read whole), or None when it cannot be read."""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - size))
            raw = f.read().decode("utf-8", "replace").splitlines()
    except (OSError, TypeError):
        return None
    docs = []
    for entry in raw:
        try:
            doc = json.loads(entry)
        except ValueError:
            continue  # the first piece is cut mid-line
        if isinstance(doc, dict) and isinstance(doc.get("payload"), dict):
            docs.append(doc)
    return docs


def codex_state(path):
    """-> working | idle | unknown from a Codex rollout: the turn ended (`task_complete`, `turn_aborted`) is idle; a turn that started, a user
    message, or any model or tool output after the last end is working."""
    for doc in reversed(codex_tail(path, 262144) or []):
        kind, inner = doc.get("type"), doc["payload"].get("type")
        if kind == "event_msg" and inner in ("task_complete", "turn_aborted"):
            return "idle"
        if (kind == "event_msg" and inner in ("task_started", "user_message")) or kind == "response_item":
            return "working"
    return "unknown"


def codex_lines(path):
    """-> (the last 20 lines a Codex window shows, UTC time of the last) like transcript_lines: user and assistant text as lines, a tool call as
    one `tool: <name>` line; developer messages, reasoning and tool output are never returned. Read-only."""
    docs = codex_tail(path, 1048576)
    if docs is None:
        return None
    text, stamps = [], []
    for doc in docs:
        item = doc["payload"]
        if doc.get("type") != "response_item":
            continue
        if item.get("type") == "message" and item.get("role") in ("user", "assistant"):
            shown = []
            for part in item.get("content") if isinstance(item.get("content"), list) else []:
                body = str(part.get("text") or "") if isinstance(part, dict) else ""
                if body and part.get("type") in ("input_text", "output_text") and not body.lstrip().startswith("<"):
                    shown.extend(
                        x for x in body.splitlines() if x.strip()
                    )  # `<environment_context>` and the like are not what Jim sees
        elif item.get("type") in ("function_call", "custom_tool_call", "local_shell_call"):
            shown = ["tool: " + str(item.get("name") or item.get("type"))[:80]]
        else:
            continue
        text.extend(shown)
        stamps.extend([doc.get("timestamp")] * len(shown))
    keep = [(x[:300], t) for x, t in zip(text, stamps)][-TAIL:]
    return [x for x, _ in keep], (keep[-1][1] if keep else None)


def read_by_transcript(row):
    """True when this window is read from its own transcript: any window without an Orca tab to read (a window Jim started himself, a VS Code or app
    window, an Orca tab Jim moved to the chat view) that has one. An Orca tab that can be found is read from its screen."""
    return bool(row.get("path")) and not (row["surface"] == "orca" and row.get("handle"))


def state_of(row):
    """-> the session's state word. A window with a screen here is read from it; any other window from its own transcript (a window Jim started himself
    too, read-only); a window with neither is `unreadable`, never `working`."""
    if row["surface"] == "orca" and row.get("handle"):
        return screen_state(read_tail(row["handle"]))
    if row.get("path"):
        return transcript_state(row["path"])
    return "unreadable"


def send_once(handle, text, retry=None):
    """-> (reply dict, request id): one `orca terminal send` of the prompt, or the same request reissued by its id (never typed twice)."""
    argv = [ORCA, "terminal", "send", "--terminal", handle, "--json"]
    argv += ["--retry-request", retry] if retry else ["--text", text, "--enter", "--wait-submit", "20"]
    for command in (argv, VIA + argv if VIA else None):
        if command is None:
            break
        try:
            done = subprocess.run(command, capture_output=True, timeout=WAIT + 25, check=False)
        except (OSError, subprocess.TimeoutExpired):
            continue
        try:
            doc = json.loads(done.stdout.decode("utf-8", "replace"))
        except ValueError:
            continue
        if isinstance(doc, dict):
            return doc, str(doc.get("id") or "")
    return {}, ""


def tab_shows(handle, nonce, tries=8):
    """Orca cannot say whether an agent took the prompt, so read the tab: the task carries a one-time tag, and it must appear there."""
    for _ in range(tries):
        out = run([ORCA, "terminal", "read", "--terminal", handle, "--json"])
        try:
            lines = json.loads(out)["result"]["terminal"]["tail"] if out else []
        except (ValueError, KeyError, TypeError):
            lines = []
        if nonce in "\n".join(str(x) for x in lines):
            return True
        time.sleep(POLL)
    return False


def deliver_orca(agent, row, text, nonce):
    doc, request = send_once(row["handle"], text)
    code = (doc.get("error") or {}).get("code")
    if (
        doc.get("ok") is not True and code == "terminal_handle_stale"
    ):  # the tab was recreated: find it again once, then send afresh
        fresh = next(
            (r for r in sessions()[0] if r["agent"] == agent and r["surface"] == "orca" and r.get("handle")), None
        )
        if fresh:
            row = fresh
            doc, request = send_once(row["handle"], text)
            code = (doc.get("error") or {}).get("code")
    if doc.get("ok") is not True and request and code != "terminal_handle_stale":
        doc, _ = send_once(
            row["handle"], text, retry=request
        )  # an unclear transport failure: replay the same request, never type it again
    if doc.get("ok") is not True:
        return f"refused deliver_failed {agent} orca {row['id']}", 12
    seen = "confirmed" if tab_shows(row["handle"], nonce) else "unconfirmed"
    return f"delivered {agent} orca {row['id']} orca {seen}", 0


def session_socket(pid):
    """-> (socket path, session id, auth token) of a running Claude Code session from its own registry files, or None."""
    try:
        meta = json.load(open(os.path.join(SESSIONS, f"{pid}.json")))
        path, sid = str(meta.get("messagingSocketPath") or ""), str(meta.get("sessionId") or "")
        key = glob.glob(os.path.join(SESSIONS, f"{pid}.*.key"))
        token = open(key[0]).read().strip() if key else ""
        info = os.stat(path)
    except (OSError, ValueError, AttributeError):
        return None
    if not (stat.S_ISSOCK(info.st_mode) and info.st_uid == os.getuid() and len(path) < 104 and sid and token):
        return None
    return path, sid, token


def deliver_socket(agent, row, text, nonce):
    """Give the task to a window through its own message socket (Claude Code's cross-session inbox): the window gets it as a message from another
    session, not typed keys. Nothing comes back from the socket, so the window's transcript is read for the one-time tag."""
    found = None if is_codex(row.get("path")) else session_socket(row["id"])
    if (
        found is None
    ):  # a Codex window outside Orca, or a Claude window with no message socket, has no way in that is not typing
        return f"refused window_not_promptable {agent} {row['surface']} {row['id']}", 11
    path, sid, token = found
    try:
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(5)
            s.connect(path)
            s.sendall((json.dumps({"type": "auth", "token": token}) + "\n").encode())
            s.sendall((json.dumps({"type": "user", "message": {"role": "user", "content": text}}) + "\n").encode())
    except OSError:
        return f"refused deliver_failed {agent} {row['surface']} {row['id']}", 12
    seen = "unconfirmed"
    for _ in range(10):
        for transcript in glob.glob(os.path.join(PROJECTS, "*", sid + ".jsonl")):
            try:
                with open(transcript, "rb") as f:
                    f.seek(max(0, os.path.getsize(transcript) - 262144))
                    if nonce in f.read().decode("utf-8", "replace"):
                        seen = "confirmed"
            except OSError:
                pass
        if seen == "confirmed":
            break
        time.sleep(POLL)
    return f"delivered {agent} {row['surface']} {row['id']} socket {seen}", 0


THREAD_OF = re.compile(r"-([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\.jsonl$")
IPC_MAX = 1048576


def ipc_frame(doc):
    """One message of Codex's IPC socket: a 4-byte little-endian length, then the JSON."""
    body = json.dumps(doc).encode()
    return struct.pack("<I", len(body)) + body


def ipc_reply(sock, request, seconds):
    """-> the response to `request` read from Codex's IPC socket within `seconds`, or None. Broadcasts and other replies are skipped."""
    buf, end = b"", time.time() + seconds
    sock.settimeout(0.5)
    while time.time() < end:
        try:
            chunk = sock.recv(65536)
        except socket.timeout:
            continue
        except OSError:
            return None
        if not chunk:
            return None
        buf += chunk
        while len(buf) >= 4:
            size = struct.unpack("<I", buf[:4])[0]
            if size == 0 or size > IPC_MAX:
                return None
            if len(buf) < 4 + size:
                break
            try:
                doc = json.loads(buf[4 : 4 + size].decode("utf-8", "replace"))
            except ValueError:
                doc = None
            buf = buf[4 + size :]
            if isinstance(doc, dict) and doc.get("type") == "response" and doc.get("requestId") == request:
                return doc
    return None


def ipc_request(sock, method, version, params, seconds, target=None):
    """-> the response to one request on an open, initialized Codex IPC connection (None when none came in time). `target`: the client id of
    the window that owns the thread, as the extension itself addresses a thread's owner."""
    ask = str(uuid.uuid4())
    doc = {"type": "request", "requestId": ask, "method": method, "version": version, "params": params}
    if method.startswith("thread-follower-"):
        doc["timeoutMs"] = 20000
    if target:
        doc["targetClientId"] = target
    sock.sendall(ipc_frame(doc))
    return ipc_reply(sock, ask, seconds)


def ipc_open(path):
    """-> a connected, initialized socket to Codex's IPC router, or None."""
    sock = socket.socket(socket.AF_UNIX)
    try:
        sock.settimeout(5)
        sock.connect(path)
        hello = ipc_request(sock, "initialize", 0, {"clientType": "lifeos-dispatch"}, 5)
        if (hello or {}).get("resultType") == "success":
            return sock
    except OSError:
        pass
    sock.close()
    return None


def thread_owner(sock, thread):
    """-> the client id of the VS Code window that has this Codex thread open (Codex's own `thread-owner-discovery`), or None. Read-only."""
    found = ipc_request(sock, "thread-owner-discovery", 1, {"hostId": "local", "conversationId": thread}, 8) or {}
    return found.get("handledByClientId") if found.get("resultType") == "success" else None


def thread_model(thread):
    """-> the model the thread last ran a turn on (from its own rollout), or None."""
    path = codex_rollout(thread)
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 262144))
            tail = f.read().decode("utf-8", "replace")
    except (OSError, TypeError):
        return None
    found = re.findall(r'"model"\s*:\s*"([^"]+)"', tail)
    return found[-1] if found else None


CODEX_MODEL = "gpt-6-luna"  # the model a Codex window LIFE OS opens runs on (Jim, Nov 30 2026: Luna); a new window's opening turn names it, never leaving it to ~/.codex/config.toml


def start_turn_params(thread, text, model=None):
    """The IPC `thread-follower-start-turn` params for one turn. `model` names the model outright (an opening turn); without it the thread's own last model is sent."""
    model = model or thread_model(
        thread
    )  # a resumed thread can come back with no model set: the turn then fails on an empty model
    return {
        "conversationId": thread,
        "turnStart": {
            "request": {
                "threadId": thread,
                "clientUserMessageId": str(uuid.uuid4()),
                "input": [{"type": "text", "text": text, "text_elements": []}],
                **(
                    {
                        "model": model,
                        "collaborationMode": {
                            "mode": "default",
                            "settings": {"model": model, "reasoning_effort": None, "developer_instructions": None},
                        },
                    }
                    if model
                    else {}
                ),
            },
            "context": {
                "useAppServerPermissionDefault": True,
                "inheritThreadSettings": True,
                "attachments": [],
                "commentAttachments": [],
            },
        },
    }


def codex_ipc():
    """-> the path of Codex's own IPC socket (the VS Code extension's router, `~/.codex/ipc/ipc.sock`) when it is a socket this user owns, or None."""
    path = os.path.join(CODEX, "ipc", "ipc.sock")
    try:
        info = os.stat(path)
    except OSError:
        return None
    return path if stat.S_ISSOCK(info.st_mode) and info.st_uid == os.getuid() and len(path) < 104 else None


def rollout_shows(path, nonce, tries=10):
    """True once the one-time tag is in the last 256 KB of a Codex rollout (the thread's own record of what it received)."""
    for _ in range(tries):
        try:
            with open(path, "rb") as f:
                f.seek(max(0, os.path.getsize(path) - 262144))
                if nonce in f.read().decode("utf-8", "replace"):
                    return True
        except OSError:
            pass
        time.sleep(POLL)
    return False


def deliver_codex(agent, row, text, nonce):
    """Give the task to a Codex window outside Orca (Codex in VS Code) through Codex's own IPC socket: `thread-follower-start-turn` goes to the window
    that owns the thread, which starts the turn itself, as when Jim types there (no second writer on the thread, no keys typed, no new credential).
    Only an idle or finished thread is started; a running turn is refused `window_busy`. The thread's own rollout is read for the one-time tag."""
    found = THREAD_OF.search(os.path.basename(str(row.get("path") or "")))
    where = f"{agent} {row['surface']} {row['id']}"
    if found is None:
        return f"refused window_not_promptable {where}", 11
    if codex_state(row["path"]) == "working":
        return f"refused window_busy {where}", 17
    path = codex_ipc()
    if path is None:  # no Codex window that could own the thread is running its router
        return f"refused window_not_promptable {where}", 11
    thread = found.group(1)
    sock = ipc_open(path)
    if sock is None:
        return f"refused deliver_failed {where}", 12
    try:
        with sock:
            owner = thread_owner(sock, thread)  # addressed to the window that has it open, as the extension does
            answer = (
                ipc_request(sock, "thread-follower-start-turn", 2, start_turn_params(thread, text), 25, owner) or {}
            )
    except OSError:
        return f"refused deliver_failed {where}", 12
    if answer.get("resultType") != "success":
        # the router's answer can be lost while the turn still starts (Dec 4 2026: a timeout, and the turn ran): the thread's own rollout decides
        if owner and rollout_shows(row["path"], nonce):
            return f"delivered {agent} {row['surface']} {row['id']} codex_ipc confirmed", 0
        # no Codex window has this thread open (closed, or moved to another app): nothing to hand it to
        reason = "thread_not_open" if answer.get("error") == "no-client-found" or not owner else "deliver_failed"
        return f"refused {reason} {where}", 12
    seen = "confirmed" if rollout_shows(row["path"], nonce) else "unconfirmed"
    return f"delivered {agent} {row['surface']} {row['id']} codex_ipc {seen}", 0


VSCODE_THREADS = "vscode-codex"  # under STATE: one record per Codex thread started from here in VS Code (name, ticket, key, thread id, time)
CODEX_BIN = os.path.join(HOME, ".local", "bin", "codex")
OPEN = "/usr/bin/open"
SEED_WAIT = 120  # seconds the short seed turn may take
OWN_WAIT = 300  # seconds VS Code may take to open the thread (a VS Code window on another desktop opens it late)
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
VSCODE_SLOTS = "vscode-slots"  # under STATE: one file per VS Code Codex name (vsc-cx1) holding the chat that took it; it outlives a VS Code restart


def slot_save(agent, thread):
    """Remember which Codex chat holds this VS Code slot name, so a dispatch after a restart can open that same chat again."""
    folder = os.path.join(STATE, VSCODE_SLOTS)
    try:
        os.makedirs(folder, mode=0o700, exist_ok=True)
        with open(os.path.join(folder, agent + ".json"), "w") as f:
            json.dump({"agent": agent, "thread": thread, "at": time.time()}, f)
    except OSError:
        pass


def slot_thread(agent):
    """-> the thread id that holds this slot name, when its rollout still exists in Jim's Codex home, else None."""
    try:
        with open(os.path.join(STATE, VSCODE_SLOTS, agent + ".json"), "rb") as f:
            rec = json.loads(f.read(1024).decode("utf-8", "replace"))
    except (OSError, ValueError):
        return None
    thread = rec.get("thread") if isinstance(rec, dict) and rec.get("agent") == agent else None
    return thread if UUID.match(str(thread or "")) and codex_rollout(thread) else None


def duplicate_host(row, named):
    """Is this row the registry entry of a shared Codex host (the VS Code app-server) whose name a thread of its own now holds? The host names no thread,
    so it is never a second window of that slot: it is hidden from the list (never stopped, never touched)."""
    return bool(
        row.get("registered")
        and not row.get("thread")
        and row["agent"] in named
        and shared_codex_host(row, int(row["id"]))
    )


ATTRIBUTION = "attribution"
DISPATCH_KEY = re.compile(r"\(dispatch key ([A-Za-z0-9_.:@-]{1,128})\)")


def stamp_of(row):
    """What makes this row the same window later: its thread, else its process start time."""
    return row.get("thread") or started_of(row["id"]) or ""


def note_attribution(row, ticket, key):
    """A task handed to a live window changes what that window is on: remember it beside the registry, bound to the window's own stamp, so a reused
    window never keeps listing its first dispatch."""
    folder = os.path.join(STATE, ATTRIBUTION)
    try:
        os.makedirs(folder, mode=0o700, exist_ok=True)
        with open(os.path.join(folder, str(row["id"]) + ".json"), "w") as f:
            f.write(json.dumps({"ticket": ticket, "key": key, "stamp": stamp_of(row)}))
    except OSError:
        pass


def overlay_attribution(rows):
    """Show each reused window on the ticket and key of the task it was last handed, only while the note still matches that very window (its thread or
    its process start time); a note of a window that is gone is ignored."""
    for r in rows:
        try:
            with open(os.path.join(STATE, ATTRIBUTION, str(r["id"]) + ".json")) as f:
                note = json.loads(f.read(1024))
        except (OSError, ValueError):
            continue
        if (
            isinstance(note, dict)
            and note.get("stamp")
            and note["stamp"] == stamp_of(r)
            and re.fullmatch(r"LIFE-[0-9]{1,6}", str(note.get("ticket")))
            and re.fullmatch(r"[A-Za-z0-9_.:@-]{1,128}", str(note.get("key")))
        ):
            r["ticket"], r["key"] = note["ticket"], note["key"]


def thread_number(thread):
    """The id a Codex thread started here in VS Code is listed with: 8 digits starting with 9, made from its thread id, never a process id (one
    VS Code window runs one Codex process for all of its threads)."""
    return "9" + str(int(thread.replace("-", ""), 16) % 10**7).zfill(7)


def thread_records():
    """-> the records of the Codex threads started from here in VS Code."""
    folder, out = os.path.join(STATE, VSCODE_THREADS), []
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return out
    for name in names:
        try:
            with open(os.path.join(folder, name), "rb") as f:
                rec = json.loads(f.read(4096).decode("utf-8", "replace"))
        except (OSError, ValueError):
            continue
        if (
            isinstance(rec, dict)
            and UUID.match(str(rec.get("thread") or ""))
            and valid_name(str(rec.get("agent") or ""))
            and re.fullmatch(r"LIFE-[0-9]{1,6}|-", str(rec.get("ticket") or ""))
            and re.fullmatch(r"[A-Za-z0-9_.:@-]{1,128}", str(rec.get("key") or ""))
        ):
            out.append(rec)
    return out


def codex_rollout(thread):
    """-> the rollout of a thread in Jim's own Codex home (the one VS Code shows), or None."""
    found = glob.glob(os.path.join(CODEX, "sessions", "*", "*", "*", "rollout-*-" + thread + ".jsonl"))
    return found[0] if found else None


def vscode_threads():
    """-> rows of the Codex threads started from here in VS Code that a VS Code window has open now (asked of Codex's own owner discovery), and
    of those started in the last 5 minutes, which VS Code may not have opened yet. Each is its own window `vsc-cx<N>`."""
    records = thread_records()
    if not records:
        return []
    path = codex_ipc()
    sock = ipc_open(path) if path else None
    rows = []
    try:
        for rec in records:
            began = float(rec.get("started") or 0)
            young = 0 <= time.time() - began <= STARTING
            if not young and (sock is None or thread_owner(sock, rec["thread"]) is None):
                continue
            rows.append(
                {
                    "agent": rec["agent"],
                    "ticket": rec["ticket"],
                    "key": rec["key"],
                    "surface": "vscode",
                    "id": thread_number(rec["thread"]),
                    "started": when(began * 1000),
                    "path": codex_rollout(rec["thread"]),
                    "thread": rec["thread"],
                }
            )
    except OSError:
        pass
    finally:
        if sock is not None:
            sock.close()
    return rows


def vscode_start(agent, ticket, key, prompt_file, folder):
    """Start a Codex window in VS Code for one dispatch -> (answer, exit code). One short read-only seed turn (`codex exec`) makes a new thread in
    Jim's own Codex home whose first prompt carries the start marker; VS Code opens it through the Codex extension's own link
    (`vscode://openai.chatgpt/local/<thread>`); once a VS Code window has it open, the start prompt goes to that window as a turn through Codex's
    IPC, as delivery does, and the one-time tag in the thread's rollout confirms it. No keys are typed and no credential is new."""
    try:
        with open(prompt_file, "rb") as f:
            prompt = f.read().decode("utf-8", "replace")
    except OSError:
        return "refused bad_request", 2
    marker = f"lifeos-agent={agent}:{ticket}:{key} lifeos-surface=vscode"
    held = slot_thread(
        agent
    )  # the chat that already holds this name (before a VS Code restart): open it again, never a second chat
    if held is not None and any(r["agent"] == agent for r in sessions()[0]):
        return f"refused window_live {agent}", 17
    seed = (
        f"{marker}\nThis Codex thread was opened by the LIFE OS orchestrator as {agent.upper()} for {ticket}; its task comes as the next"
        " message. Reply with the single word: ready"
    )
    out = ""
    try:
        done = (
            None
            if held is not None
            else subprocess.run(
                [CODEX_BIN, "exec", "--json", "--sandbox", "read-only", seed],
                cwd=folder,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=SEED_WAIT,
                check=False,
            )
        )
        out = done.stdout.decode("utf-8", "replace") if done else ""
    except (OSError, subprocess.TimeoutExpired):
        out = ""
    thread = held
    for entry in out.splitlines():
        try:
            doc = json.loads(entry)
        except ValueError:
            continue
        if (
            isinstance(doc, dict)
            and doc.get("type") == "thread.started"
            and UUID.match(str(doc.get("thread_id") or ""))
        ):
            thread = doc["thread_id"]
            break
    if thread is None:
        return f"refused seed_failed {agent}", 7
    slot_save(agent, thread)
    where = f"{agent} vscode {thread_number(thread)}"
    try:
        os.makedirs(os.path.join(STATE, VSCODE_THREADS), exist_ok=True)
        with open(os.path.join(STATE, VSCODE_THREADS, thread + ".json"), "w") as f:
            json.dump({"agent": agent, "ticket": ticket, "key": key, "thread": thread, "started": time.time()}, f)
    except OSError:
        return "refused no_state", 2
    if run([OPEN, "vscode://openai.chatgpt/local/" + thread]) is None:
        return f"refused no_gui_session {where}", 7
    sock, wait = (
        None,
        time.time() + OWN_WAIT,
    )  # right after a VS Code restart the extension's socket appears a few seconds late
    while sock is None and time.time() < wait:
        path = codex_ipc()
        sock = ipc_open(path) if path else None
        if sock is None:
            time.sleep(POLL * 3)
    if sock is None:
        return f"refused window_not_promptable {where}", 11
    nonce = uuid.uuid4().hex[:10]
    try:
        with sock:
            end, owner = time.time() + OWN_WAIT, None
            while owner is None and time.time() < end:
                owner = thread_owner(sock, thread)
                if owner is None:
                    time.sleep(POLL * 3)
            if owner is None:
                return f"refused thread_not_open {where}", 12
            ipc_request(
                sock,
                "thread-follower-start-turn",
                2,
                start_turn_params(thread, f"(task {nonce}) {prompt}", CODEX_MODEL),
                25,
                owner,
            )
    except OSError:
        pass  # the router's answer can be lost while the turn still starts: the rollout decides
    rollout = codex_rollout(thread)
    seen = "confirmed" if rollout and rollout_shows(rollout, nonce, tries=30) else "unconfirmed"
    return f"delivered {where} codex_ipc {seen}", 0


def deliver_row(agent, row, text, nonce):
    """The one way in for each kind of window: an Orca tab is typed into with Orca's own send, a Codex window outside Orca gets a turn through
    Codex's IPC socket, a Claude window a message on its own socket."""
    if row["surface"] == "orca" and row.get("handle") and not row.get("registered"):
        return deliver_orca(agent, row, text, nonce)
    if is_codex(row.get("path")):
        return deliver_codex(agent, row, text, nonce)
    return deliver_socket(agent, row, text, nonce)


FREE = ("idle", "finished")


def free_name(agent, pid):
    """-> (answer, code): give back the name of ONE window that is not working (Jim, Dec 7 2026: an idle window frees its name by itself). Only a window that registered itself,
    or a Codex thread named here, can be freed; its record is moved to a `retired` folder beside the live one (kept as evidence) and the process is left running, unnamed: if it
    ever asks `tools/agent_name.sh` again it takes the next free name like any new window. A working or unreadable window, a window started from here (its tab marker owns the
    name until it ends) and a name nobody holds are refused with a fixed word. The caller (the orchestrator) has already checked that Concord shows no claim for the window."""
    if not valid_name(agent) or not str(pid).isdigit():
        return "refused bad_request", 2
    fixed = NAME_RE.match(agent)
    if (
        fixed
        and int(fixed.group(3)) in FIXED_SLOTS.get((fixed.group(1), fixed.group(2)), ())
        and fixed.group(1) + "-" + fixed.group(2) not in wanted_slots()
    ):
        return f"refused fixed_slot {agent}", 16  # a fixed named window keeps its name until a fresh chat asked for it
    rows = [r for r in sessions()[0] if r["agent"] == agent and str(r["id"]) == str(pid)]
    if not rows:
        return f"refused none_live {agent}", 11
    row = rows[0]
    if state_of(row) not in FREE:
        return f"refused not_idle {agent}", 13
    if row.get("thread"):
        folder = os.path.join(STATE, VSCODE_THREADS)
        entry = os.path.join(folder, row["thread"] + ".json")
        gone = os.path.join(folder, "retired")
    elif row.get("registered"):
        entry = os.path.join(REGISTRY, str(row["id"]))
        gone = os.path.join(os.path.dirname(REGISTRY.rstrip("/")), "registered-retired")
    else:
        return f"refused not_registered {agent}", 12
    try:
        os.makedirs(gone, mode=0o700, exist_ok=True)
        os.replace(entry, os.path.join(gone, os.path.basename(entry)))
    except OSError:
        return f"refused free_failed {agent}", 14
    if row.get("thread"):
        try:
            os.remove(os.path.join(STATE, VSCODE_SLOTS, agent + ".json"))
        except OSError:
            pass
    return f"freed {agent} {row['id']}", 0


WANTED = "slot-wanted"
WANTED_FRESH_SECONDS = 900


def mark_wanted(place, prog):
    """A fresh chat asked for a fixed slot and every holder was live: leave one marker (`slot-wanted/<place>-<prog>`) so the orchestrator, which alone can read Concord, may
    give the name of a holder that is idle and holds no claim back at its next list. Nothing is freed here."""
    if (place, prog) not in FIXED_SLOTS or not FIXED_SLOTS[(place, prog)]:
        return
    try:
        folder = os.path.join(STATE, WANTED)
        os.makedirs(folder, mode=0o700, exist_ok=True)
        with open(os.path.join(folder, f"{place}-{prog}"), "w") as f:
            f.write(str(int(time.time())))
    except OSError:
        pass


def clear_wanted(place, prog):
    try:
        os.remove(os.path.join(STATE, WANTED, f"{place}-{prog}"))
    except OSError:
        pass


def wanted_slots():
    """-> the fixed slots (`vsc-cc`, ...: place and program) a fresh chat asked for within the last 15 minutes, sorted. Read-only."""
    folder = os.path.join(STATE, WANTED)
    out = []
    try:
        for name in sorted(os.listdir(folder)):
            if (
                re.fullmatch(r"(?:vsc|app)-c[cx]", name)
                and time.time() - os.path.getmtime(os.path.join(folder, name)) < WANTED_FRESH_SECONDS
            ):
                out.append(name)
    except OSError:
        pass
    return out


def retired_dir():
    return os.path.join(os.path.dirname(REGISTRY.rstrip("/")), "registered-retired")


def retired_live(only=None):
    """-> [(pid, agent, began, surface, path)]: entries moved to `registered-retired/` (a freed name, a shared-host label) whose process is still the same one,
    so its window is open and only its name is missing. Not those whose name another live window holds now, nor a name a fresh chat is waiting for."""
    live = registered()
    held = {agent for agent, _s, _r in live.values()}
    waiting = wanted_slots()
    found = []
    try:
        names = sorted(os.listdir(retired_dir()))
    except OSError:
        return found
    for pid in names:
        path = os.path.join(retired_dir(), pid)
        try:
            agent, began, surface, *_rest = open(path).read().split("\n")[:20]
        except (OSError, ValueError):
            continue
        fixed = NAME_RE.match(agent)
        if (
            not pid.isdigit()
            or pid in live
            or agent in held
            or not valid_name(agent)
            or surface not in SURFACES
            or (only and agent != only)
            or (fixed and f"{fixed.group(1)}-{fixed.group(2)}" in waiting)
            or not began
            or started_of(pid) != began
        ):
            continue
        found.append((pid, agent, began, surface, path))
    return found


def reattach(only=None):
    """-> [words]: give every open window that lost its registry entry its last name back, with the same Concord line, no typing. The entry moves back from
    `registered-retired/`; one name goes to one window, and a name freed for a waiting fresh chat stays free until that chat has taken it or 15 minutes pass."""
    done = []
    with slot_lock():
        taken = set()
        for pid, agent, _began, _surface, path in retired_live(only):
            if agent in taken:
                continue
            try:
                os.makedirs(REGISTRY, mode=0o700, exist_ok=True)
                os.replace(path, os.path.join(REGISTRY, pid))
            except OSError:
                continue
            taken.add(agent)
            done.append(f"reattached {agent} {pid}")
    return done


def unregistered(name):
    """-> (answer, code): an open window whose name was lost but cannot be given back now -> `unregistered <name> <id>`, code 0; none -> `none`, code 1."""
    found = retired_live(name)
    return (f"unregistered {found[0][1]} {found[0][0]}", 0) if found else ("none", 1)


HOLDS = "holds"  # under STATE: one file per held dispatch key, kept until the message is delivered or has failed
HOLD_LIFE = 1800  # seconds a held message waits for its window to be idle and listed before it ends failed
HOLD_TEXT_MAX = 8000


def hold_path(key):
    return os.path.join(STATE, HOLDS, key + ".json")


def hold_read(key):
    try:
        rec = json.loads(open(hold_path(key)).read())
    except (OSError, ValueError):
        return None
    return rec if isinstance(rec, dict) else None


def hold_write(rec):
    folder = os.path.join(STATE, HOLDS)
    os.makedirs(folder, mode=0o700, exist_ok=True)
    path = hold_path(rec["key"])
    with open(path + ".tmp", "w") as f:
        f.write(json.dumps(rec))
    os.replace(path + ".tmp", path)


def hold(agent, ticket, key, surface, window, text):
    """-> (answer, code): keep one dispatch for a window that is mid-turn, on this Mac, until the window is idle. The same key twice keeps the first record
    (a retry never holds it again). The 30-second restore job delivers it through the same `start` route and records `delivered` or `failed:<reason>`."""
    if (
        not valid_name(agent)
        or not re.fullmatch(r"LIFE-[0-9]{1,6}", ticket or "")
        or not re.fullmatch(r"[A-Za-z0-9_.:@-]{1,128}", key or "")
    ):
        return "refused bad_request", 2
    if hold_read(key) is None:
        hold_write(
            {
                "agent": agent,
                "ticket": ticket,
                "key": key,
                "surface": surface or "",
                "window": window or "",
                "text": (text or "")[:HOLD_TEXT_MAX],
                "created": time.time(),
                "status": "held",
            }
        )
    return f"held {key}", 0


def hold_finish(rec, status, reason=""):
    rec.update(status=status, reason=reason, finished=time.time(), text="")
    hold_write(rec)


def deliver_holds():
    """-> [words]: deliver every held message whose window is idle (or finished) and listed, by running the same `start` route a dispatch uses; a window that
    is still working keeps it held. A hold that cannot be delivered ends `failed` with a reason (`held_timeout`, `not_live`, or the refusal word) and
    is never dropped: `reply` shows it to the sender."""
    folder = os.path.join(STATE, HOLDS)
    try:
        names = sorted(n for n in os.listdir(folder) if n.endswith(".json"))
    except OSError:
        return []
    done = []
    rows = None
    for name in names:
        rec = hold_read(name[:-5])
        if not rec or rec.get("status") != "held" or not valid_name(rec.get("agent", "")):
            continue
        old = time.time() - float(rec.get("created") or 0) > HOLD_LIFE
        if rows is None:
            rows = sessions()[0]
        mine = [r for r in rows if r["agent"] == rec["agent"] and (not rec.get("window") or r["id"] == rec["window"])]
        if not mine:
            if old:
                hold_finish(rec, "failed", "not_live")
                done.append(f"failed {rec['key']} not_live")
            continue
        if state_of(mine[0]) not in FREE:
            if old:
                hold_finish(rec, "failed", "held_timeout")
                done.append(f"failed {rec['key']} held_timeout")
            continue
        words = ["start", rec["agent"], rec["ticket"], rec["key"]] + [
            w for w in (rec.get("surface"), mine[0]["id"]) if w
        ]
        script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "start-agent")
        try:
            out = subprocess.run(
                [script],
                input=rec.get("text", ""),
                capture_output=True,
                text=True,
                timeout=120,
                env={**os.environ, "SSH_ORIGINAL_COMMAND": " ".join(words)},
            )
            first = (out.stdout.splitlines() or [""])[0]
            code = out.returncode
        except (OSError, subprocess.SubprocessError):
            first, code = "", None
        if code == 0 and first.startswith("delivered "):
            hold_finish(rec, "delivered")
            done.append(f"delivered {rec['key']}")
        elif code == 17:
            continue  # busy with another ticket: still held
        else:
            word = first.split(" ", 1)[1].split(" ")[0] if first.startswith("refused ") else "start_failed"
            hold_finish(rec, "failed", re.sub(r"[^a-z_]", "", word)[:30] or "start_failed")
            done.append(f"failed {rec['key']} {rec['reason']}")
    return done


def free_self(pids, thread=""):
    """-> (answer, code): a window gives up its OWN name (`tools/agent_name.sh --free`): the registry entry of the closest of these process ids, or the record of the Codex
    thread `thread`, moves to the `retired` folder beside it (kept as evidence) and the process keeps running unnamed. A window started from here (its tab marker owns the name)
    and a window with no name are refused with a fixed word. Nothing about any other window is touched."""
    rows = sessions()[0]
    row = None
    if thread and UUID.match(thread):
        row = next((r for r in rows if r.get("thread") == thread), None)
    for pid in pids if row is None else []:
        row = next((r for r in rows if str(r["id"]) == str(pid)), None)
        if row:
            break
    if row is None or not valid_name(row.get("agent", "")):
        return "refused no_name", 11
    if row.get("thread"):
        entry = os.path.join(STATE, VSCODE_THREADS, row["thread"] + ".json")
        gone = os.path.join(STATE, VSCODE_THREADS, "retired")
    elif row.get("registered"):
        entry = os.path.join(REGISTRY, str(row["id"]))
        gone = os.path.join(os.path.dirname(REGISTRY.rstrip("/")), "registered-retired")
    else:
        return f"refused not_registered {row['agent']}", 12
    try:
        os.makedirs(gone, mode=0o700, exist_ok=True)
        os.replace(entry, os.path.join(gone, os.path.basename(entry)))
    except OSError:
        return f"refused free_failed {row['agent']}", 14
    return f"freed {row['agent']} {row['id']}", 0


def holder_of(agent, pid=None):
    """-> (answer, code): the Concord agent id of the ONE live window `agent` (or of the window `pid`), proved from the Mac's own process table and the runtime's own records,
    never typed or recorded: a Codex thread started from here is `codex:` plus the first 8 hex of the SHA-256 of its thread id; any other window is what `concord_id` derives from
    its own session record. Nothing provable, several windows of that name, or a name outside the slots is refused with a fixed word and nothing is guessed. The orchestrator takes the
    claim on this id before it delivers a task, so no window has to claim for itself."""
    if not valid_name(agent):
        return f"refused wrong_slot {agent}", 11
    rows = [r for r in sessions()[0] if r["agent"] == agent and (pid is None or r["id"] == pid)]
    if not rows:
        return f"refused none_live {agent}", 11
    if len(rows) > 1:
        return f"refused ambiguous_window {agent}", 15
    row = rows[0]
    holder = (
        "codex:" + hashlib.sha256(row["thread"].encode()).hexdigest()[:8]
        if row.get("thread")
        else concord_id(row["id"], row["id"], agent)
    )
    if not re.fullmatch(r"(?:claude-code|codex):[0-9a-f]{8}", holder):
        return f"refused no_identity {agent}", 12
    return holder, 0


CONCORD_IDS = "concord-ids"  # under STATE: one file per window name holding the Concord id it was last linked as
CONCORD_ID = re.compile(r"^(?:claude-code|codex):[0-9a-f]{8}$")
CONCORD_LINE = re.compile(r"^concord ((?:claude-code|codex):[0-9a-f]{8})$")
CONCORD_OWNER = (
    "Jim"  # the human accountable for every window's Concord record, so a supervisor of Jim's may free its claims
)
CONCORD_DEADLINE = 60  # seconds the whole link may take
CONCORD_MOVE_MAX = 25  # claims moved per link
# The window's own Concord server: the same ssh entry `.mcp.json` runs, with the id the Mac proved set for the session (the id wins over anything the caller passes).
CONCORD_SSH = [
    "/usr/bin/ssh",
    "-o",
    "BatchMode=yes",
    "-o",
    "ConnectTimeout=10",
    "-o",
    "ServerAliveInterval=15",
    "-o",
    "ServerAliveCountMax=2",
    "opc@lifeos-edge-01",
    "sudo",
    "-u",
    "concord",
    "env",
    "HOME=/home/concord",
    "CONCORD_REPO_ROOT=/home/concord/life-os-v7",
    "CONCORD_TELEMETRY_DISABLED=1",
    "DO_NOT_TRACK=1",
]
CONCORD_BIN = "/home/concord/.npm-global/bin/concord-mcp"


class ConcordFailed(Exception):
    """A Concord call that could not be made (`unreachable`) or that Concord refused (`refused`)."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


class ConcordLink:
    """One stdio JSON-RPC session with `concord-mcp` that speaks as exactly one window id."""

    def __init__(self, agent_id, popen=subprocess.Popen):
        self.n, self.deadline = 0, time.monotonic() + CONCORD_DEADLINE
        try:
            self.proc = popen(
                CONCORD_SSH + [f"CONCORD_AGENT_ID={agent_id}", CONCORD_BIN],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
            )
        except OSError:
            raise ConcordFailed("unreachable") from None
        self._send(
            {
                "jsonrpc": "2.0",
                "id": self._id(),
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "lifeos-register", "version": "1"},
                },
            }
        )
        self._read(self.n)
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def _id(self):
        self.n += 1
        return self.n

    def _send(self, message):
        try:
            self.proc.stdin.write(json.dumps(message) + "\n")
            self.proc.stdin.flush()
        except (OSError, ValueError):
            raise ConcordFailed("unreachable") from None

    def _read(self, want):
        while True:
            if time.monotonic() > self.deadline:
                raise ConcordFailed("unreachable")
            line = self.proc.stdout.readline()
            if not line:
                raise ConcordFailed("unreachable")
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if isinstance(message, dict) and message.get("id") == want:
                if "error" in message:
                    raise ConcordFailed("refused")
                return message.get("result") or {}

    def call(self, tool, arguments):
        """-> the structured content of one tools/call (or its text parsed as JSON); a tool error is `refused`."""
        ident = self._id()
        self._send(
            {"jsonrpc": "2.0", "id": ident, "method": "tools/call", "params": {"name": tool, "arguments": arguments}}
        )
        result = self._read(ident)
        if result.get("isError"):
            raise ConcordFailed("refused")
        if isinstance(result.get("structuredContent"), (dict, list)):
            return result["structuredContent"]
        for block in result.get("content") or []:
            if isinstance(block, dict) and isinstance(block.get("text"), str):
                try:
                    return json.loads(block["text"])
                except ValueError:
                    return {}
        return {}

    def close(self):
        try:
            self.proc.stdin.close()
            self.proc.terminate()
        except (OSError, ValueError):
            pass


SANDBOX = False


def concord_open(agent_id):
    """-> a Concord session speaking as `agent_id` (replaced in tests)."""
    return ConcordLink(agent_id)


def _dig(value, names, depth=0):
    """The first value under any of `names`, searched through dicts and lists (bounded)."""
    if depth > 5:
        return None
    if isinstance(value, dict):
        for name in names:
            if name in value:
                return value[name]
        for item in value.values():
            found = _dig(item, names, depth + 1)
            if found is not None:
                return found
    elif isinstance(value, list):
        for item in value[:300]:
            found = _dig(item, names, depth + 1)
            if found is not None:
                return found
    return None


def _task_of(result):
    task = _dig(result, ("task",))
    return task if isinstance(task, dict) else result if isinstance(result, dict) else {}


def _holder_of_task(task):
    for key in ("agentId", "agent_id", "ownerAgentId", "owner_agent_id"):
        value = task.get(key)
        if isinstance(value, str) and value:
            return value
    return ""


def _held_by(workspace):
    """-> [(holder id, task id)] from the workspace's `active` list; [] when Concord gave none."""
    active = workspace.get("active") if isinstance(workspace, dict) else None
    return [
        (t["agentId"], t["taskId"])
        for t in (active if isinstance(active, list) else [])
        if isinstance(t, dict) and isinstance(t.get("agentId"), str) and isinstance(t.get("taskId"), str)
    ]


def earlier_ids(agent, new, held):
    """-> the Concord ids this slot name held before `new`: the id the last link recorded for the name, and the holder of any `window/<name>/...` task Concord shows."""
    found = set()
    try:
        with open(os.path.join(STATE, CONCORD_IDS, agent)) as f:
            found.add(f.read(64).strip())
    except OSError:
        pass
    found.update(h for h, t in held if t.startswith(f"window/{agent}/"))
    open_now = {recorded_concord(r) for r in sessions()[0] if valid_name(r["agent"]) and r["agent"] != agent}
    return sorted(
        i for i in found if CONCORD_ID.match(i) and i != new and i not in open_now
    )  # never an id another live window holds


def take_over(client, agent, new, old):
    """-> the number of claims moved from `old` to `new`: the window's own session, whose agent Jim owns, takes each claim of its slot's earlier id the way Concord's
    supervisor does (a forced, version-checked reassign, then the window accepts it), and leaves one `[takeover]` note on each. A task whose human owner is not Jim, or with
    a handoff pending, is left alone."""
    moved = 0
    todo = [t for h, t in _held_by(client.call("inspect_work", {})) if h == old][:CONCORD_MOVE_MAX]
    for task_id in todo:
        detail = client.call("inspect_work", {"task_id": task_id})
        task = _task_of(detail)
        version = task.get("version")
        if (
            _holder_of_task(task) != old
            or task.get("owner") != CONCORD_OWNER
            or type(version) is not int
            or _dig(detail, ("pending_handoff",))
        ):
            continue
        reason = f"Takeover: {agent} re-registered as {new}; its earlier id {old} held this claim."
        try:
            client.call(
                "transfer_work",
                {
                    "action": "reassign",
                    "task_id": task_id,
                    "to_agent_id": new,
                    "expected_version": version,
                    "force": True,
                    "reason": reason,
                },
            )
            after = _task_of(client.call("inspect_work", {"task_id": task_id}))
            if type(after.get("version")) is int:
                client.call(
                    "transfer_work",
                    {"action": "accept", "task_id": task_id, "expected_version": after["version"], "reason": reason},
                )
        except ConcordFailed as error:
            if error.reason != "refused":
                raise
            continue
        if _holder_of_task(_task_of(client.call("inspect_work", {"task_id": task_id}))) != new:
            continue
        if task_id.startswith(f"window/{agent}/"):
            continue  # the slot's own earlier window record is not a claim: it is retired, not counted or noted
        moved += 1
        try:
            client.call(
                "update_work",
                {
                    "operation": "record",
                    "kind": "decision",
                    "task_id": task_id,
                    "content": f"[takeover] {agent} re-registered: claim moved from {old} to {new}.",
                },
            )
        except ConcordFailed as error:
            if error.reason != "refused":
                raise
    return moved


def retire_old_windows(client, agent, new):
    """-> the number of the slot's older `window/<agent>/...` records closed: a window holds ONE record, so after a re-register the ones an earlier id left (and
    that the takeover moved here) are finished by the window that now holds them. Anything not held by `new`, or with a handoff pending, is left alone."""
    own, closed = f"window/{agent}/{new.split(':')[1]}", 0
    for holder, task_id in _held_by(client.call("inspect_work", {})):
        if holder != new or task_id == own or not task_id.startswith(f"window/{agent}/"):
            continue
        detail = client.call("inspect_work", {"task_id": task_id})
        task = _task_of(detail)
        if type(task.get("version")) is not int or _dig(detail, ("pending_handoff",)):
            continue
        try:
            client.call(
                "finish_work",
                {
                    "task_id": task_id,
                    "expected_version": task["version"],
                    "outcome": "closed",
                    "what_changed": f"{agent} re-registered as {new}: this older window record is retired (one record per live window).",
                    "reason": "retired by the slot's own re-register",
                },
            )
            closed += 1
        except ConcordFailed as error:
            if error.reason != "refused":
                raise
    return closed


DEAD_SWEEP_GAP = 300  # seconds between two automatic dead-claim sweeps (a stamp file under STATE)


def claim_lines(client):
    """-> ['<task> <holder>'] for every active claim Concord shows, in a fixed order (the before and after lists of a sweep)."""
    return sorted(f"{t} {h}" for h, t in _held_by(client.call("inspect_work", {})))


def release_dead(client, me, task_id, holder, why):
    """-> True when one dead id's claim was released: the sweeping window takes it with the forced, version-checked reassign (as `take_over` does), accepts it, then releases it
    with the reason, so the task is unowned (`proposed`) and the next window of that name takes it with one line. A task whose human owner is not Jim, or with a handoff pending, is left."""
    detail = client.call("inspect_work", {"task_id": task_id})
    task = _task_of(detail)
    version = task.get("version")
    if (
        _holder_of_task(task) != holder
        or task.get("owner") != CONCORD_OWNER
        or type(version) is not int
        or _dig(detail, ("pending_handoff",))
    ):
        return False
    try:
        if task_id.startswith("window/"):
            if holder != me:  # a record this window already holds is finished as it is
                client.call(
                    "transfer_work",
                    {
                        "action": "reassign",
                        "task_id": task_id,
                        "to_agent_id": me,
                        "expected_version": version,
                        "force": True,
                        "reason": why,
                    },
                )
                after = _task_of(client.call("inspect_work", {"task_id": task_id}))
                client.call(
                    "transfer_work",
                    {"action": "accept", "task_id": task_id, "expected_version": after["version"], "reason": why},
                )
            after = _task_of(client.call("inspect_work", {"task_id": task_id}))
            client.call(
                "finish_work",
                {
                    "task_id": task_id,
                    "expected_version": after["version"],
                    "outcome": "closed",
                    "what_changed": why,
                    "reason": why,
                },
            )
            return True
        client.call(
            "transfer_work",
            {
                "action": "reassign",
                "task_id": task_id,
                "to_agent_id": me,
                "expected_version": version,
                "force": True,
                "reason": why,
            },
        )
        after = _task_of(client.call("inspect_work", {"task_id": task_id}))
        client.call(
            "transfer_work",
            {"action": "accept", "task_id": task_id, "expected_version": after["version"], "reason": why},
        )
        after = _task_of(client.call("inspect_work", {"task_id": task_id}))
        client.call(
            "transfer_work",
            {"action": "release", "task_id": task_id, "expected_version": after["version"], "reason": why},
        )
    except (ConcordFailed, KeyError) as error:
        if isinstance(error, ConcordFailed) and error.reason != "refused":
            raise
        return False
    return True


def dead_ids(client, me):
    """-> (held claims, sorted dead holder ids) or None when a listed window has no proved id (then nothing is called dead)."""
    linked = {recorded_concord(r) for r in sessions()[0] if valid_name(r["agent"])}
    if "" in linked:
        return None
    held = _held_by(client.call("inspect_work", {}))
    return held, sorted({h for h, _t in held if CONCORD_ID.match(h) and h not in linked | {me}})


def clear_dead_claims(client, me, name="", only=None):
    """-> (moved, released, closed) or None: a claim whose holder id is not a live window is moved to the live window of the same name when that is this window, or released
    (a dead window's own `window/...` record is closed); `only` limits it to those ids. A live window is one the Mac lists with a proved id; if any listed window has none, nothing is called dead (None).
    Ids that are not `claude-code:`/`codex:` plus 8 hex (the orchestrator, Oracle agents) are never touched."""
    found = dead_ids(client, me)
    if found is None:
        return None
    held, dead = found
    if only is not None:
        dead = [h for h in dead if h in only]
    moved = released = closed = 0
    for holder in dead:
        names = {t.split("/")[1] for h, t in held if h == holder and t.startswith("window/") and t.count("/") == 2}
        if name and name in names:
            moved += take_over(client, name, me, holder)
            closed += retire_old_windows(client, name, me)
        for h, t in [x for x in _held_by(client.call("inspect_work", {})) if x[0] == holder][:CONCORD_MOVE_MAX]:
            if release_dead(
                client,
                me,
                t,
                h,
                f"Window closed: {h} is not a live window; claim released for the next window of its name.",
            ):
                if t.startswith("window/"):
                    closed += 1
                else:
                    released += 1
    # this window's own record under a name it no longer has (a rename) is closed
    own = me.split(":")[1]
    for h, t in _held_by(client.call("inspect_work", {})):
        if h == me and t.startswith("window/") and name and t != f"window/{name}/{own}" and t.endswith("/" + own):
            if release_dead(client, me, t, h, f"{name} renamed this window; the old record is closed."):
                closed += 1
    return moved, released, closed


def sweep_dead(agent, pid=None):
    """-> (answer lines, code): `clear-claims`: the before list, the sweep, the after list, as the live window `agent` (or `pid`)."""
    answer, code = holder_of(agent, pid)
    if code:
        return [answer], code
    try:
        client = concord_open(answer)
    except ConcordFailed:
        return [f"refused concord_unreachable {agent}"], 20
    try:
        before = claim_lines(client)
        done = clear_dead_claims(client, answer, agent)
        after = claim_lines(client)
    except ConcordFailed:
        return [f"refused concord_unreachable {agent}"], 20
    finally:
        client.close()
    if done is None:
        return ["refused unlinked_window: a listed window has no proved id, so nothing is called dead"], 22
    return ["before"] + before + [f"moved={done[0]} released={done[1]} closed={done[2]}", "after"] + after, 0


def sweep_if_due():
    """-> a log word: at most once per DEAD_SWEEP_GAP, the restore job releases the claims of closed windows as the first live linked window (the claim ends unowned). An id must be
    dead on two passes in a row before its claims go, so a window that is only restarting (the 30-second restore job re-attaches it) keeps them."""
    if SANDBOX:  # a test home never reaches the real Concord
        return ""
    stamp = os.path.join(STATE, "dead-sweep")
    try:
        if time.time() - os.path.getmtime(stamp) < DEAD_SWEEP_GAP:
            return ""
    except OSError:
        pass
    rows = [r for r in sessions()[0] if valid_name(r["agent"]) and recorded_concord(r)]
    if not rows:
        return ""
    me, agent = recorded_concord(rows[0]), rows[0]["agent"]
    try:
        before = set(open(stamp).read().split())
    except OSError:
        before = set()
    client = concord_open(me)
    try:
        found = dead_ids(client, me)
        now = set(found[1]) if found else set()
        os.makedirs(STATE, mode=0o700, exist_ok=True)
        with open(stamp, "w") as f:
            f.write(" ".join(sorted(now)))
        confirmed = now & before
        if not confirmed:
            return f"dead-sweep waiting={len(now)}"
        moved, released, closed = clear_dead_claims(client, me, "", only=confirmed) or (0, 0, 0)
    finally:
        client.close()
    return f"dead-sweep {agent} released={released} closed={closed}"


def takeover(name, pids, surface, thread=""):
    """-> (one line, code): Jim tells a window "you are VSC-CC1". The closest claude process among `pids` takes exactly that name (renamed when it has another, registered when it has
    none), links in Concord (which moves the claims of the name's earlier id here and clears dead claims), and answers `<NAME> <concord id> moved=<n>`. A name another live window
    holds, a name outside the slots, or a window of another place or program is refused with one fixed word. No question is ever asked."""
    if not valid_name(name):
        return f"refused wrong_slot {name}", 11
    place, prog = NAME_RE.match(name).group(1), NAME_RE.match(name).group(2)
    names = ("codex", "claude") if prog == "cx" else ("claude",)
    pid = next((p for p in pids.split(",") if any(program_is_claude(p, n) for n in names)), None)
    began = started_of(pid) if pid else None
    if not began:
        return f"refused no_{names[0]}_process", 2
    rows = sessions()[0]
    if any(r["agent"] == name and r["id"] != pid for r in rows):
        return f"refused name_taken {name}", 13
    mine = next((r for r in rows if r["id"] == pid and valid_name(r["agent"])), None)
    if mine is not None and mine["agent"] != name:
        answer, code = rename(mine["agent"], name, pid)
        if code:
            return answer, code
    elif mine is None:
        if prog == "cx" and (len(codex_thread_ids(pid)) > 1 or (surface == "vscode" and UUID.match(thread or ""))):
            return "refused shared_codex_host", 2
        with slot_lock():
            os.makedirs(REGISTRY, mode=0o700, exist_ok=True)
            with open(os.path.join(REGISTRY, pid), "w") as f:
                f.write(f"{name}\n{began}\n{surface}\n")
    answer, code = link_concord(name, pid)
    if code:
        return answer, code
    words = answer.split()
    return f"{name.upper()} {words[2]} {words[3]}", 0


CONCORD_WINDOWS = "concord-windows"  # under STATE: for a window started from here (no registry entry): its linked id and the stamp that makes it the same window


def record_concord(agent, pid, cid, thread=None, row=None):
    """Write the linked Concord id into the window's own entry (the registry entry, or the Codex thread record; a window started from here has no entry and gets a
    stamped note) and remember it for the name."""
    try:
        if not thread and not os.path.exists(os.path.join(REGISTRY, str(pid))):
            os.makedirs(os.path.join(STATE, CONCORD_WINDOWS), mode=0o700, exist_ok=True)
            with open(os.path.join(STATE, CONCORD_WINDOWS, str(pid)), "w") as f:
                f.write(f"{cid}\n{stamp_of(row) if row else ''}\n")
        elif thread:
            path = os.path.join(STATE, VSCODE_THREADS, thread + ".json")
            with open(path) as f:
                rec = json.load(f)
            rec["concord"] = cid
            with open(path + ".tmp", "w") as f:
                json.dump(rec, f)
            os.replace(path + ".tmp", path)
        else:
            path = os.path.join(REGISTRY, str(pid))
            kept = [l for l in open(path).read().split("\n")[:40] if l and not CONCORD_LINE.match(l)]
            with open(path + ".tmp", "w") as f:
                f.write("\n".join(kept) + f"\nconcord {cid}\n")
            os.replace(path + ".tmp", path)
        os.makedirs(os.path.join(STATE, CONCORD_IDS), mode=0o700, exist_ok=True)
        with open(os.path.join(STATE, CONCORD_IDS, agent), "w") as f:
            f.write(cid)
    except (OSError, ValueError):
        return False
    return True


def link_concord(agent, pid=None):
    """-> (answer, code): link ONE live window in Concord: `start_work` as the window's own proved id with owner Jim (so a supervisor of Jim's can free
    its claims), move the claims its slot's earlier id held to the new id (a re-register after a restart is a takeover, never a second holder), and record the id in the
    window's own entry. `linked <name> <concord id> moved=<n>`, or `refused <reason>`: a window with no provable id, `concord_unreachable`, `concord_refused`. The id is derived
    from the Mac's own records and never typed; a refusal leaves the window unlinked (listed so) and changes nothing else."""
    answer, code = holder_of(agent, pid)
    if code:
        return answer, code
    new = answer
    row = next((r for r in sessions()[0] if r["agent"] == agent and (pid is None or r["id"] == pid)), None)
    if row is None:
        return f"refused none_live {agent}", 11
    try:
        client = concord_open(new)
    except ConcordFailed:
        return f"refused concord_unreachable {agent}", 20
    moved = 0
    try:
        client.call(
            "start_work",
            {
                "task_id": f"window/{agent}/{new.split(':')[1]}",
                "title": f"{agent.upper()} window",
                "kind": new.split(":")[0],
                "owner": CONCORD_OWNER,
                "agent_id": new,
                "summary": f"{agent.upper()} registered on the Mac; its claims are Jim's to free.",
                "expected_files": [],
            },
        )
        held = _held_by(client.call("inspect_work", {}))
        for old in earlier_ids(agent, new, held):
            moved += take_over(client, agent, new, old)
        retire_old_windows(client, agent, new)
        cleared = clear_dead_claims(
            client, new, agent
        )  # the claims of closed windows go back to the pool whenever a window registers
        moved += cleared[0] if cleared else 0
    except ConcordFailed as error:
        return f"refused concord_{'refused' if error.reason == 'refused' else 'unreachable'} {agent}", 20
    finally:
        client.close()
    if not record_concord(agent, row["id"], new, row.get("thread"), row):
        return f"refused record_failed {agent}", 21
    return f"linked {agent} {new} moved={moved}", 0


def recorded_concord(row):
    """-> the Concord id `link` recorded for this window, or "" (the registry entry, or the Codex thread record)."""
    try:
        if row.get("thread"):
            rec = next((r for r in thread_records() if r["thread"] == row["thread"]), {})
            return rec.get("concord", "") if CONCORD_ID.match(str(rec.get("concord", ""))) else ""
        if os.path.exists(os.path.join(REGISTRY, str(row["id"]))):
            for entry in open(os.path.join(REGISTRY, str(row["id"]))).read().split("\n")[3:40]:
                found = CONCORD_LINE.match(entry)
                if found:
                    return found.group(1)
            return ""
        cid, stamp, *_ = open(os.path.join(STATE, CONCORD_WINDOWS, str(row["id"]))).read().split("\n") + [""]
        return cid if CONCORD_ID.match(cid) and stamp and stamp == stamp_of(row) else ""
    except OSError:
        pass
    return ""


def ids():
    """-> one line per live named window: `<name> <window id> <concord id|unlinked>`. A window is linked only once `link` recorded its id; a window that never was
    (hand-started before this, or a link that failed) says `unlinked`, never a guess."""
    rows, _ = sessions()
    return [f"{r['agent']} {r['id']} {recorded_concord(r) or 'unlinked'}" for r in rows if valid_name(r["agent"])]


def deliver(agent, path, ticket=None, pid=None):
    """-> (answer, code): hand a new task to the agent's live session (see deliver_row). With a ticket, a session started for that ticket or a
    window Jim started himself (ticket `-`) takes it, and so does a window on another ticket that is idle or finished (Jim, Dec 2 2026:
    a finished window is promptable). One still working on another ticket is refused `window_busy`, never typed into (Jim, Nov 30 2026: a window
    busy with another ticket must not swallow new work), and nothing new is started beside it."""
    if not valid_name(agent):  # a name outside the permitted slots is history, never a routing target
        return f"refused wrong_slot {agent}", 11
    rows = [r for r in sessions()[0] if r["agent"] == agent]
    if (
        pid is not None
    ):  # Jim, Nov 30 2026: with several windows of one agent, the task goes to the one window named, never the first listed
        rows = [r for r in rows if r["id"] == pid]
    if not rows:
        return f"refused none_live {agent}", 11
    takers = [r for r in rows if ticket is None or r["ticket"] in (ticket, "-")]
    takers += [r for r in rows if r not in takers and state_of(r) in FREE]
    if not takers:
        return f"refused window_busy {agent} {rows[0]['surface']} {rows[0]['id']}", 17
    with open(path, "rb") as f:
        body = f.read().decode("utf-8", "replace")
    nonce = uuid.uuid4().hex[:10]
    text = f"(task {nonce}) {body}"
    orca = next((r for r in takers if r["surface"] == "orca" and r.get("handle") and not r.get("registered")), None)
    target = orca or takers[0]
    answer, code = deliver_row(agent, target, text, nonce)
    found = DISPATCH_KEY.search(body)
    if code == 0 and ticket and found:
        note_attribution(target, ticket, found.group(1))
    return answer, code


def program_is_claude(pid, program="claude"):
    """Is process `pid` this program (claude, or codex for a Codex window)? Tested by the first three words of its command line."""
    out = run([PS, "-o", "command=", "-p", str(pid)])
    return bool(out) and any(os.path.basename(w) == program for w in out.split()[:3])


ATTEST_CRED = re.compile(r"[a-z][a-z0-9-]{2,40}")
ATTEST_START = re.compile(r"[A-Za-z0-9:_]{10,40}")


def _parent(pid):
    out = (run([PS, "-o", "ppid=", "-p", str(pid)]) or "").strip()
    return out if out.isdigit() else ""


SESSION_UUID = re.compile(r"^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$")


def codex_thread_ids(pid):
    """-> the Codex thread ids process `pid` holds a writer lock open for (Codex's own `thread-writer-locks/<thread id>.lock`), read from the process's own open files."""
    out = run([LSOF, "-a", "-p", str(pid), "-Fn"])
    return {m.group(1) for x in (out or "").splitlines() if x.startswith("n") for m in [CODEX_LOCK.search(x)] if m}


def codex_concord_id(window_pid):
    """-> `codex:` plus the first 8 hex of the SHA-256 of the one thread this Codex process holds a writer lock for (the rule Concord's client applies to a
    Codex session id), or "-" when it holds none or several: a process hosting several threads (the VS Code app-server) is never one thread's identity."""
    ids = codex_thread_ids(window_pid)
    if len(ids) != 1:
        return "-"
    return "codex:" + hashlib.sha256(next(iter(ids)).encode()).hexdigest()[:8]


def concord_id(window_pid, proxy_pid, agent=""):
    """-> the Concord agent id of one Claude Code window, derived and never recorded: `claude-code:` plus the first 8 hex of the SHA-256 of the window's own
    session id (the rule Concord's own client applies to CLAUDE_CODE_SESSION_ID). The session id is read from Claude Code's own record of that process
    (`~/.claude/sessions/<pid>.json`, or the same file under an Orca profile's `home/sessions`, which must name this pid, be a live interactive session started when the process started) and, when the stdio client's
    environment shows one, the two must agree. -> "-" for anything else (a missing, stale or odd record, a disagreement, and every Codex surface)."""
    if re.search(r"-cx[0-9]+$", agent or ""):
        return codex_concord_id(window_pid)
    try:
        # a window Orca runs keeps its record under its profile's CLAUDE_CONFIG_DIR, not in ~/.claude: look in every registry folder
        folder = next(
            (
                d
                for d in [SESSIONS] + [os.path.join(h, "sessions") for h in profile_homes()]
                if os.path.exists(os.path.join(d, f"{window_pid}.json"))
            ),
            SESSIONS,
        )
        record = json.load(open(os.path.join(folder, f"{window_pid}.json")))
        began = started_of(window_pid)
        session = str(record.get("sessionId") or "")
        stamp = datetime.datetime.strptime(began, "%a %b %d %X %Y").timestamp() if began else None
        ok = (
            str(record.get("pid")) == str(window_pid)
            and SESSION_UUID.match(session)
            and isinstance(record.get("startedAt"), int)
            and stamp is not None
            and abs(record["startedAt"] / 1000 - stamp) <= 120
        )
    except (OSError, ValueError, TypeError):
        return "-"
    if not ok:
        return "-"
    seen = re.findall(
        r"(?:^| )CLAUDE_CODE_SESSION_ID=([0-9a-f-]{36})(?: |$)",
        run([PS, "-E", "-o", "command=", "-p", str(proxy_pid)]) or "",
    )
    if seen and set(seen) != {session} and str(proxy_pid) != str(window_pid):
        return "-"  # the client's own environment names another session: nothing is derived
    # (the window process itself may hold a stale session id it inherited from whatever launched it, such as VS Code started from another agent's shell; its own record decides then)
    return "claude-code:" + hashlib.sha256(session.encode()).hexdigest()[:8]


def attest(credential, proxy, start):
    """-> (answer, code): the registered window that owns this stdio client, read from the Mac's own process table and registry. Nothing is taken on trust:
    the process must still be the one started at `start` (a reused pid is refused), its own command line must name `credential`, and the window is the closest
    ancestor the registry lists, found by walking real parents (a caller's list of ancestors is never used). One window or a refusal; never a guess."""
    if not (
        ATTEST_CRED.fullmatch(credential or "") and (proxy or "").isdigit() and ATTEST_START.fullmatch(start or "")
    ):
        return "refused bad_request", 2
    began = started_of(proxy)
    if not began:
        return "refused proxy_gone", 12
    if began.replace(" ", "_") != start:
        return "refused proxy_reused", 13
    words = (run([PS, "-o", "command=", "-p", proxy]) or "").split()
    named = [words[i + 1] for i, w in enumerate(words[:-1]) if w == "--credential"] + [
        w.split("=", 1)[1] for w in words if w.startswith("--credential=")
    ]
    if named != [credential]:
        return "refused credential_mismatch", 14
    rows, _ = sessions()
    hop, seen = proxy, set()
    for _ in range(25):
        hop = _parent(hop)
        if not hop or hop in seen or hop in ("0", "1"):
            break
        seen.add(hop)
        found = [r for r in rows if r["id"] == hop and valid_name(r["agent"])]
        if len(found) > 1:
            return "refused ambiguous_window", 15
        if found:
            window_start = (started_of(hop) or "").replace(" ", "_")
            if not window_start:
                return "refused no_window", 11
            if re.search(r"-cx[0-9]+$", found[0]["agent"]) and len(codex_thread_ids(found[0]["id"])) > 1:
                return (
                    "refused ambiguous_window",
                    15,
                )  # one process hosting several Codex threads cannot say which thread a client belongs to
            bound = concord_id(found[0]["id"], proxy, found[0]["agent"])
            return f"attested {found[0]['agent']} {found[0]['id']} {found[0]['surface']} {window_start} {bound}", 0
    return "refused no_window", 11


def concord_self(proxy):
    """-> (answer, code): the Concord id of the registered window that owns this stdio client, from the Mac's own process table: the closest
    registered ancestor of `proxy`, its id derived by `concord_id` (never typed, never taken from a call). A refusal word when no single window owns it."""
    if not str(proxy).isdigit() or not started_of(proxy):
        return "refused proxy_gone", 12
    rows, _ = sessions()
    hop, seen = str(proxy), set()
    for _ in range(25):
        hop = _parent(hop)
        if not hop or hop in seen or hop in ("0", "1"):
            break
        seen.add(hop)
        found = [r for r in rows if r["id"] == hop and valid_name(r["agent"])]
        if len(found) > 1:
            return "refused ambiguous_window", 15
        if found:
            bound = concord_id(found[0]["id"], proxy, found[0]["agent"])
            return (bound, 0) if bound != "-" else ("refused no_session_id_for_window", 16)
    return "refused no_window", 11


def concord_id_of_env():
    """-> (answer, code): the Concord agent id of the session this process runs in, derived from the runtime's own session id (`CODEX_THREAD_ID` or
    `CLAUDE_CODE_SESSION_ID`) the way Concord names it: `<kind>:` plus the first 8 hex of the SHA-256 of that id. Nothing is typed or recorded."""
    for kind, sid in (
        ("codex", os.environ.get("CODEX_THREAD_ID", "").strip()),
        ("claude-code", os.environ.get("CLAUDE_CODE_SESSION_ID", "").strip()),
    ):
        if sid:
            return f"{kind}:{hashlib.sha256(sid.encode()).hexdigest()[:8]}", 0
    return "refused no_session_id", 2


def thread_agent(thread, pids):
    """-> the window name of the Codex thread `thread` (its own `CODEX_THREAD_ID`), or "". Two things must agree: a record this helper wrote for exactly
    that thread id, and a process among `pids` (the asker's own ancestors) that holds that thread's writer lock open (Codex's own evidence)."""
    if not UUID.match(thread or ""):
        return ""
    rec = next((r for r in thread_records() if r["thread"] == thread), None)
    if rec is None or not any(thread in codex_thread_ids(p) for p in pids):
        return ""
    return rec["agent"]


def shared_codex_host(row, pid):
    """Is this registered row a Codex process hosting several threads (the VS Code app-server)? Its name is then no one thread's name."""
    return bool(re.search(r"-cx[0-9]+$", row["agent"])) and len(codex_thread_ids(pid)) > 1


def whoami(pids, thread=""):
    """The agent name of the session that owns the closest of these process ids. A Codex thread (its `CODEX_THREAD_ID` given) is named by its own thread
    record first. A process that hosts several Codex threads names none of them: a thread with no record of its own gets "" (never the host's name, which
    belongs to the whole VS Code app-server and would make every thread on it the same window)."""
    named = thread_agent(thread, pids)
    if named:
        return named
    rows, _ = sessions()
    for pid in pids:
        row = next((r for r in rows if r["id"] == pid), None)
        if row:
            return "" if shared_codex_host(row, pid) else row["agent"]
    return ""


def slot_lock():
    """An exclusive lock on the slot table, held while a name is chosen and written, so two windows asking at once never get the same slot."""
    os.makedirs(STATE, mode=0o700, exist_ok=True)
    handle = open(os.path.join(STATE, "slots.lock"), "a")
    fcntl.flock(handle, fcntl.LOCK_EX)
    return handle


def holds_slot(row):
    """Does this live row hold its name? A registered Codex process that hosts several threads (the VS Code app-server) names no thread, so it holds none."""
    if row.get("thread") or not row.get("registered") or not re.search(r"-cx[0-9]+$", row["agent"]):
        return True
    return not shared_codex_host(row, int(row["id"]))


def next_name(place, prog):
    """-> the first permitted slot at this place and program that no live window holds (agent_sessions is the one source), or None when all are held.
    A slot whose window is gone (its process ended, its thread closed) is free again, so a replacement chat takes the same name."""
    used = set()
    for row in sessions()[0]:
        found = NAME_RE.match(row["agent"])
        if found and found.group(1) == place and found.group(2) == prog and holds_slot(row):
            used.add(int(found.group(3)))
    if (place, prog) == (
        "vsc",
        "cx",
    ) and not ipc_answers():  # no proof any thread is closed: every recorded thread keeps its slot
        used |= {int(NAME_RE.match(r["agent"]).group(3)) for r in thread_records()}
    free = next((n for n in slots_of(place, prog) if n not in used), None)
    return None if free is None else f"{place}-{prog}{free}"


def ipc_answers():
    """Can Codex's own owner discovery be asked right now? Without it a closed thread cannot be told from an open one."""
    path = codex_ipc()
    sock = ipc_open(path) if path else None
    if sock is None:
        return False
    sock.close()
    return True


def retire_stale_threads():
    """Move the records of Codex threads that are no longer open (and not just started) out of the live set, to `retired/` beside them: the name is
    free for the next chat, and the old record stays as audit evidence. A thread with no record keeps no name, and a retired one is never read again."""
    if not ipc_answers():  # no proof of death: retire nothing
        return
    live = {r["thread"] for r in vscode_threads()}
    folder = os.path.join(STATE, VSCODE_THREADS)
    gone = os.path.join(folder, "retired")
    for rec in thread_records():
        if rec["thread"] in live:
            continue
        try:
            os.makedirs(gone, mode=0o700, exist_ok=True)
            os.replace(os.path.join(folder, rec["thread"] + ".json"), os.path.join(gone, rec["thread"] + ".json"))
        except OSError:
            pass


def retire_duplicate_hosts():
    """Move the registry entry of a shared Codex host out of the live set (to `registered-retired/`, kept as evidence) when a thread record holds the same
    name and Codex's own owner discovery says that thread is open now. Only the label goes: the host process is never stopped. No answer from Codex, no move."""
    path = codex_ipc()
    sock = ipc_open(path) if path else None
    if sock is None:
        return
    try:
        owned = {r["agent"] for r in thread_records() if thread_owner(sock, r["thread"]) is not None}
    finally:
        sock.close()
    for pid, (agent, _surface, _renamed) in registered().items():
        if agent in owned and shared_codex_host({"agent": agent}, pid):
            gone = os.path.join(os.path.dirname(REGISTRY.rstrip("/")), "registered-retired")
            try:
                os.makedirs(gone, mode=0o700, exist_ok=True)
                os.replace(os.path.join(REGISTRY, pid), os.path.join(gone, pid))
            except OSError:
                pass


def register_thread(place, prog, pid, thread, surface):
    """-> (answer, code): a Codex thread on a process that hosts several threads (the VS Code app-server) asks for its name. The name is bound to the thread's
    own id (`CODEX_THREAD_ID`), which must be one this process holds a writer lock for, and is kept in the thread's own record, never in the host process's
    registry entry: one name per thread, the same name again on a repeat, and the host's name is never given to a thread. Refused `shared_codex_host`
    when the thread id is missing or is not held by this process."""
    if not UUID.match(thread or "") or thread not in codex_thread_ids(pid):
        return "refused shared_codex_host", 2
    named = thread_agent(thread, [pid])
    if named:
        return f"registered {named} {thread_number(thread)}", 0
    with slot_lock():
        retire_stale_threads()
        retire_duplicate_hosts()
        agent = next_name(place, prog)
        if agent is None:
            mark_wanted(place, prog)
            return "refused no_free_name", 2
        clear_wanted(place, prog)
        folder = os.path.join(STATE, VSCODE_THREADS)
        os.makedirs(folder, mode=0o700, exist_ok=True)
        rec = {"agent": agent, "ticket": "-", "key": "registered", "thread": thread, "started": time.time()}
        with open(os.path.join(folder, thread + ".json"), "w") as f:
            f.write(json.dumps(rec))
        if surface == "vscode":
            slot_save(agent, thread)
    return f"registered {agent} {thread_number(thread)}", 0


def register(place, prog, pids, surface, thread=""):
    """-> (answer, code): a session Jim started himself asks for its name: the closest claude process among these ids takes the lowest free name at
    its place, so Chat lists it by that name (never a number picked by hand)."""
    names = ("codex", "claude") if prog == "cx" else ("claude",)  # a Codex window registers like a Claude one
    pid = next((p for p in pids if any(program_is_claude(p, name) for name in names)), None)
    began = started_of(pid) if pid else None
    if not began:
        return f"refused no_{names[0]}_process", 2
    if prog == "cx" and (len(codex_thread_ids(pid)) > 1 or (surface == "vscode" and UUID.match(thread or ""))):
        return register_thread(place, prog, pid, thread, surface)
    mine = next((r for r in sessions()[0] if r["id"] == pid and valid_name(r["agent"])), None)
    if (
        mine is not None
    ):  # a window started from here already has its name (its marker): asking for one changes nothing and it stays stoppable
        return f"registered {mine['agent']} {pid}", 0
    with slot_lock():
        agent = next_name(place, prog)
        if agent is None:
            mark_wanted(place, prog)
            return "refused no_free_name", 2
        clear_wanted(place, prog)
        os.makedirs(REGISTRY, mode=0o700, exist_ok=True)
        with open(os.path.join(REGISTRY, pid), "w") as f:
            f.write(f"{agent}\n{began}\n{surface}\n")
    return f"registered {agent} {pid}", 0


CLAUDE_SLOTS = "claude-slots"  # under STATE: one file per fixed VS Code Claude name (vsc-cc1): the session it runs and its Concord line; it outlives a VS Code restart
REOPEN_AFTER = 60  # seconds between two reopen attempts of the same window


def vscode_running():
    return bool(run(["/usr/bin/pgrep", "-f", "Visual Studio Code.app/Contents/MacOS"]))


def retired_thread(agent):
    """-> the thread of the newest record in `vscode-codex/retired/` that held this name and whose rollout still exists, else None."""
    folder = os.path.join(STATE, VSCODE_THREADS, "retired")
    try:
        files = sorted(
            (os.path.join(folder, n) for n in os.listdir(folder) if n.endswith(".json")),
            key=os.path.getmtime,
            reverse=True,
        )
    except OSError:
        return None
    for path in files:
        try:
            rec = json.loads(open(path).read())
        except (OSError, ValueError):
            continue
        thread = rec.get("thread") if isinstance(rec, dict) and rec.get("agent") == agent else None
        if thread and UUID.match(str(thread)) and codex_rollout(thread):
            return thread
    return None


def unretire_thread(agent, thread):
    """Put a retired thread record and its slot back, so the reopened chat is listed under its own name again."""
    live = os.path.join(STATE, VSCODE_THREADS)
    old = os.path.join(live, "retired", thread + ".json")
    if os.path.exists(old) and not os.path.exists(os.path.join(live, thread + ".json")):
        try:
            os.replace(old, os.path.join(live, thread + ".json"))
        except OSError:
            return
    if slot_thread(agent) is None:
        slot_save(agent, thread)


def reopen_codex():
    """-> log lines: a named VS Code Codex window (vsc-cx1) whose recorded thread has no owner while Codex's own owner discovery answers (so the thread is
    proven closed) is opened again with the extension's own link for that exact thread, at most once a minute. Never another thread, never a new one."""
    folder = os.path.join(STATE, VSCODE_SLOTS)
    try:
        names = sorted(n for n in os.listdir(folder) if n.endswith(".json"))
    except OSError:
        names = []  # no slot file at all (the sweep took it): the fixed name is still looked up in retired/
    out, rows = [], None
    fixed = [f"vsc-cx{n}" for n in FIXED_SLOTS.get(("vsc", "cx"), ())]
    for agent in sorted({n[:-5] for n in names} | set(fixed)):
        thread = (slot_thread(agent) or retired_thread(agent)) if valid_name(agent) else None
        if not thread or not UUID.match(thread):
            continue
        rows = sessions()[0] if rows is None else rows
        if any(r["agent"] == agent for r in rows):
            continue
        if not ipc_answers():
            out.append(f"waiting {agent} codex_owner_discovery_silent")
            continue
        marker = os.path.join(STATE, CLAUDE_SLOTS, agent + ".opened")
        try:
            recent = time.time() - os.path.getmtime(marker) < REOPEN_AFTER
        except OSError:
            recent = False
        if recent or not vscode_running():
            continue
        unretire_thread(agent, thread)
        os.makedirs(os.path.dirname(marker), mode=0o700, exist_ok=True)
        with open(marker, "w") as f:
            f.write(str(time.time()))
        run([OPEN, "vscode://openai.chatgpt/local/" + thread])
        out.append(f"reopened {agent} {thread_number(thread)}")
    return out


def restore():
    """-> a short word: keep the VS Code Claude windows named after a restart. Each pass remembers the session and Concord line of every registered fixed-slot
    VS Code Claude window (`claude-slots/<name>.json`); a name whose window has no live registry entry is re-attached to the same session when that session
    runs again (same name, same Concord line); a Claude chat is never opened by link. A Codex window whose own thread is proven closed is reopened with its own thread link. Nobody types."""
    delivered = deliver_holds()  # a held message goes to its window the moment the window is idle
    again = (
        delivered + reattach()
    )  # any open window that lost its name gets its last one back, not only a VS Code Claude window
    listed = agents_json()
    if listed is None:
        return "; ".join(again) or "restore unreadable"
    by_pid = {str(x.get("pid")): x for x in listed if isinstance(x, dict)}
    by_session = {str(x.get("sessionId")): x for x in listed if isinstance(x, dict) and x.get("sessionId")}
    folder = os.path.join(STATE, CLAUDE_SLOTS)
    os.makedirs(folder, mode=0o700, exist_ok=True)
    live = registered()
    named = {agent for agent, _s, _r in live.values()}
    done = []
    for pid, (agent, surface, _renamed) in live.items():
        fixed = NAME_RE.match(agent)
        row = by_pid.get(pid)
        if (
            surface != "vscode"
            or not fixed
            or fixed.groups()[:2] != ("vsc", "cc")
            or not row
            or not row.get("sessionId")
        ):
            continue
        try:
            rest = open(os.path.join(REGISTRY, pid)).read().split("\n")[3:20]
            concord = next((x for x in rest if x.startswith("concord ")), "")
            with open(os.path.join(folder, agent + ".json"), "w") as f:
                f.write(
                    json.dumps(
                        {"agent": agent, "session": str(row["sessionId"]), "surface": surface, "concord": concord}
                    )
                )
        except OSError:
            continue
    for name in sorted(n for n in os.listdir(folder) if n.endswith(".json")):
        try:
            rec = json.loads(open(os.path.join(folder, name)).read())
        except (OSError, ValueError):
            continue
        if not isinstance(rec, dict):
            continue
        agent, session = rec.get("agent"), str(rec.get("session") or "")
        if agent in named or not valid_name(agent or "") or not UUID.match(session):
            continue
        row = by_session.get(session)
        if row is not None and str(row.get("pid")).isdigit():
            began = started_of(str(row["pid"]))
            if began:
                with slot_lock():
                    os.makedirs(REGISTRY, mode=0o700, exist_ok=True)
                    with open(os.path.join(REGISTRY, str(row["pid"])), "w") as f:
                        f.write(f"{agent}\n{began}\n{rec.get('surface') or 'vscode'}\n{rec.get('concord') or ''}\n")
                done.append(f"reattached {agent} {row['pid']}")
            continue
        # The exact session is not running: never open a chat by link for it (a link can open a blank one beside the real chat). Say so and wait.
        done.append(f"waiting {agent} session_not_running")
    done += reopen_codex()
    return "; ".join(again + done) or "restore nothing_to_do"


def rename(old, new, pid=None):
    """-> (answer, code): give the live window `old` the name `new` by rewriting its one registry entry (agent_sessions, status and tools/agent_name.sh
    read it, so they all show the new name), then tell the window in one line. A window whose screen cannot be read is renamed just the same. Refused,
    with a fixed word: bad_pattern (not a window name, another program, or another place than the window's surface), unknown_agent, ambiguous_window
    (several windows hold the name: say which id), name_taken (a live window holds `new`), sessions_unreadable (a source could not be read, so a holder
    could be missed), rename_failed. A name whose window closed is free."""
    if not valid_name(new):
        return "refused bad_pattern", 2
    rows, unreadable = sessions()
    mine = [r for r in rows if r["agent"] == old and (pid is None or r["id"] == pid)]
    if not mine:
        return (f"refused sessions_unreadable {old}", 10) if unreadable else (f"refused unknown_agent {old}", 11)
    if len(mine) > 1:
        return f"refused ambiguous_window {old}", 14
    row = mine[0]
    was, now = NAME_RE.match(old), NAME_RE.match(new)
    if was.group(2) != now.group(2) or (
        row["surface"] in PLACE_OF and PLACE_OF[row["surface"]] != now.group(1)
    ):  # the program stays; the place must be the one the window runs in
        return "refused bad_pattern", 2
    if new == old:
        return f"renamed {old} {new} {row['surface']} {row['id']} unchanged", 0
    holder = next((r for r in rows if r["agent"] == new), None)
    if holder:
        return f"refused name_taken {new} {holder['surface']} {holder['id']}", 13
    if unreadable:  # a live window holding `new` could be among the sources that could not be read
        return f"refused sessions_unreadable {old}", 10
    began = started_of(row["id"])
    if not began:
        return f"refused rename_failed {old}", 15
    surface = row["surface"] if row["surface"] in SURFACES else "other"
    path = os.path.join(REGISTRY, row["id"])
    try:
        os.makedirs(REGISTRY, mode=0o700, exist_ok=True)
        with open(path + ".tmp", "w") as f:
            f.write(
                f"{new}\n{began}\n{surface}\n"
                + ("" if row.get("registered") else "renamed\n")
                + "".join(l + "\n" for l in native_lines(path))
                + "".join(l + "\n" for l in _read_lines(path) if CONCORD_LINE.match(l))
            )
        os.replace(path + ".tmp", path)
    except OSError:
        return f"refused rename_failed {old}", 15
    row = {**row, "agent": new}
    cid = recorded_concord(row)
    if cid:  # the id follows the window to its new name: the old name's file must not keep naming this window, or the next window of that name would take its claims
        try:
            os.makedirs(os.path.join(STATE, CONCORD_IDS), mode=0o700, exist_ok=True)
            with open(os.path.join(STATE, CONCORD_IDS, new), "w") as f:
                f.write(cid)
            if open(os.path.join(STATE, CONCORD_IDS, old)).read(64).strip() == cid:
                os.remove(os.path.join(STATE, CONCORD_IDS, old))
        except OSError:
            pass
    text = "Registry renamed you from %s to %s. Sign as %s from now on." % (old.upper(), new.upper(), new.upper())
    nonce = uuid.uuid4().hex[:10]
    text = f"(notice {nonce}) {text}"
    told, _ = deliver_row(new, row, text, nonce)
    seen = (
        "notified"
        if told.endswith(" confirmed")
        else "unconfirmed"
        if told.startswith("delivered")
        else "not_delivered"
    )
    return f"renamed {old} {new} {row['surface']} {row['id']} {seen}", 0


def live(agent):
    rows, _ = sessions()
    return [r for r in rows if r["agent"] == agent]


def when_iso(iso):
    """A transcript line's UTC time (`2026-12-01T21:28:28.800Z`) as Jim reads it, Central Time 12-hour; None when it cannot be read."""
    try:
        moment = datetime.datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
        return moment.astimezone(zoneinfo.ZoneInfo("America/Chicago")).strftime("%b %d, %I:%M %p CT")
    except (TypeError, ValueError, OverflowError, OSError, KeyError):
        return None


def transcript_lines(path):
    """-> (the last 20 lines of what a Claude session's own transcript shows, the UTC time of the last of them) or None when the file cannot be read. The last
    megabyte is read: a transcript ends in large tool results and prompt records, so a smaller piece can hold fewer than 20 lines.
    Text blocks are kept as lines and a tool call is one `tool: <name>` line; nothing else of the transcript is returned. Read-only."""
    if is_codex(path):
        return codex_lines(path)
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 1048576))
            raw = f.read().decode("utf-8", "replace").splitlines()
    except (OSError, TypeError):
        return None
    text, stamps = [], []
    for entry in raw:
        try:
            doc = json.loads(entry)
            if doc.get("type") not in (
                "user",
                "assistant",
            ):  # not `api-request-blob` and the like: they hold the whole prompt sent to the model
                continue
            message = doc.get("message") or {}
            content = message.get("content")
        except (ValueError, AttributeError):
            continue
        parts = content if isinstance(content, list) else [{"type": "text", "text": content}]
        for part in parts:
            if isinstance(part, dict) and part.get("type") == "text" and part.get("text"):
                shown = [x for x in str(part["text"]).splitlines() if x.strip()]
            elif isinstance(part, dict) and part.get("type") == "tool_use":
                shown = ["tool: " + str(part.get("name"))[:80]]
            else:
                continue
            text.extend(shown)
            stamps.extend([doc.get("timestamp")] * len(shown))
    keep = [(x[:300], t) for x, t in zip(text, stamps)][-TAIL:]
    return [x for x, _ in keep], (keep[-1][1] if keep else None)


def transcript_last(path):
    """-> the time of the last line of a window's transcript in CT, or None (no file, no lines)."""
    got = transcript_lines(path)
    return when_iso(got[1]) if got and got[1] else None


def tail_of(row):
    """-> the lines `status` prints after the session's line. An Orca tab that can be found: its screen. Any other window with a transcript (one Jim
    started himself too: read-only, never stopped from here): `last_line_at=<CT or ->`, then its last 20 lines. A window whose transcript cannot be
    found or read: the one word `transcript_not_found <id>`, never an empty success."""
    if row["surface"] == "orca" and row.get("handle"):
        return [x[:300] for x in read_tail(row["handle"])][-TAIL:]
    got = transcript_lines(row["path"]) if row.get("path") else None
    if got is None:
        return ["transcript_not_found " + str(row["id"])]
    return ["last_line_at=" + (when_iso(got[1]) or "-")] + got[0]


REPLY_READ = (
    8388608  # the last 8 MB of a transcript are searched for the dispatch; an older one is `dispatch_not_found`
)
COMPACTED = "This session is being continued from a previous conversation"
REPLY_MAX = 6000  # characters of a reply returned; a longer one is cut at the end and says so


def owned_transcript(row):
    """-> the transcript of a live window: the one its row names, else the one its process writes (a Claude session's own registry, an Orca profile's
    too, or a Codex rollout), else None. Read-only."""
    if row.get("path"):
        return row["path"]
    pid = str(row.get("id") or "")
    found = session_transcript(pid) or codex_transcript(pid)
    if found or not pid.isdigit():
        return found
    for home in profile_homes():  # an Orca window keeps its session registry and transcripts in its profile's home
        try:
            with open(os.path.join(home, "sessions", pid + ".json"), "rb") as f:
                sid = str(json.loads(f.read(65536).decode("utf-8", "replace")).get("sessionId") or "")
        except (OSError, ValueError, AttributeError):
            continue
        if re.fullmatch(r"[0-9a-fA-F-]{8,64}", sid):
            for path in glob.glob(os.path.join(home, "projects", "*", sid + ".jsonl")):
                if os.path.isfile(path):
                    return path
    return None


def is_rollout(path):
    """True for a Codex rollout wherever it is kept: Jim's own Codex home, or the one a window started from here uses (~/.lifeos/agent-start/codex-home)."""
    return bool(path) and os.path.basename(str(path)).startswith("rollout-") and str(path).endswith(".jsonl")


def dispatch_mark(key):
    """The dispatch key as a task carries it: `(dispatch key <key>)` in a task given to a live window, or the marker of a window started for it."""
    return re.compile(
        r"(?:dispatch key |lifeos-agent=" + NAME + r":LIFE-[0-9]{1,6}:)" + re.escape(key) + r"(?![A-Za-z0-9_.:@-])"
    )


ROOM_POST = re.compile(r"(?:^|[_.])(?:update_work|finish_work|buzz_publish)$")
# the Buzz posts that end a turn; progress and evidence never do
BUZZ_LAST_WORD = ("completion", "blocker", "handoff_request")


def room_post(name, args):
    """-> the text a window reported as its turn's last word, or None: a signed Buzz completion, blocker or handoff request (`buzz_publish`,
    its `arguments.text`), or the older Concord update_work or finish_work call (its `content`, `summary` or `what_changed`)."""
    if not ROOM_POST.search(str(name or "")):
        return None
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            return None
    if not isinstance(args, dict):
        return None
    if str(name).endswith("buzz_publish"):
        inner = args.get("arguments")
        said = inner.get("text") if args.get("operation") in BUZZ_LAST_WORD and isinstance(inner, dict) else None
    else:
        said = args.get("content") or args.get("summary") or args.get("what_changed")
    return said.strip() if isinstance(said, str) and said.strip() else None


def reply_entries(path):
    """-> the transcript as (role, kind, text, time) in order: role user or assistant, kind text, tool, posted (what a tool call reported to Buzz or Concord,
    right after that tool), end, prompt_meta or summary; or None when it cannot be read.
    A Claude transcript and a Codex rollout give the same shape. Tool results, reasoning and developer messages are left out."""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - REPLY_READ))
            raw = f.read().decode("utf-8", "replace").splitlines()
    except (OSError, TypeError):
        return None
    rollout = is_rollout(path)
    out = []
    for entry in raw:
        try:
            doc = json.loads(entry)
        except ValueError:
            continue
        if not isinstance(doc, dict):
            continue
        stamp = doc.get("timestamp")
        if rollout:
            item = doc.get("payload") if isinstance(doc.get("payload"), dict) else {}
            if doc.get("type") == "event_msg" and item.get("type") in ("task_complete", "turn_aborted"):
                out.append(("assistant", "end", "", stamp))
            if doc.get("type") != "response_item":
                continue
            if item.get("type") == "message" and item.get("role") in ("user", "assistant"):
                for part in item.get("content") if isinstance(item.get("content"), list) else []:
                    body = str(part.get("text") or "") if isinstance(part, dict) else ""
                    if body and part.get("type") in ("input_text", "output_text"):
                        meta = item["role"] == "user" and body.lstrip().startswith("<")
                        out.append((item["role"], "prompt_meta" if meta else "text", body, stamp))
            elif item.get("type") in ("function_call", "custom_tool_call", "local_shell_call"):
                out.append(("assistant", "tool", "", stamp))
                posted = room_post(item.get("name"), item.get("arguments"))
                if posted:
                    out.append(("assistant", "posted", posted, stamp))
            continue
        if doc.get("type") not in ("user", "assistant"):
            continue
        message = doc.get("message") if isinstance(doc.get("message"), dict) else {}
        role, content = message.get("role"), message.get("content")
        if role not in ("user", "assistant"):
            continue
        parts = content if isinstance(content, list) else [{"type": "text", "text": content}]
        for part in parts:
            if not isinstance(part, dict):
                continue
            if part.get("type") == "text" and part.get("text"):
                body = str(part["text"])
                if role == "user" and (doc.get("isCompactSummary") or body.lstrip().startswith(COMPACTED)):
                    kind = "summary"  # what a compacted session writes back in: it quotes old prompts, so it is neither a prompt nor a dispatch
                elif role == "user" and (doc.get("isMeta") or body.lstrip().startswith("<")):
                    kind = "prompt_meta"  # a system note or a wrapped message
                else:
                    kind = "text"
                out.append((role, kind, body, stamp))
            elif part.get("type") == "tool_use":
                out.append(("assistant", "tool", "", stamp))
                posted = room_post(part.get("name"), part.get("input"))
                if posted:
                    out.append(("assistant", "posted", posted, stamp))
        if role == "assistant" and message.get("stop_reason") == "end_turn":
            out.append(("assistant", "end", "", stamp))
    return out


def reply_of(path, key, gone=False):
    """-> (state, text, UTC time) of a window's answer to one dispatch, read from its own transcript: the turn that starts at the last user message
    carrying that dispatch key and runs to the next prompt Jim or Chat gave it, or to the end. `replied`: the turn ended with text (its last text: the
    text after the turn's last tool call, else the text before the tool calls it ended on, such as end_session; what it last reported to Buzz or Concord instead when that came later); `no_reply_yet`: it ended with none, or
    its state cannot be read; `working`: it has not ended, or not begun (never the text so far); `dispatch_not_found`: no user message in the
    transcript carries the key; `transcript_not_found`: it cannot be read. `gone`: the window has exited, so its turn is over wherever it
    stopped."""
    entries = reply_entries(path)
    if entries is None:
        return "transcript_not_found", "", None
    mark = dispatch_mark(key)
    start = max(
        (i for i, e in enumerate(entries) if e[0] == "user" and e[1] != "summary" and mark.search(e[2])), default=None
    )
    if start is None:
        return "dispatch_not_found", "", None
    turn, ended = [], False
    for entry in entries[start + 1 :]:
        if entry[0] == "user" and (
            entry[1] == "text"
            or (entry[1] == "prompt_meta" and ("dispatch key " in entry[2] or "lifeos-agent=" in entry[2]))
        ):
            # the next real prompt, or the next dispatch however it arrived: the turn for this dispatch is over
            ended = True
            break
        turn.append(entry)
    if not ended:
        ended = gone or (bool(turn) and turn[-1][1] == "end")
    if not ended and not any(e[0] == "assistant" for e in turn):
        return "working", "", None  # delivered, its turn not begun yet: the window reads idle for a moment
    if not ended:
        state = codex_state(path) if is_rollout(path) else transcript_state(path)
        if state == "working":
            return "working", "", None
        if state != "idle":
            return "no_reply_yet", "", None
    final = []  # the turn's last word: its last run of text, or what it last reported to Buzz or Concord when that came later
    for entry in reversed(turn):
        if entry[0] == "assistant" and entry[1] == "text":
            final.insert(0, entry)
        elif entry[1] == "posted" and not final:
            final = [entry]
            break
        elif entry[1] == "tool" and final:
            break
    if not final:
        return "no_reply_yet", "", None
    text = "\n".join(e[2].strip() for e in final if e[2].strip())
    if len(text) > REPLY_MAX:
        text = text[:REPLY_MAX] + "\n[cut: the reply is longer]"
    return "replied", text, final[-1][3]


STARTING = 300  # seconds: a window started for a dispatch this recently may not have written its transcript yet


def starting(row, key):
    """True for a live window started for this very dispatch in the last 5 minutes (its process start time, from ps)."""
    if row.get("key") != key or not str(row.get("id") or "").isdigit():
        return False
    try:  # ps lstart: `Thu Dec 4 04:15:01 2026`
        _, month, day, clock, year = (started_of(row["id"]) or "").split()
        hour, minute, second = (int(x) for x in clock.split(":"))
        began = time.mktime(time.strptime(f"{month} {day} {year}", "%b %d %Y")) + hour * 3600 + minute * 60 + second
    except (ValueError, OverflowError):
        return False
    return 0 <= time.time() - began <= STARTING


ENDED_DAYS = 3  # how far back the transcript of an exited window is looked for, by its last write


def ended_transcript(agent, key):
    """-> (path, ticket, surface) of the newest transcript, written in the last 3 days, of a window started from here under that name (its first prompt
    carries `lifeos-agent=<agent>:<ticket>:<key>`) that holds this dispatch, as its start key or as a task given to it later, and whose process has
    exited, such as after its own end_session; None when there is none. Claude transcripts (~/.claude and each Orca profile) and the Codex rollouts of
    windows started from here. Read-only: the head of each file, and the last 8 MB of one started under that name."""
    mark = re.compile(r"lifeos-agent=" + re.escape(agent) + r":(LIFE-[0-9]{1,6}):([A-Za-z0-9_.:@-]{1,128})")
    given = re.compile(r"for (LIFE-[0-9]{1,6}) \(dispatch key " + re.escape(key) + r"\)")
    since, found = time.time() - ENDED_DAYS * 86400, []
    claude = [os.path.join(PROJECTS, "*", "*.jsonl")] + [
        os.path.join(h, "projects", "*", "*.jsonl") for h in profile_homes()
    ]
    codex = [os.path.join(STATE, "codex-home", "sessions", "*", "*", "*", "rollout-*.jsonl")]
    for size, pattern in [(65536, x) for x in claude] + [(1048576, x) for x in codex]:
        for path in glob.glob(pattern):
            try:
                written = os.path.getmtime(path)
                if written < since:
                    continue
                with open(path, "rb") as f:
                    head = f.read(size).decode("utf-8", "replace")
            except OSError:
                continue
            got, surface = mark.search(head), SURFACE.search(head)
            if not got:
                continue
            ticket = got.group(1) if got.group(2) == key else None
            if ticket is None:  # a task given to that window after it started: the dispatch key in its transcript
                try:
                    with open(path, "rb") as f:
                        f.seek(0, os.SEEK_END)
                        f.seek(max(0, f.tell() - REPLY_READ))
                        later = given.findall(f.read().decode("utf-8", "replace"))
                except OSError:
                    continue
                ticket = later[-1] if later else None
            if ticket:
                found.append((written, path, ticket, surface.group(1) if surface else "other"))
    return max(found)[1:] if found else None


def reply_lines(row, key, gone=False):
    """-> the lines `reply` prints after the session's line: `reply_state=<state>`, plus `at=<CT or ->` and the reply text when it replied. A window
    started for this dispatch moments ago whose transcript is not written yet is `working`, not `transcript_not_found`."""
    path = row.get("path") if gone else owned_transcript(row)
    if not path:
        return ["reply_state=working"] if starting(row, key) else ["transcript_not_found " + str(row["id"])]
    state, text, stamp = reply_of(path, key, gone)
    if state == "transcript_not_found":
        return ["transcript_not_found " + str(row["id"])]
    if state == "dispatch_not_found" and starting(row, key):
        return ["reply_state=working"]
    if state != "replied":
        return ["reply_state=" + state]
    return ["reply_state=replied", "at=" + (when_iso(stamp) or "-")] + text.splitlines()


def kill(pid):
    try:
        pid = int(pid)
    except ValueError:
        return False
    if pid <= 0:  # never a process group
        return False
    for sig, wait in ((signal.SIGTERM, 6), (signal.SIGKILL, 3)):
        try:
            os.kill(pid, sig)
        except ProcessLookupError:
            return True
        except OSError:
            return False
        for _ in range(wait * 5):
            time.sleep(0.2)
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return True
            except OSError:
                break
    return False


def stop(row):
    if row["surface"] == "orca" and row.get("handle"):
        run([ORCA, "terminal", "close", "--terminal", row["handle"], "--tab", "--json"])
        time.sleep(0.5)
    return kill(
        row["id"]
    )  # the agent itself is ended whichever way its tab went (ProcessLookupError means it is already gone)


def cancel(agent, pid=None):
    rows = [r for r in live(agent) if pid is None or r["id"] == pid]  # a named window, or the agent's first
    if not rows:
        return "none_live " + agent, 0
    started_here = [r for r in rows if not r.get("registered")]
    if not started_here:  # a window Jim started himself is closed by Jim in its app, never from here
        return f"refused registered_window {agent} {rows[0]['surface']} {rows[0]['id']}", 8
    mine = started_here[0]
    if mine.get(
        "thread"
    ):  # a Codex thread in VS Code shares its window's process with the other threads there: Jim closes its tab himself
        return f"refused registered_window {agent} {mine['surface']} {mine['id']}", 8
    holder = concord_id(
        mine["id"], mine["id"], agent
    )  # read before the process ends: its own session record is the only proof of who it was
    stop(mine)
    time.sleep(0.3)
    after = [r for r in live(agent) if r["id"] == mine["id"]]
    if after:
        return f"cancel_failed {agent} {mine['surface']} {mine['id']} still_alive", 9
    return f"cancelled {agent} {mine['surface']} {mine['id']} gone {holder}", 0


TAB_MARK = re.compile(r"lifeos-agent=(" + NAME + r"):(LIFE-[0-9]{1,6}):([A-Za-z0-9_.:@-]{1,128})")
FRESH = 180  # seconds: a tab whose prompt file is this new may be starting its agent right now, so it is never closed


def terminals():
    """-> Orca's own list of terminal tabs, or None when it cannot be read."""
    out = run([ORCA, "terminal", "list", "--json"])
    try:
        found = json.loads(out)["result"]["terminals"] if out else None
    except (ValueError, KeyError, TypeError):
        return None
    return [t for t in found if isinstance(t, dict)] if isinstance(found, list) else None


def handle_keys():
    """-> {Orca handle: (name, ticket, key)} from the handle files start-agent writes for the tabs it creates."""
    keys = {}
    try:
        names = os.listdir(HANDLES)
    except OSError:
        return keys
    for name in names:
        parts = name.split(".", 2)
        if len(parts) != 3 or not valid_name(parts[0]):
            continue
        try:
            with open(os.path.join(HANDLES, name)) as f:
                keys[f.read().strip()] = tuple(parts)
        except OSError:
            continue
    return keys


def clean(text, size=40):
    """A tab title as one safe word for a fixed-word answer line."""
    return (re.sub(r"[^A-Za-z0-9_.:@-]+", "_", str(text or "")).strip("_") or "-")[:size]


def tidy(rows=None):
    """-> (answer lines, the live rows or None, the names on tabs started here) of one tidy pass (Jim, Dec 2 2026: "You need to have a mechanism to close these"). A tab started from
    here (its title marker or its handle file) whose agent has ended, by its own end_session or any exit, is closed with Orca's own close and its handle
    file removed; the name is free again because only live agents hold names. A tab whose agent is still running (working, idle, or stopped on a blocker),
    a window Jim started himself, and a tab started in the last few minutes are never closed. A tab nobody here knows is only reported, for Jim to close.
    No timer: this runs when someone asks (list, a program start). The live list is asked only when a tab needs it."""
    tabs = terminals()
    if not tabs:
        return [], rows, set()
    by_handle, now = handle_keys(), time.time()
    looked, named = [], set()
    for t in tabs:
        handle = str(t.get("handle") or "")
        if not re.fullmatch(r"term_[A-Za-z0-9-]{1,80}", handle):
            continue
        title = f"{t.get('title') or ''} {t.get('paneTitle') or ''}"
        found = TAB_MARK.search(title)
        key = found.groups() if found else by_handle.get(handle)
        if key is not None:
            named.add(key[0])
            try:
                started = os.path.getmtime(os.path.join(STATE, "prompts", f"{key[0]}-{key[1]}.txt"))
            except OSError:
                started = 0
            if now - started < FRESH:
                continue  # it may be starting its agent right now
        looked.append((t, handle, title, key))
    if not looked:
        return [], rows, named
    if rows is None:
        rows, unreadable = sessions()
        if unreadable:  # an agent that could not be seen might be alive: close nothing
            return [], rows, named
    # a dispatch key names one start: compared without the name, which a rename changes while the tab title keeps the first one
    alive = {(r["ticket"], r.get("marker_key") or r["key"]) for r in rows}
    live_handles = {r.get("handle") for r in rows if r.get("handle")}
    names = {r["agent"].upper() for r in rows}  # an agent renames its tab to its own name (ORCA-CC1): that tab is known
    lines = []
    for t, handle, title, key in looked:
        if key is None:
            if handle in live_handles or any(n in title.upper() for n in names):
                continue
            ms = t.get("lastOutputAt")
            age = f"{int((now * 1000 - ms) / 60000)}m" if isinstance(ms, (int, float)) and ms > 0 else "-"
            lines.append(f"orca_tab unknown {handle} {age} {clean(t.get('title'))}")
            continue
        if (key[1], key[2]) in alive or handle in live_handles:
            continue
        run([ORCA, "terminal", "close", "--terminal", handle, "--tab", "--json"])
        try:
            os.remove(os.path.join(HANDLES, ".".join(key)))
        except OSError:
            pass
        lines.append(f"orca_tab closed {handle} {key[0]} {key[1]}")
        named.discard(key[0])
    return lines, rows, named


def reusable(place, prog):
    """-> "<name> <id>" of a live window started from here at this place and program that is idle or finished (reuse it before opening another
    tab), or "" when there is none. A window Jim started himself is never reused. The tabs of ended agents are closed first (tidy)."""
    _, rows, named = tidy()
    if not any(n.startswith(f"{place}-{prog}") for n in named):
        return ""  # a window started here in Orca always has its tab (marker or handle): none of this program, nothing to reuse
    for row in rows if rows is not None else sessions()[0]:
        found = NAME_RE.match(row["agent"])
        if (
            found
            and found.group(1) == place
            and found.group(2) == prog
            and not row.get("registered")
            and state_of(row) in FREE
        ):
            return f"{row['agent']} {row['id']}"
    return ""


def link(kind, prompt_file, folder):
    with open(prompt_file, "rb") as f:
        prompt = f.read().decode("utf-8", "replace")
    q = urllib.parse.quote(prompt, safe="")
    if kind == "vscode":
        return "vscode://anthropic.claude-code/open?prompt=" + q
    return "claude://code/new?prompt=" + q + "&folder=" + urllib.parse.quote(folder, safe="")


def main(argv):
    global \
        SANDBOX, \
        ORCA, \
        CLAUDE, \
        PROJECTS, \
        VIA, \
        PS, \
        REGISTRY, \
        SESSIONS, \
        POLL, \
        HANDLES, \
        PROFILES, \
        CODEX, \
        LSOF, \
        STATE, \
        CODEX_BIN, \
        OPEN
    argv = list(argv)
    while len(argv) > 2 and argv[1] in (
        "--home",
        "--orca",
        "--claude",
        "--projects",
        "--via",
        "--ps",
        "--poll",
        "--lsof",
        "--codex-bin",
        "--open",
    ):
        name, value = argv[1], argv[2]
        del argv[1:3]
        if name == "--home":
            SANDBOX = True  # a test home: nothing here may reach the real Concord
            CLAUDE = os.path.join(value, ".local", "bin", "claude")
            PROJECTS = os.path.join(value, ".claude", "projects")
            REGISTRY = os.path.join(value, ".lifeos", "agent-start", "registered")
            SESSIONS = os.path.join(value, ".claude", "sessions")
            HANDLES = os.path.join(value, ".lifeos", "agent-start", "handles")
            STATE = os.path.join(value, ".lifeos", "agent-start")
            PROFILES = os.path.join(value, "Library", "Application Support", "orca", "claude-profiles")
            CODEX = os.path.join(value, ".codex")
        elif name == "--lsof":
            LSOF = value
        elif name == "--codex-bin":
            CODEX_BIN = value
        elif name == "--open":
            OPEN = value
        elif name == "--orca":
            ORCA = value
        elif name == "--via":
            VIA = value.split()
        elif name == "--ps":
            PS = value
        elif name == "--poll":
            POLL = float(value)
        elif name == "--claude":
            CLAUDE = value
        else:
            PROJECTS = value
    verb = argv[1] if len(argv) > 1 else ""
    arg = argv[2] if len(argv) > 2 else ""
    if verb == "live" and valid_name(arg):
        rows = live(arg)
        print(
            "\n".join(line(r, False) for r in rows)
        )  # every live session of the agent: start-agent picks the one for its ticket
        return 0
    if verb == "list":
        rows, unreadable = sessions()
        tidied = tidy(rows if not unreadable else None)[
            0
        ]  # every list closes the tabs of ended agents and reports tabs nobody knows
        print("\n".join(([line(r) for r in rows] or ["none_live"]) + tidied))
        return 0 if not unreadable else 10
    if verb == "tidy" and len(argv) == 2:
        print("\n".join(tidy()[0]))
        return 0
    if verb == "reusable" and arg in PLACES and len(argv) == 4 and argv[3] in PROGS:
        print(reusable(arg, argv[3]))
        return 0
    if verb in ("status", "cancel") and valid_name(arg) and (len(argv) == 3 or (len(argv) == 4 and argv[3].isdigit())):
        pid = argv[3] if len(argv) == 4 else None
        if verb == "cancel":
            answer, code = cancel(arg, pid)
            print(answer)
            return code
        rows = [r for r in live(arg) if pid is None or r["id"] == pid]
        if not rows:
            print("none_live " + arg)
            return 0
        print(line(rows[0]))
        print("\n".join(tail_of(rows[0])))
        return 0
    if (
        verb == "reply"
        and valid_name(arg)
        and len(argv) in (4, 5)
        and re.fullmatch(r"[A-Za-z0-9_.:@-]{1,128}", argv[3])
        and (len(argv) == 4 or argv[4].isdigit())
    ):
        rows = [r for r in live(arg) if len(argv) == 4 or r["id"] == argv[4]]
        answers = [(r, reply_lines(r, argv[3])) for r in rows]
        held = next(  # of several live windows with that name, the one that holds this dispatch
            (
                (r, a)
                for r, a in answers
                if a != ["reply_state=dispatch_not_found"] and not a[0].startswith("transcript_not_found ")
            ),
            None,
        )
        hold_rec = hold_read(argv[3])
        if hold_rec and hold_rec.get("status") in ("held", "failed") and rows:
            word = "held" if hold_rec["status"] == "held" else "failed_" + str(hold_rec.get("reason") or "failed")
            print(line(rows[0]))
            print("reply_state=" + word)
            return 0
        if held:
            print(line(held[0]))
            print("\n".join(held[1]))
            return 0
        # no live window of that name holds this dispatch: the window that had it may have exited after its answer
        ended = ended_transcript(arg, argv[3]) if len(argv) == 4 else None
        if ended:
            path, ticket, surface = ended
            print(" ".join((arg, ticket, surface, argv[3], "ended", "-")) + " state=finished")
            print("\n".join(reply_lines({"id": "ended", "path": path}, argv[3], gone=True)))
            return 0
        if not rows:
            print("none_live " + arg)
            return 0
        print(line(answers[0][0]))
        print("\n".join(answers[0][1]))
        return 0
    if (
        verb == "vscode-start"
        and valid_name(arg)
        and arg.startswith("vsc-cx")
        and len(argv) == 7
        and re.fullmatch(r"LIFE-[0-9]{1,6}", argv[3])
        and re.fullmatch(r"[A-Za-z0-9_.:@-]{1,128}", argv[4])
    ):
        answer, code = vscode_start(arg, argv[3], argv[4], argv[5], argv[6])
        print(answer)
        return code
    if (
        verb == "deliver"
        and valid_name(arg)
        and (
            len(argv) == 4
            or (len(argv) == 5 and re.fullmatch(r"LIFE-[0-9]{1,6}|-", argv[4]))
            or (len(argv) == 6 and re.fullmatch(r"LIFE-[0-9]{1,6}|-", argv[4]) and argv[5].isdigit())
        )
    ):
        ticket = (
            argv[4] if len(argv) >= 5 and argv[4] != "-" else None
        )  # `-`: the window named, whatever ticket it is on
        answer, code = deliver(arg, argv[3], ticket, argv[5] if len(argv) == 6 else None)
        print(answer)
        return code
    if verb == "free-name" and len(argv) == 4 and valid_name(arg) and argv[3].isdigit():
        answer, code = free_name(arg, argv[3])
        print(answer)
        return code
    if verb == "holder" and valid_name(arg) and (len(argv) == 3 or (len(argv) == 4 and argv[3].isdigit())):
        answer, code = holder_of(arg, argv[3] if len(argv) == 4 else None)
        print(answer)
        return code
    if verb == "concord-link" and valid_name(arg) and (len(argv) == 3 or (len(argv) == 4 and argv[3].isdigit())):
        answer, code = link_concord(arg, argv[3] if len(argv) == 4 else None)
        print(answer)
        return code
    if verb == "hold" and len(argv) in (5, 6, 7):
        surface_ = argv[5] if len(argv) >= 6 and not argv[5].isdigit() else ""
        window_ = argv[-1] if len(argv) >= 6 and argv[-1].isdigit() else ""
        answer, code = hold(arg, argv[3], argv[4], surface_, window_, sys.stdin.read())
        print(answer)
        return code
    if verb == "reattach" and len(argv) in (2, 3) and (len(argv) == 2 or valid_name(arg)):
        print("; ".join(reattach(arg if len(argv) == 3 else None)) or "none")
        return 0
    if verb == "unregistered" and len(argv) == 3 and valid_name(arg):
        answer, code = unregistered(arg)
        print(answer)
        return code
    if verb == "ids" and len(argv) == 2:
        print("\n".join(ids()) or "none_live")
        return 0
    if verb == "concord-self" and len(argv) == 3 and arg.isdigit():
        answer, code = concord_self(arg)
        print(answer)
        return code
    if verb == "concord-id" and len(argv) == 2:
        answer, code = concord_id_of_env()
        print(answer)
        return code
    if verb == "attest" and len(argv) == 5:
        answer, code = attest(arg, argv[3], argv[4])
        print(answer)
        return code
    pids = [p for p in arg.split(",") if p.isdigit()]
    if verb == "whoami" and pids and len(argv) in (3, 4):
        print(whoami(pids, argv[3] if len(argv) == 4 else ""))
        return 0
    if verb == "next" and arg in PLACES and len(argv) == 4 and argv[3] in PROGS:
        name = next_name(arg, argv[3])
        print(name or "refused no_free_name")
        return 0 if name else 2
    if (
        verb == "register"
        and arg in PLACES
        and len(argv) in (6, 7)
        and argv[3] in PROGS
        and argv[4] in SURFACES
        and all(p.isdigit() for p in argv[5].split(","))
    ):
        answer, code = register(arg, argv[3], argv[5].split(","), argv[4], argv[6] if len(argv) == 7 else "")
        print(answer)
        words = answer.split()
        if not SANDBOX and code == 0 and len(words) >= 3 and words[0] == "registered" and valid_name(words[1]):
            # the link lives here, in the installed helper, so a window running an old checkout's agent_name.sh is linked too
            try:
                linked, _ = link_concord(words[1], words[2] if words[2].isdigit() else None)
            except Exception:  # noqa: BLE001 - a failed link leaves the window registered but unlinked; run the command again to retry
                linked = f"refused link_failed {words[1]}"
            print(f"concord: {linked}", file=sys.stderr)
        return code
    if verb == "restore" and len(argv) == 2:
        answer = restore()
        try:
            swept = sweep_if_due()  # a closed window's claims are released within minutes, with no window involved (the launchd job only; never inside a test)
        except (ConcordFailed, OSError, ValueError, KeyError) as error:
            swept = f"dead-sweep failed {type(error).__name__}"
        print(answer + (f"; {swept}" if swept else ""))
        return 0
    if verb == "wanted" and len(argv) == 2:
        print(" ".join(wanted_slots()) or "none")
        return 0
    if verb == "clear-claims" and valid_name(arg) and len(argv) in (3, 4) and (len(argv) == 3 or argv[3].isdigit()):
        lines, code = sweep_dead(arg, argv[3] if len(argv) == 4 else None)
        print("\n".join(lines))
        return code
    if verb == "takeover" and valid_name(arg) and len(argv) in (5, 6):
        answer, code = takeover(arg, argv[3], argv[4], argv[5] if len(argv) == 6 else "")
        print(answer)
        return code
    if verb == "free-self" and pids and len(argv) in (3, 4):
        answer, code = free_self(pids, argv[3] if len(argv) == 4 else "")
        print(answer)
        return code
    if verb == "natives":
        print(json.dumps(natives(), separators=(",", ":")))
        return 0
    if verb == "native" and pids and len(argv) == 4:
        answer, code = set_native(pids, argv[3])
        print(answer)
        return code
    if verb == "rename" and len(argv) in (4, 5) and (len(argv) == 4 or argv[4].isdigit()):
        answer, code = (
            rename(arg, argv[3], argv[4] if len(argv) == 5 else None)
            if valid_name(arg)
            else ("refused unknown_agent", 11)
        )
        print(answer)
        return code
    if verb == "link" and arg in ("vscode", "claude-app") and len(argv) == 5:
        print(link(arg, argv[3], argv[4]))
        return 0
    print("refused bad_request")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
