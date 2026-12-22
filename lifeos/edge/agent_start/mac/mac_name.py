"""Naming: the registry of window names, their native tools, name slots, rename and take."""

import datetime
import fcntl
import json
import os
import re
import time
import uuid

import mac_base
import mac_list
import mac_wake


def registered():
    """-> {pid: (agent, surface, renamed)} for the windows that said who they are (or were renamed) and are still the same process (its start time still matches).
    `renamed` is true for a window started from here that was later given another name (its marker still carries the first one)."""
    found = {}
    try:
        names = os.listdir(mac_base.REGISTRY)
    except OSError:
        return found
    for name in names:
        path = os.path.join(mac_base.REGISTRY, name)
        try:
            agent, began, surface, *rest = open(path).read().split("\n")[:20]
        except (OSError, ValueError):
            continue
        if (
            name.isdigit()
            and mac_base.valid_name(agent)
            and surface in mac_base.SURFACES
            and mac_base.started_of(name) == began
        ):
            found[name] = (agent, surface, "renamed" in rest)
        elif name.isdigit():
            now = mac_base.started_of(name)
            if (
                now != began and (now or not mac_base.pid_exists(name))
            ):  # a `ps` that answered nothing for a process that still exists is a failed read, not an ended window: keep the entry
                try:
                    os.remove(path)
                except OSError:
                    pass
    return found


# the same list as lifeos.platform.native_first.CATEGORIES (a test holds them equal): the six that decide gateway calls, then one per Tool Inventory row
NATIVE_CATEGORIES = (
    "notion",
    "jira",
    "github",
    "google",
    "todoist",
    "buzz",
    "gmail",
    "calendar",
    "drive",
    "docs",
    "granola",
    "slack",
    "microsoft365",
    "hubspot",
    "linkedin",
    "memory",
    "dispatch",
    "browser",
    "money",
    "figma",
    "other",
)
NATIVE_STATES = ("native", "native_denied", "none")
NATIVE_LINE = re.compile(r"^native (" + "|".join(NATIVE_CATEGORIES) + r") (native|native_denied|none) ([0-9T:Z-]{20})$")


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
    """-> {agent: {category: {"state", "confirmed"}}} from the registry entries of the windows still alive, and from the records of the VS Code
    Codex threads VS Code has open (several threads share one app-server process, so a thread keeps its record in its own thread file)."""
    out = {}
    for pid, (agent, _surface, _renamed) in registered().items():
        for entry in native_lines(os.path.join(mac_base.REGISTRY, pid)):
            if not entry.startswith("native "):
                continue
            _, category, state, when_ = entry.split(" ")
            out.setdefault(agent, {})[category] = {"state": state, "confirmed": when_}
    held = [rec for rec in mac_list.thread_records() if isinstance(rec.get("native"), dict)]
    live = (
        {row["agent"] for row in mac_list.vscode_threads()} if held else set()
    )  # asks Codex only when a thread recorded something
    for rec in held:
        if rec["agent"] in live:
            for category, entry in rec["native"].items():
                if (
                    category in NATIVE_CATEGORIES
                    and isinstance(entry, dict)
                    and entry.get("state") in NATIVE_STATES
                    and re.fullmatch(r"[0-9T:Z-]{20}", str(entry.get("confirmed") or ""))
                ):
                    out.setdefault(rec["agent"], {})[category] = {
                        "state": entry["state"],
                        "confirmed": entry["confirmed"],
                    }
    return out


def _thread_native(thread, pids, wanted, now):
    """-> (answer, code) when `thread` is a VS Code Codex thread this helper named and one of `pids` holds it open, else None. Its states go into its
    own thread record, merged with what it recorded before."""
    agent = mac_list.thread_agent(thread, pids)
    if not agent:
        return None
    path = os.path.join(mac_base.STATE, VSCODE_THREADS, thread + ".json")
    try:
        with open(path) as f:
            rec = json.loads(f.read(4096))
        kept = rec.get("native") if isinstance(rec.get("native"), dict) else {}
        kept.update({c: {"state": s, "confirmed": now} for c, s in wanted.items()})
        rec["native"] = kept
        with open(path + ".tmp", "w") as f:
            f.write(json.dumps(rec))
        os.replace(path + ".tmp", path)
    except (OSError, ValueError, AttributeError):
        return f"refused native_failed {agent}", 15
    return f"native {agent} {mac_list.thread_number(thread)} " + " ".join(f"{c}={s}" for c, s in wanted.items()), 0


