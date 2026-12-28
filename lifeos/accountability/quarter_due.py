"""The scheduled half of `quarter check`: in a quarter's last week and on its first day the daily Jira reconcile checks
that both boards are ready and, when they are not, sends one phone alert per set of gaps. It reads Jira and the
membership file and writes nothing. The Jira job holds no Agent Inbox token, so this alerts by push."""

from lifeos.accountability import quarter
from lifeos.platform import clock

ALERT_KEY = "quarter_not_ready"


def run(now, live, alert, jira):
    """-> None outside the window, else counts only (the Actions log is public). It never raises: a broken check must
    not fail the reconcile."""
    today = clock.date_ct(now)
    due = quarter.due_for_check(today)
    if not due:
        return None
    try:
        result = quarter.check(jira, *due, today)
        gaps = sum(len(row["missing"]) for row in result["boards"].values())
        if live and gaps:
            item = quarter.inbox_item(result)
            alert(item["subject"], item["details"], ALERT_KEY, True)
    except Exception as error:  # noqa: BLE001
        if live:
            alert(f"Quarter check could not run ({type(error).__name__})", "Run: quarter check", ALERT_KEY, True)
        return {"quarter": quarter.quarter_id(*due), "status": "error"}
    return {"quarter": result["quarter"], "ready": result["ready"], "gaps": gaps}
