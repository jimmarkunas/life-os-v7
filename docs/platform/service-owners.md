# Service owners (LIFE-1335 P1-01)

<!-- Generated from lifeos/platform/service_owners.json by `python3 -m lifeos.platform.service_owners`; edit the JSON, not this file. -->

Read-only health check of the LIFE OS hosts: every running service and its owner. Nothing was restarted or changed. No addresses, keys or personal identifiers. Owner is the ticket or doc that defines the service; Jim is the accountable human for all of them. `unknown` marks a service whose owner no doc or ticket names. docs/platform/service-owners.md is generated from this file (tools/service_owners.py). Last check: Dec 15 2026, 6:12 PM CT. `system_status` reports these rows per host.

## Hosts

| Host | Reachable | Checked | Evidence |
|---|---|---|---|
| Oracle `lifeos-edge-01` | yes | Dec 15 2026, 6:12 PM CT, ORCA-CC2, rechecked in full by APP-CC2 | ssh answered; up 7 days; tailnet link direct; read with sudo, read only: system services, sockets, timers, containers and the services of the ubuntu user |
| MacBook Pro | yes | Dec 15 2026, 6:12 PM CT, ORCA-CC2, rechecked in full by APP-CC2 | the checking session runs on it; launchd agents, daemons, programs and listening ports read |
| Mac mini | yes | Dec 15 2026, 5:39 PM CT, APP-CC2 | ssh from Oracle (existing read-only key) and, since Dec 15 2026, 6:08 PM CT, from the MacBook Pro (its own key for this host); macOS 15.8.3, up 7 days; launchd agents, daemons, programs and listening ports read |
| Tailscale (tailnet) | yes | Dec 15 2026, 5:39 PM CT, ORCA-CC2, rechecked by APP-CC2 | Oracle, the Mac mini and the MacBook Pro active and direct; the Buzz and Duet nodes on Oracle idle by design; muse-1 offline, last seen Dec 15 2026, 1:54 PM CT |

## Oracle `lifeos-edge-01`