def set_native(pids, pairs, thread=""):
    """-> (answer, code): the closest live window among these process ids records what it can do natively. The entry keeps its name, start time,
    surface and `renamed` mark; each category given is replaced, the others stay. A window never recorded before gets an entry now (event-driven: nothing polls)."""
    wanted = {}
    for pair in pairs.split(","):
        category, _, state = pair.partition("=")
        if category not in NATIVE_CATEGORIES or state not in NATIVE_STATES:
            return "refused bad_request", 2
        wanted[category] = state
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    chat = mac_list.own_chat()
    if not chat and wanted:  # a VS Code Codex thread is named by its thread id, as whoami names it
        done = _thread_native(thread, pids, wanted, now)
        if done:
            return done
    if chat:  # a chat's row has no process id: its record is kept under its own program's process
        pid = next((p for p in pids if any(mac_base.program_is_claude(p, n) for n in ("claude", "codex"))), None)
        row = {"agent": chat, "id": pid, "surface": "orca"} if pid else None
    else:
        rows, _ = mac_list.sessions()
        row = next((r for p in pids for r in rows if r["id"] == p and mac_base.valid_name(r["agent"])), None)
    if row is None or not wanted:
        return "refused unknown_agent", 11
    began = mac_base.started_of(row["id"])
    if not began:
        return f"refused native_failed {row['agent']}", 15
    path = os.path.join(mac_base.REGISTRY, row["id"])
    try:
        lines = open(path).read().split("\n")[:20]
    except OSError:
        lines = []
    renamed = "renamed" in lines[3:]
    kept = {m.group(1): e for e in native_lines(path) for m in [NATIVE_LINE.match(e)] if m}
    for category, state in wanted.items():
        kept[category] = f"native {category} {state} {now}"
    surface = row["surface"] if row["surface"] in mac_base.SURFACES else "other"
    try:
        os.makedirs(mac_base.REGISTRY, mode=0o700, exist_ok=True)
        with open(path + ".tmp", "w") as f:
            f.write(
                f"{row['agent']}\n{began}\n{surface}\n"
                + ("renamed\n" if renamed else "")
                + "".join(e + "\n" for e in kept.values())
            )
        os.replace(path + ".tmp", path)
    except OSError:
        return f"refused native_failed {row['agent']}", 15
    return f"native {row['agent']} {row['id']} " + " ".join(f"{c}={s}" for c, s in wanted.items()), 0


VSCODE_THREADS = "vscode-codex"  # under STATE: one record per Codex thread started from here in VS Code (name, ticket, key, thread id, time)
VSCODE_SLOTS = "vscode-slots"  # under STATE: one file per VS Code Codex name (vsc-cx1) holding the chat that took it; it outlives a VS Code restart


def slot_save(agent, thread):
    """Remember which Codex chat holds this VS Code slot name, so a dispatch after a restart can open that same chat again."""
    folder = os.path.join(mac_base.STATE, VSCODE_SLOTS)
    try:
        os.makedirs(folder, mode=0o700, exist_ok=True)
        with open(os.path.join(folder, agent + ".json"), "w") as f:
            json.dump({"agent": agent, "thread": thread, "at": time.time()}, f)
    except OSError:
        pass


def slot_thread(agent):
    """-> the thread id that holds this slot name, when its rollout still exists in Jim's Codex home, else None."""
    try:
        with open(os.path.join(mac_base.STATE, VSCODE_SLOTS, agent + ".json"), "rb") as f:
            rec = json.loads(f.read(1024).decode("utf-8", "replace"))
    except (OSError, ValueError):
        return None
    thread = rec.get("thread") if isinstance(rec, dict) and rec.get("agent") == agent else None
    return thread if mac_base.UUID.match(str(thread or "")) and mac_list.codex_rollout(thread) else None


