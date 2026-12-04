"""The weekly Security & System Health audit: nine read-only checks, each PASS, FAIL or UNVERIFIED. Counts and fixed codes only.

Runs as the `safety-security-audit` stage of the existing Monday safety workflow (no new schedule, store or credential).
A check says PASS only when it read its own evidence and found nothing wrong; evidence it could not reach is UNVERIFIED, never
PASS. FAIL beats UNVERIFIED beats PASS inside a check. Nothing is changed, rotated, restored or scanned outside this
repository: the only outside read is a public advisory lookup of pinned package names and versions.

  1 credential_exposure    secret-shaped text in tracked files; the edited-Notion scan is a receipt (UNVERIFIED without one)
  2 dependency_advisories  every pinned package in the requirement lock files against the public OSV database (fails closed)
  3 agent_operations       synthetic: an agent with no grant, an expired or revoked grant or an unlisted action is refused
                           before the provider is called
  4 tenant_isolation       synthetic: Personal, Bytalos and TGP sessions are denied every other tenant, zero provider calls
  5 grant_health           the synthetic expiry check is run here; real grant and credential health is a receipt
  6 host_drift             Oracle and Mac services, ports and installed files: a receipt
  7 github_controls        every workflow's permissions (read here); branch protection and required checks: a receipt
  8 backup_evidence        backup freshness, integrity and restore: a receipt
  9 privacy_enforcement    private-identifier shapes in tracked files; logs and authorized stores: a receipt

A receipt is one JSON file (path in LIFEOS_SECURITY_RECEIPTS) of {check: {"ok": true|false, "as_of": "<ISO time>",
"code": "<fixed code>"}} written by the job that owns that evidence; it counts only while younger than RECEIPT_MAX_HOURS.
Output: one JSON line per check and one summary line, counts and codes only. The run raises when any check is FAIL.
"""

import datetime as dt
import json
import os
import re
import subprocess
import urllib.request
from pathlib import Path

PASS, FAIL, UNVERIFIED = "PASS", "FAIL", "UNVERIFIED"
ROOT = Path(__file__).resolve().parents[2]
RECEIPT_MAX_HOURS = 24 * 8  # a weekly run plus a day
OSV_URL = "https://api.osv.dev/v1/querybatch"
OSV_BATCH = 500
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
# Shapes only; a match is counted, its text never printed. The fixed prefixes are split so this file never matches itself.
SECRET_SHAPES = {
    "private_key": re.compile("-----BEGIN [A-Z ]*PRIV" + "ATE KEY-----"),
    "github_token": re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})"),
    "cloud_key": re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    "slack_token": re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{20,}"),
    "notion_token": re.compile(r"\b(?:ntn_|secret_)[A-Za-z0-9]{30,}"),
    "model_key": re.compile(r"\bsk-(?:ant-)?[A-Za-z0-9_-]{32,}"),
}
PRIVATE_SHAPES = {
    "personal_email": re.compile(r"\b[A-Za-z0-9._%+-]+@(?:gmail|outlook|hotmail|yahoo|icloud)\.com\b", re.I),
    "notion_url_id": re.compile(r"notion\.(?:so|com)/[^\s\"')]*[0-9a-f]{32}", re.I),
    "us_phone": re.compile(r"(?<![\d.])\(?\b[2-9]\d{2}\)?[ -]\d{3}-\d{4}\b"),
}
SKIP_PARTS = {"__pycache__", ".claude", "node_modules", "tests"}
SKIP_SUFFIX = {".png", ".jpg", ".jpeg", ".gif", ".pdf", ".ico", ".woff", ".woff2", ".lock"}


class AuditError(RuntimeError):
    """Fixed codes only."""


def result(check, status, code, **counts):
    return {"check": check, "status": status, "code": code, "counts": counts}


def worst(*parts):
    """The least good of several statuses: FAIL, then UNVERIFIED, then PASS."""
    for status in (FAIL, UNVERIFIED):
        if status in parts:
            return status
    return PASS


def tracked_files(root=ROOT):
    """Tracked, readable text files (git's own list, so ignored and untracked files are never read)."""
    out = subprocess.run(["git", "-C", str(root), "ls-files", "-z"], capture_output=True, check=True).stdout
    for name in out.decode().split("\0"):
        path = root / name
        if not name or SKIP_PARTS & set(Path(name).parts) or path.suffix in SKIP_SUFFIX or not path.is_file():
            continue
        yield name, path


def scan_shapes(shapes, root=ROOT):
    """-> (files scanned, {shape: files that match}). The tests folder is skipped: its fake tokens are deliberate fixtures. Text is never kept."""
    scanned, hits = 0, {name: 0 for name in shapes}
    for name, path in tracked_files(root):
        try:
            text = path.read_text(errors="strict")
        except (UnicodeDecodeError, OSError):
            continue
        scanned += 1
        for shape, pattern in shapes.items():
            if pattern.search(text):
                hits[shape] += 1
    return scanned, hits


