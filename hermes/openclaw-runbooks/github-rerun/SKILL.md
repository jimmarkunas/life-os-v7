---
name: github-rerun
description: Inspect a failed GitHub Actions run and, only after the LIFE-1332 approval tap, rerun its failed jobs.
---

# Rerun failed GitHub Actions

Scope: repository `jimmarkunas/life-os-v7`; one explicitly identified failed run. Never change workflow files or code.

## Before

1. Read the run with the approved read-only GitHub path. Confirm the repository, numeric run ID, failed status, workflow, branch and commit. Record the run URL and status.
2. If the exact run cannot be verified, stop. Do not guess an ID or use a run from another repository.
3. Present the single proposed action to Jim through the shared LIFE-1332 approval tap. Wait for a valid, unexpired, single-use approval bound to `gh run rerun <id> --failed`. If the shared tap is not available, stop without executing.

## Fixed action

After the valid tap only: `gh run rerun <id> --failed` in `jimmarkunas/life-os-v7`, replacing `<id>` with the verified numeric run ID. Do not add flags or change the target.

## After and rollback

Read that same run again and record the new attempt ID, URL and queued/running state. A rerun does not alter repository contents. If it must be stopped, request a separate approval tap bound to `gh run cancel <id>` for the new attempt; never cancel by inference. Report the run and attempt IDs and link evidence.