def retired_dir():
    return os.path.join(os.path.dirname(mac_base.REGISTRY.rstrip("/")), "registered-retired")


def retired_live(only=None):
    """-> [(pid, agent, began, surface, path)]: entries moved to `registered-retired/` (a freed name, a shared-host label) whose process is still the same one,
    so its window is open and only its name is missing. Not those whose name another live window holds now."""
    live = registered()
    held = {agent for agent, _s, _r in live.values()}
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
        if (
            not pid.isdigit()
            or pid in live
            or agent in held
            or not mac_base.valid_name(agent)
            or surface not in mac_base.SURFACES
            or (only and agent != only)
            or not began
            or mac_base.started_of(pid) != began
        ):
            continue
        found.append((pid, agent, began, surface, path))
    return found


def reattach(only=None):
    """-> [words]: give every open window that lost its registry entry its last name back, no typing. The entry moves back from
    `registered-retired/`; one name goes to one window."""
    done = []
    with slot_lock():
        taken = set()
        for pid, agent, _began, _surface, path in retired_live(only):
            if agent in taken:
                continue
            try:
                os.makedirs(mac_base.REGISTRY, mode=0o700, exist_ok=True)
                os.replace(path, os.path.join(mac_base.REGISTRY, pid))
            except OSError:
                continue
            taken.add(agent)
            done.append(f"reattached {agent} {pid}")
    return done


def unregistered(name):
    """-> (answer, code): an open window whose name was lost but cannot be given back now -> `unregistered <name> <id>`, code 0; none -> `none`, code 1."""
    found = retired_live(name)
    return (f"unregistered {found[0][1]} {found[0][0]}", 0) if found else ("none", 1)


def whoami(pids, thread=""):
    """The agent name of the session that owns the closest of these process ids. A Codex thread (its `CODEX_THREAD_ID` given) is named by its own thread
    record first. A process that hosts several Codex threads names none of them: a thread with no record of its own gets "" (never the host's name, which
    belongs to the whole VS Code app-server and would make every thread on it the same window)."""
    named = mac_list.own_chat(thread) or mac_list.thread_agent(
        thread, pids
    )  # an Orca chat is named by the start that made it
    if named:
        return named
    rows, _ = mac_list.sessions()
    for pid in pids:
        row = next((r for r in rows if r["id"] == pid), None)
        if row:
            return "" if mac_list.shared_codex_host(row, pid) else row["agent"]
    return ""


def env_of(pid, name):
    """-> the value of one environment variable of a running process of this user, read from the process itself, else ""."""
    out = mac_base.run([mac_base.PS, "eww", "-o", "command=", "-p", str(pid)]) or ""
    found = re.search(r"(?:^|\s)%s=(\S+)" % re.escape(name), out)
    return found.group(1) if found else ""


def window_of(credential, pid, start, thread=""):
    """-> the window name behind one bridge process, or "". Nothing the caller says about a window is believed: the process must still be the one that
    started at `start`, its command line must be the LIFE OS bridge holding `credential`, and the name comes from its own parent chain."""
    run, ps = mac_base.run, mac_base.PS
    seen = run([ps, "-o", "lstart=", "-p", str(pid)])
    if not seen or "_".join(seen.split()) != start:
        return ""
    words = (run([ps, "-o", "command=", "-p", str(pid)]) or "").split()
    if not any(w.endswith("lifeos_mcp_stdio.py") for w in words) or ("--credential", credential) not in zip(
        words, words[1:]
    ):
        return ""
    chain, at = [], str(pid)
    while at.isdigit() and int(at) > 1 and len(chain) < 25:
        chain.append(at)
        at = (run([ps, "-o", "ppid=", "-p", at]) or "").strip()
    named = mac_list.own_chat(thread, env_of(pid, "ORCA_AGENT_SESSION_ID")) or mac_list.thread_agent(thread, chain)
    if named:
        return named
    mine = registered()  # the registry only: listing every session takes too long for a message to wait on
    at = next((x for x in chain if x in mine), "")
    return "" if not at or mac_list.shared_codex_host({"agent": mine[at][0]}, at) else mine[at][0]


