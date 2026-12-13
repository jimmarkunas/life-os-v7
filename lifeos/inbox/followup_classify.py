"""The bounded Followup classifier: an item becomes evidence only when its title starts with a marker or ends with a direction tag.

Input is the delta readers' minimal items (source, id, link, observed time, a title of at most 120 characters, a due
date only when the SOURCE holds one); no body or attendee is read. Only items in the user's own task or notes systems
create a loop; mail, calendar, open Jira tickets and plain Todoist tasks are observation only. The text after the
marker is the outcome and the source's due date is the checkpoint (none: a suggestion, never counted). A loop closes
only through the store's strong-proof path (`outcome_ended`), never because a task was completed.
"""

import re

ELIGIBLE = frozenset({"todoist", "jira", "notion", "interview_os"})
JIRA_PROJECTS = frozenset({"JFM"})  # Jim's own task project; every other Jira project is engineering work  # fmt: skip
BROWSE = re.compile(r"/browse/([A-Z][A-Z0-9]+)-\d+")
MAX_KEY = 120
MARKERS = (
    (re.compile(r"^\s*(?:waiting\s+(?:on|for)\b|wfr\s*:)[\s:.\-]*", re.I), "waiting_on", "external"),
    (re.compile(r"^\s*(?:follow[\s\-]?up\b|fu\s*:)[\s:.\-]*", re.I), "jim_capture", "jim"),
    (re.compile(r"^\s*(?:i\s+owe\b|owe\b|promised\b|promise\s*:)[\s:.\-]*", re.I), "promise", "jim"),
    (re.compile(r"^\s*deliverable\s*:\s*", re.I), "deliverable", "jim"),
    (re.compile(r"^\s*value[\s\-]?add\s*:\s*", re.I), "value_add", "jim"),
    (re.compile(r"(?=(?P<o>.+?)\s*\(\s*owed\s+to\s+jim\s*\)\s*$)", re.I), "waiting_on", "external"),  # fmt: skip
    (re.compile(r"(?=(?P<o>.+?)\s*\(\s*jim\s+owes\s*\)\s*$)", re.I), "promise", "jim"),  # fmt: skip
)
LABELS = {"owed-to-jim": ("waiting_on", "external"), "owed-by-jim": ("promise", "jim")}
_SPACE = re.compile(r"\s+")


def outcome_of(title):
    """The outcome text after the marker, normalized; None when too short or too long to be a store identity."""
    text = _SPACE.sub(" ", str(title or "")).strip().rstrip(".,;:!").strip()
    return text if 3 <= len(text) <= MAX_KEY else None


def link_ok(link):
    """False for a Jira link into an engineering project: such a title is never a commitment, new or already stored."""
    found = BROWSE.search(str(link or ""))
    return found is None or found.group(1) in JIRA_PROJECTS


def classify(item):
    if not isinstance(item, dict) or item.get("source") not in ELIGIBLE:
        return None
    if item.get("source") == "jira" and not link_ok(item.get("link")):
        return None
    title = str(item.get("title") or "")
    label = next((LABELS[x] for x in item.get("labels") or () if x in LABELS), None)  # a label decides direction
    hit = next(((m, k, o) for p, k, o in MARKERS if (m := p.match(title))), None)
    text = (hit[0].groupdict().get("o") or title[hit[0].end() :]) if hit else title
    outcome = outcome_of(text) if hit or label else None
    if outcome is None:
        return None
    kind, owner = label or hit[1:]
    return {
        "kind": kind,
        "outcome_key": outcome,
        "owner": owner,
        "who": "",
        "title": outcome,
        "link": item["link"],
        "checkpoint": item.get("due") or None,
        "checkpoint_source": "source" if item.get("due") else "suggested",
        "observed_at": item["observed_at"],
    }


def propose(item, now_date=None):
    """WP3: a classified item as one commitment PROPOSAL (both directions), or None. Never a write, never a second ledger.

    Fields: direction, owner, outcome, due (the source's date only), status (open, or overdue when `now_date` is past the
    due date), evidence (the source link). The proposal id is the outcome key, so the same input twice is one proposal."""
    found = classify(item)
    if found is None:
        return None
    due = found["checkpoint"] if found["checkpoint_source"] == "source" else None
    status = "open"
    if due and now_date and str(due)[:10] < str(now_date)[:10]:
        status = "overdue"
    return {
        "id": found["outcome_key"].lower(),
        "direction": "owed_to_jim" if found["owner"] == "external" else "owed_by_jim",
        "owner": found["owner"],
        "outcome": found["outcome_key"],
        "due": due,
        "status": status,
        "evidence": found["link"],
        "proposal_only": True,
    }


__all__ = ["ELIGIBLE", "JIRA_PROJECTS", "MARKERS", "classify", "link_ok", "outcome_of", "propose"]
