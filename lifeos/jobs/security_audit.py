"""The weekly Security & System Health audit: nine read-only checks, each PASS, FAIL or UNVERIFIED.

Runs as the `safety-security-audit` stage of the Monday safety workflow: no new schedule, store or credential. A check
says PASS only when it read its own evidence and found nothing wrong; evidence it could not reach is UNVERIFIED, and FAIL
beats UNVERIFIED beats PASS inside a check. Nothing is changed or scanned outside this repository (the one outside read
is a public advisory lookup of pinned names and versions). Checks: credential exposure, dependency advisories, agent
operations and tenant isolation (synthetic denials through the real gate, zero provider calls), grant health, host
drift, GitHub controls, backup evidence, privacy enforcement.

A receipt is made inside this run by a fixed producer (`produce_receipts`) from a source the run already may read; no file
or other job can hand it one, so none can be unsigned or stale. Its code must be in CODES. Output: one JSON line per check
and a summary, counts and codes only. The run raises when any check is FAIL."""

import datetime as dt
import json
import os
import re
import subprocess
import urllib.request
from pathlib import Path

PASS, FAIL, UNVERIFIED = "PASS", "FAIL", "UNVERIFIED"
ROOT = Path(__file__).resolve().parents[2]
PROTECTED_BRANCH = "main"
REQUIRED_CHECK = "unit-tests"
CODES = frozenset(
    {
        "BRANCH_PROTECTION_OK",
        "BRANCH_NOT_PROTECTED",
        "REQUIRED_CHECK_MISSING",
        "PROTECTION_DETAIL_HIDDEN",
        "PROTECTION_UNREADABLE",
    }
)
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
SKIP_PARTS = {"__pycache__", ".claude", "node_modules"}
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
    """-> [(name, path)] of tracked files and a list of names left out by rule (binary types, caches, the tests folder)."""
    out = subprocess.run(["git", "-C", str(root), "ls-files", "-z"], capture_output=True, check=True).stdout
    kept, left = [], 0
    for name in out.decode().split("\0"):
        path = root / name
        if not name or not path.is_file():
            continue
        if SKIP_PARTS & set(Path(name).parts) or path.suffix in SKIP_SUFFIX:
            left += 1
            continue
        kept.append((name, path))
    return kept, left


def read_all(root=ROOT, skip_tests=False):
    """-> ([(name, text)], unreadable count, excluded count): every tracked file is either read, counted unreadable or counted excluded."""
    kept, excluded = tracked_files(root)
    texts, unreadable = [], 0
    for name, path in kept:
        if skip_tests and Path(name).parts[0] == "tests":
            excluded += 1
            continue
        try:
            texts.append((name, path.read_text(errors="strict")))
        except (UnicodeDecodeError, OSError):
            unreadable += 1
    return texts, unreadable, excluded


def receipt_state(receipts, key, now):
    """-> (PASS | FAIL | UNVERIFIED, code): only a receipt this run produced, with a registered code, counts."""
    item = receipts.get(key)
    if not isinstance(item, dict) or not isinstance(item.get("ok"), bool) or item.get("code") not in CODES:
        return UNVERIFIED, "NO_RECEIPT" if item is None else "RECEIPT_INVALID"
    if item.get("unreadable"):
        return UNVERIFIED, item["code"]
    return (PASS, "RECEIPT_OK") if item["ok"] else (FAIL, item["code"])


def produce_receipts(environ=os.environ, get=None):
    """-> {check: receipt} from sources this run already may read: today the branch protection of the default branch
    through the workflow's own read token. A source that cannot be read gives no receipt, never a pass."""
    repo, token = environ.get("GITHUB_REPOSITORY"), environ.get("GITHUB_TOKEN")
    if not repo or not token:
        return {}
    get = get or _get_json
    try:
        doc = get(f"https://api.github.com/repos/{repo}/branches/{PROTECTED_BRANCH}", token)
    except (OSError, ValueError):
        return {"branch_protection": {"ok": False, "code": "PROTECTION_UNREADABLE", "unreadable": True}}
    if not isinstance(doc, dict) or not isinstance(doc.get("protected"), bool):
        return {"branch_protection": {"ok": False, "code": "PROTECTION_UNREADABLE", "unreadable": True}}
    if not doc["protected"]:
        return {"branch_protection": {"ok": False, "code": "BRANCH_NOT_PROTECTED"}}
    checks = ((doc.get("protection") or {}).get("required_status_checks") or {}).get("contexts")
    if not isinstance(checks, list):
        return {"branch_protection": {"ok": False, "code": "PROTECTION_DETAIL_HIDDEN", "unreadable": True}}
    if REQUIRED_CHECK not in checks:
        return {"branch_protection": {"ok": False, "code": "REQUIRED_CHECK_MISSING"}}
    return {"branch_protection": {"ok": True, "code": "BRANCH_PROTECTION_OK"}}


def _get_json(url, token):
    request = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "lifeos-safety",
        },
    )
    with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310 - fixed https URL
        return json.loads(response.read())


