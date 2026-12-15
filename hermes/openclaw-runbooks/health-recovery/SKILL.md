---
name: health-recovery
description: Check Hermes and the OpenClaw gateway, and offer the approved service-restart runbook only when a check is unhealthy.
---

# Check Hermes and gateway health; recover only if unhealthy

## Before

1. Run only the existing approved read-only Hermes and OpenClaw gateway health checks. Capture timestamp and each result. Do not equate a successful CLI response with healthy services.
2. If both checks are healthy, stop with the evidence; do not restart anything.
3. If either check is unhealthy, identify which one and select only its mapped, allowed LIFE-1332 unit (`lifeos-buzz-mcp`, `hermes-eval-backend`, or `hermes-eval-buzz`). If the mapping is not explicit from current service metadata, stop.
4. Delegate the proposed single restart to `service-restart`. That skill must verify before state, exact rollback and one-use approval for the selected unit. Without the shared approval tap, do not restart.

## After and rollback

Repeat the same two health checks and compare before/after results. If still unhealthy, do not retry or restart another service. Use only `service-restart`'s verified rollback path when the shared approval flow authorizes it. Include both health results and the selected unit in the receipt.
