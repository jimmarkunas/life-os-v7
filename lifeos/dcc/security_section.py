"""The Security & System Health section of the Weekly LIFE OS Review, read from the week's Monday safety run.

The safety workflow's security-audit stage prints one JSON line per check and a summary (counts and fixed codes only).
This reads that job's log through GitHub with the review's own read token, validates every line and returns the nine
rows, or None when the run, the log or any row is missing or malformed: a section it cannot prove is shown UNVERIFIED,
never green. Nothing is written to a store; the page is the only copy."""

import json
import re
import urllib.request
from datetime import timedelta
from urllib.error import HTTPError
from urllib.parse import quote

from lifeos.platform import branches
from lifeos.platform.security_checks import CHECKS, FAIL, PASS, UNVERIFIED

API = "https://api.github.com"
WORKFLOW = "safety.yml"
STATUSES = (PASS, FAIL, UNVERIFIED)
CODE = re.compile(r"[A-Z][A-Z0-9_]{1,59}")
COUNT_KEY = re.compile(r"[a-z][a-z0-9_]{1,39}")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _log(environ, job_id, opener=None):
    """The job log as text. GitHub answers 302 with a signed address; that address is fetched WITHOUT the token."""
    repo, token = environ["GITHUB_REPOSITORY"], environ["GITHUB_TOKEN"]
    request = urllib.request.Request(
        f"{API}/repos/{repo}/actions/jobs/{job_id}/logs", headers={"Authorization": f"Bearer {token}"}
    )
    if opener:
        return opener(request, timeout=30).read().decode("utf-8", "replace")
    try:
        urllib.request.build_opener(_NoRedirect).open(request, timeout=30)
    except HTTPError as error:
        location = error.headers.get("Location") if error.code in (301, 302, 303, 307) else None
        if not location or not location.startswith("https://"):
            raise
        with urllib.request.urlopen(location, timeout=30) as reply:  # noqa: S310 - signed https address, no token
            return reply.read().decode("utf-8", "replace")
    raise OSError("LOG_NOT_REDIRECTED")


def parse(text):
    """-> {"rows": [nine rows in check order], "as_of": str} from a job log, or None unless it holds exactly one valid row per check."""
    rows, as_of = {}, None
    for line in text.splitlines():
        start = line.find("{")
        if start < 0:
            continue
        try:
            doc = json.loads(line[start:])
        except ValueError:
            continue
        if not isinstance(doc, dict):
            continue
        if "check" in doc:
            counts = doc.get("counts")
            if (
                doc["check"] not in CHECKS
                or doc["check"] in rows
                or doc.get("status") not in STATUSES
                or not isinstance(doc.get("code"), str)
                or not CODE.fullmatch(doc["code"])
                or not isinstance(counts, dict)
                or not all(
                    COUNT_KEY.fullmatch(k) and isinstance(v, int) and not isinstance(v, bool) for k, v in counts.items()
                )
            ):
                return None
            rows[doc["check"]] = {"check": doc["check"], "status": doc["status"], "code": doc["code"], "counts": counts}
        elif "summary" in doc and isinstance(doc.get("as_of"), str):
            as_of = doc["as_of"]
    if set(rows) != set(CHECKS) or not as_of:
        return None
    return {"rows": [rows[name] for name in CHECKS], "as_of": as_of}


def read(environ, friday, opener=None, log_opener=None):
    """-> the parsed section from the newest finished safety run of the review week, or None."""
    repo, token = environ.get("GITHUB_REPOSITORY"), environ.get("GITHUB_TOKEN")
    if not repo or not token:
        return None
    window = f"{(friday - timedelta(days=6)).isoformat()}..{(friday + timedelta(days=1)).isoformat()}"
    extra = {"opener": opener} if opener else {}
    try:
        runs = branches.gh(
            f"/repos/{repo}/actions/workflows/{WORKFLOW}/runs?per_page=10&status=completed&created={quote(window, safe='.')}",
            token,
            **extra,
        )
        for run in (runs or {}).get("workflow_runs", []):
            if run.get("conclusion") not in ("success", "failure"):
                continue
            jobs = (branches.gh(f"/repos/{repo}/actions/runs/{run['id']}/jobs?per_page=10", token, **extra) or {}).get(
                "jobs", []
            )
            for job in jobs:
                if job.get("name") == "safety":
                    return parse(_log(environ, job["id"], log_opener))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, branches.BranchError):
        return None
    return None


