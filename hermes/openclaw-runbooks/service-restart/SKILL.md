---
name: service-restart
description: Restart one explicitly approved LIFE OS service from the LIFE-1332 fixed list and verify health.
---

# Restart one stuck LIFE OS service

Allowed unit names only: `lifeos-buzz-mcp`, `hermes-eval-backend`, `hermes-eval-buzz` on `lifeos-edge-01`. One service per request. Never use `sudo` as `ubuntu`, restart another unit, or guess a release path.

## Before

1. Use an existing approved read-only health/status path. Record the unit's current active state, release symlink target and service health. If any item cannot be read, stop and name the missing read capability.
2. Resolve and verify the unit-specific rollback command from its deployed unit/release metadata. No universal rollback command is established by LIFE-1332. If there is no exact verified rollback command, stop before proposing a restart.
3. Send the exact unit name, restart command, expected impact, rollback command and before evidence through the shared single-use approval tap. Run only after a valid approval bound to this one restart. If the tap is unavailable, stop.

## Fixed action

The approved action is only `systemctl --user restart <unit>` for one of the three listed units, executed by the bounded approved runner on `lifeos-edge-01` as the service owner. This command is currently outside the OpenClaw exec allowlist; never try it directly. Stop until the bounded runner and tap are live.

## After and rollback

Read the same health and unit state immediately after the restart. If healthy, report before/after evidence. If unhealthy, do not retry. Use the exact pre-verified rollback command only with the rollback authorization exposed by the shared tap; otherwise stop and page Jim with the saved rollback line and evidence.
