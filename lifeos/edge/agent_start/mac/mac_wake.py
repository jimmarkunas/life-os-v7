"""Wake: hand a task to a live window (Orca, message socket, Codex IPC), now or held until it is idle."""

import glob
import json
import os
import re
import socket
import stat
import struct
import subprocess
import time
import uuid

import mac_base
import mac_list
import mac_report


def deliver_chat(agent, row, text, nonce):
    out = mac_base.run([mac_base.ORCA, "agent", "send", mac_base.CHAT + row["chat"], text, "--json"])
    try:
        taken = json.loads(out)["ok"] is True
    except (ValueError, KeyError, TypeError):
        taken = False
    if not taken:
        return f"refused deliver_failed {agent} orca {row['id']}", 12
    for _ in range(8):
        if nonce in "\n".join(mac_list.chat_lines(row["chat"])):
            return f"delivered {agent} orca {row['id']} orca confirmed", 0
        time.sleep(mac_base.POLL)
    return f"delivered {agent} orca {row['id']} orca unconfirmed", 0


def send_once(handle, text, retry=None):
    """-> (reply dict, request id): one `orca terminal send` of the prompt, or the same request reissued by its id (never typed twice)."""
    argv = [mac_base.ORCA, "terminal", "send", "--terminal", handle, "--json"]
    argv += ["--retry-request", retry] if retry else ["--text", text, "--enter", "--wait-submit", "20"]
    for command in (argv, mac_base.VIA + argv if mac_base.VIA else None):
        if command is None:
            break
        try:
            done = subprocess.run(command, capture_output=True, timeout=mac_base.WAIT + 25, check=False)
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
        out = mac_base.run([mac_base.ORCA, "terminal", "read", "--terminal", handle, "--json"])
        try:
            lines = json.loads(out)["result"]["terminal"]["tail"] if out else []
        except (ValueError, KeyError, TypeError):
            lines = []
        if nonce in "\n".join(str(x) for x in lines):
            return True
        time.sleep(mac_base.POLL)
    return False