def slot_lock():
    """An exclusive lock on the slot table, held while a name is chosen and written, so two windows asking at once never get the same slot."""
    os.makedirs(mac_base.STATE, mode=0o700, exist_ok=True)
    handle = open(os.path.join(mac_base.STATE, "slots.lock"), "a")
    fcntl.flock(handle, fcntl.LOCK_EX)
    return handle


def holds_slot(row):
    """Does this live row hold its name? A registered Codex process that hosts several threads (the VS Code app-server) names no thread, so it holds none."""
    if row.get("thread") or not row.get("registered") or not re.search(r"-cx[0-9]+$", row["agent"]):
        return True
    return not mac_list.shared_codex_host(row, int(row["id"]))


def next_name(place, prog):
    """-> the lowest `<place>-<prog><N>` (N 1 to 99) that no live window holds (agent_sessions is the one source), or None when all are held.
    The name of a window that is gone (its process ended, its thread closed) is free again, so a replacement chat takes the same name."""
    used = set()
    for row in mac_list.sessions()[0]:
        found = mac_base.NAME_RE.match(row["agent"])
        if found and found.group(1) == place and found.group(2) == prog and holds_slot(row):
            used.add(int(found.group(3)))
    if (place, prog) == (
        "vsc",
        "cx",
    ):  # a recorded chat keeps its slot while it is open, or while what is open cannot be read
        held = mac_base.codex_open()
        used |= {
            int(mac_base.NAME_RE.match(r["agent"]).group(3))
            for r in mac_list.thread_records()
            if held is None or r["thread"] in held
        }
    free = next((n for n in range(1, 100) if n not in used), None)
    return None if free is None else f"{place}-{prog}{free}"


def retire_stale_threads():
    """Move the records of Codex threads that are no longer open (and not just started) out of the live set, to `retired/` beside them: the name is
    free for the next chat, and the old record stays as audit evidence. A thread with no record keeps no name, and a retired one is never read again."""
    held = mac_base.codex_open()
    if held is None:  # no proof of death: retire nothing
        return
    live = {r["thread"] for r in mac_list.vscode_threads()} | set(
        held
    )  # one look decides: a later failed look retires nothing open
    folder = os.path.join(mac_base.STATE, VSCODE_THREADS)
    gone = os.path.join(folder, "retired")
    for rec in mac_list.thread_records():
        if rec["thread"] in live:
            continue
        try:
            os.makedirs(gone, mode=0o700, exist_ok=True)
            os.replace(os.path.join(folder, rec["thread"] + ".json"), os.path.join(gone, rec["thread"] + ".json"))
        except OSError:
            pass


def retire_duplicate_hosts():
    """Move the registry entry of a shared Codex host out of the live set (to `registered-retired/`, kept as evidence) when a thread record holds the same
    name and that thread is open now. Only the label goes: the host process is never stopped. No answer from Codex, no move."""
    held = mac_base.codex_open()
    if held is None:
        return
    owned = {r["agent"] for r in mac_list.thread_records() if r["thread"] in held}
    for pid, (agent, _surface, _renamed) in registered().items():
        if agent in owned and mac_list.shared_codex_host({"agent": agent}, pid):
            gone = os.path.join(os.path.dirname(mac_base.REGISTRY.rstrip("/")), "registered-retired")
            try:
                os.makedirs(gone, mode=0o700, exist_ok=True)
                os.replace(os.path.join(mac_base.REGISTRY, pid), os.path.join(gone, pid))
            except OSError:
                pass