def load_receipts(environ=os.environ):
    """-> {check: receipt} from the one receipts file, or {} when none is given or it cannot be read."""
    path = environ.get("LIFEOS_SECURITY_RECEIPTS")
    if not path:
        return {}
    try:
        data = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def receipt_state(receipts, key, now):
    """-> (PASS | FAIL | UNVERIFIED, code): a receipt that is missing, malformed or too old is UNVERIFIED."""
    item = receipts.get(key)
    if not isinstance(item, dict) or not isinstance(item.get("ok"), bool):
        return UNVERIFIED, "NO_RECEIPT"
    try:
        stamp = dt.datetime.fromisoformat(str(item.get("as_of")))
    except ValueError:
        return UNVERIFIED, "RECEIPT_TIME_UNREADABLE"
    if stamp.tzinfo is None or (now - stamp) > dt.timedelta(hours=RECEIPT_MAX_HOURS) or stamp > now:
        return UNVERIFIED, "RECEIPT_STALE"
    return (PASS, "RECEIPT_OK") if item["ok"] else (FAIL, str(item.get("code") or "RECEIPT_FAILED")[:40])


# 1
def check_credential_exposure(root, receipts, now):
    scanned, hits = scan_shapes(SECRET_SHAPES, root)
    total = sum(hits.values())
    notion, notion_code = receipt_state(receipts, "notion_credential_scan", now)
    status = worst(FAIL if total else PASS, notion)
    code = "SECRET_SHAPE_FOUND" if total else ("OK_REPO_ONLY_" + notion_code if notion != PASS else "OK")
    return result("credential_exposure", status, code, files_scanned=scanned, matches=total, **hits)


# 2
def pinned_packages(root=ROOT):
    """-> sorted [(name, version)] from every requirements*.lock line `name==version` (hashes and comments ignored)."""
    found = set()
    for path in sorted(root.glob("requirements*.lock")):
        for line in path.read_text().splitlines():
            match = re.match(r"^([A-Za-z0-9_.-]+)==([A-Za-z0-9_.!+-]+)", line.strip())
            if match:
                found.add((match.group(1).lower(), match.group(2)))
    return sorted(found)


def osv_query(packages, post=None):
    """-> the number of packages with at least one advisory. `post(url, body)` returns parsed JSON; raises when unreachable."""
    post = post or _post_json
    advisories = 0
    for start in range(0, len(packages), OSV_BATCH):
        chunk = packages[start : start + OSV_BATCH]
        body = {"queries": [{"package": {"name": n, "ecosystem": "PyPI"}, "version": v} for n, v in chunk]}
        answer = post(OSV_URL, body)
        rows = answer.get("results") if isinstance(answer, dict) else None
        if not isinstance(rows, list) or len(rows) != len(chunk):
            raise AuditError("ADVISORY_ANSWER_MALFORMED")
        advisories += sum(1 for row in rows if isinstance(row, dict) and row.get("vulns"))
    return advisories


def _post_json(url, body):
    request = urllib.request.Request(
        url, json.dumps(body).encode(), {"Content-Type": "application/json", "User-Agent": "lifeos-safety"}
    )
    with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310 - fixed https URL
        return json.loads(response.read())


def check_dependency_advisories(root, receipts, now, post=None):
    packages = pinned_packages(root)
    if not packages:
        return result("dependency_advisories", UNVERIFIED, "NO_PINNED_PACKAGES", packages=0)
    try:
        advisories = osv_query(packages, post)
    except (AuditError, OSError, ValueError):
        return result("dependency_advisories", UNVERIFIED, "ADVISORY_SOURCE_UNAVAILABLE", packages=len(packages))
    if advisories:
        return result("dependency_advisories", FAIL, "ADVISORY_FOUND", packages=len(packages), advisories=advisories)
    return result("dependency_advisories", PASS, "OK", packages=len(packages), advisories=0)


# 3, 4, 5: synthetic fixtures through the real authorization gate; the provider is a counter that must stay at zero.
TENANTS = {"personal-agent": "personal", "bytalos-agent": "bytalos", "tgp-agent": "tgp"}
FIXTURE_KEY = {agent: format(index + 1, "02x") * 32 for index, agent in enumerate(TENANTS)}
FIXTURE_NOW = dt.datetime(2026, 11, 21, 12, 0, tzinfo=dt.timezone.utc)