| Service | What it is | Owner |
|---|---|---|
| lifeos-buzz-mcp | Edge Gateway (the shared MCP service) | [buzz-remote-mcp-deploy.md](../buzz-remote-mcp-deploy.md) |
| tailscaled, tailscaled-buzz, tailscaled-duet | Tailnet node and the two Funnel nodes for the gateway | [buzz-remote-mcp-deploy.md](../buzz-remote-mcp-deploy.md) |
| honcho-api, honcho-deriver, honcho-database, honcho-redis (containers) | The retained Honcho memory store | [buzz-remote-mcp-deploy.md](../buzz-remote-mcp-deploy.md) |
| lifeos-honcho-meter | Honcho metering proxy ($25 a month cap) | LIFE-867 |
| lifeos-buzz-selfhost relay, postgres, redis, minio (containers) | The private Buzz relay (minio-init ran once and exited) | [buzz-selfhost-relay.md](../buzz-selfhost-relay.md) |
| lifeos-botstudio | Bot Studio static page, loopback, served by tailscale serve | LIFE-327 |
| lifeos-wa-attention (service and socket) | WhatsApp attention counts, own user | Production Contract, platform |
| hermes-eval-backend, hermes-eval-buzz | Hermes desktop backend and gateway | LIFE-278 |
| hermes-eval-nft | Hermes egress filter | LIFE-275 |
| ollama | Local model server | [EDGE_GATEWAY_SCOPE.md](../EDGE_GATEWAY_SCOPE.md) |
| docker, containerd | Container runtime for the containers above | Oracle base image |
| unified-monitoring-agent, snap oracle-cloud-agent | Oracle Cloud agents | Oracle Cloud (provider) |
| ssh, cron, systemd-*, snapd, multipathd, iscsid, polkit, rsyslog, udisks2, unattended-upgrades | Operating system | Ubuntu base image |
| lifeos-close (socket) | Close service on the tailnet, one worker per connection | LIFE-47 |
| lifeos-concord (socket) | Read-only Concord health helper | LIFE-977 |
| lifeos-concord-gateway (socket, one instance per connection) | Concord gateway for the orchestrator | LIFE-987 |
| lifeos-drive (socket) | Read-only Drive weekly-count helper | LIFE-945 |
| lifeos-gran, lifeos-gran-gateway (sockets) | Granola helper and its gateway socket | LIFE-37, [buzz-remote-mcp-deploy.md](../buzz-remote-mcp-deploy.md) |
| lifeos-anthropic-report (socket) | Anthropic usage and cost report reader | LIFE-921 |
| lifeos-resume (socket) | Tailored resume builder (Luna), on demand | D234 |
| claude-handoff (socket) | Hermes to claude-svc handoff, fixed modes only | LIFE-300, [hermes-files.md](../hermes-files.md) |
| openclaw-gateway (ubuntu user service) | OpenClaw gateway | EDGE-1.2, [EDGE_GATEWAY_SCOPE.md](../EDGE_GATEWAY_SCOPE.md) |
| lifeos-alerts-whatsapp (ubuntu user service) | Copies LIFE OS alerts to Jim's WhatsApp self-chat via OpenClaw | COMM-1.1 (LIFE-28) |
| lifeos-fit-gw (ubuntu user service) | Fit gateway helper: one loaded OpenClaw client on a private socket | LIFE-41 |
| lifeos-imessage-alerts (ubuntu user socket) | Private iMessage alert-metadata endpoint | COMM-1.4b (LIFE-31) |
| lifeos-buzz-mcp-watch (timer) | Gateway watch | [buzz-remote-mcp-deploy.md](../buzz-remote-mcp-deploy.md) |
| lifeos-buzz-selfhost-health (timer) | Private relay health | LIFE-870 |
| lifeos-close-release (timer) | Release proof | [release-proof.md](release-proof.md) |
| lifeos-graph-refresh, lifeos-people-jobs (timers) | Graph refresh and people jobs | [V8 platform part](https://github.com/jimmarkunas/life-os-v8/blob/main/docs/production-contract/platform.md) |
| lifeos-grooming-report, lifeos-notion-grooming (timers) | Grooming | [V8 platform part](https://github.com/jimmarkunas/life-os-v8/blob/main/docs/production-contract/platform.md) |
| lifeos-honcho-backup, lifeos-honcho-token-renew, lifeos-offsite-backup (timers) | Backups and token renewal | [V8 platform part](https://github.com/jimmarkunas/life-os-v8/blob/main/docs/production-contract/platform.md) |
| lifeos-ticker-tick, lifeos-ticker-safety, lifeos-ticker-watch (timers) | Ticker | [health-model.md](health-model.md) |

## MacBook Pro

| Service | What it is | Owner |
|---|---|---|
| Tailscale | Tailnet node | Tailnet, Jim |
| Orca (app, terminals, updater) | Agent workspace app | Jim's agent workspace app |
| com.lifeos.mac-backup | Weekly Mac backup | [V8 platform part](https://github.com/jimmarkunas/life-os-v8/blob/main/docs/production-contract/platform.md) |
| ai.lifeos.prune-worktrees, ai.lifeos.people-contacts | Agent start and the Contacts people job | agent-start, [V8 platform part](https://github.com/jimmarkunas/life-os-v8/blob/main/docs/production-contract/platform.md) |
| Hermes (app, runtime agent, gateway) | Hermes desktop app and its local gateway | LIFE-278, [hermes-files.md](../hermes-files.md) |
| OpenClaw (app, node worker) | OpenClaw app and its node worker | EDGE-1.2, [EDGE_GATEWAY_SCOPE.md](../EDGE_GATEWAY_SCOPE.md) |
| Claude, ChatGPT, Codex, VS Code with Copilot, Antigravity, Granola, Figma (apps, helpers and updaters) | Jim's assistant and work apps | Jim (assistant and work apps) |
| Google Drive, Box, OneDrive, Microsoft Office, Grammarly, Adobe, Zoom, Discord, Docker (apps, helpers and updaters) | Storage and productivity apps; not part of LIFE OS | Jim (personal apps) |
| Device and vendor helpers (Canon, Western Digital, Line 6, CleverFiles, GlobalProtect, Kindle Previewer, audio drivers) | Hardware and vendor helpers; not part of LIFE OS | Jim (personal apps) |
| ssh-agent, Remote Management agent, AirPlay receiver, rapportd | Operating system | macOS |

## Mac mini

| Service | What it is | Owner |
|---|---|---|
| ai.lifeos.imessage-attention | Read-only Messages reader (signed helper), starts on demand | COMM-1.4 (`lifeos/imessage/mac`) |
| ai.lifeos.imessage-relay | Tailnet-only relay to the Messages reader, starts on demand | COMM-1.4 (`lifeos/imessage/mac/relay.sh`) |
| OpenClaw (ai.openclaw.mac, openclaw-node-worker) | OpenClaw app and its node worker | EDGE-1.2, [EDGE_GATEWAY_SCOPE.md](../EDGE_GATEWAY_SCOPE.md) |
| Tailscale (app, network extension) | Tailnet node | Tailnet, Jim |
| Claude, ChatGPT, Codex (apps and updaters) | Jim's assistant apps | Jim (assistant apps) |
| Google Chrome (app, updater, keystone agents) | Browser | Jim (personal apps) |
| Logic Pro and its audio vendor helpers (Universal Audio, Waves, Antares, PACE and CodeMeter licensing, Solid State Logic, Audinate Dante, Line 6, Native Instruments, Plugin Alliance, Slate, Softube, Toontrack, XLN) | Music production; not part of LIFE OS | Jim (personal apps) |
| us.zoom.ZoomDaemon | Zoom helper | Jim (personal apps) |
| sshd, rapportd, AirPlay receiver, media sharing | Operating system (remote login is how Oracle reads this host) | macOS |

## Tailscale (tailnet)

| Service | What it is | Owner |
|---|---|---|
| muse-1 (tailnet node, offline) | Muse's node on Jim's tailnet, created Oct 28 2026, OS not reported; offline at the check, last seen Dec 15 2026, 1:54 PM CT | Muse (agent; Jim, Dec 15 2026) |

## Findings

1. muse-1 is Muse's node (Jim, Dec 15 2026). It is offline at the check, last seen Dec 15 2026, 1:54 PM CT; Muse also reaches LIFE OS by its own bearer credential (LIFE-923).
2. Oracle had 6 failed one-off units (`run-u*.service`: probe scripts, a Contacts people-job run and two count reads), not services. Cleared with `systemctl reset-failed` on Dec 15 2026 (Jim); Oracle now reports 0 failed units and `running`. A later full recheck (Dec 15 2026, 6:12 PM CT) found one failed one-connection Concord gateway instance (1 of 1,289 connections since Dec 14), left for review.
3. The MacBook Pro now reaches the Mac mini over ssh (Jim, Dec 15 2026): its known hosts list the mini by name with the fingerprint the mini reports for itself, and a key made only for this host is authorized there. Revoke by removing the `lifeos-mac-to-mini` line from the mini's authorized keys.
4. Full recheck (Dec 15 2026, 6:12 PM CT): the first check listed only running system services, so it missed 8 socket-started LIFE OS services and the claude-handoff socket on Oracle, 4 units run by Oracle's ubuntu user, and the MacBook Pro's Hermes gateway and OpenClaw. All are now listed with their owners.
