# Proof and tests, task-specific rules (policy section 9)

Policy section 9 in full (moved unchanged), then the task-specific rules that were already here.

- **Prove:** a fixture or clock test, or a replay of one recorded real input; never on a live run.
- **Natural runs, one rule:** a natural run never gates a build ticket's Done; its UAT ticket checks it, and a fault is filed as a Bug under LIFE-615.
- **Fail closed:** a full result or an error, never a partial one. Dry run is the default; writes need `--live`.
- **Keep the suite under 90 s;** delete tests with the code they covered.
- **Net size:** `python -m lifeos.platform.net_size` prints the PR's change and the headroom left. CI fails only if the merge would put `lifeos/` or `tests/` over its ceiling. A consolidation initiative lowers the ceiling by the lines it removes, in the same PR. Raising a ceiling needs Jim's yes.
- **Decision numbers:** only from `python -m lifeos.sources.devtools.decisions claim`.
- **More proof rules:** [detail](policy/proof-and-tests.md).

---

Detail for `docs/life-os-development-policy.md` section 9, and the proof for section 2 (sustainable by design). Read it when a change touches runtime code, Jobs stages or Notion pages.

- **Fix on the real failing shape.** A defect seen live is fixed and proved on that input or a structure-keeping fixture. For Jobs qualification: real job description → requirement rows → non-null Fit → correct disposition.
- **Runtime-facing changes:** prove the production entry point calls the change, its inputs load, the happy path completes, missing input fails closed, writes use the existing owner, and read-back is wired.
- **Jobs increments:** test for the future source count before copying a pattern.
- **Full width:** a page V7 creates under a page uses `template=notion.FULL_WIDTH`; a repo test enforces it.
- **Lifecycle proof (policy section 2):** where it applies, runtime tests cover a legitimate edit to the mutable source, stale or missing data, recovery after a failed run, a repeat run (idempotent) and downstream consumer impact. A proof that pins an editable source to a snapshot hash, count or offset does not count; strict checksums on immutable inputs and migrations stay. Docs-only work writes `N/A` with the reason. Review rejects a PR or ticket missing applicable proof.
- **Code comments say what and why now;** ticket history lives in Jira and git, not in code.