def register_thread(place, prog, pid, thread, surface):
    """-> (answer, code): a Codex thread on a process that hosts several threads (the VS Code app-server) asks for its name. The name is bound to the thread's
    own id (`CODEX_THREAD_ID`), which must be one this process holds a writer lock for, and is kept in the thread's own record, never in the host process's
    registry entry: one name per thread, the same name again on a repeat, and the host's name is never given to a thread. Refused `shared_codex_host`
    when the thread id is missing or is not held by this process."""
    if not mac_base.UUID.match(thread or "") or thread not in mac_base.codex_thread_ids(pid):
        return "refused shared_codex_host", 2
    named = mac_list.thread_agent(thread, [pid])
    if named:
        return f"registered {named} {mac_list.thread_number(thread)}", 0
    with slot_lock():
        retire_stale_threads()
        retire_duplicate_hosts()
        agent = next_name(place, prog)
        if agent is None:
            return "refused no_free_name", 2
        folder = os.path.join(mac_base.STATE, VSCODE_THREADS)
        os.makedirs(folder, mode=0o700, exist_ok=True)
        rec = {"agent": agent, "ticket": "-", "key": "registered", "thread": thread, "started": time.time()}
        with open(os.path.join(folder, thread + ".json"), "w") as f:
            f.write(json.dumps(rec))
        if surface == "vscode":
            slot_save(agent, thread)
    return f"registered {agent} {mac_list.thread_number(thread)}", 0


NEW_CHAT = 600  # seconds after its first message a Codex chat counts as new: it takes vsc-cx1, as a new Claude chat takes vsc-cc1


def _nameless_chat(thread, pid):
    """-> the time an open Codex chat began, when it is one Jim has open in VS Code on life-os-v8, else None (a subagent, a `codex exec` run, another
    project, or a chat in another app). Read from the chat's own first line and the program that holds it open."""
    program = (mac_base.run([mac_base.PS, "-o", "comm=", "-p", str(pid)]) or "").strip()
    path = mac_list.codex_rollout(thread)
    if "/.vscode/extensions/" not in program or not path:
        return None
    try:
        with open(path, "rb") as f:
            head = json.loads(f.readline(262144).decode("utf-8", "replace"))
        source = head["payload"].get("source")
        began = datetime.datetime.fromisoformat(head["timestamp"].replace("Z", "+00:00")).timestamp()
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    mine = source != "exec" and "subagent" not in json.dumps(source)
    return began if mine and mac_base.project_of_path(mac_base.rollout_cwd(path)) == mac_base.V8 else None


def name_codex_chats():
    """-> [words]: give every nameless Codex chat open in VS Code on life-os-v8 its name, with no hook, approval or typing. A new chat becomes vsc-cx1
    and the open chat that had it takes the next free number; an older chat opened again takes the lowest free name."""
    held = mac_base.codex_open() or {}
    known = {r["thread"] for r in mac_list.thread_records()}
    found = [(_nameless_chat(t, pid), t) for t, pid in held.items() if t not in known]
    found = sorted(x for x in found if x[0] is not None)  # the newest last, so it ends with the name
    if not found:
        return []
    done = []
    retire_stale_threads()  # a closed chat gives its name up
    with slot_lock():
        folder = os.path.join(mac_base.STATE, VSCODE_THREADS)
        os.makedirs(folder, mode=0o700, exist_ok=True)
        for began, thread in found:
            records = mac_list.thread_records()
            if any(r["thread"] == thread for r in records):
                continue
            place, prog = "vsc", "cx"
            agent, first = next_name(place, prog), f"{place}-{prog}1"  # the first name goes to the newest chat
            holder = next((r for r in records if r["agent"] == first), None)
            if holder and agent and time.time() - began <= NEW_CHAT:
                if not write_thread_name(holder, agent):
                    continue
                done.append(f"relabeled {mac_list.thread_number(holder['thread'])} {agent}")
                agent = first
            if agent is None:
                continue
            rec = {"agent": agent, "ticket": "-", "key": "registered", "thread": thread, "started": time.time()}
            path = os.path.join(folder, thread + ".json")
            with open(path + ".tmp", "w") as f:
                f.write(json.dumps(rec))
            os.replace(path + ".tmp", path)
            slot_save(agent, thread)
            done.append(f"named {agent} {mac_list.thread_number(thread)}")
    return done


