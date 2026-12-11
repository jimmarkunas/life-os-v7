"""Start: a Codex window in VS Code, windows reopened after a restart, and the deep link that opens a session."""

import json
import os
import subprocess
import time
import uuid
import urllib.parse

import mac_base
import mac_list
import mac_name
import mac_wake

SEED_WAIT = 120  # seconds the short seed turn may take
OWN_WAIT = 300  # seconds VS Code may take to open the thread (a VS Code window on another desktop opens it late)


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
    held = mac_name.slot_thread(
        agent
    )  # the chat that already holds this name (before a VS Code restart): open it again, never a second chat
    if held is not None and any(r["agent"] == agent for r in mac_list.sessions()[0]):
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
                [mac_base.CODEX_BIN, "exec", "--json", "--sandbox", "read-only", seed],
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
            and mac_base.UUID.match(str(doc.get("thread_id") or ""))
        ):
            thread = doc["thread_id"]
            break
    if thread is None:
        return f"refused seed_failed {agent}", 7
    mac_name.slot_save(agent, thread)
    where = f"{agent} vscode {mac_list.thread_number(thread)}"
    try:
        os.makedirs(os.path.join(mac_base.STATE, mac_name.VSCODE_THREADS), exist_ok=True)
        with open(os.path.join(mac_base.STATE, mac_name.VSCODE_THREADS, thread + ".json"), "w") as f:
            json.dump({"agent": agent, "ticket": ticket, "key": key, "thread": thread, "started": time.time()}, f)
    except OSError:
        return "refused no_state", 2
    if mac_base.run([mac_base.OPEN, "-g", "vscode://openai.chatgpt/local/" + thread]) is None:
        return f"refused no_gui_session {where}", 7
    sock, wait = (
        None,
        time.time() + OWN_WAIT,
    )  # right after a VS Code restart the extension's socket appears a few seconds late
    while sock is None and time.time() < wait:
        path = mac_wake.codex_ipc()
        sock = mac_wake.ipc_open(path) if path else None
        if sock is None:
            time.sleep(mac_base.POLL * 3)
    if sock is None:
        return f"refused window_not_promptable {where}", 11
    nonce = uuid.uuid4().hex[:10]
    try:
        with sock:
            end, owner = time.time() + OWN_WAIT, None
            while owner is None and time.time() < end:
                owner = mac_wake.thread_owner(sock, thread)
                if owner is None:
                    time.sleep(mac_base.POLL * 3)
            if owner is None:
                return f"refused thread_not_open {where}", 12
            mac_wake.ipc_request(
                sock,
                "thread-follower-start-turn",
                2,
                mac_wake.start_turn_params(thread, f"(task {nonce}) {prompt}", mac_wake.CODEX_MODEL),
                25,
                owner,
            )
    except OSError:
        pass  # the router's answer can be lost while the turn still starts: the rollout decides
    rollout = mac_list.codex_rollout(thread)
    seen = "confirmed" if rollout and mac_wake.rollout_shows(rollout, nonce, tries=30) else "unconfirmed"
    return f"delivered {where} codex_ipc {seen}", 0


CLAUDE_SLOTS = "claude-slots"  # under STATE: one file per numbered VS Code Claude name (vsc-cc1): the session it runs; it outlives a VS Code restart
REOPEN_AFTER = 60  # seconds between two reopen attempts of the same window


def vscode_running():
    return bool(mac_base.run(["/usr/bin/pgrep", "-f", "Visual Studio Code.app/Contents/MacOS"]))


def retired_names():
    """-> the window names of the records in `vscode-codex/retired/`."""
    folder = os.path.join(mac_base.STATE, mac_name.VSCODE_THREADS, "retired")
    found = set()
    try:
        files = [os.path.join(folder, n) for n in os.listdir(folder) if n.endswith(".json")]
    except OSError:
        return found
    for path in files:
        try:
            rec = json.loads(open(path).read())
        except (OSError, ValueError):
            continue
        if isinstance(rec, dict) and isinstance(rec.get("agent"), str):
            found.add(rec["agent"])
    return found


def retired_thread(agent):
    """-> the thread of the newest record in `vscode-codex/retired/` that held this name and whose rollout still exists, else None."""
    folder = os.path.join(mac_base.STATE, mac_name.VSCODE_THREADS, "retired")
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
        if not isinstance(rec, dict) or rec.get("agent") != agent:
            continue
        if rec.get("cancelled"):  # ended on purpose: neither that chat nor an older one comes back under its name
            return None
        thread = rec.get("thread")
        if thread and mac_base.UUID.match(str(thread)) and mac_list.codex_rollout(thread):
            return thread
    return None


