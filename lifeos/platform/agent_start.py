"""See, start and cancel coding agents on Jim's Mac with ONE fixed ssh call each (stdlib only).

The gateway holds one restricted key; the Mac's `authorized_keys` line forces the command `start-agent`, so the key can run nothing else. The
words sent here are the whole request (`start <agent> <ticket> <key> [surface]`, `list`, `status <agent>`, `reply <agent> <key>`, `cancel <agent>`); the dispatch text
travels on stdin as untrusted data. The host key is pinned in a known-hosts file, never learned. Every agent runs in a window Jim can see (Orca,
VS Code or the Claude app); what is running is asked of the Mac each time. Reads retry once after an SSH failure, but dispatches
and other writes are never replayed. Nothing here schedules or records liveness; the first offline timestamp is process-local.
Every successful answer is fixed. Each request names the version it speaks; the Mac refuses any other, and every operation then answers
`contract_mismatch`, so an update of one side can never be misread by the other."""

import json
import re
import subprocess
import time

from lifeos.platform import ct_stamp

PROGRAMS = ("claude", "codex")  # a program starts a new window; a name (orca-cc1) is one window that already exists
NAME = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,39}$")  # a window name is a plain label
SURFACES = ("orca", "vscode", "claude-app", "cloud")
TICKET = re.compile(r"^(?:LIFE|LOS8)-[0-9]{1,6}$")  # LIFE (project life-os-v7) or LOS8 (project life-os-v8)
KEY = re.compile(r"^[A-Za-z0-9_.:@-]{1,128}$")
HOST = re.compile(r"^[A-Za-z0-9.-]{1,80}$")
USER = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")
WORD = re.compile(r"^[a-z_]{3,30}$")
SSH = "/usr/bin/ssh"
CONTRACT = "1"  # the version of what this file and the Mac's connector say to each other (CONTRACT in life-os-v8 connector/agents.py)
WAIT = 25
FIELDS = ("agent", "ticket", "surface", "key", "id", "started", "screen", "project", "seen", "last_line_at")
# on_screen and hidden come only from a layout reading of the Claude app (`seen` is its UTC time); a live process alone is never idle there
SCREEN = ("working", "idle", "finished", "unknown", "unreadable", "on_screen", "hidden")
LINE = re.compile(
    r"^([a-z0-9][a-z0-9_.-]{0,39}) ((?:LIFE|LOS8)-[0-9]{1,6}|-) (orca|vscode|claude-app|other) ([A-Za-z0-9_.:@-]{1,128}) ([A-Za-z0-9_.-]{1,80}) (.{1,40}?)(?: state=(working|idle|finished|unknown|unreadable|on_screen|hidden))?(?: project=(life-os-v[0-9]{1,2}))?(?: seen=([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:]{8}Z))?(?: last=(.{1,30}))?$"
)
CANCELLED = re.compile(r"^cancelled ([a-z0-9][a-z0-9_.-]{0,39}) (orca|vscode|claude-app) ([A-Za-z0-9_.-]{1,80}) gone$")
FAILED_CANCEL = re.compile(
    r"^cancel_failed ([a-z0-9][a-z0-9_.-]{0,39}) (orca|vscode|claude-app) ([A-Za-z0-9_.-]{1,80}) still_alive$"
)
WAITING = re.compile(
    r"^waiting_for_jim ([a-z0-9][a-z0-9_.-]{0,39}) (vscode|claude-app) (VS Code|Claude app): (.{1,120})$"
)
REGISTERED = re.compile(
    r"^refused registered_window ([a-z0-9][a-z0-9_.-]{0,39}) (orca|vscode|claude-app|other) ([A-Za-z0-9_.-]{1,80})$"
)
DELIVERED = re.compile(
    r"^delivered ([a-z0-9][a-z0-9_.-]{0,39}) (orca|vscode|claude-app|other) ([A-Za-z0-9_.-]{1,80}) (orca|socket|codex_ipc) (confirmed|unconfirmed)$"
)
RENAMED = re.compile(
    r"^renamed ([a-z0-9][a-z0-9_.-]{0,39}) ([a-z0-9][a-z0-9_.-]{0,39}) (orca|vscode|claude-app|other) ([A-Za-z0-9_.-]{1,80}) (notified|unconfirmed|not_delivered|unchanged)((?: relabeled [A-Za-z0-9_.-]{1,80} [a-z0-9][a-z0-9_.-]{0,39})*)$"
)
RENAME_REFUSED = ("not_a_label", "unknown_agent", "sessions_unreadable", "rename_failed")
TAB = re.compile(
    r"^orca_tab (closed|unknown) (term_[A-Za-z0-9-]{1,80}) ([A-Za-z0-9_.:@-]{1,40}) ([A-Za-z0-9_.:@-]{1,40})$"
)
TICKET_WORK = re.compile(r"^ticket_work ([a-z0-9][a-z0-9_.-]{0,39}) (LIFE-[0-9]{1,6}) (uncommitted|unmerged)$")
REPLY_STATE = re.compile(r"^reply_state=(replied|working|no_reply_yet|dispatch_not_found|held|failed_[a-z_]{3,30})$")
REPLY_MAX = 6100  # the Mac cuts a reply at 6,000 characters and says so
# The dispatch text carried to the Mac and to Concord: the caller's task (at most 4,000 characters, the published limit) after the
# gateway's tool-order preface (under 2,000). 8,000 always holds both, and is what the Mac's hold keeps, so nothing on the way cuts the task.
DISPATCH_TEXT_MAX = 8000
TICKET_BUSY = re.compile(r"^refused ticket_busy ([a-z0-9][a-z0-9_.-]{0,39})$")  # the agent that holds the ticket
STARTED = re.compile(r"^started ([a-z0-9][a-z0-9_.-]{0,39}) orca$")
OFFLINE_SSH_ERROR = re.compile(
    r"(?:could not resolve hostname|connection timed out|operation timed out|no route to host|network is unreachable|connection refused)",
    re.I,
)
DELIVERY_UNKNOWN_SSH_ERROR = re.compile(
    r"(?:broken pipe|connection reset by peer|connection closed by remote host)", re.I
)


