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
  checkout <name> <ticket> <key> [repo]  make that window's checkout for the ticket ready: `ready <path> <branch> registered|switched|created`,
                                      `busy` (exit 17: working on another ticket, untouched) or `refused <reason>` (exit 18)
  checkout-holder <ticket> <exclude>  `<name> <id>` of another live window that has a ready checkout for the ticket and can take it now, or `none`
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
                            window, with an 8-digit id made from its thread id, while a VS Code window has it open; `cancel` ends that one chat and it stays ended
  reusable <orca> <cc|cx>   the name and id of a live window started from here at that place and program that is idle or finished, or nothing
  whoami <pid,pid,...>      the agent name of the session that owns the closest of these process ids (a session asks with its own ancestors), or nothing
  next <orca|app|vsc> <cc|cx>   the lowest free name at that place and program, for example `orca-cc2` (nothing is free past 99)
  register <orca|app|vsc> <cc|cx> <surface> <pid,pid,...>   a session Jim started himself asks for its name: it takes the lowest free one at its place and is then listed (key `registered`); `cancel` ends it when it is a claude process
  take <name> <pid,pid,...> <surface> [thread]   Jim says "you are <name>": the closest claude or codex process takes exactly that label (any label is accepted); a live window already holding it is relabeled with the next free number; one line `<NAME>`
  natives                   one json line {name: {category: {state, confirmed}}} of what each live window says it can do with its own tools
  native <pid,pid,...> <cat=state,...> [thread]   a window (a VS Code Codex thread by its CODEX_THREAD_ID) records its own native tools (notion, jira, github, google, todoist, buzz and the Tool Inventory rows gmail, calendar, drive, docs, granola, slack, microsoft365, hubspot, linkedin, memory, dispatch, browser, money, other = native | native_denied | none) in its registry entry, with the time confirmed
  rename <old> <new> [id]   change the name of a live window in the registry (the one entry the other verbs and tools/agent_name.sh read), then tell the window in one line; a live window already holding <new> is relabeled with the next free number
