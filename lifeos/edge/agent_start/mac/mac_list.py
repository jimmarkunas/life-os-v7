"""What is running: the process table, Orca's tabs, Claude's and Codex's own records, and the tabs left to close."""

import glob
import json
import os
import re
import time

import mac_base
import mac_report
import mac_name
import mac_wake
import mac_cancel

AGENT_PROGRAMS = ("claude", "codex")
TEMP_ROOTS = ("/tmp/", "/private/tmp/", "/var/folders/", "/private/var/folders/")


def in_foreign_temp(path):
    """True when `path` sits in a temporary folder that is not this helper's own home: the fake agents the tests start (`<tmp>/agent-bin/claude`, with a
    marker in their command line) are real processes, so a listing on the Mac would show them as live windows.
    A test run keeps seeing its own fakes because its home is that temporary folder."""
    path = os.path.realpath(path) + "/"
    own = os.path.realpath(os.path.dirname(os.path.dirname(mac_base.STATE))) + "/"
    return path.startswith(TEMP_ROOTS) and not path.startswith(own)


def process_rows():
    """The agents running in Orca tabs, from the process table: their command line carries the whole prompt, so the marker is in it. This is the
    truth about liveness (Orca renames tabs and may stop reporting a title), the tab list only tells which tab to close."""
    out = mac_base.run([mac_base.PS, "-axo", "pid=,command="])
    if out is None:
        return None
    rows, seen = [], set()
    for text in out.splitlines():
        found = mac_base.MARKER.search(text)
        surface = mac_base.SURFACE.search(text)
        words = text.split()
        if not found or not surface or surface.group(1) != "orca" or len(words) < 2:
            continue
        program = next((w for w in words[1:3] if os.path.basename(w) in AGENT_PROGRAMS), None)
        if program is None:  # the agent itself, not a shell or a search that mentions it
            continue
        if in_foreign_temp(program):  # a test's fake agent, never a real window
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
    out = mac_base.run([mac_base.ORCA, "terminal", "list", "--json"])
    try:
        terminals = json.loads(out)["result"]["terminals"] if out else []
    except (ValueError, KeyError, TypeError):
        return None
    mark = "lifeos-agent=%s:%s:%s" % (row["agent"], row["ticket"], row["key"])
    for t in terminals:
        if mark in str(t.get("title") or "") or mark in str(t.get("paneTitle") or ""):
            return t
    try:
        with open(os.path.join(mac_base.HANDLES, "%s.%s.%s" % (row["agent"], row["ticket"], row["key"]))) as f:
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
        r["started"] = mac_base.when(tab.get("lastOutputAt")) if tab else "-"
    return rows


def transcript_head(session_id):
    path = mac_base.transcript_path(session_id)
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
    for folder in [mac_base.SESSIONS] + [os.path.join(h, "sessions") for h in mac_base.profile_homes()]:
        try:
            with open(os.path.join(folder, str(pid) + ".json"), "rb") as f:
                doc = json.loads(f.read(65536).decode("utf-8", "replace"))
        except (OSError, ValueError):
            continue
        if isinstance(doc, dict) and (doc.get("pid") is None or str(doc.get("pid")) == str(pid)):
            found = mac_base.transcript_path(str(doc.get("sessionId") or ""))
            if found:
                return found
    return None