def unretire_thread(agent, thread):
    """Put a retired thread record and its slot back, so the reopened chat is listed under its own name again."""
    live = os.path.join(mac_base.STATE, mac_name.VSCODE_THREADS)
    old = os.path.join(live, "retired", thread + ".json")
    if os.path.exists(old) and not os.path.exists(os.path.join(live, thread + ".json")):
        try:
            os.replace(old, os.path.join(live, thread + ".json"))
        except OSError:
            return
    if mac_name.slot_thread(agent) is None:
        mac_name.slot_save(agent, thread)


def reopen_codex():
    """-> log lines: a named VS Code Codex window (vsc-cx1) whose recorded thread has no owner while Codex's own owner discovery answers (so the thread is
    proven closed) is opened again with the extension's own link for that exact thread, at most once a minute. Never another thread, never a new one."""
    folder = os.path.join(mac_base.STATE, mac_name.VSCODE_SLOTS)
    try:
        names = sorted(n for n in os.listdir(folder) if n.endswith(".json"))
    except OSError:
        names = []  # no slot file at all: a name is still looked up in retired/
    out, rows = [], None
    for agent in sorted({n[:-5] for n in names} | retired_names()):
        thread = (mac_name.slot_thread(agent) or retired_thread(agent)) if mac_base.valid_name(agent) else None
        if not thread or not mac_base.UUID.match(thread):
            continue
        rows = mac_list.sessions()[0] if rows is None else rows
        if any(r["agent"] == agent for r in rows):
            continue
        if not mac_name.ipc_answers():
            out.append(f"waiting {agent} codex_owner_discovery_silent")
            continue
        marker = os.path.join(mac_base.STATE, CLAUDE_SLOTS, agent + ".opened")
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
        mac_base.run([mac_base.OPEN, "vscode://openai.chatgpt/local/" + thread])
        out.append(f"reopened {agent} {mac_list.thread_number(thread)}")
    return out


def restore():
    """-> a short word: keep the VS Code Claude windows named after a restart. Each pass remembers the session of every registered numbered
    VS Code Claude window (`claude-slots/<name>.json`); a name whose window has no live registry entry is re-attached to the same session when that session
    runs again (same name); a Claude chat is never opened by link. A Codex window whose own thread is proven closed is reopened with its own thread link. Nobody types."""
    delivered = mac_wake.deliver_holds()  # a held message goes to its window the moment the window is idle
    again = (
        delivered + mac_name.reattach()
    )  # any open window that lost its name gets its last one back, not only a VS Code Claude window
    listed = mac_list.agents_json()
    if listed is None:
        return "; ".join(again) or "restore unreadable"
    by_pid = {str(x.get("pid")): x for x in listed if isinstance(x, dict)}
    by_session = {str(x.get("sessionId")): x for x in listed if isinstance(x, dict) and x.get("sessionId")}
    folder = os.path.join(mac_base.STATE, CLAUDE_SLOTS)
    os.makedirs(folder, mode=0o700, exist_ok=True)
    live = mac_name.registered()
    named = {agent for agent, _s, _r in live.values()}
    done = []
    for pid, (agent, surface, _renamed) in live.items():
        fixed = mac_base.NAME_RE.match(agent)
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
            with open(os.path.join(folder, agent + ".json"), "w") as f:
                f.write(json.dumps({"agent": agent, "session": str(row["sessionId"]), "surface": surface}))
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
        if agent in named or not mac_base.valid_name(agent or "") or not mac_base.UUID.match(session):
            continue
        row = by_session.get(session)
        if row is not None and str(row.get("pid")).isdigit():
            began = mac_base.started_of(str(row["pid"]))
            if began:
                with mac_name.slot_lock():
                    os.makedirs(mac_base.REGISTRY, mode=0o700, exist_ok=True)
                    with open(os.path.join(mac_base.REGISTRY, str(row["pid"])), "w") as f:
                        f.write(f"{agent}\n{began}\n{rec.get('surface') or 'vscode'}\n")
                done.append(f"reattached {agent} {row['pid']}")
            continue
        # The exact session is not running: never open a chat by link for it (a link can open a blank one beside the real chat). Say so and wait.
        done.append(f"waiting {agent} session_not_running")
    done += reopen_codex()
    return "; ".join(again + done) or "restore nothing_to_do"


def link(kind, prompt_file, folder):
    with open(prompt_file, "rb") as f:
        prompt = f.read().decode("utf-8", "replace")
    q = urllib.parse.quote(prompt, safe="")
    if kind == "vscode":
        return "vscode://anthropic.claude-code/open?prompt=" + q
    return "claude://code/new?prompt=" + q + "&folder=" + urllib.parse.quote(folder, safe="")
