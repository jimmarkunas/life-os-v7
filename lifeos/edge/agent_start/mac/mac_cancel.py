"""Cancel: stop a window on its own surface and say gone only when it is."""

import datetime
import json
import os
import signal
import subprocess
import time
import zoneinfo

import mac_base
import mac_list
import mac_report
import mac_name
import mac_wake
import mac_start


def retire_cancelled(agent, thread):
    """Retire one Codex chat's record marked `cancelled` and drop its name slot, so it is not listed and no restore or start opens it again."""
    live = os.path.join(mac_base.STATE, mac_name.VSCODE_THREADS)
    gone = os.path.join(live, "retired")
    rec = next((r for r in mac_list.thread_records() if r["thread"] == thread), {"agent": agent, "thread": thread})
    os.makedirs(gone, mode=0o700, exist_ok=True)
    with open(os.path.join(gone, thread + ".json"), "w") as f:
        f.write(json.dumps({**rec, "agent": agent, "cancelled": True}))
    slot = os.path.join(mac_base.STATE, mac_name.VSCODE_SLOTS, agent + ".json")
    for path in [os.path.join(live, thread + ".json")] + ([slot] if mac_name.slot_thread(agent) == thread else []):
        try:
            os.remove(path)
        except OSError:
            pass


def end_thread(agent, row):
    """End one Codex chat in VS Code and no other: stop a running turn, tell VS Code that this chat is released (Codex's own `thread-archived`
    broadcast), then retire its record as cancelled. The Codex process, its other chats and the saved chat itself are left alone."""
    where, thread = f"{agent} {row['surface']} {row['id']}", row["thread"]
    path = mac_wake.codex_ipc()
    sock = mac_wake.ipc_open(path) if path else None
    if sock is None:
        return f"cancel_failed {where} still_alive", 9
    try:
        with sock:
            owner = mac_wake.thread_owner(sock, thread)
            if owner and mac_report.codex_state(row["path"]) == "working":
                stop_turn = {"conversationId": thread, "mode": "user-stop"}
                mac_wake.ipc_request(sock, "thread-follower-interrupt-turn", 4, stop_turn, 25, owner)
            sock.sendall(
                mac_wake.ipc_frame(
                    {
                        "type": "broadcast",
                        "method": "thread-archived",
                        "version": 2,
                        "sourceClientId": "lifeos-dispatch",
                        "params": {"hostId": "local", "conversationId": thread},
                    }
                )
            )
            for _ in range(10):
                if mac_wake.thread_owner(sock, thread) is None:
                    break
                time.sleep(mac_base.POLL)
            else:
                return f"cancel_failed {where} still_alive", 9
    except OSError:
        return f"cancel_failed {where} still_alive", 9
    retire_cancelled(agent, thread)
    return f"cancelled {where} gone", 0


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


def note_close(why, row_name, handle):
    """One line in start.log for every tab this program closes (Orca's trace does not say who closed a tab, so the closer names itself): when (CT), why (cancel or tidy), the window, its Orca handle, and the process that ran this program with its parent's command."""
    try:
        parent = (
            subprocess.run(
                [mac_base.PS, "-o", "command=", "-p", str(os.getppid())], capture_output=True, timeout=5, check=False
            )
            .stdout.decode("utf-8", "replace")
            .strip()[:160]
        )
        moment = datetime.datetime.now(zoneinfo.ZoneInfo("America/Chicago")).strftime("%Y-%m-%d %I:%M:%S %p %Z")
        with open(os.path.join(mac_base.STATE, "start.log"), "a", encoding="utf-8") as log:
            log.write(
                f"{moment} tab_close {why} {row_name} {handle} pid {os.getpid()} parent {os.getppid()} {parent}\n"
            )
    except (OSError, subprocess.SubprocessError, ValueError):
        pass  # a log line never blocks the close


def stop(row):
    if row.get(
        "chat"
    ):  # Orca has no stop for a chat: end its processes and forget the start, so it is not listed again
        note_close("cancel", row.get("agent", "-"), mac_base.CHAT + row["chat"])
        ended = all([kill(p) for p in mac_list.chat_pids(row["chat"])])
        for handle, key in mac_list.handle_keys().items():
            if ended and handle == mac_base.CHAT + row["chat"]:
                os.remove(os.path.join(mac_base.HANDLES, ".".join(key)))
        return ended
    if row["surface"] == "orca" and row.get("handle"):
        note_close("cancel", row.get("agent", "-"), row["handle"])
        mac_base.run([mac_base.ORCA, "terminal", "close", "--terminal", row["handle"], "--tab", "--json"])
        time.sleep(0.5)
    return kill(
        row["id"]
    )  # the agent itself is ended whichever way its tab went (ProcessLookupError means it is already gone)


def cancel(agent, pid=None):
    rows = [r for r in mac_list.live(agent) if pid is None or r["id"] == pid]  # a named window, or the agent's first
    if not rows:
        return "none_live " + agent, 0
    mine = ([r for r in rows if not r.get("registered")] or rows)[0]
    if mine.get(
        "thread"
    ):  # a Codex thread in VS Code shares its process with the other threads there: only it is ended
        return end_thread(agent, mine)
    if mine.get("registered") and not mac_base.program_is_claude(
        mine["id"]
    ):  # a Codex process may host other chats: never signalled
        return f"refused registered_window {agent} {mine['surface']} {mine['id']}", 8
    stop(mine)
    time.sleep(0.3)
    after = [r for r in mac_list.live(agent) if r["id"] == mine["id"]]
    if after:
        return f"cancel_failed {agent} {mine['surface']} {mine['id']} still_alive", 9
    try:  # a VS Code Claude name remembers its session: forget it, so nothing re-attaches an ended window
        os.remove(os.path.join(mac_base.STATE, mac_start.CLAUDE_SLOTS, agent + ".json"))
    except OSError:
        pass
    return f"cancelled {agent} {mine['surface']} {mine['id']} gone", 0
