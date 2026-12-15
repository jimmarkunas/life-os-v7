# OpenClaw runbook skills (LIFE-1332)

These five `SKILL.md` files package only the runbooks approved in LIFE-1332. They are source material for the OpenClaw main agent's workspace skill loader; they do not change the runtime or its exec allowlist.

Each state-changing runbook is fail-closed until the shared, single-use Jim approval tap from LIFE-1332 item 5 is deployed and callable by OpenClaw. A natural-language “yes” is not a substitute. Current exec policy does not allow the GitHub rerun, systemd restart, or cleanup commands below. Do not install/enable these skills as executable until the action-specific gate and narrow command runner are available. No production action was run while building these files.

LIFE-1332 does not supply fixed cleanup paths, a verified service rollback command per service, or exact device metric commands. Skills 2, 4 and 5 name those gaps and must stop when the required target/path/rollback/reader is not known. Do not infer paths or broaden host permissions.
