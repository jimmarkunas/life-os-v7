"""The Tool Inventory tab, written from `agent_native`: one command builds columns B to H, so no cell there is typed by hand.

`python3 -m lifeos.platform.tool_inventory --oracle` is the writer: the hourly V7 tick starts it on Oracle after each tick
(lifeos-tool-inventory.service). It reads the same `agent_native` answer the gateway gives (the live windows from the Mac through the
gateway's existing Mac key, the clients' own reports from the gateway's state folder), reads the tab's column A and writes B1 to H<n>
with the Central-time read time, through the Google write module's one Tool Inventory route and Oracle's existing Google login.

`python3 -m lifeos.platform.tool_inventory [--labels FILE|-]` on the Mac only previews: it prints the range and values as JSON, with
the live windows from this Mac's own registry (`--labels` takes column A as a JSON list, row 1 first). It cannot see the clients' own
reports, which live on Oracle. A label this module does not know gets empty cells.
"""

import argparse
import json
import os
import subprocess
import sys

from lifeos.platform import agent_roster, ct_stamp, native_first

SHEET_TAB = "Tool Inventory"
HELPER = os.path.join(os.path.expanduser("~"), ".lifeos", "bin", "agent_sessions.py")

# column B to H: (header, where its record comes from). A client is a key of native_first's baselines; windows are the Directory's
# live windows of one program (cc = Claude Code, cx = Codex), read from the Mac registry.
COLUMNS = (
    ("Claude chat (CHAT-CL1)", "client", "claude-chat"),
    ("Hermes (Mac app, Oracle backend)", "client", "hermes-app"),
    ("OpenClaw (Mac app, Oracle wrappers)", "client", "openclaw-app"),
    ("ChatGPT / Duet (ChatGPT Mac app)", "client", "chatgpt-chat"),
    ("Muse (Meta app)", "client", "muse-app"),
    ("Claude Code windows", "windows", "cc"),
    ("Codex windows", "windows", "cx"),
)

# row label (column A) -> the parts it shows: (display name or None, category, fallback category or None). A fallback is read only when
# the category itself is unknown: a window that reported `google` shows it on the Gmail, Calendar and Drive rows.
ROWS = {
    "Gmail": ((None, "gmail", "google"),),
    "Google Calendar": ((None, "calendar", "google"),),
    "Google Drive": ((None, "drive", "google"),),
    "Google Docs / Sheets / Slides": ((None, "docs", None),),
    "Granola (meetings)": ((None, "granola", None),),
    "Notion": ((None, "notion", None),),
    "Jira / Atlassian": ((None, "jira", None),),
    "Todoist": ((None, "todoist", None),),
    "Slack / Microsoft 365 / HubSpot": (
        ("Slack", "slack", None),
        ("Microsoft 365", "microsoft365", None),
        ("HubSpot", "hubspot", None),
    ),
    "LinkedIn (Taplio)": ((None, "linkedin", None),),
    "Buzz gateway (LIFE OS)": ((None, "buzz", None),),
    "Memory recall / store": ((None, "memory", None),),
    "Agent dispatch / sessions": ((None, "dispatch", None),),
    "Browser": ((None, "browser", None),),
    "Money connectors (risk)": ((None, "money", None),),
    "Other Claude-only connectors": ((None, "other", None),),
}
HEADER, NOTE = "Capability", "How this was checked"
DEFAULT_LABELS = (HEADER,) + tuple(ROWS) + (NOTE,)
ORDER = native_first.STATES + (native_first.UNKNOWN,)


def _day(iso):
    """'2026-12-15' or '2026-12-15T19:32:07Z' -> 'Dec 15 2026'; anything else -> ''."""
    try:
        y, m, d = (int(x) for x in str(iso)[:10].split("-"))
    except ValueError:
        return ""
    months = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
    return f"{months[m - 1]} {d} {y}" if 1 <= m <= 12 else ""


def _entry(record, category, fallback):
    """-> (state, confirmed, via fallback?) of one category of a normalized record."""
    entry = record.get(category) or {}
    if entry.get("state", native_first.UNKNOWN) == native_first.UNKNOWN and fallback:
        other = record.get(fallback) or {}
        if other.get("state", native_first.UNKNOWN) != native_first.UNKNOWN:
            return other["state"], other.get("confirmed"), True
    return entry.get("state", native_first.UNKNOWN), entry.get("confirmed"), False


def client_cell(record, parts):
    """One client's cell: 'native (confirmed Dec 15 2026)', or one such phrase per named part."""
    out = []
    for name, category, fallback in parts:
        state, confirmed, via = _entry(record or {}, category, fallback)
        text = "unknown (not reported)" if state == native_first.UNKNOWN else state
        if state != native_first.UNKNOWN and confirmed:
            text += f" ({'from ' + fallback + ', ' if via else ''}confirmed {_day(confirmed)})"
        out.append(f"{name}: {text}" if name else text)
    return "; ".join(out)


def windows_cell(records, names, parts):
    """Live windows of one program: 'native: app-cc1, app-cc2 (seed) | unknown: orca-cc1', one such group list per named part. A
    window shown from its program's Dec 15 seed, not its own report, carries '(seed)'."""
    out = []
    for name, category, fallback in parts:
        groups = {}
        for agent in names:
            record = records.get(agent) or {}
            state, _confirmed, via = _entry(record, category, fallback)
            seed = (record.get(fallback if via else category) or {}).get("source") == native_first.SEED_SOURCE
            groups.setdefault(state, []).append(agent + (" (seed)" if seed else ""))
        text = " | ".join(f"{s}: {', '.join(groups[s])}" for s in ORDER if s in groups) or "no window"
        out.append(f"{name}: {text}" if name else text)
    return "; ".join(out)


