# Notion Credential Audit Scanner Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a reusable local deterministic Notion credential scanner, validate it synthetically, and use it for a read-only metadata-only audit with honest coverage gaps.

**Architecture:** Extend the repository-owned Notion client with opt-in source-independent construction, then add a scanner that recursively enumerates discovered pages, rows, properties, and blocks while emitting only metadata. The report is fail-closed and explicitly partial where Notion inventory, attachments, or downstream readers cannot prove coverage.

**Tech Stack:** Python 3.12, existing `lifeos.platform.notion_client`, `lifeos.platform.notion_pages`, pytest; no added dependencies or integrations.

**Spec:** `docs/superpowers/specs/2026-11-30-notion-credential-audit-design.md`

## Global Constraints

- Never return or persist an actual credential value, partial value, hash, or content excerpt.
- Never call AI-powered Notion content tools or the Bitwarden CLI create operation.
- No Notion writes, credential migrations, removals, rotations, permission changes, or external login tests.
- Use synthetic fixtures for all implementation tests before live content reads.
- Mark incomplete inventory, inaccessible sources, unsupported attachments, and unavailable downstream readers `UNVERIFIED`.
- Preserve the existing Notion API pacing and pagination rules; no metered MCP rows/SQL calls.

## Review Focus

- **No default source ID:** source-independent client works for search, while a data-source query without an explicit ID fails with a fixed code. Test constructor and query failure.
- **Search result ceiling or status:** incomplete response metadata is not treated as exhaustive. Test incomplete status and pagination cursor failure.
- **Nested/table content:** text in nested rich-text structures is scanned without printing the input. Test nested block/table/property extraction.
- **False positives/placeholders:** contextual examples are distinguished from likely credential syntax where possible; uncertain matches remain suspected. Test placeholders and secret-like values.
- **Exception/output leakage:** raw values and API bodies never appear in output or error strings. Test stdout, stderr, and fixed error code surfaces with synthetic markers.

---

### Task 1: Source-independent Notion reader mode

**Files:**
- Modify: `lifeos/platform/notion_client.py`
- Test: `tests/platform/test_notion_client.py`

**Interfaces:**
- Adds opt-in constructor flag `allow_missing_source: bool = False`; all existing callers preserve current behavior.
- When enabled, client still requires `NOTION_API_TOKEN`; source-specific queries require an explicit valid `source_id`.

- [x] Add failing tests for token-only construction in opt-in mode, unchanged default refusal, and source query refusal without explicit ID.
- [x] Run the focused tests and verify expected failures.
- [x] Implement the optional mode with fixed error codes and unchanged default semantics.
- [x] Run the focused and complete client module tests; all 15 client tests pass.

### Task 2: Metadata-only detector and text traversal

**Files:**
- Create: `lifeos/platform/notion_credential_audit.py`
- Test: `tests/platform/test_notion_credential_audit.py`

**Interfaces:**
- `scan_text(text: str, location: str) -> list[Detection]` returns category/location only; it never returns matched text or spans.
- `Finding` contains metadata fields only; default confidence is `suspected`, activity and vault status are `unknown`, remediation is `pending`.
- `iter_notion_text(value)` yields text with structural locations for rich text, page properties, and nested block data; attachment payloads are not downloaded.

- [x] Add synthetic tests for password/token/key/credential-URL patterns, placeholders, nested properties and table text, and proof that markers never appear in serialized findings.
- [x] Run initial tests and verify expected failures for missing scanner behavior.
- [x] Implement conservative deterministic patterns and location-aware text traversal.
- [x] Run focused tests and confirm synthetic markers do not escape in returned data.

### Task 3: Fail-closed inventory traversal and metadata report

**Files:**
- Modify: `lifeos/platform/notion_credential_audit.py`
- Test: `tests/platform/test_notion_credential_audit.py`

**Interfaces:**
- `audit_workspace(client, seed_pages=(), seed_data_sources=()) -> AuditReport` uses the existing client and page paginator; no persistent raw-content cache.
- `AuditReport` contains findings, page/source counts, and explicit `UNVERIFIED` coverage reasons. Search discovery never implies complete workspace coverage.
- The module CLI emits only redacted metadata and exits nonzero with a fixed code on failed/incomplete traversal.

- [x] Add synthetic tests for cursor paging, request-level result limits, database row properties, nested block traversal, and attachment/downstream gaps.
- [x] Run initial tests and verify expected failures for missing scanner behavior.
- [x] Implement search discovery, recursive child traversal, explicit per-source row queries, fail-closed statuses, deterministic finding numbering, and metadata-only serialization.
- [x] Run the focused scanner and client suites; synthetic markers are absent from serialized reports and captured CLI output.

### Task 4: Gate the live read-only audit

**Files:** no additional files; use the validated module and existing read-only integration.

**Interfaces:**
- Run only after synthetic validation, a green Jira Dry run comment and `dry-run-green`, and LIFE-1161 enters Agent Go.
- No writes are allowed. Return only the redacted findings inventory and coverage evidence.

- [x] Verify Jira release state and that only read-only scope is approved.
- [x] Run the scanner through the existing Notion API client; do not route content through an AI Notion connector.
- [ ] Report reachable findings, exact unverified coverage, and secure migration alternatives. Do not migrate, remove, rotate, or verify vault values.
