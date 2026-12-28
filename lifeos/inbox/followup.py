"""Pure projection of accepted Followup evidence into open-loop states."""

from dataclasses import dataclass, field
from datetime import datetime
import re

from lifeos.platform.clock import CT as CENTRAL_ZONE

CLASSES = ("waiting_on_someone", "deliverable_owed", "post_interaction_value_add", "temporary_outcome_thread")
CREATES_LOOP = frozenset({"promise", "waiting_on", "deliverable", "value_add", "outcome_thread", "jim_capture"})
IMPLIED = frozenset({"implied_promise"})
NEVER_ALONE = frozenset({"unread_mail", "meeting_ended", "open_jira_task", "open_todoist_task"})
OUTCOME_ENDED = frozenset({"outcome_ended", "jim_resolved", "jim_abandoned"})
INTERMEDIATE = frozenset({"jira_done", "todoist_done", "chase_sent", "calendar_ended"})
ACTIVE = ("needs_action_today", "waiting_aging", "upcoming")
ELIGIBLE = frozenset({"todoist", "jira", "notion", "interview_os"})
JIRA_PROJECTS = frozenset({"JFM"})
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


@dataclass(frozen=True)
class Projection:
    native: list
    review: list
    degraded: bool
    counts: dict
    states: dict = field(default_factory=dict)  # thread id -> state


def _dt(text):
    if not isinstance(text, str):
        return None
    parsed = datetime.fromisoformat(text)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=CENTRAL_ZONE)


def outcome_of(title):
    text = _SPACE.sub(" ", str(title or "")).strip().rstrip(".,;:!").strip()
    return text if 3 <= len(text) <= MAX_KEY else None


def link_ok(link):
    found = BROWSE.search(str(link or ""))
    return found is None or found.group(1) in JIRA_PROJECTS


def classify(item):
    if not isinstance(item, dict) or item.get("source") not in ELIGIBLE:
        return None
    if item.get("source") == "jira" and not link_ok(item.get("link")):
        return None
    title = str(item.get("title") or "")
    label = next((LABELS[x] for x in item.get("labels") or () if x in LABELS), None)
    hit = next(((m, k, o) for p, k, o in MARKERS if (m := p.match(title))), None)
    text = (hit[0].groupdict().get("o") or title[hit[0].end() :]) if hit else title
    outcome = outcome_of(text) if hit or label else None
    if outcome is None:
        return None
    kind, owner = label or hit[1:]
    ended = item.get("source") == "jira" and item.get("ended") is True
    if ended:
        kind = "outcome_ended"  # a finished ticket ends its outcome (a reopened one comes back as open)
    return {
        **({"ticket_ended": True} if ended else {}),  # it ends a stored row only when every link on it is finished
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


def _proposal(found, now_date=None):
    due = found["checkpoint"] if found["checkpoint_source"] == "source" else None
    status = "overdue" if due and now_date and str(due)[:10] < str(now_date)[:10] else "open"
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


def propose(item, now_date=None):
    found = classify(item)
    return _proposal(found, now_date) if found else None


def project(evidence, now, workspace="personal"):
    """Project evidence for one workspace into native and review-only open-loop states."""
    degraded, groups = False, {}
    for item in evidence:
        if item.get("workspace") != workspace:
            continue
        if item.get("denied") or item.get("stale") or not item.get("link"):
            degraded = True
            continue
        groups.setdefault(item["outcome_key"], []).append(item)
    native, review = [], []
    for key in sorted(groups):
        items = groups[key]
        kinds = {i["kind"] for i in items}
        if kinds & OUTCOME_ENDED:
            continue
        explicit = [i for i in items if i["kind"] in CREATES_LOOP]
        implied = [i for i in items if i["kind"] in IMPLIED]
        if not explicit and not implied:
            continue
        owners = {i["owner"] for i in explicit if i.get("owner") in ("jim", "external")}
        if len(owners) > 1:  # contradictory observations never auto-merge: each stays its own review-only entry
            for n, item in enumerate(explicit):
                review.append(
                    {
                        "id": f"{key}#{n}",
                        "url": item["link"],
                        "title": item.get("title", ""),
                        "notes": "contradictory evidence",
                        "owner": item.get("who", ""),
                        "status": "open",
                        "next_checkpoint": item.get("checkpoint"),
                        "tz": "America/Chicago",
                        "updated": item["observed_at"],
                        "correlation_id": None,
                        "state": "review_needed",
                    }
                )
            continue
        lead = (explicit or implied)[0]
        links = sorted({i["link"] for i in items})
        override = next((i["override"] for i in items if i.get("override")), None)
        dated = next((i for i in explicit if i.get("checkpoint") and i.get("checkpoint_source") == "source"), None)
        checkpoint = override or (dated or lead).get("checkpoint")
        indicator = "jim_override" if override else "source-backed" if dated else "suggested"
        loop = {
            "id": key,
            "url": links[0],
            "title": lead.get("title", ""),
            "notes": f"checkpoint {indicator}; evidence {len(links)}",
            "owner": lead.get("who", ""),
            "status": "waiting" if (lead.get("owner") == "external") else "open",
            "direction": "owed_to_jim" if lead.get("owner") == "external" else "owed_by_jim",
            "next_checkpoint": checkpoint,
            "tz": "America/Chicago",
            "updated": max(i["observed_at"] for i in items),
            "correlation_id": None,
            "state": "",
        }
        if implied and not explicit or lead.get("owner") == "ambiguous" or (indicator == "suggested" and not override):
            loop["state"] = "review_needed"
            review.append(loop)
            continue
        due = _dt(checkpoint)
        loop["state"] = (
            "waiting_aging"
            if loop["status"] == "waiting"
            else "needs_action_today"
            if due and due <= now
            else "upcoming"
        )
        native.append(loop)
    counts = {s: sum(1 for loop in native if loop["state"] == s) for s in ACTIVE}
    states = {**{loop["id"]: loop["state"] for loop in native}, **{loop["id"]: "review_needed" for loop in review}}
    return Projection(
        [{k: v for k, v in loop.items() if k != "state"} for loop in native], review, degraded, counts, states
    )
