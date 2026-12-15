# Service owners (LIFE-1335 P1-01)

<!-- Generated from lifeos/platform/service_owners.json by `python3 -m lifeos.platform.service_owners`; edit the JSON, not this file. -->

Read-only health check of the LIFE OS hosts: every running service and its owner. Nothing was restarted or changed. No addresses, keys or personal identifiers. Owner is the ticket or doc that defines the service; Jim is the accountable human for all of them. `unknown` marks a service whose owner no doc or ticket names. docs/platform/service-owners.md is generated from this file (tools/service_owners.py). Last check: Dec 15 2026, 5:39 PM CT. `system_status` reports these rows per host.

## Hosts

| Host | Reachable | Checked | Evidence |
|---|---|---|---|
| Oracle `lifeos-edge-01` | yes | Dec 15 2026, 5:39 PM CT, ORCA-CC2, rechecked by APP-CC2 | ssh answered; up 7 days; disk 72% of 45G; tailnet link direct; containers listed with sudo (read only) |
| MacBook Pro | yes | Dec 15 2026, 4:23 PM CT, ORCA-CC2 | the checking session runs on it |
| Mac mini | yes | Dec 15 2026, 5:39 PM CT, APP-CC2 | ssh from Oracle over the tailnet with the existing read-only key; macOS 15.8.3, up 7 days; launchd agents, daemons, programs and listening ports read |
| Tailscale (tailnet) | yes | Dec 15 2026, 5:39 PM CT, ORCA-CC2, rechecked by APP-CC2 | Oracle, the Mac mini and the MacBook Pro active and direct; the Buzz and Duet nodes on Oracle idle by design; muse-1 offline, last seen Dec 15 2026, 1:54 PM CT |

## Oracle `lifeos-edge-01`

| Service | What it is | Owner |
|---|---|---|
| lifeos-buzz-mcp | Buzz remote MCP gateway | [buzz-remote-mcp-deploy.md](../buzz-remote-mcp-deploy.md) |
| tailscaled, tailscaled-buzz, tailscaled-duet | Tailnet node and the two Funnel nodes for the gateway | [buzz-remote-mcp-deploy.md](../buzz-remote-mcp-deploy.md) |
| honcho-api, honcho-deriver, honcho-database, honcho-redis (containers) | The retained Honcho memory store | [buzz-remote-mcp-deploy.md](../buzz-remote-mcp-deploy.md) |
| lifeos-honcho-meter | Honcho metering proxy ($25 a month cap) | LIFE-867 |
| lifeos-buzz-selfhost relay, postgres, redis, minio (containers) | The private Buzz relay (minio-init ran once and exited) | [buzz-selfhost-relay.md](../buzz-selfhost-relay.md) |
| lifeos-botstudio | Bot Studio static page, loopback, served by tailscale serve | LIFE-327 |
| lifeos-wa-attention | WhatsApp attention counts, own user | Production Contract, platform |
| hermes-eval-backend, hermes-eval-buzz | Hermes desktop backend and gateway | LIFE-278 |
| hermes-eval-nft | Hermes egress filter | LIFE-275 |
| ollama | Local model server | [EDGE_GATEWAY_SCOPE.md](../EDGE_GATEWAY_SCOPE.md) |
| docker, containerd | Container runtime for the containers above | Oracle base image |
| unified-monitoring-agent, snap oracle-cloud-agent | Oracle Cloud agents | Oracle Cloud (provider) |
| ssh, cron, systemd-*, snapd, multipathd, iscsid, polkit, rsyslog, udisks2, unattended-upgrades | Operating system | Ubuntu base image |
| lifeos-buzz-mcp-watch (timer) | Gateway watch | [buzz-remote-mcp-deploy.md](../buzz-remote-mcp-deploy.md) |
| lifeos-buzz-selfhost-health (timer) | Private relay health | LIFE-870 |
| lifeos-close-release (timer) | Release proof | [release-proof.md](release-proof.md) |
| lifeos-graph-refresh, lifeos-people-jobs (timers) | Graph refresh and people jobs | [production-contract/02-platform.md](../production-contract/02-platform.md) |
| lifeos-grooming-report, lifeos-notion-grooming (timers) | Grooming | [production-contract/02-platform.md](../production-contract/02-platform.md) |
| lifeos-honcho-backup, lifeos-honcho-token-renew, lifeos-offsite-backup (timers) | Backups and token renewal | [production-contract/02-platform.md](../production-contract/02-platform.md) |
| lifeos-ticker-tick, lifeos-ticker-safety, lifeos-ticker-watch (timers) | Ticker | [health-model.md](health-model.md) |

## MacBook Pro

| Service | What it is | Owner |
|---|---|---|
| Tailscale | Tailnet node | Tailnet, Jim |
| Orca (app, terminals, updater) | Agent workspace app | Jim's agent workspace app |
| com.lifeos.mac-backup | Weekly Mac backup | [production-contract/02-platform.md](../production-contract/02-platform.md) |
| ai.lifeos.prune-worktrees, ai.lifeos.restore-windows, ai.lifeos.people-contacts | Agent start and the Contacts people job | agent-start, [production-contract/02-platform.md](../production-contract/02-platform.md) |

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
| muse-1 (tailnet node, offline) | Node on Jim's tailnet, created Oct 28 2026, OS not reported; no doc, ticket or roster names it | unknown |

## Findings

1. muse-1: owner unknown. It is a node on Jim's tailnet, created Oct 28 2026, last seen Dec 15 2026, 1:54 PM CT, with no OS reported. No repo doc, Jira ticket or agent roster names it (Muse itself is Meta-hosted and reaches LIFE OS by bearer credential, LIFE-923, not by a tailnet node). It stays listed as unknown until Jim names its owner or removes it.
2. Oracle has 6 failed one-off units (`run-u*.service`: probe scripts and a `graph_people_job.py contacts` run). Not recurring services; clearing them needs `systemctl reset-failed`, a change this check does not make.
3. The Mac mini is reached from Oracle, not from the MacBook Pro: the MacBook Pro's ssh to it fails host-key verification and the key file was left alone.