def codex_transcript(pid):
    """-> the rollout file of the Codex thread that process `pid` is writing, or None. A Codex window holds
    `~/.codex/thread-writer-locks/<thread id>.lock` open while it writes `~/.codex/sessions/YYYY/MM/DD/rollout-<time>-<thread id>.jsonl`,
    so the process's own open files tie the window to its transcript: nothing is guessed from folder or timing. Of several threads it holds,
    the newest-written one that is not a subagent's, not one started from here in VS Code (its own window), and not one seeded by
    `codex exec` (a probe or seed only opened in that panel), is the window's own. Read-only: only the first line of each candidate is opened."""
    if not str(pid).isdigit():
        return None
    out = mac_base.run([mac_base.LSOF, "-a", "-p", str(pid), "-Fn"])
    ids = {
        m.group(1) for x in (out or "").splitlines() if x.startswith("n") for m in [mac_base.CODEX_LOCK.search(x)] if m
    }
    found = []
    homes = (
        mac_base.CODEX,
        os.path.join(mac_base.STATE, "codex-home"),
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


def agents_json(config_dir=None, require_complete=False):
    """-> Claude's own list of running sessions for one config dir (the default one, or an Orca profile's), [] when it says none, None when it cannot be read."""
    out = mac_base.run(
        [mac_base.CLAUDE, "agents", "--json"]
        if config_dir is None
        else ["/usr/bin/env", "CLAUDE_CONFIG_DIR=" + config_dir, mac_base.CLAUDE, "agents", "--json"]
    )
    if out is None and require_complete:
        return None
    try:
        sessions = json.loads(out) if out else []
    except ValueError:
        return None
    return sessions if isinstance(sessions, list) else []


def native_claude_rows(require_complete=False):
    """-> Claude's authenticated native session records, without requiring a transcript launch marker."""
    sessions = agents_json(require_complete=True) if require_complete else agents_json()
    if sessions is None:
        return None
    seen = {
        str(s.get("pid")): (str(s.get("sessionId") or ""), s.get("cwd"))
        for s in sessions
        if isinstance(s, dict) and s.get("pid") is not None
    }
    for home in mac_base.profile_homes():
        profile_sessions = agents_json(home, require_complete=True) if require_complete else agents_json(home)
        if profile_sessions is None:
            if require_complete:
                return None
            continue
        if require_complete and any(not isinstance(s, dict) for s in profile_sessions):
            return None
        for session in profile_sessions:
            if not isinstance(session, dict):
                continue
            pid = session.get("pid")
            if pid is None:
                sessions.append(session)
                continue
            key = str(pid)
            if key in seen:
                if require_complete and seen[key] != (str(session.get("sessionId") or ""), session.get("cwd")):
                    return None
                continue
            sessions.append(session)
            seen[key] = (str(session.get("sessionId") or ""), session.get("cwd"))
    if require_complete and any(not isinstance(s, dict) for s in sessions):
        return None
    return [
        {
            "id": str(s.get("pid") or ""),
            "sessionId": str(s.get("sessionId") or ""),
            "nativeCwd": s.get("cwd"),
            "kind": s.get("kind"),
            "nativeStartedAt": s.get("startedAt"),
        }
        for s in sessions
        if isinstance(s, dict)
    ]


def claude_rows(require_complete=False):
    sessions = agents_json(require_complete=True) if require_complete else agents_json()
    if sessions is None:
        return None
    seen = {s.get("pid") for s in sessions if isinstance(s, dict)}
    for home in (
        mac_base.profile_homes()
    ):  # a window Orca runs lists itself in its profile's config dir, which a caller without that variable cannot see
        profile_sessions = agents_json(home, require_complete=True) if require_complete else agents_json(home)
        if profile_sessions is None:
            if require_complete:
                return None
            continue
        for s in profile_sessions:
            if isinstance(s, dict) and s.get("pid") not in seen:
                seen.add(s.get("pid"))
                sessions.append(s)
    rows = []
    for s in sessions:
        head, path = transcript_head(str(s.get("sessionId") or ""))
        found, surface = mac_base.MARKER.search(head), mac_base.SURFACE.search(head)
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
                "sessionId": str(s.get("sessionId") or ""),
                "started": mac_base.when(s.get("startedAt")),
                "path": path,
            }
        )
    return rows


def chat_records():
    """-> {Orca chat session id: (name, ticket, key)} from the handle files start-agent writes for the chats it starts."""
    return {h[len(mac_base.CHAT) :]: k for h, k in handle_keys().items() if h.startswith(mac_base.CHAT)}


def chat_mark(agent, ticket, key):
    """The words only this start's own prompt carries."""
    return "lifeos-agent=%s:%s:%s lifeos-surface=" % (agent, ticket, key)


