"""See, start and cancel coding agents on Jim's Mac with ONE fixed ssh call each (stdlib only).

The gateway holds one restricted key; the Mac's `authorized_keys` line forces the command `start-agent`, so the key can run nothing else. The
words sent here are the whole request (`start <agent> <ticket> <key> [surface]`, `list`, `status <agent>`, `reply <agent> <key>`, `cancel <agent>`); the dispatch text
travels on stdin as untrusted data. The host key is pinned in a known-hosts file, never learned. Every agent runs in a window Jim can see (Orca,
VS Code or the Claude app); what is running is asked of the Mac each time, and nothing here retries, schedules, polls or records liveness.
Every answer is a fixed word."""

import json
import re
import subprocess

PROGRAMS = ("claude", "codex")  # a program starts a new window; a name (orca-cc1) is one window that already exists
NAME = re.compile(r"^(?:orca|app|vsc)-(?:cc|cx)(?:[1-9]|[1-9][0-9])$")
SURFACES = ("orca", "vscode", "claude-app", "cloud")
TICKET = re.compile(r"^LIFE-[0-9]{1,6}$")
KEY = re.compile(r"^[A-Za-z0-9_.:@-]{1,128}$")
HOST = re.compile(r"^[A-Za-z0-9.-]{1,80}$")
USER = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")
WORD = re.compile(r"^[a-z_]{3,30}$")
SSH = "/usr/bin/ssh"
WAIT = 25
FIELDS = ("agent", "ticket", "surface", "key", "id", "started", "screen", "last_line_at")
SCREEN = ("working", "idle", "finished", "unknown", "unreadable")
LINE = re.compile(
    r"^((?:orca|app|vsc)-(?:cc|cx)(?:[1-9]|[1-9][0-9])) (LIFE-[0-9]{1,6}|-) (orca|vscode|claude-app|other) ([A-Za-z0-9_.:@-]{1,128}) ([A-Za-z0-9_.-]{1,80}) (.{1,40}?)(?: state=(working|idle|finished|unknown|unreadable))?(?: last=(.{1,30}))?$"
)
CANCELLED = re.compile(
    r"^cancelled ((?:orca|app|vsc)-(?:cc|cx)(?:[1-9]|[1-9][0-9])) (orca|vscode|claude-app) ([A-Za-z0-9_.-]{1,80}) gone(?: (-|(?:claude-code|codex):[0-9a-f]{8}))?$"
)
FAILED_CANCEL = re.compile(
    r"^cancel_failed ((?:orca|app|vsc)-(?:cc|cx)(?:[1-9]|[1-9][0-9])) (orca|vscode|claude-app) ([A-Za-z0-9_.-]{1,80}) still_alive$"
)
WAITING = re.compile(
    r"^waiting_for_jim ((?:orca|app|vsc)-(?:cc|cx)(?:[1-9]|[1-9][0-9])) (vscode|claude-app) (VS Code|Claude app): (.{1,120})$"
)
REGISTERED = re.compile(
    r"^refused registered_window ((?:orca|app|vsc)-(?:cc|cx)(?:[1-9]|[1-9][0-9])) (orca|vscode|claude-app|other) ([A-Za-z0-9_.-]{1,80})$"
)
DELIVERED = re.compile(
    r"^delivered ((?:orca|app|vsc)-(?:cc|cx)(?:[1-9]|[1-9][0-9])) (orca|vscode|claude-app|other) ([A-Za-z0-9_.-]{1,80}) (orca|socket|codex_ipc) (confirmed|unconfirmed)$"
)
RENAMED = re.compile(
    r"^renamed ((?:orca|app|vsc)-(?:cc|cx)(?:[1-9]|[1-9][0-9])) ((?:orca|app|vsc)-(?:cc|cx)(?:[1-9]|[1-9][0-9])) (orca|vscode|claude-app|other) ([A-Za-z0-9_.-]{1,80}) (notified|unconfirmed|not_delivered|unchanged)$"
)
TAKEN = re.compile(
    r"^refused name_taken ((?:orca|app|vsc)-(?:cc|cx)(?:[1-9]|[1-9][0-9])) (orca|vscode|claude-app|other) ([A-Za-z0-9_.-]{1,80})$"
)
RENAME_REFUSED = ("bad_pattern", "unknown_agent", "ambiguous_window", "sessions_unreadable", "rename_failed")
TAB = re.compile(
    r"^orca_tab (closed|unknown) (term_[A-Za-z0-9-]{1,80}) ([A-Za-z0-9_.:@-]{1,40}) ([A-Za-z0-9_.:@-]{1,40})$"
)
IDS_LINE = re.compile(
    r"^((?:orca|app|vsc)-(?:cc|cx)(?:[1-9]|[1-9][0-9])) ([A-Za-z0-9_.-]{1,80}) (unlinked|(?:claude-code|codex):[0-9a-f]{8})$"
)
REPLY_STATE = re.compile(r"^reply_state=(replied|working|no_reply_yet|dispatch_not_found|held|failed_[a-z_]{3,30})$")
REPLY_MAX = 6100  # the Mac cuts a reply at 6,000 characters and says so
STARTED = re.compile(r"^started ((?:orca|app|vsc)-(?:cc|cx)(?:[1-9]|[1-9][0-9])) orca$")


