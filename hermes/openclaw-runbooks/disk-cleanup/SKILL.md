---
name: disk-cleanup
description: Inspect disk usage and propose removal of old logs or caches from a verified fixed path; never touch user files.
---

# Free disk space (logs/cache only)

Targets named by LIFE-1332: `lifeos-edge-01` or the Mac mini. Cleanup paths and age thresholds are not listed in the ticket. Therefore this runbook is inspection/proposal only until a fixed approved path list with retention thresholds is present in the existing service contract. Do not derive a path from a broad search.

## Before

1. Use approved read-only disk/usage commands for the named host and record free space, filesystem and timestamp.
2. If no exact approved log/cache path and age threshold can be verified, stop; do not enumerate or delete files. Never target home directories, documents, repositories, backups, databases, credentials, or any user file.
3. If an approved path list becomes available, show each exact path, matched item count, age/size and expected reclaim. Send that exact manifest and deletion action through the shared single-use approval tap. If it is unavailable, do not execute.

## Fixed action and after

No cleanup command is authorized by the present path list because it is empty. Never invent one, use wildcards outside a listed directory, or permanently delete by default. After a future tap and bounded cleanup runner, reread disk usage and verify only the approved old log/cache items changed. Preserve before/after output and the manifest.

## Rollback

Deletion has no reliable rollback. This runbook must not execute until the existing contract provides a reversible quarantine/retention mechanism; an approval tap cannot make irreversible cleanup reversible. Stop and report the missing path list and quarantine mechanism.