def build(answer, roster_names, labels, read_ct):
    """The agent_native answer -> rows of seven cells (B to H), one per label."""
    windows, clients, seeds = answer.get("windows") or {}, answer.get("clients") or {}, answer.get("seeds") or {}
    program = {
        kind: sorted({n for n in set(roster_names) | set(windows) if n.split("-")[-1].startswith(kind)})
        for kind in ("cc", "cx")
    }
    # a Directory window that never reported anything shows its program's Dec 15 inventory seed
    windows = {**{n: seeds[k] for k, names in program.items() if k in seeds for n in names}, **windows}
    rows = []
    for label in labels:
        label = str(label or "").strip()
        if label == HEADER:
            rows.append([c[0] for c in COLUMNS])
        elif label == NOTE:
            rows.append(
                [
                    f"Columns B to H are written from agent_native every hour after the V7 tick, read {read_ct}. Do not edit them"
                    " by hand: a window records its own tools with `sh tools/agent_name.sh --native`; Hermes, OpenClaw and Muse"
                    " with the gateway's agent_native_report. A window marked (seed) has not reported that row yet and shows the"
                    " tab as it stood before 2:32 PM CT Dec 15 2026 (LIFE-1333 comments 18838, 18839)."
                ]
                + [""] * (len(COLUMNS) - 1)
            )
        elif label in ROWS:
            parts = ROWS[label]
            rows.append(
                [
                    client_cell(clients.get(key), parts)
                    if kind == "client"
                    else windows_cell(windows, program[key], parts)
                    for _header, kind, key in COLUMNS
                ]
            )
        else:
            rows.append([""] * len(COLUMNS))
    return rows


def mac_natives(run=subprocess.run):
    """The live windows' records from this Mac's registry (the `natives` verb the gateway calls), or {}."""
    try:
        done = run(["/usr/bin/python3", "-I", HELPER, "natives"], capture_output=True, text=True, timeout=30)
        found = json.loads(done.stdout) if done.returncode == 0 and done.stdout.strip() else {}
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}
    return found if isinstance(found, dict) else {}


def roster_names():
    """The Directory's live windows: the installed copy when this Mac has one, else the checked-in copy."""
    return agent_roster.names(agent_roster.INSTALLED if os.path.exists(agent_roster.INSTALLED) else agent_roster.COPY)


def credentials(environ):
    """The environment plus each systemd credential file as an upper-case name (the gateway's own rule)."""
    out = dict(environ)
    folder = environ.get("CREDENTIALS_DIRECTORY")
    for name in sorted(os.listdir(folder)) if folder and os.path.isdir(folder) else ():
        with open(os.path.join(folder, name), encoding="utf-8") as f:
            out[name.upper()] = f.read().strip()
    return out


def oracle(environ, writer=None, mac=None, stamp=ct_stamp.stamp):
    """The hourly job on Oracle -> (exit code, one JSON receipt with no cell text). Fixed reasons only."""
    from lifeos.platform import agent_start, google_read, google_write

    env = credentials(environ)
    sheet = str(env.get("TOOL_INVENTORY_SHEET") or "").strip()
    if not sheet:
        return 3, {"result": "refused", "reason": "not_configured"}
    if writer is None:
        creds = google_read.creds_from_env(env)
        if creds is None:
            return 3, {"result": "refused", "reason": "not_configured"}
        writer = google_write.GoogleWrite(creds)
    try:
        labels = writer.inventory_labels("personal", sheet)
        if HEADER not in labels:
            return 4, {"result": "refused", "reason": "labels_not_found"}
        answer = native_first.run(
            "agent_native", {}, {"orch": {"mac": mac if mac is not None else agent_start.make(env)}, "environ": env}
        )
        read_ct = stamp()
        values = build(answer, agent_roster.names(agent_roster.COPY), labels, read_ct)
        done = writer.inventory_write("personal", sheet, values)
    except google_write.GoogleError as error:
        return 5, {"result": "failed", "reason": error.reason if hasattr(error, "reason") else str(error)}
    unknown = sum(1 for row in values for cell in row if "unknown" in cell)
    return 0, {
        "result": "written",
        "range": done["range"],
        "cells": done["cells"],
        "unknown_cells": unknown,
        "windows": len(answer.get("windows") or {}),
        "read_ct": read_ct,
    }


def main(argv, stdin=sys.stdin, natives=mac_natives):
    parser = argparse.ArgumentParser(prog="python3 -m lifeos.platform.tool_inventory")
    parser.add_argument("--labels", help="column A as a JSON list, row 1 first (a file, or - for stdin)")
    parser.add_argument("--oracle", action="store_true", help="the hourly job on Oracle: read column A, write B to H")
    args = parser.parse_args(argv)
    if args.oracle:
        code, receipt = oracle(os.environ)
        print(json.dumps(receipt))
        return code
    labels = DEFAULT_LABELS
    if args.labels:
        text = stdin.read() if args.labels == "-" else open(args.labels, encoding="utf-8").read()
        labels = json.loads(text)
        if not isinstance(labels, list) or not labels:
            print(json.dumps({"refused": "labels_not_a_list"}))
            return 2
    found = natives()
    answer = native_first.run(
        "agent_native", {}, {"orch": {"mac": type("Mac", (), {"natives": staticmethod(lambda: found)})}}
    )
    read_ct = ct_stamp.stamp()
    values = build(answer, roster_names(), labels, read_ct)
    print(
        json.dumps(
            {
                "range": f"'{SHEET_TAB}'!B1:H{len(values)}",
                "values": values,
                "read_ct": read_ct,
                "windows": sorted(answer.get("windows") or {}),
            }
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