A window's name is a plain label. A window with no name is numbered `<place>-<program><N>` (orca, app or vsc; cc or cx; for example `orca-cc1`); any other label is accepted as given. A session is found by the marker `lifeos-agent=<name>:<ticket>:<key>` (Orca: the tab title; Claude sessions: the first prompt in the session's own
transcript, which also holds `lifeos-surface=<surface>`). Answers are fixed words; no session text is ever turned into a command."""

import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # `python3 -I` leaves our own folder off the path

import mac_base  # noqa: E402
import mac_list  # noqa: E402
import mac_report  # noqa: E402
import mac_name  # noqa: E402
import mac_wake  # noqa: E402
import mac_start  # noqa: E402
import mac_cancel  # noqa: E402
import mac_checkout  # noqa: E402

# the names callers import from here
from mac_list import (
    codex_transcript,
    note_attribution,
    overlay_attribution,
    thread_number,
    thread_records,
    vscode_threads,
)  # noqa: E402,F401
from mac_report import (
    STALE_SECONDS,
    ended_transcript,
    reply_lines,
    reply_of,
    room_post,
    screen_state,
    transcript_state,
    when_iso,
)  # noqa: E402,F401
from mac_name import (
    next_name,
    register_thread,
    registered,
    retire_stale_threads,
    slot_save,
    slot_thread,
    unregistered,
    write_name,
)  # noqa: E402,F401
from mac_wake import HOLD_LIFE, deliver_holds, deliver_row, hold, hold_read, hold_write  # noqa: E402,F401
from mac_start import restore, vscode_start  # noqa: E402,F401


def main(argv):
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
            mac_base.CLAUDE = os.path.join(value, ".local", "bin", "claude")
            mac_base.PROJECTS = os.path.join(value, ".claude", "projects")
            mac_base.REGISTRY = os.path.join(value, ".lifeos", "agent-start", "registered")
            mac_base.SESSIONS = os.path.join(value, ".claude", "sessions")
            mac_base.HANDLES = os.path.join(value, ".lifeos", "agent-start", "handles")
            mac_base.STATE = os.path.join(value, ".lifeos", "agent-start")
            mac_base.PROFILES = os.path.join(value, "Library", "Application Support", "orca", "claude-profiles")
            mac_base.CODEX = os.path.join(value, ".codex")
        elif name == "--lsof":
            mac_base.LSOF = value
        elif name == "--codex-bin":
            mac_base.CODEX_BIN = value
        elif name == "--open":
            mac_base.OPEN = value
        elif name == "--orca":
            mac_base.ORCA = value
        elif name == "--via":
            mac_base.VIA = value.split()
        elif name == "--ps":
            mac_base.PS = value
        elif name == "--poll":
            mac_base.POLL = float(value)
        elif name == "--claude":
            mac_base.CLAUDE = value
        else:
            mac_base.PROJECTS = value
    verb = argv[1] if len(argv) > 1 else ""
    arg = argv[2] if len(argv) > 2 else ""
    if verb == "roster" and mac_base.valid_name(arg):  # what the Agent Directory says about this name
        row = mac_base.roster().get(arg.lower())
        print(
            f"directory: {row['surface']} commit={'yes' if row['commit'] else 'no'}" if row else "directory: NOT LISTED"
        )
        return 0 if row else 1
    if verb == "live" and mac_base.valid_name(arg):
        rows = mac_list.live(arg)
        print(
            "\n".join(mac_report.line(r, False) for r in rows)
        )  # every live session of the agent: start-agent picks the one for its ticket
        return 0
    if verb == "list":
        rows, unreadable = mac_list.sessions()
        tidied = mac_list.tidy(rows if not unreadable else None)[
            0
        ]  # every list closes the tabs of ended agents and reports tabs nobody knows
        print("\n".join(([mac_report.line(r) for r in rows] or ["none_live"]) + tidied + mac_checkout.outstanding()))
        return 0 if not unreadable else 10
    if verb == "tidy" and len(argv) == 2:
        print("\n".join(mac_list.tidy()[0]))
        return 0
    if verb == "reusable" and arg in mac_base.PLACES and len(argv) == 4 and argv[3] in mac_base.PROGS:
        print(mac_list.reusable(arg, argv[3]))
        return 0
    if (
        verb in ("status", "cancel")
        and mac_base.valid_name(arg)
        and (len(argv) == 3 or (len(argv) == 4 and argv[3].isdigit()))
    ):
        pid = argv[3] if len(argv) == 4 else None
        if verb == "cancel":
            answer, code = mac_cancel.cancel(arg, pid)
            print(answer)
            return code
        rows = [r for r in mac_list.live(arg) if pid is None or r["id"] == pid]
        if not rows:
            print("none_live " + arg)
            return 0
        print(mac_report.line(rows[0]))
        print("\n".join(mac_report.tail_of(rows[0])))
        return 0
    if (
        verb == "reply"
        and mac_base.valid_name(arg)
        and len(argv) in (4, 5)
        and re.fullmatch(r"[A-Za-z0-9_.:@-]{1,128}", argv[3])
        and (len(argv) == 4 or argv[4].isdigit())
    ):
        rows = [r for r in mac_list.live(arg) if len(argv) == 4 or r["id"] == argv[4]]
        answers = [(r, mac_report.reply_lines(r, argv[3])) for r in rows]
        held = next(  # of several live windows with that name, the one that holds this dispatch
            (
                (r, a)
                for r, a in answers
                if a != ["reply_state=dispatch_not_found"] and not a[0].startswith("transcript_not_found ")
            ),
            None,
        )
        hold_rec = mac_wake.hold_read(argv[3])
        if hold_rec and hold_rec.get("status") in ("held", "failed") and rows:
            word = "held" if hold_rec["status"] == "held" else "failed_" + str(hold_rec.get("reason") or "failed")
            print(mac_report.line(rows[0]))
            print("reply_state=" + word)
            return 0
        if held:
            print(mac_report.line(held[0]))
            print("\n".join(held[1]))
            return 0
        # no live window of that name holds this dispatch: the window that had it may have exited after its answer
        ended = mac_report.ended_transcript(arg, argv[3]) if len(argv) == 4 else None
        if ended:
            path, ticket, surface = ended
            print(" ".join((arg, ticket, surface, argv[3], "ended", "-")) + " state=finished")
            print("\n".join(mac_report.reply_lines({"id": "ended", "path": path}, argv[3], gone=True)))
            return 0
        if not rows:
            print("none_live " + arg)
            return 0
        print(mac_report.line(answers[0][0]))
        print("\n".join(answers[0][1]))
        return 0
    if (
        verb == "vscode-start"
        and mac_base.valid_name(arg)
        and arg.startswith("vsc-cx")
        and len(argv) == 7
        and re.fullmatch(r"LIFE-[0-9]{1,6}", argv[3])
        and re.fullmatch(r"[A-Za-z0-9_.:@-]{1,128}", argv[4])
    ):
        answer, code = mac_start.vscode_start(arg, argv[3], argv[4], argv[5], argv[6])
        print(answer)
        return code
    if (
        verb == "deliver"
        and mac_base.valid_name(arg)
        and (
            len(argv) == 4
            or (len(argv) == 5 and re.fullmatch(mac_base.KEY + r"|-", argv[4]))
            or (len(argv) == 6 and re.fullmatch(mac_base.KEY + r"|-", argv[4]) and argv[5].isdigit())
        )
    ):
        ticket = (
            argv[4] if len(argv) >= 5 and argv[4] != "-" else None
        )  # `-`: the window named, whatever ticket it is on
        answer, code = mac_wake.deliver(arg, argv[3], ticket, argv[5] if len(argv) == 6 else None)
        print(answer)
        return code
    if (  # the ticket's checkout, made ready before a task is handed over (mac_checkout.py)
        verb == "checkout"
        and mac_base.valid_name(arg)
        and len(argv) in (5, 6)
        and re.fullmatch(r"LIFE-[0-9]{1,6}", argv[3])
        and re.fullmatch(r"[A-Za-z0-9_.:@-]{1,128}", argv[4])
        and (len(argv) == 5 or argv[5].startswith("/"))
    ):
        if len(argv) == 6:
            mac_checkout.REPO = argv[5]
        answer, code = mac_checkout.prepare(arg, argv[3], argv[4])
        print(answer)
        return code
    if (
        verb == "checkout-holder"
        and re.fullmatch(r"LIFE-[0-9]{1,6}", arg)
        and len(argv) == 4
        and mac_base.valid_name(argv[3])
    ):
        found = mac_checkout.holder(arg, argv[3])
        print(found or "none")
        return 0 if found else 1
    if verb == "hold" and len(argv) in (5, 6, 7):
        surface_ = argv[5] if len(argv) >= 6 and not argv[5].isdigit() else ""
        window_ = argv[-1] if len(argv) >= 6 and argv[-1].isdigit() else ""
        answer, code = mac_wake.hold(arg, argv[3], argv[4], surface_, window_, sys.stdin.read())
        print(answer)
        return code
    if verb == "reattach" and len(argv) in (2, 3) and (len(argv) == 2 or mac_base.valid_name(arg)):
        print("; ".join(mac_name.reattach(arg if len(argv) == 3 else None)) or "none")
        return 0
    if verb == "unregistered" and len(argv) == 3 and mac_base.valid_name(arg):
        answer, code = mac_name.unregistered(arg)
        print(answer)
        return code
    if verb == "window" and len(argv) in (5, 6) and argv[3].isdigit():
        print(mac_name.window_of(arg, argv[3], argv[4], argv[5] if len(argv) == 6 else ""))
        return 0
    pids = [p for p in arg.split(",") if p.isdigit()]
    if verb == "whoami" and pids and len(argv) in (3, 4):
        print(mac_name.whoami(pids, argv[3] if len(argv) == 4 else ""))
        return 0
    if verb == "next" and arg in mac_base.PLACES and len(argv) == 4 and argv[3] in mac_base.PROGS:
        name = mac_name.next_name(arg, argv[3])
        print(name or "refused no_free_name")
        return 0 if name else 2
    if (
        verb == "register"
        and arg in mac_base.PLACES
        and len(argv) in (6, 7)
        and argv[3] in mac_base.PROGS
        and argv[4] in mac_base.SURFACES
        and all(p.isdigit() for p in argv[5].split(","))
    ):
        answer, code = mac_name.register(arg, argv[3], argv[5].split(","), argv[4], argv[6] if len(argv) == 7 else "")
        print(answer)
        return code
    if verb == "restore" and len(argv) == 2:
        print(mac_start.restore())
        return 0
    if verb == "take" and mac_base.valid_name(arg) and len(argv) in (5, 6):
        answer, code = mac_name.take(arg, argv[3], argv[4], argv[5] if len(argv) == 6 else "")
        print(answer)
        return code
    if verb == "natives":
        print(json.dumps(mac_name.natives(), separators=(",", ":")))
        return 0
    if verb == "native" and pids and len(argv) in (4, 5):
        answer, code = mac_name.set_native(pids, argv[3], argv[4] if len(argv) == 5 else "")
        print(answer)
        return code
    if verb == "rename" and len(argv) in (4, 5) and (len(argv) == 4 or argv[4].isdigit()):
        answer, code = (
            mac_name.rename(arg, argv[3], argv[4] if len(argv) == 5 else None)
            if mac_base.valid_name(arg)
            else ("refused unknown_agent", 11)
        )
        print(answer)
        return code
    if verb == "link" and arg in ("vscode", "claude-app") and len(argv) == 5:
        print(mac_start.link(arg, argv[3], argv[4]))
        return 0
    print("refused bad_request")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
