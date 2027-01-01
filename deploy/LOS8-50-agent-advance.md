# LOS8-50 Mac advance timer

This disabled-by-default Oracle systemd timer requests exactly `v1 advance` from the Mac over the existing restricted agent-start SSH key. The Mac forced command runs the connector's existing `advance` path. The Oracle unit starts no agent and invokes no other Mac command.

The timer first runs five minutes after boot, then five minutes after the previous one-shot request finishes. `AccuracySec=1min` lets systemd coalesce the wake within one minute.

This task does not install or enable the timer. Its `.timer` unit has an install target, but nothing enables it by default. A later install/activation is a separate step. To switch it off after a future enablement, run `systemctl disable --now lifeos-agent-advance.timer`. To check it without changing state, run `systemctl is-enabled lifeos-agent-advance.timer` and `systemctl is-active lifeos-agent-advance.timer`.

The unit loads the existing `agent_start_key` and pinned `agent_start_hostkey` from the current encrypted credential files and reads the current `AGENT_START_USER` and `AGENT_START_HOST` from the existing Tool Inventory environment file. It does not add a key, credential, grant, environment file, service account, or systemd enablement.
