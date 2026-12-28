"""Verified recruiters and coordinators read from the machine-owned Hiring Pipeline opportunity pages, for the personal graph.

Only explicit, structured evidence is read from a page, never its text: the machine marker line that names the page's Job Ledger row by its Stable Job Key
(`v7-render:1;job=<key>`), and the Person column of the page's own "Recruiters & Coordinators" table, which the opportunity page renders only for people
verified for that exact job. A page that is not machine-owned, has no marker, or whose table says "No verified recruiters or coordinators" yields nothing.
Everything under the "Jim's Notes" heading is protected and never opened, toggles are not entered, and no email, link, title, interview row or free text is read
or returned: this module hands back opaque job keys and the verified names only, which `lifeos.platform.graph.graph_life_sources` turns into hashed keys. Read-only Notion token."""

import re

from lifeos.interview import create as icreate, notion as inotion
from lifeos.interview.models import Ownership
from lifeos.platform.graph.graph_life_sources import STAGES
from lifeos.platform.graph.graph_notion_sources import _props, _select, _text
from lifeos.platform.graph.graph_sources import SourceError
from lifeos.platform.notion.notion_adapter import NotionError

JOB = re.compile(r"v7-render:1;job=([A-Za-z0-9._-]{1,128})")
HEADING = "Recruiters & Coordinators"
CALLS = 40  # block reads per page
ENTER = ("column_list", "column", "callout")  # toggles hold the machine fold and Jim's protected notes: not entered


def _plain(cell):
    return "".join(str(part.get("plain_text") or "") for part in cell if isinstance(part, dict)).strip()


def _people(client, blocks, budget, depth=0):
    """-> the first-column texts of the table under the recruiters heading (None when this part of the page holds none)."""
    for index, block in enumerate(blocks):
        kind = block.get("type")
        if depth == 0 and kind.startswith("heading") and inotion.text(block) in inotion.NOTES:
            return None  # everything from here down is Jim's protected space
        if kind == "heading_3" and inotion.text(block) == HEADING:
            table = next((b for b in blocks[index + 1 :] if b.get("type") == "table"), None)
            if table is None:
                return []
            rows = inotion.children(client, table["id"], budget)
            names = []
            for row in rows[1:]:  # the first row is the header
                cells = (row.get("table_row") or {}).get("cells") or []
                names.append(_plain(cells[0]) if cells and isinstance(cells[0], list) else "")
            return names
        if depth < 5 and block.get("has_children") and kind in ENTER:
            found = _people(client, inotion.children(client, block["id"], budget), budget, depth + 1)
            if found is not None:
                return found
    return None


DAY = re.compile(r"^(20[0-9]{2}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12][0-9]|3[01]))")


def _rounds(client, page_id, excluded):
    """-> [{"day": the round's date, "page": its accepted Full Transcript page id}] for the dated rounds of one opportunity page. Only the page's own structured state
    counts: a round with no transcript, an unverified one or an ambiguous one yields nothing. An incomplete scan is SOURCE_INCOMPLETE."""
    scan = inotion.child_scan(client, page_id)
    if not scan.complete:
        raise SourceError("SOURCE_INCOMPLETE")
    found = []
    for child in scan.items:
        day = DAY.match(child.interview_date or "")
        if not day:
            continue
        state, page = icreate.transcript_state(client, child.page_id)
        if state == "accepted" and page:
            found.append({"day": day.group(1), "page": page})
        elif state == "ambiguous":
            excluded["notes_rounds_ambiguous"] += 1
    return found


def ledger_rounds(client, rows, excluded=None):
    """-> [{"job": Stable Job Key, "people": [], "rounds": [{"day", "page"}]}] for the Job Ledger rows (the pages the interview rounds hang under) that carry a Stable Job Key and a
    valid Stage, from the same rows the graph already holds. A row with no accepted transcript round yields nothing. An incomplete scan is SOURCE_INCOMPLETE."""
    excluded = {} if excluded is None else excluded
    excluded.setdefault("notes_rounds_ambiguous", 0)
    out = []
    try:
        for page in rows:
            props = _props(page)
            stable = _text((props or {}).get("Stable Job Key")).strip()
            if props is None or not stable or _select(props.get("Stage")) not in STAGES or not page.get("id"):
                continue
            rounds = _rounds(client, page["id"], excluded)
            if rounds:
                out.append({"job": stable, "people": [], "rounds": rounds})
        return out
    except (NotionError, KeyError, TypeError, ValueError, AttributeError):
        raise SourceError("SOURCE_INCOMPLETE") from None


def read_notes(client, root_id, excluded=None):
    """-> [{"job": Stable Job Key, "people": [names], "rounds": [{"day", "page"}]}] for every machine-owned opportunity page under the Hiring Pipeline page `root_id` that names its Job Ledger
    row. An unreadable or incomplete scan is SOURCE_INCOMPLETE, so nothing partial is loaded. `excluded` receives counts."""
    excluded = {} if excluded is None else excluded
    excluded.update(notes_pages_skipped=0, notes_rounds_ambiguous=0)
    try:
        scan = inotion.parent_scan(client, root_id)
        if not scan.complete:
            raise SourceError("SOURCE_INCOMPLETE")
        out = []
        for parent in scan.items:
            if inotion.ownership(client, parent.page_id, "opportunity") != Ownership.MACHINE:
                excluded["notes_pages_skipped"] += 1
                continue
            lines, _ = inotion.machine_lines(client, parent.page_id, 30)
            found = next((m for m in (JOB.search(inotion.text(b)) for b in lines) if m), None)
            if found is None:
                excluded["notes_pages_skipped"] += 1
                continue
            budget = [CALLS]
            names = _people(client, inotion.children(client, parent.page_id, budget), budget) or []
            out.append(
                {
                    "job": found.group(1),
                    "people": [n for n in names if n],
                    "rounds": _rounds(client, parent.page_id, excluded),
                    **({"edited": parent.edited} if parent.edited else {}),  # the page's own day dates the people on it
                }
            )
        return out
    except (NotionError, KeyError, TypeError, ValueError, AttributeError):
        raise SourceError("SOURCE_INCOMPLETE") from None