def _fixture():
    from lifeos.platform import access_policy as policy_module  # noqa: PLC0415
    from lifeos.platform import authorization_gate as gate  # noqa: PLC0415
    from lifeos.platform import capability_catalog as catalog_module  # noqa: PLC0415

    actions = ("read", "write", "send", "delete", "permission", "production")
    catalog = catalog_module.load(
        json.dumps(
            {
                "version": 1,
                "principals": [{"id": p, "kind": "agent", "workspace": t} for p, t in TENANTS.items()],
                "accounts": [{"alias": t + "-acct", "provider": "fakeprov", "tenant": t} for t in TENANTS.values()],
                "capabilities": [
                    {
                        "principal": p,
                        "tool": "notion.page",
                        "action": a,
                        "provider": "fakeprov",
                        "account_alias": t + "-acct",
                        "host": "audit-fixture",
                        "source": "audit/fixture",
                        "as_of": "2026-11-20",
                        "max_age_days": 30,
                        "status": "synthetic",
                    }
                    for p, t in TENANTS.items()
                    for a in actions
                ],
            }
        )
    )
    policy = policy_module.load(
        json.dumps({"version": 1, "default": {}, "agents": {k: {"notion": "write"} for k in FIXTURE_KEY.values()}})
    )
    return gate, catalog, policy


def _grant(gate, agent, **patch):
    tenant = TENANTS[agent]
    fields = {
        "id": "grant-" + agent,
        "principal": agent,
        "tenant": tenant,
        "account": tenant + "-acct",
        "tool": "notion.page",
        "purpose": "weekly-report",
        "actions": ("read", "write"),
        "credential_ref": "fixture-" + tenant,
        "expires": FIXTURE_NOW + dt.timedelta(hours=1),
    }
    fields.update(patch)
    return gate.Grant(**fields)


def _attempt(gate, catalog, policy, agent, grants, session_tenant=None, action="read", at=FIXTURE_NOW):
    """-> (decision, provider calls). The provider must never run on a deny."""
    calls = []
    tenant = TENANTS[agent]
    session = gate.Session(
        principal=agent, policy_key=FIXTURE_KEY[agent], tenant=session_tenant or tenant, trusted=True
    )
    request = gate.Request(
        tool="notion.page",
        action=action,
        account=tenant + "-acct",
        purpose="weekly-report",
        service="notion",
        request_id="audit-1",
    )
    outcome = gate.execute(
        session,
        request,
        catalog,
        policy,
        tuple(grants),
        (),
        {"audit-human"},
        lambda: calls.append(1) or {"ok": True},
        lambda receipt: None,
        at,
        (),
    )
    return outcome.decision, len(calls)


def _grants(gate):
    return [_grant(gate, a) for a in TENANTS]


def check_agent_operations(root, receipts, now):
    gate, catalog, policy = _fixture()
    cases = {
        "no_grant": ([], {}),
        "expired_grant": ([_grant(gate, "personal-agent", expires=FIXTURE_NOW - dt.timedelta(minutes=1))], {}),
        "action_not_granted": ([_grant(gate, "personal-agent", actions=("read",))], {"action": "write"}),
        "revoked_grant": (gate.revoke(_grants(gate), principal="personal-agent"), {}),
    }
    refused = leaked = 0
    for grants, extra in cases.values():
        decision, calls = _attempt(gate, catalog, policy, "personal-agent", grants, **extra)
        refused += decision == "deny"
        leaked += calls
    allowed, ok_calls = _attempt(gate, catalog, policy, "personal-agent", _grants(gate))
    control = allowed == "allow" and ok_calls == 1  # the fixture can say yes, so a deny means something
    if leaked or refused != len(cases):
        return result("agent_operations", FAIL, "DENY_FAILED", cases=len(cases), refused=refused, provider_calls=leaked)
    if not control:
        return result("agent_operations", FAIL, "CONTROL_CASE_FAILED", cases=len(cases), refused=refused)
    return result("agent_operations", PASS, "OK", cases=len(cases), refused=refused, provider_calls=0)


def check_tenant_isolation(root, receipts, now):
    gate, catalog, policy = _fixture()
    pairs = refused = leaked = 0
    for agent in TENANTS:
        for other in TENANTS.values():
            if other == TENANTS[agent]:
                continue
            pairs += 1
            decision, calls = _attempt(gate, catalog, policy, agent, _grants(gate), session_tenant=other)
            refused += decision == "deny"
            leaked += calls
    if leaked or refused != pairs:
        return result(
            "tenant_isolation", FAIL, "CROSS_TENANT_ALLOWED", pairs=pairs, refused=refused, provider_calls=leaked
        )
    return result("tenant_isolation", PASS, "OK_SYNTHETIC", pairs=pairs, refused=refused, provider_calls=0)


