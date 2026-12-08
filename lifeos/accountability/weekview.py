"""The V3 weekly sprint view as native Notion blocks.

Pure: no Notion, no Jira, no clock. `spec` gives block specs {"type", "rich": [(text, link, bold, color)],
"children": [spec], "icon": emoji, "color": block colour} for `region.write_tree`."""

from datetime import timedelta

from lifeos.accountability import read
from lifeos.platform import ct_stamp

GRAY, RED, GREEN = "gray", "red", "green"


def r(text, link=None, bold=False, color=None):
    return (text, link, bold, color)


def node(kind, rich=(), children=(), **extra):
    return {"type": kind, "rich": list(rich), "children": list(children), **extra}


def sprint_name(project, monday):
    year, week = monday.isocalendar()[:2]
    return f"{project} W{week} {year}"


def _title(text):
    return node("paragraph", [r(text, None, True)])


def lead(title, now):
    """The one paragraph under the heading: the bold sprint title, then the gray refresh time."""
    return [*title["rich"], r(" · "), r(f"Updated {ct_stamp.when(now)}", None, False, GRAY)]


BAR_CELLS = 25


def bar_pieces(done, committed):
    """The 25-cell bar as coloured rich text: a green filled run, then a gray empty run (an empty run is left out)."""
    bar = progress_bar(done, committed)
    filled = bar.count("█")
    pieces = []
    if filled:
        pieces.append(r(bar[:filled], None, False, GREEN))
    if filled < len(bar):
        pieces.append(r(bar[filled:], None, False, GRAY))
    return pieces


def progress_bar(done, committed):
    """A 25-cell bar; filled cells are the completed share of committed scope (none when there is no scope)."""
    filled = round(BAR_CELLS * done / committed) if committed else 0
    return "█" * filled + "░" * (BAR_CELLS - filled)


def _tile(icon, number, label, line=None, red=False):
    return node(
        "callout",
        [],
        [
            node("heading_3", [r(str(number), None, False, RED if red and number else None)]),
            node("paragraph", [r(label, None, True), *([r("\n" + line, None, False, GRAY)] if line else [])]),
        ],
        icon=icon,
        color="default",
    )


def spec(week, today, site, project, now):
    monday = today - timedelta(days=today.weekday())
    sunday = monday + timedelta(days=6)
    metrics = read.metrics(week, today)
    title = (
        f"{sprint_name(project, monday)} · {monday.strftime('%b')} {monday.day} – {sunday.strftime('%b')} {sunday.day}"
    )
    percent = "—" if metrics["percent"] is None else f"{metrics['percent']}%"
    completion = node(
        "paragraph",
        [
            r(f"{percent} complete · {metrics['done']} of {metrics['committed']} · ", None, True),
            *bar_pieces(metrics["done"], metrics["committed"]),
        ],
    )
    # Exactly six tiles: no Completed tile (the line above carries it) and no Other tile. A nonzero unknown-state count
    # is never dropped: it gets its own line below the tiles.
    tiles = node(
        "column_list",
        [],
        [
            node(
                "column",
                [],
                [
                    _tile("📋", metrics["committed"], "Committed scope"),
                    _tile("🔄", metrics["in_progress"], "In progress", "Active sprint"),
                    _tile("⬜", metrics["to_do"], "To do", "Active sprint"),
                ],
            ),
            node(
                "column",
                [],
                [
                    _tile("⛔", metrics["blocked_in_sprint"], "Blocked in sprint", red=True),
                    _tile("📅", metrics["overdue"], "Overdue", "All unresolved work", True),
                    _tile(
                        "🚧", metrics["blocked_outside"], "Blocked outside sprint", "Backlog and future sprint", True
                    ),
                ],
            ),
        ],
    )
    unknown = (
        [
            node(
                "paragraph",
                [
                    r(
                        f"{metrics['other']} committed items are in states not classified (no status guessed).",
                        None,
                        False,
                        GRAY,
                    )
                ],
            )
        ]
        if metrics["other"]
        else []
    )
    active_url = read.jql_url(site, week["jql"])
    overdue_url = read.jql_url(site, week.get("overdue_jql", "project = " + project + ' AND duedate < startOfDay()'))
    blocked_url = read.jql_url(site, week.get("blocked_jql", "project = " + project + " AND status = blocked"))
    priorities = [
        node(
            "bulleted_list_item",
            [r(f"{reason}: "), r(row["key"], read.issue_url(site, row["key"]), True), r(f" — {row['summary']}")],
        )
        for reason, row in metrics["priorities"]
    ] or [node("paragraph", [r("No evidence-backed priority items.", None, False, GRAY)])]
    return [
        _title(title),
        completion,
        tiles,
        *unknown,
        _title("Discussion priorities"),
        *priorities,
        node(
            "paragraph",
            [
                r("Drill through: "),
                r("Active sprint", active_url),
                r(" · "),
                r("Overdue", overdue_url),
                r(" · "),
                r("Blocked outside sprint", blocked_url),
            ],
        ),
    ]


def plain(specs, depth=0):
    out = []
    for item in specs:
        text = "".join(piece[0] for piece in item["rich"])
        if text or item["type"] not in ("column_list", "column", "callout"):
            out.append("    " * depth + text.replace("\n", " | "))
        out += plain(item["children"], depth + 1)
    return out


def _fixture(project):
    p = project

    def row(key, status="To Do", due=None, labels=()):
        return {
            "key": key,
            "summary": f"Synthetic {key}",
            "status": status,
            "category": "done" if status == "Done" else "indeterminate" if status == "In Progress" else "new",
            "due": due,
            "done": status == "Done",
            "labels": list(labels),
        }

    week = {
        "v3": True,
        "open": [row(f"{p}-1", "In Progress"), row(f"{p}-2"), row(f"{p}-3", "Blocked")],
        "committed": [row(f"{p}-1", "In Progress"), row(f"{p}-2"), row(f"{p}-3", "Blocked"), row(f"{p}-30", "Done")],
        "subtasks": {f"{p}-1": [row(f"{p}-11"), row(f"{p}-12", "In Progress")]},
        "subtasks_elsewhere": 0,
        "blocked": [row(f"{p}-21", "Blocked"), row(f"{p}-22", "Blocked")],
        "overdue": [row(f"{p}-20", "To Do", "2026-11-20")],
        "overdue_scheduled": [{**row(f"{p}-23", "To Do", "2026-11-24"), "sprint": f"{p} W50 2026"}],
        "done": [
            {**row(f"{p}-30", "Done", None, ["auto-closed"]), "kind": "delivered_auto"},
            {**row(f"{p}-31", "Done"), "kind": "delivered_manual"},
            {**row(f"{p}-32", "Done"), "kind": "unknown"},
        ],
        "cancelled": [{**row(f"{p}-33", "Done", None, ["superseded"]), "kind": "cancelled"}],
        "jql": f"project = {p}",
        "outside_jql": f"project = {p} AND sprint is EMPTY",
    }
    return week


def main(argv):
    if list(argv) != ["--synthetic"]:
        print("usage: python -m lifeos.accountability.weekview --synthetic")
        return 2
    now, today = datetime(2026, 11, 25, 8, 0, tzinfo=CHI), date(2026, 11, 25)
    for project in ("JFM", "MEJ"):
        print("\n".join(plain(spec(_fixture(project), today, "https://example.invalid", project, now))))
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