NOTION_MAX_CALLS = 300
NOTION_MAX_SECONDS = 120


def notion_scan(client, friday, scan=None):
    """-> {"pages": n, "findings": n} from a bounded, read-only credential scan of the Notion pages this review's own token
    can reach and that were edited in the review week, or None when it could not run. Metadata counts only; no page
    text, title or id is kept. The scan cannot prove the workspace complete, so it can only add a FAIL, never a PASS."""
    if scan is None:
        from lifeos.platform.notion_credential_audit import audit_workspace as scan  # noqa: PLC0415
    since = (friday - timedelta(days=6)).isoformat() + "T00:00:00.000Z"
    try:
        report = scan(
            client,
            state={"pages": {}, "checkpoint": since},
            incremental=True,
            max_calls=NOTION_MAX_CALLS,
            max_seconds=NOTION_MAX_SECONDS,
        )
        found = report.coverage.pages_scanned
        if "scanner_failed_unverified" in report.coverage.unverified:
            return None
        return {"pages": int(found), "findings": len(report.findings)}
    except Exception:  # noqa: BLE001 - any failure is "could not run", reported UNVERIFIED
        return None


def overlay(section, notion):
    """The section with the Notion scan folded into the credential row: a finding makes it FAIL; a clean bounded scan
    adds its counts and leaves the row's own status (UNVERIFIED stays UNVERIFIED: the scan is not a full inventory)."""
    if section is None or notion is None:
        return section
    rows = []
    for row in section["rows"]:
        if row["check"] == "credential_exposure":
            counts = dict(row["counts"], notion_pages_read=notion["pages"], notion_findings=notion["findings"])
            if notion["findings"]:
                row = {**row, "status": FAIL, "code": "NOTION_CREDENTIAL_SHAPE_FOUND", "counts": counts}
            else:
                row = {**row, "counts": counts}
        rows.append(row)
    return {**section, "rows": rows}


def queue_items(section):
    """-> [("System Maintenance", text)]: one line per FAIL, and one line naming the UNVERIFIED checks; nothing when the section is None."""
    if section is None:
        return [
            ("System Maintenance", "Security audit: the Monday run could not be read; every category is UNVERIFIED.")
        ]
    items = [
        ("System Maintenance", f"Security audit {r['check']}: FAIL ({r['code']})")
        for r in section["rows"]
        if r["status"] == FAIL
    ]
    unverified = [r["check"] for r in section["rows"] if r["status"] == UNVERIFIED]
    if unverified:
        items.append(("System Maintenance", f"Security audit UNVERIFIED, no evidence yet: {', '.join(unverified)}."))
    return items


def lines(section, now_text):
    """-> (callout text, [row lines]) for the page."""
    if section is None:
        return (
            f"Security & System Health, {now_text}: UNVERIFIED. This week's Monday safety run or its log could not be read, so no category is reported.",
            [f"{name}: UNVERIFIED (SOURCE_UNREADABLE)" for name in CHECKS],
        )
    tally = {s: sum(1 for r in section["rows"] if r["status"] == s) for s in STATUSES}
    head = (
        f"Security & System Health, read-only audit of {section['as_of']} (UTC): "
        f"{tally[PASS]} PASS, {tally[FAIL]} FAIL, {tally[UNVERIFIED]} UNVERIFIED. UNVERIFIED means no evidence was reachable, not a pass."
    )
    rows = [
        f"{r['check']}: {r['status']} ({r['code']}) " + ", ".join(f"{k} {v}" for k, v in sorted(r["counts"].items()))
        for r in section["rows"]
    ]
    return head, rows
