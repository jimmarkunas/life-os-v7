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
    Jim's own Codex home whose first prompt carries the start marker. Nothing opens VS Code or the thread (a link makes VS Code take Jim's focus, Dec 11
    2026): Jim opens the thread when he chooses, and once a VS Code window has it open, the start prompt goes to that window as a turn through Codex's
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
    seen = "confirmed" if rollout and mac_wake.rollout_shows(rollout, nonce, seconds=30) else "unconfirmed"
    return f"delivered {where} codex_ipc {seen}", 0


CLAUDE_SLOTS = "claude-slots"  # under STATE: one file per numbered VS Code Claude name (vsc-cc1): the session it runs; it outlives a VS Code restart


def restore():
    """-> a short word: keep the VS Code Claude windows named after a restart. Each pass remembers the session of every registered numbered
    VS Code Claude window (`claude-slots/<name>.json`); a name whose window has no live registry entry is re-attached to the same session when that session
    runs again (same name); a Claude chat is never opened by link. Nobody types."""
    delivered = mac_wake.deliver_holds()  # a held message goes to its window the moment the window is idle
    again = (
        delivered + mac_name.reattach()
    )  # any open window that lost its name gets its last one back, not only a VS Code Claude window
    listed = mac_list.native_claude_rows(require_complete=True)
    if listed is None:
        return "; ".join(again) or "restore unreadable"
    by_pid, by_session = {}, {}
    for row in listed:
        if not isinstance(row, dict):
            continue
        pid, session = str(row.get("id") or ""), str(row.get("sessionId") or "")
        if pid.isdigit():
            by_pid.setdefault(pid, []).append(row)
        if mac_base.UUID.match(session):
            by_session.setdefault(session, []).append(row)
    folder = os.path.join(mac_base.STATE, CLAUDE_SLOTS)
    os.makedirs(folder, mode=0o700, exist_ok=True)
    live = mac_name.registered()
    named = {agent for agent, _s, _r in live.values()}
    done = []
    for pid, (agent, surface, _renamed) in live.items():
        fixed = mac_base.NAME_RE.match(agent)
        rows = by_pid.get(pid, [])
        row = rows[0] if len(rows) == 1 else None
        if (
            surface != "vscode"
            or not fixed
            or fixed.groups()[:2] != ("vsc", "cc")
            or not row
            or not row.get("sessionId")
            or row.get("nativeStartedAt") is None
            or row.get("kind") != "interactive"
            or not mac_base.is_vscode_claude_process(pid)
        ):
            continue
        session = str(row.get("sessionId") or "")
        project = mac_list.project_of(row)
        began = mac_base.started_of(pid)
        if not mac_base.UUID.match(session) or not began or not project:
            continue
        try:
            with mac_name.slot_lock():
                current = mac_name.registered()
                current_start = mac_base.started_of(pid)
                current_row = current.get(pid)
                if current_row and current_row[:2] == (agent, surface) and current_start == began:
                    slot_path = os.path.join(folder, agent + ".json")
                    with open(slot_path + ".tmp", "w") as f:
                        json.dump(
                            {
                                "agent": agent,
                                "session": session,
                                "surface": surface,
                                "project": project,
                                "pid": pid,
                                "process_started": began,
                            },
                            f,
                        )
                    os.replace(slot_path + ".tmp", slot_path)
        except OSError:
            continue
    for name in sorted(n for n in os.listdir(folder) if n.endswith(".json")):
        try:
            with open(os.path.join(folder, name)) as f:
                rec = json.load(f)
        except (OSError, ValueError):
            continue
        if not isinstance(rec, dict):
            continue
        agent, session = rec.get("agent"), str(rec.get("session") or "")
        if agent in named or not mac_base.valid_name(agent or "") or not mac_base.UUID.match(session):
            continue
        rows = by_session.get(session, [])
        row = rows[0] if len(rows) == 1 else None
        if row is not None and str(row.get("id")).isdigit():
            pid = str(row["id"])
            began = mac_base.started_of(pid)
            project = mac_list.project_of(row)
            surface = str(rec.get("surface") or "vscode")
            native_owner = surface != "vscode" or (
                row.get("kind") == "interactive"
                and row.get("nativeStartedAt") is not None
                and mac_base.is_vscode_claude_process(pid)
            )
            if began and native_owner and (rec.get("project") is None or rec.get("project") == project):
                with mac_name.slot_lock():
                    os.makedirs(mac_base.REGISTRY, mode=0o700, exist_ok=True)
                    current = mac_name.registered()
                    if (
                        pid not in current
                        and agent not in {a for a, _s, _r in current.values()}
                        and mac_base.started_of(pid) == began
                        and (surface != "vscode" or mac_base.is_vscode_claude_process(pid))
                    ):
                        with open(os.path.join(mac_base.REGISTRY, pid), "w") as f:
                            f.write(f"{agent}\n{began}\n{surface}\n")
                        done.append(f"reattached {agent} {pid}")
                        named.add(agent)
            else:
                done.append(f"waiting {agent} wrong_project_or_stale_process")
            continue
        if len(rows) > 1:
            done.append(f"waiting {agent} ambiguous_session_binding")
            continue
        # The exact session is not running: never open a chat by link for it (a link can open a blank one beside the real chat). Say so and wait.
        done.append(f"waiting {agent} session_not_running")

    # A V8 Claude identity outlives its session only when the durable slot and one current native session
    # identify the same repository, and there is exactly one possible window on each side.
    dormant = []
    for name in sorted(n for n in os.listdir(folder) if n.endswith(".json")):
        try:
            with open(os.path.join(folder, name)) as f:
                rec = json.load(f)
        except (OSError, ValueError):
            continue
        if (
            isinstance(rec, dict)
            and rec.get("agent") not in named
            and mac_base.NAME_RE.match(str(rec.get("agent") or ""))
            and mac_base.NAME_RE.match(str(rec.get("agent") or "")).groups()[:2] == ("vsc", "cc")
            and rec.get("surface") == "vscode"
            and rec.get("project") == mac_base.V8
            and mac_base.UUID.match(str(rec.get("session") or ""))
            and str(rec.get("pid") or "").isdigit()
            and rec.get("process_started")
            and _previous_process_ended(rec)
            and rec.get("session") not in by_session
        ):
            dormant.append(rec)
    candidates = []
    occupied = mac_name.registered()
    for row in listed:
        pid, session = str(row.get("id") or ""), str(row.get("sessionId") or "")
        if (
            row.get("kind") == "interactive"
            and row.get("nativeStartedAt") is not None
            and pid.isdigit()
            and pid not in occupied
            and mac_base.UUID.match(session)
            and mac_list.project_of(row) == mac_base.V8
            and mac_base.is_vscode_claude_process(pid)
            and mac_base.started_of(pid)
        ):
            candidates.append((row, mac_base.started_of(pid)))
    if dormant and len(candidates) == 0:
        done.extend(f"waiting {rec['agent']} no_v8_candidate" for rec in dormant)
    elif dormant and (len(dormant) != 1 or len(candidates) != 1):
        done.extend(f"waiting {rec['agent']} ambiguous_project_binding" for rec in dormant)
    elif len(dormant) == 1 and len(candidates) == 1:
        rec, (row, began) = dormant[0], candidates[0]
        pid, session = str(row["id"]), str(row["sessionId"])
        with mac_name.slot_lock():
            current = mac_name.registered()
            held_names = {a for a, _s, _r in current.values()}
            if pid not in current and rec["agent"] not in held_names and mac_base.started_of(pid) == began:
                try:
                    with open(os.path.join(mac_base.REGISTRY, pid), "w") as f:
                        f.write(f"{rec['agent']}\n{began}\nvscode\n")
                    slot_path = os.path.join(folder, rec["agent"] + ".json")
                    with open(slot_path + ".tmp", "w") as f:
                        json.dump(
                            {
                                "agent": rec["agent"],
                                "session": session,
                                "surface": "vscode",
                                "project": mac_base.V8,
                                "pid": pid,
                                "process_started": began,
                            },
                            f,
                        )
                    os.replace(slot_path + ".tmp", slot_path)
                    done.append(f"reattached {rec['agent']} {pid}")
                except OSError:
                    done.append(f"waiting {rec['agent']} binding_write_failed")
    return "; ".join(again + done) or "restore nothing_to_do"


def _previous_process_ended(rec):
    """A stale V8 session slot is reusable only after its recorded process ended or its PID was reused."""
    pid, began = str(rec.get("pid") or ""), str(rec.get("process_started") or "")
    if not pid.isdigit() or not began:
        return False
    if not mac_base.pid_exists(pid):
        return True
    current = mac_base.started_of(pid)
    return bool(current and current != began)


def link(kind, prompt_file, folder):
    with open(prompt_file, "rb") as f:
        prompt = f.read().decode("utf-8", "replace")
    q = urllib.parse.quote(prompt, safe="")
    if kind == "vscode":
        return "vscode://anthropic.claude-code/open?prompt=" + q
    return "claude://code/new?prompt=" + q + "&folder=" + urllib.parse.quote(folder, safe="")