def own_chat(thread="", sid=""):
    """-> the name of the Orca chat that is asking, else "". By its session id in the environment, or `sid` when the caller read it from the asking process
    itself (a helper started from the gateway has none of its own); a Codex tool server gets no environment, only the thread id, so then by the first start
    marker in that thread's own transcript, when Orca started the thread."""
    records, own = chat_records(), sid or os.environ.get("ORCA_AGENT_SESSION_ID", "")
    named = next((agent for sid, (agent, _, _) in records.items() if sid in own), "")
    path = codex_rollout(thread) if not named and records and mac_base.UUID.match(thread or "") else None
    if not path:
        return named
    try:
        with open(path, "rb") as f:
            head = f.read(524288)
        if json.loads(head.split(b"\n", 1)[0])["payload"]["originator"] != "orca_desktop":
            return ""
    except (OSError, ValueError, KeyError, TypeError):
        return ""
    found = [(head.find(chat_mark(*r).encode()), r[0]) for r in records.values()]
    return min((f for f in found if f[0] >= 0), default=(0, ""))[1]


def chat_transcript(mark):
    """-> the newest-started transcript (Claude or Codex) whose first prompt carries this start's marker, or None."""
    found, floor = [], time.time() - 14 * 86400
    for pattern in (
        os.path.join(mac_base.PROJECTS, "*", "*.jsonl"),
        os.path.join(mac_base.CODEX, "sessions", "*", "*", "*", "*.jsonl"),
    ):
        for path in glob.glob(pattern):
            try:
                if os.path.getmtime(path) > floor:
                    with open(path, "rb") as f:
                        at = f.read(524288).find(mark.encode())
                    if at >= 0:
                        found.append((at, path))
            except OSError:
                continue
    return min(found)[1] if found else None


def chat_rows():
    """-> the chats started from here that Orca still lists, or None when Orca cannot be asked."""
    records = chat_records()
    if not records:
        return []
    out = mac_base.run([mac_base.ORCA, "agent", "list", "--json"])
    try:
        listed = {
            str(a.get("orcaSessionId")): a for a in json.loads(out)["result"]["agents"] if a.get("kind") == "chat"
        }
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
    return [
        {
            "agent": agent,
            "ticket": ticket,
            "surface": "orca",
            "key": key,
            "id": str(int(sid.replace("-", "")[:6], 16)),  # a stable window number, never a process id
            "chat": sid,
            "worktree": str(listed[sid].get("worktreeId") or ""),
            "chat_state": str(listed[sid].get("state") or ""),
            "handle": None,
            "started": mac_base.when(listed[sid].get("updatedAt")),
            "path": chat_transcript(chat_mark(agent, ticket, key)),
        }
        for sid, (agent, ticket, key) in records.items()
        if sid in listed
    ]


def chat_lines(sid):
    """-> the chat's newest messages and tool names, one line each (never tool output)."""
    out = mac_base.run([mac_base.ORCA, "agent", "read", mac_base.CHAT + sid, "--limit", str(mac_base.TAIL), "--json"])
    try:
        entries = json.loads(out)["result"]["entries"]
        return [
            ("%s: %s" % (e.get("role") or e.get("kind"), " ".join(str(e.get("text") or e.get("name") or "").split())))[
                :300
            ]
            for e in entries
        ]
    except (ValueError, KeyError, TypeError, AttributeError):
        return []


def chat_pids(sid):
    """-> the processes Orca runs for one chat, found by the session id in their environment."""
    out = mac_base.run([mac_base.PS, "axeww", "-o", "pid=,command="]) or ""
    mark = "ORCA_AGENT_SESSION_ID="
    return [
        words[0]
        for words in (x.split() for x in out.splitlines())
        if words and words[0] != str(os.getpid()) and any(w.startswith(mark) and sid in w for w in words)
    ]