def _row(found):
    """-> the session fields of a matched line; `screen` is left out when the Mac did not say (an older script)."""
    return {k: v for k, v in zip(FIELDS, found.groups()) if v is not None}


def make(environ, run=subprocess.run):
    """-> an object with start, sessions, status and cancel, or None when the host, user, key or pinned host key is not placed."""
    host = str(environ.get("AGENT_START_HOST") or "").strip()
    user = str(environ.get("AGENT_START_USER") or "").strip()
    known = str(environ.get("AGENT_START_KNOWN_HOSTS") or "").strip()
    directory = str(environ.get("CREDENTIALS_DIRECTORY") or "").strip()
    if not (HOST.match(host) and USER.match(user) and known.startswith("/") and directory.startswith("/")):
        return None
    identity = directory.rstrip("/") + "/agent_start_key"

    def call(words, text=""):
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
            "ConnectTimeout=6",
            "-o",
            "LogLevel=ERROR",
            f"{user}@{host}",
            " ".join(words),
        ]
        try:
            done = run(argv, input=str(text or "")[:4000].encode(), capture_output=True, timeout=WAIT, check=False)
        except subprocess.TimeoutExpired:
            return None, "ssh_timeout"
        except OSError:
            return None, "ssh_unavailable"
        return done.returncode, done.stdout.decode("utf-8", "replace").strip()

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
                return {
                    "state": "delivered",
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
            code, out = call(["list"])
            if code not in (0, 10):
                return {"error": "ssh_failed" if code is not None else out}
            rows, tabs = [], {"closed": [], "unknown": []}
            for line in out.splitlines():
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
            return {"sessions": rows, "partial": code == 10, "orca_tabs": tabs}

        @staticmethod
        def attest(credential, pid, start):
            """-> {"agent", "id", "surface", "window_start"} when the Mac's own process table and registry say this stdio client (that pid, started at `start`,
            holding exactly this credential name) belongs to one registered window, else {"refused": <fixed word>}. Read-only; the Mac decides, never the caller."""
            if not (
                isinstance(credential, str)
                and re.fullmatch(r"[a-z][a-z0-9-]{2,40}", credential)
                and isinstance(pid, int)
                and 1 < pid < 10**9
                and isinstance(start, str)
                and re.fullmatch(r"[A-Za-z0-9:_]{10,40}", start)
            ):
                return {"refused": "bad_request"}
            code, out = call(["attest", credential, str(pid), start])
            if code is None:
                return {"refused": out if re.fullmatch(r"[a-z_]{3,30}", str(out)) else "ssh_failed"}
            first = (out.splitlines() or [""])[0].split()
            if (
                code == 0
                and len(first) in (5, 6)
                and first[0] == "attested"
                and NAME.match(first[1])
                and first[2].isdigit()
            ):
                bound = first[5] if len(first) == 6 else "-"  # an older Mac says nothing: no recorded Concord id
                if not re.fullmatch(r"-|ambiguous|(?:claude-code|codex):[0-9a-f]{8}", bound):
                    bound = "-"
                return {
                    "agent": first[1],
                    "id": first[2],
                    "surface": first[3],
                    "window_start": first[4],
                    "concord": bound,
                }
            word = first[1] if len(first) >= 2 and first[0] == "refused" else "ssh_failed"
            return {"refused": word if re.fullmatch(r"[a-z_]{3,30}", word) else "bad_reply"}

        @staticmethod
        def natives():
            """-> {agent: {category: {state, confirmed}}} of what each live window recorded about its own tools ), or {} when the Mac cannot say."""
            code, out = call(["natives"])
            try:
                found = json.loads(out) if code == 0 and out else {}
            except ValueError:
                return {}
            return found if isinstance(found, dict) else {}

        @staticmethod
        def holder(agent, window=None):
            """-> {"holder": "claude-code:<8 hex>" | "codex:<8 hex>"} the Concord id the Mac itself proves for the ONE live window `agent` (or window id `window`), else
            {"refused": <fixed word>} (`none_live`, `ambiguous_window`, `no_identity`, `wrong_slot`, `ssh_failed`, `bad_reply`). The Mac decides; nothing the caller says is trusted."""
            if not (isinstance(agent, str) and NAME.match(agent)) or (
                window is not None and not (str(window).isdigit() and len(str(window)) <= 8)
            ):
                return {"refused": "invalid_argument"}
            code, out = call(["holder", agent] + ([str(window)] if window else []))
            first = (out.splitlines() or [""])[0].split()
            if code == 0 and len(first) == 1 and re.fullmatch(r"(?:claude-code|codex):[0-9a-f]{8}", first[0]):
                return {"holder": first[0]}
            if code is None:
                return {"refused": "ssh_failed"}
            word = first[1] if len(first) >= 2 and first[0] == "refused" else "bad_reply"
            return {"refused": word if re.fullmatch(r"[a-z_]{3,30}", word) else "bad_reply"}

        @staticmethod
        def claims_on():
            """-> True only when the Mac's one claims switch (`~/.lifeos/agent-start/CLAIMS_ON`) is on. Off, an older script that does not know the word, and an ssh
            failure all read as off (Jim, Dec 9 2026: no more claims)."""
            code, out = call(["claims"])
            return code == 0 and (out.split() or [""])[0] == "on"

        @staticmethod
        def ids():
            """-> {(agent, window id): "claude-code:<8 hex>" | "codex:<8 hex>" | "unlinked"} as the Mac records it: a window is linked once its registration
            recorded its Concord id; any other is `unlinked`, never a guess. {} when the Mac cannot say (an older script, or ssh failed): the caller shows nothing then, never `unlinked`."""
            code, out = call(["ids"])
            if code != 0:
                return {}
            found = {}
            for line in out.splitlines():
                m = IDS_LINE.match(line)
                if m:
                    found[(m.group(1), m.group(2))] = m.group(3)
            return found

        @staticmethod
        def wanted():
            """-> the fixed slots (`vsc-cc`, `vsc-cx`, `app-cc`) a fresh chat asked for in the last 15 minutes (the Mac wrote a marker when every holder was live), or [] (also
            on any failure). Read-only."""
            code, out = call(["wanted"])
            names = (out.splitlines() or [""])[0].split()
            if code == 0 and names and all(re.fullmatch(r"(?:vsc|app)-c[cx]", n) for n in names):
                return names
            return []

        @staticmethod
        def free_name(agent, window):
            """-> {"freed": "<agent> <id>"} when the Mac gave back the name of that one idle window, else {"refused": <fixed word>} (`none_live`, `not_idle`,
            `not_registered`, `free_failed`, `bad_request`, `ssh_failed`, `bad_reply`). The Mac decides again; only a window that is not working is ever freed."""
            if not (isinstance(agent, str) and NAME.match(agent)) or not (
                str(window).isdigit() and len(str(window)) <= 8
            ):
                return {"refused": "invalid_argument"}
            code, out = call(["free-name", agent, str(window)])
            first = (out.splitlines() or [""])[0].split()
            if code == 0 and len(first) == 3 and first[0] == "freed" and first[1] == agent:
                return {"freed": f"{first[1]} {first[2]}"}
            if code is None:
                return {"refused": "ssh_failed"}
            word = first[1] if len(first) >= 2 and first[0] == "refused" else "bad_reply"
            return {"refused": word if re.fullmatch(r"[a-z_]{3,30}", word) else "bad_reply"}

        @staticmethod
        def status(agent, window=None):
            if not (isinstance(agent, str) and NAME.match(agent)) or (
                window is not None and not (str(window).isdigit() and len(str(window)) <= 8)
            ):
                return {"error": "invalid_argument"}
            code, out = call(["status", agent] + ([str(window)] if window else []))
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
            code, out = call(["reply", agent, key] + ([str(window)] if window else []))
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
        def cancel(agent, window=None):
            if not (isinstance(agent, str) and NAME.match(agent)) or (
                window is not None and not (str(window).isdigit() and len(str(window)) <= 8)
            ):
                return {"error": "invalid_argument"}
            code, out = call(["cancel", agent] + ([str(window)] if window else []))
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
                    "holder": done.group(4)
                    or "-",  # the cancelled session's own Concord id, "-" when the Mac could not prove one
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
                }
            held = TAKEN.match(first)
            if held:
                return {
                    "state": "refused",
                    "reason": "name_taken",
                    "holder": {"agent": held.group(1), "surface": held.group(2), "id": held.group(3)},
                }
            word = first.split(" ", 2)[1] if first.startswith("refused ") else ""
            if word in RENAME_REFUSED:
                return {"state": "refused", "reason": word}
            return {"error": "ssh_failed" if code is not None else out}

    return Mac()
