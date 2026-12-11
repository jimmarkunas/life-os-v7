# Notion Credential Audit Scanner Design

## Intent

Build a reusable deterministic Python component for credential detection in Notion content. LIFE-1161 will use it for a value-blind read-only audit; LIFE-1162 may reuse the scanner before daily grooming ingestion. The scanner must make findings and coverage visible without returning or persisting credential values.

## Goals

- Process Notion content locally and in memory through the repository-owned Notion API client.
- Scan page properties, rich text, nested blocks, table cells, code blocks, toggles, synced blocks, and discovered database rows.
- Emit metadata-only findings: stable finding number, safe page title and URL, property or structural location, category, activity and vault status (`unknown` unless supported evidence exists), confidence, recommended action, and remediation status.
- Fail closed on malformed or incomplete pagination and suppress raw API bodies, exception details, and content from all output.
- Keep one scanner API reusable by the future LIFE-1162 grooming flow.
- Validate behavior with synthetic fixtures before any real page content is read.

## Non-goals

- No Bitwarden item creation, overwrite, deletion, or verification; the available BWS create command requires the secret as a positional argument.
- No Notion write, delete, move, permission change, or external credential test.
- No inference that a credential is inactive from age or page state.
- No complete-workspace claim when the available inventory source cannot prove completeness.
- No attachment content extraction without an existing approved local parser; unsupported attachments are coverage gaps.

## Constraints

- Credential values must never enter AI context, logs, memory, Jira, Buzz, Concord, Honcho, AuraDB, repository artifacts, or reports.
- Do not use AI-powered Notion search or page-fetch tools.
- Reuse `lifeos/platform/notion/notion_client.py` and `lifeos/platform/notion/notion_pages.py`; do not create a second Notion transport.
- Search results are discovery hints, not proof of complete inventory. LIFE-1155 recorded an incomplete 1,360-page/135-reference baseline, and current Notion documentation says Search cannot provide a complete inventory. Unseen roots, archived/trash entries, inaccessible data sources, and unsupported attachments must remain `UNVERIFIED`.
- The optional default data-source ID may be absent. Search and page retrieval must still work; data-source queries must pass an explicit discovered ID.
- Use API reads and the existing rate limiter. Do not use metered MCP row/SQL queries.

## Approaches

1. **Selected: local in-memory scanner over the existing API client.** This preserves the credential boundary, is testable with synthetic pages, and can be reused by LIFE-1162. Search and recursive traversal provide a broad partial inventory, with explicit gaps and no claim of exhaustiveness.
2. **Notion export followed by local scanning.** Rejected because it creates additional plaintext copies and introduces a cleanup/retention risk.
3. **AI-powered Notion search or fetch.** Rejected because raw credential values could enter model context.

Jim approved the selected approach in chat on Nov 30, 2026. This approval covers scanner implementation and read-only audit only; every credential migration, removal, or rotation remains individually gated.

## Design

Add an opt-in `allow_missing_source` mode to the existing Notion client. Existing callers retain the current required-source default. The audit constructs a source-independent client, enumerates page/data-source results through the existing cursor helper without the generic 20-page cap, traverses nested block children, and queries each discovered data source with an explicit ID. It retains one API object at a time, extracting text fields and discarding each source object after scanning.

Detection returns only category and structural/index location metadata. Pattern matches, source text, and spans are transient; no matched value, partial, hash, title, or content excerpt is retained in the result. Findings default to suspected, activity unknown, Bitwarden unknown, and remediation pending. The report withholds page titles and reconstructs canonical Notion links from valid page IDs so content-like titles or URL parameters cannot escape. A metadata-only CLI summary is the only output. Any traversal or response marked incomplete is counted as unverified; Notion Search's documented incompleteness means workspace coverage is always reported as partial unless an independent complete inventory is available.

Attachments are listed as unverified until an existing approved in-memory text extractor is available. Downstream stores outside Notion are reported as unverified unless an existing value-blind reader can establish coverage.

## Decisions left to the builder

- Keep detection rules contextual and conservative, using synthetic examples for assignments, common token forms, private-key headers, recovery-code patterns, and credential-bearing URLs.
- Assign deterministic sequential finding IDs from a stable sorted metadata order; never derive an identifier from a credential value.
- Do not print raw page/block data even when debug mode or an exception is enabled.