def _row(found):
    """-> the session fields of a matched line; `screen` is left out when the Mac did not say (an older script)."""
    return {k: v for k, v in zip(FIELDS, found.groups()) if v is not None}


def make(environ, run=subprocess.run, sleep=time.sleep, now=ct_stamp.stamp, monotonic=time.monotonic):
    """-> an object with start, sessions, status and cancel, or None when the host, user, key or pinned host key is not placed."""
    host = str(environ.get("AGENT_START_HOST") or "").strip()
    user = str(environ.get("AGENT_START_USER") or "").strip()
    known = str(environ.get("AGENT_START_KNOWN_HOSTS") or "").strip()
    directory = str(environ.get("CREDENTIALS_DIRECTORY") or "").strip()
    if not (HOST.match(host) and USER.match(user) and known.startswith("/") and directory.startswith("/")):
        return None
    identity = directory.rstrip("/") + "/agent_start_key"
    offline_since = None

    def call(words, text="", wait=WAIT, read=False):
        nonlocal offline_since
        attempts = 2 if read else 1
        retry_deadline = monotonic() + 9.5 if read else None
        for attempt in range(attempts):
            timeout = wait
            connect_timeout = 4
            if read:
                remaining = retry_deadline - monotonic()
                if remaining <= 0:
                    return None, f"Mac offline since {offline_since}" if offline_since else "ssh_failed"
                # Reserve time for the retry even when the first SSH process hangs after connecting.
                timeout = min(wait, remaining / 2 if attempt == 0 else remaining)
                connect_timeout = max(1, min(4, int(timeout)))
            argv = [
                SSH,
                "-F",
                "/dev/null",
                "-i",
                identity,
                "-o",
                "IdentitiesOnly=yes",
                "-o",
                "BatchMode=yes",
                "-o",
                "StrictHostKeyChecking=yes",
                "-o",
                "UserKnownHostsFile=" + known,
                "-o",
                f"ConnectTimeout={connect_timeout}",
                "-o",
                "LogLevel=ERROR",
                f"{user}@{host}",
                "v" + CONTRACT,  # ssh joins this and the words with a space
                " ".join(words),
            ]
            try:
                done = run(
                    argv,
                    input=str(text or "")[:DISPATCH_TEXT_MAX].encode(),
                    capture_output=True,
                    timeout=timeout,
                    check=False,
                )
            except subprocess.TimeoutExpired:
                if read and attempt == 0:
                    sleep(0.2)
                    continue
                return None, "ssh_timeout"
            except OSError:
                return None, "ssh_unavailable"
            said = done.stdout.decode("utf-8", "replace").strip()
            if done.returncode == 255:
                ssh_error = done.stderr.decode("utf-8", "replace")
                unreachable = bool(OFFLINE_SSH_ERROR.search(ssh_error))
                if unreachable and offline_since is None:
                    offline_since = now()
                elif not unreachable:
                    offline_since = None
                if read and attempt == 0:
                    sleep(0.2)
                    continue
                if unreachable:
                    return None, f"Mac offline since {offline_since}"
                return None, "delivery_unknown" if DELIVERY_UNKNOWN_SSH_ERROR.search(ssh_error) else "ssh_failed"
            offline_since = None
            if done.returncode in (126, 127):  # the Mac answered, but its shell found no connector to run
                return None, "mac_connector_stopped"
            break
        if said.startswith("refused contract "):  # the Mac speaks another version, and did nothing
            return None, "contract_mismatch"
        return done.returncode, said

    def valid_agent(agent):
        return isinstance(agent, str) and (agent in PROGRAMS or bool(NAME.match(agent)))

    class Mac:
        @staticmethod
        def start(agent, ticket, key, text, surface=None, window=None):
            """-> {"state": "started" | "waiting_for_jim" | "refused" | "failed", ...}; only session_live is a refusal, anything else
            falls back to the inbox item."""
            if (
                not valid_agent(agent)
                or not TICKET.match(ticket)
                or not KEY.match(key)
                or surface not in (None, *SURFACES)
            ):
                return {"state": "failed", "reason": "invalid_argument"}
            if window is not None and not (str(window).isdigit() and len(str(window)) <= 8):
                return {"state": "failed", "reason": "invalid_argument"}
            words = ["start", agent, ticket, key] + ([surface] if surface else []) + ([str(window)] if window else [])
            code, out = call(words, text)
            first = out.splitlines()[0] if out else ""
            handed = DELIVERED.match(first) if code == 0 else None
            if handed:
                moved = out.splitlines()[1].split() if len(out.splitlines()) > 1 else []
                return {
                    "state": "delivered",
                    "agent": handed.group(
                        1
                    ),  # the window that took it; another one when the named window had no checkout
                    **(
                        {
                            "rerouted_from": moved[1],
                            "reroute_why": moved[2] if len(moved) > 2 and WORD.match(moved[2]) else "not_given",
                        }
                        if len(moved) >= 2 and moved[0] == "rerouted_from" and NAME.match(moved[1])
                        else {}
                    ),
                    "surface": handed.group(2),
                    "id": handed.group(3),
                    "via": handed.group(4),
                    "confirmed": handed.group(5) == "confirmed",
                }
            began = STARTED.match(first) if code == 0 else None
            if began:
                return {"state": "started", "surface": "orca", "agent": began.group(1)}
            waiting = WAITING.match(first) if code == 0 else None
            if waiting:
                return {
                    "state": "waiting_for_jim",
                    "agent": waiting.group(1),
                    "surface": waiting.group(2),
                    "app": waiting.group(3),
                    "click": waiting.group(4),
                }
            holder = TICKET_BUSY.match(first) if code else None
            if holder:  # no window can take it while that agent holds the ticket
                return {"state": "refused", "reason": "ticket_busy", "held_by": holder.group(1)}
            if (
                code
                in (
                    3,
                    16,
                    17,
                )
            ):  # 16: the window is live but can only be typed into; 17: it is still working on another ticket. Refused, never started beside it
                where = (
                    out.splitlines()[1][7:]
                    if len(out.splitlines()) > 1 and out.splitlines()[1].startswith("where: ")
                    else ""
                )
                found = LINE.match(where)
                reason = {16: "window_not_promptable", 17: "window_busy"}.get(code, "session_live")
                if code == 3 and (first == "refused none_live_window" or (where and not found)):
                    reason = "window_not_live"  # exit 3 is also "no such live window": never say a session is live when none is
                if code == 3 and first.startswith("refused unregistered "):
                    reason = "unregistered"  # the window is open but its name was lost: the Mac gives it back, a dispatch never says it is not live
                return {"state": "refused", "reason": reason, **({"where": _row(found)} if found else {})}
            word = first.split(" ", 1)[1] if first.startswith("refused ") else ""
            return {"state": "failed", "reason": word if WORD.match(word) else (out if code is None else "ssh_failed")}

        @staticmethod
        def sessions():
            """-> {"sessions": [{agent, ticket, surface, key, id, started}], "partial": bool, "orca_tabs": {"closed": [...], "unknown": [...]}}
            or {"error": word}."""
            code, out = call(["list"], read=True)
            if code not in (0, 10):
                return {"error": "ssh_failed" if code is not None else out}
            rows, tabs, work, unread = [], {"closed": [], "unknown": []}, [], False
            for line in out.splitlines():
                held = TICKET_WORK.match(line)
                if held:  # a ticket branch with uncommitted or unmerged work, and the window that owns it
                    work.append({"agent": held.group(1), "ticket": held.group(2), "why": held.group(3)})
                    continue
                found = LINE.match(line)
                if found:
                    rows.append(_row(found))
                tab = TAB.match(line)
                if tab:  # tabs of ended agents the Mac closed, and tabs nobody there knows (closed only on Jim's yes)
                    kind, handle, a, b = tab.groups()
                    tabs[kind].append(
                        {"tab": handle, "agent": a, "ticket": b}
                        if kind == "closed"
                        else {"tab": handle, "age": a, "title": b}
                    )
                unread = unread or not (found or tab or not line.strip() or line == "none_live")
            return {"sessions": rows, "partial": code == 10 or unread, "orca_tabs": tabs, "ticket_work": work}

        @staticmethod
        def window_of(credential, pid, start, thread=""):
            """-> the window name the Mac gives the bridge process that signed a request, or "" (unknown, unreachable, refused). A short wait: a post never hangs on it."""
            code, out = call(["window", credential, str(pid), start] + ([thread] if thread else []), wait=6, read=True)
            return out if code == 0 and NAME.match(out) else ""

        @staticmethod
        def natives():
            """-> {agent: {category: {state, confirmed}}} of what each live window recorded about its own tools ), or {} when the Mac cannot say."""
            code, out = call(["natives"], read=True)
            try:
                found = json.loads(out) if code == 0 and out else {}
            except ValueError:
                return {}
            return found if isinstance(found, dict) else {}

        @staticmethod
        def status(agent, window=None):
            if not (isinstance(agent, str) and NAME.match(agent)) or (
                window is not None and not (str(window).isdigit() and len(str(window)) <= 8)
            ):
                return {"error": "invalid_argument"}
            code, out = call(["status", agent] + ([str(window)] if window else []), read=True)
            if code != 0:
                return {"error": "ssh_failed" if code is not None else out}
            lines = out.splitlines()
            if not lines or lines[0].startswith("none_live"):
                return {"state": "none_live", "agent": agent}
            found = LINE.match(lines[0])
            if not found:
                return {"error": "bad_reply"}
            row = _row(found)
            if len(lines) > 1 and lines[1].startswith(
                "transcript_not_found "
            ):  # a window read from its transcript, which is not there
                return {"state": "transcript_not_found", **row, "window": row["id"]}
            if len(lines) > 1 and lines[1].startswith(
                "last_line_at="
            ):  # the time of the last line, then the last 20 lines of the transcript
                return {
                    "state": "live",
                    **row,
                    "last_line_at": lines[1][13:43],
                    "recent": [x[:300] for x in lines[2:22]],
                }
            return {"state": "live", **row, "recent": [x[:300] for x in lines[1:21]]}

        @staticmethod
        def hold(agent, ticket, key, text, surface=None, window=None):
            """-> {"state": "held"} once the Mac keeps the message until the window is idle (it delivers it itself, confirms it and records the end), else {"state": "failed", ...}."""
            if (
                not valid_agent(agent)
                or not TICKET.match(ticket)
                or not KEY.match(key)
                or surface not in (None, *SURFACES)
                or (window is not None and not (str(window).isdigit() and len(str(window)) <= 8))
            ):
                return {"state": "failed", "reason": "invalid_argument"}
            code, out = call(
                ["hold", agent, ticket, key] + ([surface] if surface else []) + ([str(window)] if window else []), text
            )
            return (
                {"state": "held"}
                if code == 0 and out.startswith("held ")
                else {"state": "failed", "reason": "hold_failed"}
            )

        @staticmethod
        def reply(agent, key, window=None):
            """-> {"state": replied | working | no_reply_yet | dispatch_not_found | transcript_not_found | none_live, ...}: that window's answer
            to the dispatch with that key, read on the Mac from the window's own transcript; {"error": ...} when the Mac cannot be asked."""
            if (
                not (isinstance(agent, str) and NAME.match(agent))
                or not (isinstance(key, str) and KEY.match(key))
                or (window is not None and not (str(window).isdigit() and len(str(window)) <= 8))
            ):
                return {"error": "invalid_argument"}
            code, out = call(["reply", agent, key] + ([str(window)] if window else []), read=True)
            if code != 0:
                return {"error": "ssh_failed" if code is not None else out}
            lines = out.splitlines()
            if not lines or lines[0].startswith("none_live"):
                return {"state": "none_live", "agent": agent}
            found = LINE.match(lines[0])
            if not found or len(lines) < 2:
                return {"error": "bad_reply"}
            row = _row(found)
            if lines[1].startswith("transcript_not_found "):
                return {"state": "transcript_not_found", **row}
            said = REPLY_STATE.match(lines[1])
            if not said:
                return {"error": "bad_reply"}
            if said.group(1) != "replied":
                return {"state": said.group(1), **row}
            at = lines[2][3:43] if len(lines) > 2 and lines[2].startswith("at=") else "-"
            return {"state": "replied", **row, "at": at, "text": "\n".join(lines[3:])[:REPLY_MAX]}

        @staticmethod
        def cancel(agent, window=None, jim_asked=False):
            """`jim_asked` lets the Mac stop a Claude app chat: only for CHAT-CL1 quoting Jim's request, and the Mac still refuses a working chat."""
            if not (isinstance(agent, str) and NAME.match(agent)) or (
                window is not None and not (str(window).isdigit() and len(str(window)) <= 8)
            ):
                return {"error": "invalid_argument"}
            code, out = call(
                ["cancel", agent] + ([str(window)] if window else []) + (["jim_asked"] if jim_asked else [])
            )
            first = out.splitlines()[0] if out else ""
            if code == 0 and first.startswith("none_live"):
                return {"state": "none_live", "agent": agent}
            done = CANCELLED.match(first)
            if code == 0 and done:
                return {
                    "state": "cancelled",
                    "agent": done.group(1),
                    "surface": done.group(2),
                    "id": done.group(3),
                    "gone": True,
                }
            held = REGISTERED.match(first)
            if held:
                return {
                    "state": "not_cancellable",
                    "agent": held.group(1),
                    "surface": held.group(2),
                    "id": held.group(3),
                    "reason": "registered_window",
                    "note": "A window Jim started himself: close it in its app. Chat lists it but does not stop it.",
                }
            if code == 17 and first.startswith(f"refused window_busy {agent} "):
                return {"state": "not_cancellable", "agent": agent, "reason": "window_busy"}
            failed = FAILED_CANCEL.match(first)
            if failed:
                return {
                    "state": "cancel_failed",
                    "agent": failed.group(1),
                    "surface": failed.group(2),
                    "id": failed.group(3),
                    "gone": False,
                }
            return {"error": "ssh_failed" if code is not None else out}

        @staticmethod
        def rename(agent, new_name, window=None):
            """-> {"state": "renamed", agent, new_name, surface, id, notice} or {"state": "refused", "reason": word, ...} or {"error": word}."""
            if (
                not (isinstance(agent, str) and NAME.match(agent))
                or not (isinstance(new_name, str) and NAME.match(new_name))
                or (window is not None and not (str(window).isdigit() and len(str(window)) <= 8))
            ):
                return {"error": "invalid_argument"}
            code, out = call(["rename", agent, new_name] + ([str(window)] if window else []))
            first = out.splitlines()[0] if out else ""
            done = RENAMED.match(first) if code == 0 else None
            if done:
                return {
                    "state": "renamed",
                    "agent": done.group(1),
                    "new_name": done.group(2),
                    "surface": done.group(3),
                    "id": done.group(4),
                    "notice": done.group(5),
                    **({"relabeled": done.group(6).split()} if done.group(6) else {}),
                }
            word = first.split(" ", 2)[1] if first.startswith("refused ") else ""
            if word in RENAME_REFUSED:
                return {"state": "refused", "reason": word}
            return {"error": "ssh_failed" if code is not None else out}

    return Mac()
