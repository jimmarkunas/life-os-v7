# Service owners (LIFE-1335 P1-01)

Read-only health check, Dec 15 2026, 4:23 PM CT, run by ORCA-CC2. Nothing was restarted or changed. No addresses, keys or personal identifiers are recorded here. "Owner" is the ticket or doc that defines the service; Jim is the accountable human for all of them.

## Hosts

| Host | Reachable | Evidence |
|---|---|---|
| Oracle `lifeos-edge-01` | Yes | ssh answered; up 7 days; disk 72% of 45G; tailnet link direct |
| MacBook Pro (this Mac) | Yes | this session runs on it |
| Mac mini | Yes, network only | tailnet ping answered in 8 ms, link direct. Its services were not listed: ssh from this window fails host-key verification and the key file was left alone |
| Tailscale (tailnet) | Yes | Oracle, Mac mini and this Mac are active; two extra Oracle nodes (Buzz, Duet) are idle by design; one unrelated node (`muse-1`) is offline |

## Oracle services (running)

| Service | What it is | Owner |
|---|---|---|
| lifeos-buzz-mcp | Buzz remote MCP gateway | [buzz-remote-mcp-deploy.md](../buzz-remote-mcp-deploy.md) |
| tailscaled, tailscaled-buzz, tailscaled-duet | Tailnet node and the two Funnel nodes for the gateway | [buzz-remote-mcp-deploy.md](../buzz-remote-mcp-deploy.md) |
| lifeos-honcho-meter | Honcho metering proxy ($25 a month cap) | LIFE-867 |
| lifeos-botstudio | Bot Studio static page, loopback, served by tailscale serve | LIFE-327 |
| lifeos-wa-attention | WhatsApp attention counts, own user | Production Contract, platform |
| hermes-eval-backend, hermes-eval-buzz | Hermes desktop backend and gateway | LIFE-278 |
| hermes-eval-nft | Hermes egress filter | LIFE-275 |
| ollama | Local model server | [EDGE_GATEWAY_SCOPE.md](../EDGE_GATEWAY_SCOPE.md) |
| docker, containerd | Container runtime (containers not listed: no permission for opc) | Oracle base image |
| unified-monitoring-agent, snap oracle-cloud-agent | Oracle Cloud agents | Oracle Cloud (provider) |
| ssh, cron, systemd-*, snapd, multipathd, iscsid, polkit, rsyslog, udisks2, unattended-upgrades | Operating system | Ubuntu base image |

## Oracle timers (all enabled)

| Timer | Owner |
|---|---|
| lifeos-buzz-mcp-watch | [buzz-remote-mcp-deploy.md](../buzz-remote-mcp-deploy.md) |
| lifeos-buzz-selfhost-health | LIFE-870 |
| lifeos-close-release | [release-proof.md](release-proof.md) |
| lifeos-graph-refresh, lifeos-people-jobs | [production-contract/02-platform.md](../production-contract/02-platform.md) |
| lifeos-grooming-report, lifeos-notion-grooming | [production-contract/02-platform.md](../production-contract/02-platform.md) |
| lifeos-honcho-backup, lifeos-honcho-token-renew, lifeos-offsite-backup | [production-contract/02-platform.md](../production-contract/02-platform.md) |
| lifeos-ticker-tick, lifeos-ticker-safety, lifeos-ticker-watch | [health-model.md](health-model.md) |

## MacBook Pro (running)

| Service | Owner |
|---|---|
| Tailscale | Tailnet, Jim |
| Orca (app, terminals, updater) | Jim's agent workspace app |
| com.lifeos.mac-backup | [production-contract/02-platform.md](../production-contract/02-platform.md) |
| ai.lifeos.prune-worktrees, ai.lifeos.restore-windows, ai.lifeos.people-contacts | agent-start, [production-contract/02-platform.md](../production-contract/02-platform.md) |

## Findings

1. Mac mini: reachable, but its running services are not enumerated. P1-01's "every running service has an owner" is open for this host until a session that trusts its host key lists them.
2. Oracle has 6 failed one-off units (`run-u*.service`: probe scripts and a `graph_people_job.py contacts` run). Not recurring services; cleanup needs `systemctl reset-failed`, a change this check does not make.
3. `muse-1` is an offline tailnet node with no owner in the repository.