def sessions():
    """-> (rows, unreadable): every live session found, and whether a source could not be read. A window that registered under another name than the
    marker it was started with, or that was never started from here, is listed as `registered`."""
    a, b, c = orca_rows(), claude_rows(), chat_rows()
    seen = {r["id"] for r in a or []}
    chats = {(r["ticket"], r["key"]) for r in c or []}  # a chat is listed once, as the chat
    rows = (a or []) + [r for r in b or [] if not (r["surface"] == "orca" and r["id"] in seen)]
    rows = [r for r in rows if (r["ticket"], r["key"]) not in chats] + (c or [])
    rows += vscode_threads()  # Codex threads started from here in VS Code, each its own window
    chat_names = {r["agent"] for r in c or []}
    for pid, (agent, surface, renamed) in mac_name.registered().items():
        if agent in chat_names:
            continue  # a chat's native record, not a second window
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
    for r in rows:
        r["project"] = project_of(r)
    return rows, a is None or b is None or c is None


def project_of(row):
    """-> the project a window is in (`life-os-v7`, `life-os-v8`) or None, from evidence this Mac reads itself: the working directory of the Codex thread's own
    rollout, else of the window's own process, and the git remote of that folder. Never from a name, a ticket or anything a message says."""
    if row.get("chat"):
        return None
    if "nativeCwd" in row and not (isinstance(row.get("nativeCwd"), str) and row["nativeCwd"].strip()):
        return None
    where = row.get("nativeCwd") if isinstance(row.get("nativeCwd"), str) else None
    if row.get("thread"):
        where = mac_base.rollout_cwd(row.get("path") or "")
    elif str(row.get("id")).isdigit():
        current = mac_base.process_cwd(row["id"])
        if "nativeCwd" in row and not current:
            return None
        if where and current and mac_base.project_of_path(where) != mac_base.project_of_path(current):
            return None
        where = current or where
    return mac_base.project_of_path(where) if where else None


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
    return row.get("thread") or mac_base.started_of(row["id"]) or ""


def note_attribution(row, ticket, key):
    """A task handed to a live window changes what that window is on: remember it beside the registry, bound to the window's own stamp, so a reused
    window never keeps listing its first dispatch."""
    folder = os.path.join(mac_base.STATE, ATTRIBUTION)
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
            with open(os.path.join(mac_base.STATE, ATTRIBUTION, str(r["id"]) + ".json")) as f:
                note = json.loads(f.read(1024))
        except (OSError, ValueError):
            continue
        if (
            isinstance(note, dict)
            and note.get("stamp")
            and note["stamp"] == stamp_of(r)
            and re.fullmatch(mac_base.KEY, str(note.get("ticket")))
            and re.fullmatch(r"[A-Za-z0-9_.:@-]{1,128}", str(note.get("key")))
        ):
            r["ticket"], r["key"] = note["ticket"], note["key"]


def thread_number(thread):
    """The id a Codex thread started here in VS Code is listed with: 8 digits starting with 9, made from its thread id, never a process id (one
    VS Code window runs one Codex process for all of its threads)."""
    return "9" + str(int(thread.replace("-", ""), 16) % 10**7).zfill(7)


def thread_records():
    """-> the records of the Codex threads started from here in VS Code."""
    folder, out = os.path.join(mac_base.STATE, mac_name.VSCODE_THREADS), []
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
            and mac_base.UUID.match(str(rec.get("thread") or ""))
            and mac_base.valid_name(str(rec.get("agent") or ""))
            and re.fullmatch(mac_base.KEY + r"|-", str(rec.get("ticket") or ""))
            and re.fullmatch(r"[A-Za-z0-9_.:@-]{1,128}", str(rec.get("key") or ""))
        ):
            out.append(rec)
    return out


def codex_rollout(thread):
    """-> the rollout of a thread in Jim's own Codex home (the one VS Code shows), or None."""
    found = glob.glob(os.path.join(mac_base.CODEX, "sessions", "*", "*", "*", "rollout-*-" + thread + ".jsonl"))
    return found[0] if found else None


