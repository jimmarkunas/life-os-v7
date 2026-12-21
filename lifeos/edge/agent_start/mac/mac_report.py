"""Reporting: a window's state, last lines and its answer to a dispatch, read from its screen or transcript."""

import datetime
import glob
import json
import os
import re
import time
import zoneinfo

import mac_base
import mac_list


def read_tail(handle):
    out = mac_base.run([mac_base.ORCA, "terminal", "read", "--terminal", handle, "--json"])
    try:
        return [str(x) for x in json.loads(out)["result"]["terminal"]["tail"]]
    except (ValueError, KeyError, TypeError):
        return []


def line(row, with_state=True):
    base = " ".join(row[k] for k in ("agent", "ticket", "surface", "key", "id", "started"))
    if not with_state:
        return base
    last = transcript_last(row["path"]) if read_by_transcript(row) else None
    return (
        base
        + " state="
        + state_of(row)
        + (
            " project=" + mac_base.V8 if row.get("project") == mac_base.V8 else ""
        )  # only a V8 window is marked: every other line stays as it was
        + (" last=" + last if last else "")
    )


EMPTY_PROMPT = re.compile(r"^\s*[\u203a\u276f>]\s*(?:Ask Codex to do anything)?\s*$")
WORKING = re.compile(r"esc to interrupt", re.I)
FINISHED = re.compile(r"Worked for \d|\bfor \d+[smh][^\n]*\u00b7 done \d", re.I)
LOCAL_COMMAND = re.compile(r"^\s*<(?:local-command-[\w-]+|command-(?:name|args|message|suggestion))\b")


def transcript_message(doc):
    """-> a real user or assistant message, excluding transcript-only metadata and local slash-command records."""
    if not isinstance(doc, dict) or doc.get("type") not in ("user", "assistant") or doc.get("isMeta"):
        return None
    message = doc.get("message")
    if not isinstance(message, dict) or message.get("role") not in ("assistant", "user"):
        return None
    if message["role"] == "user":
        content = message.get("content")
        if isinstance(content, str):
            text = content
        elif isinstance(content, list):
            text = "\n".join(
                part.get("text", "") for part in content if isinstance(part, dict) and isinstance(part.get("text"), str)
            )
        else:
            text = ""
        if LOCAL_COMMAND.search(text):
            return None
    return message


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
    if mac_base.is_codex(path):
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
        message = transcript_message(doc)
        if message is None:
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
    keep = [(x[:300], t) for x, t in zip(text, stamps)][-mac_base.TAIL :]
    return [x for x, _ in keep], (keep[-1][1] if keep else None)


def read_by_transcript(row):
    """True when this window is read from its own transcript: any window without an Orca tab to read (a window Jim started himself, a VS Code or app
    window, an Orca tab Jim moved to the chat view) that has one. An Orca tab that can be found is read from its screen."""
    return bool(row.get("path")) and not (row["surface"] == "orca" and row.get("handle"))


def state_of(row):
    """-> the session's state word. A window with a screen here is read from it; any other window from its own transcript (a window Jim started himself
    too, read-only); a window with neither is `unreadable`, never `working`."""
    if row.get("chat"):
        return "idle" if row["chat_state"] == "done" else "working"
    if row["surface"] == "orca" and row.get("handle"):
        return screen_state(read_tail(row["handle"]))
    if row.get("path"):
        return transcript_state(row["path"])
    return "unreadable"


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
    if mac_base.is_codex(path):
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
            message = transcript_message(doc)
            if message is None:  # not `api-request-blob`, metadata, or local slash commands
                continue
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
    keep = [(x[:300], t) for x, t in zip(text, stamps)][-mac_base.TAIL :]
    return [x for x, _ in keep], (keep[-1][1] if keep else None)


def transcript_last(path):
    """-> the time of the last line of a window's transcript in CT, or None (no file, no lines)."""
    got = transcript_lines(path)
    return when_iso(got[1]) if got and got[1] else None


def tail_of(row):
    """-> the lines `status` prints after the session's line. An Orca tab that can be found: its screen. Any other window with a transcript (one Jim
    started himself too: read-only): `last_line_at=<CT or ->`, then its last 20 lines. A window whose transcript cannot be
    found or read: the one word `transcript_not_found <id>`, never an empty success."""
    if row.get("chat"):
        return mac_list.chat_lines(row["chat"])
    if row["surface"] == "orca" and row.get("handle"):
        return [x[:300] for x in read_tail(row["handle"])][-mac_base.TAIL :]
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
    found = mac_list.session_transcript(pid) or mac_list.codex_transcript(pid)
    if found or not pid.isdigit():
        return found
    for (
        home
    ) in mac_base.profile_homes():  # an Orca window keeps its session registry and transcripts in its profile's home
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
        r"(?:dispatch key |lifeos-agent="
        + mac_base.NAME
        + r":"
        + mac_base.KEY
        + r":)"
        + re.escape(key)
        + r"(?![A-Za-z0-9_.:@-])"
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
        _, month, day, clock, year = (mac_base.started_of(row["id"]) or "").split()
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
    mark = re.compile(r"lifeos-agent=" + re.escape(agent) + r":(" + mac_base.KEY + r"):([A-Za-z0-9_.:@-]{1,128})")
    given = re.compile(r"for (" + mac_base.KEY + r") \(dispatch key " + re.escape(key) + r"\)")
    since, found = time.time() - ENDED_DAYS * 86400, []
    claude = [os.path.join(mac_base.PROJECTS, "*", "*.jsonl")] + [
        os.path.join(h, "projects", "*", "*.jsonl") for h in mac_base.profile_homes()
    ]
    codex = [os.path.join(mac_base.STATE, "codex-home", "sessions", "*", "*", "*", "rollout-*.jsonl")]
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
            got, surface = mark.search(head), mac_base.SURFACE.search(head)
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
