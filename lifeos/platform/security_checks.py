"""The names the security audit and the Weekly Review share: the nine checks and the three statuses."""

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
