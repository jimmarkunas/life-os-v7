---
name: device-check
description: Read-only online, disk, memory and uptime check for the Mac mini and lifeos-edge-01.
---

# Read-only device check

This runbook does not restart, wake, install, configure, delete, or change either device.

## Before and checks

1. Record the check time and identify both targets: Mac mini and `lifeos-edge-01`.
2. For each target, use only an existing approved read-only device/status path to collect online state, disk free/total, memory available/total and uptime.
3. Include each source command/result and mark an unavailable metric `UNKNOWN`, naming the missing reader. Do not substitute an inference or use an interactive sign-in, new credential, new grant or unapproved remote command.

## After and rollback

Repeat the same read-only checks only if one returned a transient error and retry is permitted by that reader. Report both devices' metrics and unknowns. No state changes occur, so rollback is not applicable.