def deliver_orca(agent, row, text, nonce):
    doc, request = send_once(row["handle"], text)
    code = (doc.get("error") or {}).get("code")
    if (
        doc.get("ok") is not True and code == "terminal_handle_stale"
    ):  # the tab was recreated: find it again once, then send afresh
        fresh = next(
            (r for r in mac_list.sessions()[0] if r["agent"] == agent and r["surface"] == "orca" and r.get("handle")),
            None,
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
        meta = json.load(open(os.path.join(mac_base.SESSIONS, f"{pid}.json")))
        path, sid = str(meta.get("messagingSocketPath") or ""), str(meta.get("sessionId") or "")
        key = glob.glob(os.path.join(mac_base.SESSIONS, f"{pid}.*.key"))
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
    found = None if mac_base.is_codex(row.get("path")) else session_socket(row["id"])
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
        for transcript in glob.glob(os.path.join(mac_base.PROJECTS, "*", sid + ".jsonl")):
            try:
                with open(transcript, "rb") as f:
                    f.seek(max(0, os.path.getsize(transcript) - 262144))
                    if nonce in f.read().decode("utf-8", "replace"):
                        seen = "confirmed"
            except OSError:
                pass
        if seen == "confirmed":
            break
        time.sleep(mac_base.POLL)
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
    path = mac_list.codex_rollout(thread)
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
    path = os.path.join(mac_base.CODEX, "ipc", "ipc.sock")
    try:
        info = os.stat(path)
    except OSError:
        return None
    return path if stat.S_ISSOCK(info.st_mode) and info.st_uid == os.getuid() and len(path) < 104 else None


def rollout_shows(path, nonce, seconds=4):
    """True once the one-time tag is in the last 256 KB of a Codex rollout (the thread's own record of what it received).
    The wait is in real seconds, not polls, so a short test poll never shrinks it on a busy runner."""
    end = time.time() + seconds
    while True:
        try:
            with open(path, "rb") as f:
                f.seek(max(0, os.path.getsize(path) - 262144))
                if nonce in f.read().decode("utf-8", "replace"):
                    return True
        except OSError:
            pass
        if time.time() >= end:
            return False
        time.sleep(mac_base.POLL)


def deliver_codex(agent, row, text, nonce):
    """Give the task to a Codex window outside Orca (Codex in VS Code) through Codex's own IPC socket: `thread-follower-start-turn` goes to the window
    that owns the thread, which starts the turn itself, as when Jim types there (no second writer on the thread, no keys typed, no new credential).
    Only an idle or finished thread is started; a running turn is refused `window_busy`. The thread's own rollout is read for the one-time tag."""
    found = THREAD_OF.search(os.path.basename(str(row.get("path") or "")))
    where = f"{agent} {row['surface']} {row['id']}"
    if found is None:
        return f"refused window_not_promptable {where}", 11
    if mac_report.codex_state(row["path"]) == "working":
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


def deliver_row(agent, row, text, nonce):
    """The one way in for each kind of window: an Orca tab is typed into with Orca's own send, a Codex window outside Orca gets a turn through
    Codex's IPC socket, a Claude window a message on its own socket."""
    if row.get("chat"):
        return deliver_chat(agent, row, text, nonce)
    if row["surface"] == "orca" and row.get("handle") and not row.get("registered"):
        return deliver_orca(agent, row, text, nonce)
    if mac_base.is_codex(row.get("path")):
        return deliver_codex(agent, row, text, nonce)
    return deliver_socket(agent, row, text, nonce)


FREE = ("idle", "finished")
HOLDS = "holds"  # under STATE: one file per held dispatch key, kept until the message is delivered or has failed
HOLD_LIFE = 1800  # seconds a held message waits for its window to be idle and listed before it ends failed
HOLD_TEXT_MAX = 8000


def hold_path(key):
    return os.path.join(mac_base.STATE, HOLDS, key + ".json")


def hold_read(key):
    try:
        rec = json.loads(open(hold_path(key)).read())
    except (OSError, ValueError):
        return None
    return rec if isinstance(rec, dict) else None


def hold_write(rec):
    folder = os.path.join(mac_base.STATE, HOLDS)
    os.makedirs(folder, mode=0o700, exist_ok=True)
    path = hold_path(rec["key"])
    with open(path + ".tmp", "w") as f:
        f.write(json.dumps(rec))
    os.replace(path + ".tmp", path)


def hold(agent, ticket, key, surface, window, text):
    """-> (answer, code): keep one dispatch for a window that is mid-turn, on this Mac, until the window is idle. The same key twice keeps the first record
    (a retry never holds it again). The 30-second restore job delivers it through the same `start` route and records `delivered` or `failed:<reason>`."""
    if (
        not mac_base.valid_name(agent)
        or not re.fullmatch(mac_base.KEY, ticket or "")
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
    folder = os.path.join(mac_base.STATE, HOLDS)
    try:
        names = sorted(n for n in os.listdir(folder) if n.endswith(".json"))
    except OSError:
        return []
    done = []
    rows = None
    for name in names:
        rec = hold_read(name[:-5])
        if not rec or rec.get("status") != "held" or not mac_base.valid_name(rec.get("agent", "")):
            continue
        old = time.time() - float(rec.get("created") or 0) > HOLD_LIFE
        if rows is None:
            rows = mac_list.sessions()[0]
        mine = [r for r in rows if r["agent"] == rec["agent"] and (not rec.get("window") or r["id"] == rec["window"])]
        if not mine:
            if old:
                hold_finish(rec, "failed", "not_live")
                done.append(f"failed {rec['key']} not_live")
            continue
        if mac_report.state_of(mine[0]) not in FREE:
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


def deliver(agent, path, ticket=None, pid=None):
    """-> (answer, code): hand a new task to the agent's live session (see deliver_row). With a ticket, a session started for that ticket or a
    window Jim started himself (ticket `-`) takes it, and so does a window on another ticket that is idle or finished (Jim, Dec 2 2026:
    a finished window is promptable). One still working on another ticket is refused `window_busy`, never typed into (Jim, Nov 30 2026: a window
    busy with another ticket must not swallow new work), and nothing new is started beside it."""
    rows = [r for r in mac_list.sessions()[0] if r["agent"] == agent]
    if (
        pid is not None
    ):  # Jim, Nov 30 2026: with several windows of one agent, the task goes to the one window named, never the first listed
        rows = [r for r in rows if r["id"] == pid]
    if not rows:
        return f"refused none_live {agent}", 11
    # the project is read again from the window's own process and folder now: an LOS8 task goes only to a life-os-v8 window, a LIFE task never to one
    rows = [r for r in rows if mac_base.project_allows(ticket, r.get("project"))]
    if not rows:
        return f"refused wrong_project {agent}", 19
    takers = [r for r in rows if ticket is None or r["ticket"] in (ticket, "-")]
    takers += [r for r in rows if r not in takers and mac_report.state_of(r) in FREE]
    if not takers:
        return f"refused window_busy {agent} {rows[0]['surface']} {rows[0]['id']}", 17
    with open(path, "rb") as f:
        body = f.read().decode("utf-8", "replace")
    nonce = uuid.uuid4().hex[:10]
    text = f"(task {nonce}) {body}"
    orca = next((r for r in takers if r["surface"] == "orca" and r.get("handle") and not r.get("registered")), None)
    target = orca or takers[0]
    answer, code = deliver_row(agent, target, text, nonce)
    found = mac_list.DISPATCH_KEY.search(body)
    if code == 0 and ticket and found:
        mac_list.note_attribution(target, ticket, found.group(1))
    if code == 0 and ticket and target.get("chat"):  # the card reads <AGENT> · <TICKET> · on every dispatch
        o, name = mac_base.ORCA, f"{agent.upper()} · {ticket} · new task"
        mac_base.run([o, "chat", "rename", "--session", target["chat"], "--name", name])
        mac_base.run([o, "worktree", "set", "--worktree", "id:" + target["worktree"], "--display-name", ticket])
    return answer, code