def register(place, prog, pids, surface, thread=""):
    """-> (answer, code): a session Jim started himself asks for its name: the closest claude process among these ids takes the lowest free name at
    its place, so Chat lists it by that name (never a number picked by hand)."""
    chat = mac_list.own_chat(thread)
    if chat:  # it already has its Orca name: a second record would rename it
        return f"registered {chat} -", 0
    names = ("codex", "claude") if prog == "cx" else ("claude",)  # a Codex window registers like a Claude one
    pid = next((p for p in pids if any(mac_base.program_is_claude(p, name) for name in names)), None)
    began = mac_base.started_of(pid) if pid else None
    if not began:
        return f"refused no_{names[0]}_process", 2
    if prog == "cx" and (
        len(mac_base.codex_thread_ids(pid)) > 1 or (surface == "vscode" and mac_base.UUID.match(thread or ""))
    ):
        return register_thread(place, prog, pid, thread, surface)
    mine = next((r for r in mac_list.sessions()[0] if r["id"] == pid and mac_base.valid_name(r["agent"])), None)
    if (
        mine is not None
    ):  # a window started from here already has its name (its marker): asking for one changes nothing and it stays stoppable
        return f"registered {mine['agent']} {pid}", 0
    with slot_lock():
        agent = next_name(place, prog)
        if agent is None:
            return "refused no_free_name", 2
        os.makedirs(mac_base.REGISTRY, mode=0o700, exist_ok=True)
        with open(os.path.join(mac_base.REGISTRY, pid), "w") as f:
            f.write(f"{agent}\n{began}\n{surface}\n")
    return f"registered {agent} {pid}", 0


def free_label(name):
    """-> a label no live window holds, for the window that gives up `name`: the next free number at its place and program for a numbered name, else `<name>-2`, `<name>-3`..."""
    held = {r["agent"] for r in mac_list.sessions()[0]}
    if mac_base.NAME_RE.match(name):
        found = next_name(mac_base.NAME_RE.match(name).group(1), mac_base.NAME_RE.match(name).group(2))
        if found and found not in held:
            return found
    base = re.sub(r"-[0-9]+$", "", name)[:36]
    return next(f"{base}-{n}" for n in range(2, 1000) if f"{base}-{n}" not in held)


def write_thread_name(row, new):
    """Rewrite the `agent` of this Codex chat's thread record (every other field stays) and make `new` its slot, so every verb shows `new`. True when written."""
    path = os.path.join(mac_base.STATE, VSCODE_THREADS, row["thread"] + ".json")
    try:
        with open(path, "rb") as f:
            rec = json.loads(f.read(4096).decode("utf-8", "replace"))
        if not isinstance(rec, dict) or rec.get("thread") != row["thread"]:
            return False
        rec["agent"] = new
        with open(path + ".tmp", "w") as f:
            json.dump(rec, f)
        os.replace(path + ".tmp", path)
    except (OSError, ValueError):
        return False
    slot_save(new, row["thread"])
    return True


def write_name(row, new):
    """Rewrite the one registry entry of this window so every verb and tools/agent_name.sh show `new`; keeps its recorded native tools. True when written."""
    if row.get(
        "thread"
    ):  # a Codex chat in VS Code: its id comes from its thread id (no process to ask `ps` about); its name lives in its thread record
        return write_thread_name(row, new)
    began = mac_base.started_of(row["id"])
    if not began:
        return False
    surface = row["surface"] if row["surface"] in mac_base.SURFACES else "other"
    path = os.path.join(mac_base.REGISTRY, row["id"])
    try:
        os.makedirs(mac_base.REGISTRY, mode=0o700, exist_ok=True)
        with open(path + ".tmp", "w") as f:
            f.write(
                f"{new}\n{began}\n{surface}\n"
                + ("" if row.get("registered") else "renamed\n")
                + "".join(l + "\n" for l in native_lines(path))
            )
        os.replace(path + ".tmp", path)
    except OSError:
        return False
    return True


def tell_name(row, old, new):
    """-> notified | unconfirmed | not_delivered: tell the window in one line what its name is now."""
    text = "Registry renamed you from %s to %s. Sign as %s from now on." % (old.upper(), new.upper(), new.upper())
    nonce = uuid.uuid4().hex[:10]
    told, _ = mac_wake.deliver_row(new, {**row, "agent": new}, f"(notice {nonce}) {text}", nonce)
    return (
        "notified"
        if told.endswith(" confirmed")
        else "unconfirmed"
        if told.startswith("delivered")
        else "not_delivered"
    )


