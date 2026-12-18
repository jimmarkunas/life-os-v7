# Agent rules groom (S-09)

The `agent-rules-groom` step runs inside the existing V7 tick. `AGENT_RULES_GROOM` in `lifeos/platform/switches.json` is off by default. When enabled, it scans only `AGENTS.md` and `lifeos/platform/assistant_rules.md` for exact repeated nonblank lines. It keeps the first copy and opens one signed GitHub pull request per finding on `jimmarkunas/life-os-v7`, using the tick's run-scoped `GITHUB_TOKEN`. It creates no credential, scheduler or other write route.

After each V7 tick, the existing Oracle `lifeos-tool-inventory.service` reads the same two public files at one pinned `main` commit and uses `GoogleWrite.plan_row_write()` to add or clear `S09-GROOM:` rows in the existing System Plan (E2E) tab. The writer shares its existing spreadsheet and credential with S-06 and refuses to overwrite rows outside its explicit prefixes. A finding row is keyed by a hash of its file path and line content; no rule text is copied into the row.

The pass proof is one live tick: enable the switch, merge one test duplicate into a target file, confirm exactly one groom PR and one System Plan row, merge the groom PR, and read the target file back from `main` to confirm the duplicate is gone. Turn the switch off after proof unless the approved operational state changes.

[approvals] Jim's LIFE-1334 comment 19093 approves the V7 tick's `contents: write` and `pull-requests: write` permissions plus System Plan (E2E) row writes, using the existing `GITHUB_TOKEN` and Google writer credential; no credential is added or moved.