def gaps(unreadable, excluded):
    """The coverage counts every scan reports: files it could not read and files it left out by rule."""
    return {"unreadable_files": unreadable, "excluded_files": excluded}


# 1
def scan_shapes(shapes, texts):
    """-> {shape: files that match}; the text is never kept."""
    hits = {name: 0 for name in shapes}
    for _, text in texts:
        for shape, pattern in shapes.items():
            if pattern.search(text):
                hits[shape] += 1
    return hits


def verdict(found, unreadable, receipt):
    """FAIL for a finding, else UNVERIFIED for a coverage gap or a missing receipt, else PASS."""
    return worst(FAIL if found else PASS, UNVERIFIED if unreadable else PASS, receipt)


def check_credential_exposure(root, receipts, now):
    texts, unreadable, excluded = read_all(root, skip_tests=True)
    hits = scan_shapes(SECRET_SHAPES, texts)
    total = sum(hits.values())
    notion, notion_code = receipt_state(receipts, "notion_credential_scan", now)
    status = verdict(total, unreadable, notion)
    if total:
        code = "SECRET_SHAPE_FOUND"
    elif unreadable:
        code = "COVERAGE_GAP"
    else:
        code = "OK" if notion == PASS else "OK_REPO_ONLY_" + notion_code
    return result(
        "credential_exposure",
        status,
        code,
        files_scanned=len(texts),
        matches=total,
        **gaps(unreadable, excluded),
        **hits,
    )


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
    """-> (packages with an advisory, advisory ids). Every row must be a mapping with a list or nothing in `vulns` and no
    paging token without vulns; anything else raises, so a malformed row is never read as clean."""
    post = post or _post_json
    affected = ids = 0
    for start in range(0, len(packages), OSV_BATCH):
        chunk = packages[start : start + OSV_BATCH]
        body = {"queries": [{"package": {"name": n, "ecosystem": "PyPI"}, "version": v} for n, v in chunk]}
        answer = post(OSV_URL, body)
        rows = answer.get("results") if isinstance(answer, dict) else None
        if not isinstance(rows, list) or len(rows) != len(chunk):
            raise AuditError("ADVISORY_ANSWER_MALFORMED")
        for row in rows:
            vulns = row.get("vulns") if isinstance(row, dict) else AuditError
            if vulns is AuditError or (vulns is not None and not isinstance(vulns, list)):
                raise AuditError("ADVISORY_ANSWER_MALFORMED")
            if vulns and not all(isinstance(v, dict) and isinstance(v.get("id"), str) for v in vulns):
                raise AuditError("ADVISORY_ANSWER_MALFORMED")
            if not vulns and row.get("next_page_token"):
                raise AuditError("ADVISORY_ANSWER_MALFORMED")
            if vulns:
                affected += 1
                ids += len(vulns)
    return affected, ids


def _post_json(url, body):
    request = urllib.request.Request(
        url, json.dumps(body).encode(), {"Content-Type": "application/json", "User-Agent": "lifeos-safety"}
    )
    with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310 - fixed https URL
        return json.loads(response.read())


def check_dependency_advisories(root, receipts, now, post=None):
    packages = pinned_packages(root)
    if not packages:
        return result("dependency_advisories", UNVERIFIED, "NO_PINNED_PACKAGES", packages_checked=0)
    try:
        affected, ids = osv_query(packages, post)
    except (AuditError, OSError, ValueError):
        return result(
            "dependency_advisories", UNVERIFIED, "ADVISORY_SOURCE_UNAVAILABLE", packages_checked=len(packages)
        )
    counts = {"packages_checked": len(packages), "packages_affected": affected, "advisory_ids": ids}
    if affected:
        return result("dependency_advisories", FAIL, "ADVISORY_FOUND", **counts)
    return result("dependency_advisories", PASS, "OK", **counts)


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


# 9: the existing public-repository guard (personal email addresses and real Notion ids), over every tracked file
def check_privacy_enforcement(root, receipts, now):
    from lifeos.platform import public_repo_guard as guard  # noqa: PLC0415

    texts, unreadable, excluded = read_all(root)
    allowed = guard.load_allowlist(str(root / "tools" / "public_repo_guard_allow.txt"))
    kinds = {"personal email": 0, "notion id": 0}
    for name, text in texts:
        for _, _, kind, _ in guard.scan_text(name, text, allowed):
            kinds[kind] += 1
    total = sum(kinds.values())
    stores, code = receipt_state(receipts, "privacy_stores", now)
    status = verdict(total, unreadable, stores)
    if total:
        label = "PRIVATE_SHAPE_FOUND"
    elif unreadable:
        label = "COVERAGE_GAP"
    else:
        label = "OK" if stores == PASS else "OK_REPO_ONLY_" + code
    return result(
        "privacy_enforcement",
        status,
        label,
        files_scanned=len(texts),
        matches=total,
        personal_emails=kinds["personal email"],
        notion_ids=kinds["notion id"],
        **gaps(unreadable, excluded),
    )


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
    receipts = produce_receipts() if receipts is None else receipts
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