def make_room(rows, name, keep_id):
    """-> (relabeled words, failure): a live window (not `keep_id`) that holds `name` gives it up: the window most recently told keeps a name, the other takes the next free one."""
    out = []
    for other in [r for r in rows if r["agent"] == name and r["id"] != keep_id]:
        fresh = free_label(name)
        if not write_name(other, fresh):
            return out, f"refused rename_failed {name}"
        tell_name(other, name, fresh)
        out.append(f"relabeled {other['id']} {fresh}")
    return out, ""


def rename(old, new, pid=None):
    """-> (answer, code): give the live window `old` the label `new` by rewriting its one registry entry (agent_sessions, status and tools/agent_name.sh read it, so they all
    show the new name), then tell the window in one line. Any label is accepted. A live window that already holds `new` is relabeled with the next free number (the window
    most recently told keeps the name); several windows named `old` with no id given: the first listed. A window whose screen cannot be read is renamed just the same.
    Refused only when no such window is listed (`unknown_agent`, or `sessions_unreadable` when a source could not be read) or the entry cannot be written (`rename_failed`)."""
    if not mac_base.valid_name(new):
        return "refused not_a_label", 2
    rows, unreadable = mac_list.sessions()
    mine = [r for r in rows if r["agent"] == old and (pid is None or r["id"] == pid)]
    if not mine:
        return (f"refused sessions_unreadable {old}", 10) if unreadable else (f"refused unknown_agent {old}", 11)
    row = mine[0]
    if new == old:
        return f"renamed {old} {new} {row['surface']} {row['id']} unchanged", 0
    moved, failed = make_room(rows, new, row["id"])
    if failed:
        return failed, 15
    if not write_name(row, new):
        return f"refused rename_failed {old}", 15
    seen = tell_name(row, old, new)
    return f"renamed {old} {new} {row['surface']} {row['id']} {seen}" + "".join(" " + m for m in moved), 0


def take(name, pids, surface, thread=""):
    """-> (one line, code): Jim tells a window "you are VSC-CC1". The closest claude or codex process among `pids` takes exactly that label (renamed when it has another, registered when it
    has none) and the answer is `<NAME>`. Any label is accepted; a live window that already holds it is relabeled with the next free number. No question is ever asked."""
    if not mac_base.valid_name(name):
        return "refused not_a_label", 2
    pid = next((p for p in pids.split(",") if any(mac_base.program_is_claude(p, n) for n in ("claude", "codex"))), None)
    began = mac_base.started_of(pid) if pid else None
    if not began:
        return "refused no_claude_process", 2
    claude = mac_base.program_is_claude(pid) and not mac_base.codex_thread_ids(
        pid
    )  # only a Codex host holds chat locks
    if surface == "vscode" and claude and not mac_base.is_vscode_claude_process(pid):
        return "refused not_in_vscode", 2  # an environment marker can be inherited; the process's own parents cannot
    rows = mac_list.sessions()[0]
    mine = next((r for r in rows if r["id"] == pid), None)
    if mac_base.UUID.match(thread or "") and thread in mac_base.codex_thread_ids(
        pid
    ):  # a Codex chat: its row is its thread's (id from the thread id, not the host's pid)
        mine = next((r for r in rows if r.get("thread") == thread), mine)
    if mine is not None and mine["agent"] == name:
        return name.upper(), 0
    if mine is None and (
        len(mac_base.codex_thread_ids(pid)) > 1 or (surface == "vscode" and mac_base.UUID.match(thread or ""))
    ):
        return "refused shared_codex_host", 2
    _, failed = make_room(rows, name, pid)
    if failed:
        return failed, 15
    if mine is not None:
        old = mine["agent"]
        if not write_name(mine, name):
            return f"refused rename_failed {old}", 15
        tell_name(mine, old, name)
    else:
        with slot_lock():
            os.makedirs(mac_base.REGISTRY, mode=0o700, exist_ok=True)
            with open(os.path.join(mac_base.REGISTRY, pid), "w") as f:
                f.write(f"{name}\n{began}\n{surface}\n")
    return name.upper(), 0
