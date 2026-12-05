"""The names the security audit and the Weekly Review share: the nine checks, the three statuses and the log line form."""

import json

PASS, FAIL, UNVERIFIED = "PASS", "FAIL", "UNVERIFIED"
CHECKS = (
    "credential_exposure",
    "dependency_advisories",
    "agent_operations",
    "tenant_isolation",
    "grant_health",
    "host_drift",
    "github_controls",
    "backup_evidence",
    "privacy_enforcement",
)

MARK = "SECAUDIT "


def encode(doc):
    """One log line for a row or the summary. GitHub masks a short secret such as a brace in job logs, so braces are
    written as angle brackets, which no code or count name holds."""
    return MARK + json.dumps(doc, sort_keys=True).replace("{", "<").replace("}", ">")


def decode(line):
    """-> the dict on a log line made by `encode`, or None."""
    start = line.find(MARK)
    if start < 0:
        return None
    try:
        doc = json.loads(line[start + len(MARK) :].replace("<", "{").replace(">", "}"))
    except ValueError:
        return None
    return doc if isinstance(doc, dict) else None