def vscode_threads():
    """-> rows of the Codex threads started from here in VS Code that a VS Code window has open now (asked of Codex's own owner discovery), and
    of those started in the last 5 minutes, which VS Code may not have opened yet. Each is its own window `vsc-cx<N>`."""
    records = thread_records()
    if not records:
        return []
    path = mac_wake.codex_ipc()
    sock = mac_wake.ipc_open(path) if path else None
    opened = []
    try:
        for rec in records:
            began = float(rec.get("started") or 0)
            young = 0 <= time.time() - began <= mac_report.STARTING
            if not young and (sock is None or mac_wake.thread_owner(sock, rec["thread"]) is None):
                continue
            opened.append(
                {
                    "agent": rec["agent"],
                    "ticket": rec["ticket"],
                    "key": rec["key"],
                    "surface": "vscode",
                    "id": thread_number(rec["thread"]),
                    "started": mac_base.when(began * 1000),
                    "path": codex_rollout(rec["thread"]),
                    "thread": rec["thread"],
                }
            )
    except OSError:
        pass
    finally:
        if sock is not None:
            sock.close()
    by_agent = {}
    for row in opened:
        by_agent.setdefault(row["agent"], []).append(row)
    return [matches[0] for matches in by_agent.values() if len(matches) == 1]


def thread_agent(thread, pids):
    """-> the window name of the Codex thread `thread` (its own `CODEX_THREAD_ID`), or "". Two things must agree: a record this helper wrote for exactly
    that thread id, and a process among `pids` (the asker's own ancestors) that holds that thread's writer lock open (Codex's own evidence)."""
    if not mac_base.UUID.match(thread or ""):
        return ""
    rec = next((r for r in thread_records() if r["thread"] == thread), None)
    if rec is None or not any(thread in mac_base.codex_thread_ids(p) for p in pids):
        return ""
    return rec["agent"]


def shared_codex_host(row, pid):
    """Is this registered row a Codex process hosting several threads (the VS Code app-server)? Its name is then no one thread's name."""
    return bool(re.search(r"-cx[0-9]+$", row["agent"])) and len(mac_base.codex_thread_ids(pid)) > 1


def live(agent):
    rows, _ = sessions()
    return [r for r in rows if r["agent"] == agent]


TAB_MARK = re.compile(r"lifeos-agent=(" + mac_base.NAME + r"):(" + mac_base.KEY + r"):([A-Za-z0-9_.:@-]{1,128})")
FRESH = 180  # seconds: a tab whose prompt file is this new may be starting its agent right now, so it is never closed


def terminals():
    """-> Orca's own list of terminal tabs, or None when it cannot be read."""
    out = mac_base.run([mac_base.ORCA, "terminal", "list", "--json"])
    try:
        found = json.loads(out)["result"]["terminals"] if out else None
    except (ValueError, KeyError, TypeError):
        return None
    return [t for t in found if isinstance(t, dict)] if isinstance(found, list) else None


def handle_keys():
    """-> {Orca handle: (name, ticket, key)} from the handle files start-agent writes for the tabs it creates."""
    keys = {}
    try:
        names = os.listdir(mac_base.HANDLES)
    except OSError:
        return keys
    for name in names:
        parts = name.split(".", 2)
        if len(parts) != 3 or not mac_base.valid_name(parts[0]):
            continue
        try:
            with open(os.path.join(mac_base.HANDLES, name)) as f:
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
                started = os.path.getmtime(os.path.join(mac_base.STATE, "prompts", f"{key[0]}-{key[1]}.txt"))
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
        mac_cancel.note_close("tidy", key[0], handle)
        mac_base.run([mac_base.ORCA, "terminal", "close", "--terminal", handle, "--tab", "--json"])
        try:
            os.remove(os.path.join(mac_base.HANDLES, ".".join(key)))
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
        found = mac_base.NAME_RE.match(row["agent"])
        if (
            found
            and found.group(1) == place
            and found.group(2) == prog
            and not row.get("registered")
            and mac_report.state_of(row) in mac_wake.FREE
        ):
            return f"{row['agent']} {row['id']}"
    return ""