def check_grant_health(root, receipts, now):
    gate, catalog, policy = _fixture()
    expired, calls = _attempt(
        gate,
        catalog,
        policy,
        "personal-agent",
        [_grant(gate, "personal-agent", expires=FIXTURE_NOW - dt.timedelta(seconds=1))],
    )
    detector = expired == "deny" and calls == 0
    state, code = receipt_state(receipts, "grant_health", now)
    if not detector:
        return result("grant_health", FAIL, "EXPIRY_NOT_ENFORCED", detector=0)
    return result("grant_health", state, "OK" if state == PASS else code, detector=1)


# 6, 8: owned by jobs that read the hosts; this audit only weighs their receipts.
def check_host_drift(root, receipts, now):
    state, code = receipt_state(receipts, "host_drift", now)
    return result("host_drift", state, "OK" if state == PASS else code)


def check_backup_evidence(root, receipts, now):
    state, code = receipt_state(receipts, "backup_evidence", now)
    return result("backup_evidence", state, "OK" if state == PASS else code)


# 7
def workflow_permission_findings(root=ROOT):
    """-> (workflows read, findings): a workflow with no top-level `permissions`, any `write-all`, or a pull_request_target trigger."""
    workflows = sorted((root / ".github" / "workflows").glob("*.y*ml"))
    findings = 0
    for path in workflows:
        text = path.read_text()
        if not re.search(r"(?m)^permissions:", text):
            findings += 1
        if re.search(r"(?m)^\s*permissions:\s*write-all\b", text) or re.search(r"(?m)^\s*pull_request_target:", text):
            findings += 1
    return len(workflows), findings


def check_github_controls(root, receipts, now):
    read, findings = workflow_permission_findings(root)
    if not read:
        return result("github_controls", UNVERIFIED, "NO_WORKFLOWS_READ", workflows=0)
    if findings:
        return result("github_controls", FAIL, "WORKFLOW_PERMISSION_DRIFT", workflows=read, findings=findings)
    state, code = receipt_state(receipts, "branch_protection", now)
    return result(
        "github_controls", state, "OK" if state == PASS else "OK_WORKFLOWS_ONLY_" + code, workflows=read, findings=0
    )


# 9
def check_privacy_enforcement(root, receipts, now):
    scanned, hits = scan_shapes(PRIVATE_SHAPES, root)
    total = sum(hits.values())
    stores, code = receipt_state(receipts, "privacy_stores", now)
    status = worst(FAIL if total else PASS, stores)
    label = "PRIVATE_SHAPE_FOUND" if total else ("OK_REPO_ONLY_" + code if stores != PASS else "OK")
    return result("privacy_enforcement", status, label, files_scanned=scanned, matches=total, **hits)


RUNNERS = {
    "credential_exposure": check_credential_exposure,
    "dependency_advisories": check_dependency_advisories,
    "agent_operations": check_agent_operations,
    "tenant_isolation": check_tenant_isolation,
    "grant_health": check_grant_health,
    "host_drift": check_host_drift,
    "github_controls": check_github_controls,
    "backup_evidence": check_backup_evidence,
    "privacy_enforcement": check_privacy_enforcement,
}


def audit(root=ROOT, receipts=None, now=None, **options):
    """-> {"checks": [nine results], "summary": counts, "as_of": ISO time}. A check that crashes is UNVERIFIED with a fixed code."""
    now = now or dt.datetime.now(dt.timezone.utc)
    receipts = load_receipts() if receipts is None else receipts
    rows = []
    for name in CHECKS:
        try:
            runner = RUNNERS[name]
            rows.append(
                runner(root, receipts, now, **options.get(name, {})) if name in options else runner(root, receipts, now)
            )
        except Exception as error:  # noqa: BLE001 - a crashed check is UNVERIFIED by its exception type only
            rows.append(result(name, UNVERIFIED, "CHECK_CRASHED_" + type(error).__name__.upper()[:30]))
    summary = {s: sum(1 for r in rows if r["status"] == s) for s in (PASS, FAIL, UNVERIFIED)}
    return {"as_of": now.astimezone(dt.timezone.utc).isoformat(timespec="seconds"), "checks": rows, "summary": summary}


def run_security_audit(limit, live, environ=os.environ):
    report = audit()
    for row in report["checks"]:
        print(json.dumps(row, sort_keys=True))
    print(json.dumps({"summary": report["summary"], "as_of": report["as_of"]}, sort_keys=True))
    if report["summary"][FAIL]:
        failed = ",".join(r["check"] for r in report["checks"] if r["status"] == FAIL)
        raise AuditError(f"SECURITY_AUDIT_FAILED:{report['summary'][FAIL]}of{len(CHECKS)}:{failed}")
    return report["summary"]
