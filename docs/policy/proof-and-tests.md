# Proof and tests, task-specific rules (policy section 9)

Detail for `docs/life-os-development-policy.md` section 9, and the proof for section 2 (sustainable by design). Read it when a change touches runtime code, Jobs stages or Notion pages.

- **Fix on the real failing shape.** A defect seen live is fixed and proved on that input or a structure-keeping fixture. For Jobs qualification: real job description → requirement rows → non-null Fit → correct disposition.
- **Runtime-facing changes:** prove the production entry point calls the change, its inputs load, the happy path completes, missing input fails closed, writes use the existing owner, and read-back is wired.
- **Jobs increments:** test for the future source count before copying a pattern.
- **Full width:** a page V7 creates under a page uses `template=notion.FULL_WIDTH`; a repo test enforces it.
- **Lifecycle proof (policy section 2):** where it applies, runtime tests cover a legitimate edit to the mutable source, stale or missing data, recovery after a failed run, a repeat run (idempotent) and downstream consumer impact. A proof that pins an editable source to a snapshot hash, count or offset does not count; strict checksums on immutable inputs and migrations stay. Docs-only work writes `N/A` with the reason. Review rejects a PR or ticket missing applicable proof.
- **Code comments say what and why now;** ticket history lives in Jira and git, not in code.
