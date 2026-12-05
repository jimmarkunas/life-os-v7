"""Scope gate 4 on every closure path: a ticket moved to Done outside `closeout` (Jira screen, plain REST, automation) is held to the same closure check afterwards.

Jira cannot refuse the move with our code (that needs a workflow validator or a Forge app), so this is detect-and-reopen: each hour it finds every
ticket whose status changed to Done in the last few hours, runs `scope_gate.closure_reason` on the newest comment that is acceptable proof (the
ticket passes when any recent comment is), and for a ticket that fails posts one `[done-audit]` comment naming the gap and moves it back to the
status it came from. One comment and one reopen per Done move (the marker holds the move's time); a ticket the owner closes again is audited again.
At most MAX_REOPEN tickets are reopened per run; the rest wait for the next hour. Dry run unless live. Counts only in the stage output."""

import os
from datetime import datetime, timezone

from lifeos.jira import scope_gate
from lifeos.jira.closeout import adf
from lifeos.jira.release import text_of
from lifeos.jira.search import search
from lifeos.platform.ct_stamp import stamp
from lifeos.platform.jira import Jira

MARK = "[done-audit]"
WINDOW_HOURS = 3
MAX_REOPEN = 0  # held at 0 until the owner has seen what the first live run would reopen; the dry run still names them
FALLBACK = "In Progress"
JQL = f"project = LIFE AND status CHANGED TO Done AFTER -{WINDOW_HOURS}h"


def last_done_move(jira, key):
    """-> (time of the newest move to Done, the status it came from) or (None, None)."""
    first = jira.get(f"/rest/api/3/issue/{key}/changelog", {"maxResults": 1}) or {}
    total = int(first.get("total") or 0)
    page = jira.get(f"/rest/api/3/issue/{key}/changelog", {"startAt": max(0, total - 100), "maxResults": 100}) or {}
    for history in reversed(page.get("values") or []):
        for item in history.get("items") or []:
            if item.get("field") == "status" and (item.get("toString") or "").lower() == "done":
                return history.get("created"), item.get("fromString") or FALLBACK
    return None, None


def audit_one(jira, issue, live):
    """-> (outcome, reason): outcomes `clean`, `already_audited`, `no_move`, `held` (dry run), `reopened`, `commented` (no way back found), `partial`."""
    key, fields = issue["key"], issue.get("fields") or {}
    if ((fields.get("status") or {}).get("name") or "").lower() != "done":
        return "clean", None
    moved, back_to = last_done_move(jira, key)
    if not moved:
        return "no_move", None
    comments = (jira.get(f"/rest/api/3/issue/{key}/comment", {"orderBy": "-created", "maxResults": 30}) or {}).get(
        "comments"
    ) or []
    texts = [text_of(c.get("body")) for c in comments]
    mark = f"{MARK} {key} Done at {moved}"
    if any(mark in t for t in texts):
        return "already_audited", None
    reasons = [scope_gate.closure_reason(fields, t, key) for t in texts[:10]] or [
        scope_gate.closure_reason(fields, "", key)
    ]
    if None in reasons:  # exempt, not held, or some recent comment is acceptable proof
        return "clean", None
    reason = next((r for r in reasons if r != "no_live_proof"), "no_live_proof")
    if not live:
        return "held", reason
    transitions = (jira.get(f"/rest/api/3/issue/{key}/transitions") or {}).get("transitions") or []
    target = next((t for t in transitions if ((t.get("to") or {}).get("name") or "").lower() == back_to.lower()), None)
    body = (
        f"{mark}\nMoved to Done without the closure proof the scope gate needs: {reason}. "
        f"Back to {back_to if target else 'Done (no way back found)'}. Close it again with a comment that shows the live result "
        "(a number or receipt from production); or cite an Owner disposition in the description.\n"
        f"{stamp(datetime.now(timezone.utc))}\n— LIFE OS done audit (LIFE-1140)"
    )
    jira.post(f"/rest/api/3/issue/{key}/comment", {"body": adf(body)})
    if not target:
        return "commented", reason
    jira.post(f"/rest/api/3/issue/{key}/transitions", {"transition": {"id": target["id"]}})
    now = ((jira.get(f"/rest/api/3/issue/{key}", {"fields": "status"}) or {}).get("fields") or {}).get("status") or {}
    return ("reopened" if (now.get("name") or "").lower() != "done" else "partial"), reason


def audit(jira, live, max_reopen=MAX_REOPEN):
    counts = {"checked": 0, "clean": 0, "held": 0, "reopened": 0, "commented": 0, "partial": 0, "deferred": 0}
    for issue in search(jira, JQL, "status,labels,description"):
        counts["checked"] += 1
        if live and counts["reopened"] + counts["commented"] + counts["partial"] >= max_reopen:
            counts["deferred"] += 1  # over the cap: the next hour audits it (still inside the window)
            continue
        outcome, _ = audit_one(jira, issue, live)
        counts["clean" if outcome in ("clean", "already_audited", "no_move") else outcome] += 1
    return counts


def run(limit, live, environ=None, jira=None):
    return audit(jira or Jira.from_env(os.environ if environ is None else environ), live)
