# OpenClaw runbook skills (LIFE-1332)

These five `SKILL.md` files package only the runbooks approved in LIFE-1332. They are source material for the OpenClaw main agent's workspace skill loader; they do not change the runtime or its exec allowlist.

## Runtime boundary checked against `docs/EDGE_GATEWAY_SCOPE.md`

* GitHub `gh run list` and `gh run view` are allowlisted reads. `gh run rerun` and `gh run cancel` are not allowlisted.
* OpenClaw `health --json` and `nodes status --json` are allowlisted reads. No `systemctl`, disk cleanup, host memory, disk or uptime command is allowlisted.
* The live main-agent skills list does not yet include these five names.
* The shared single-use Jim approval tap belongs to LIFE-1332 item 5 and is not part of this package. A natural-language “yes” is not a substitute.

Therefore these definitions are not installed/enabled and cannot safely execute the state-changing runbooks yet. Do not add exec permissions or a new runner here. No production action was run while building these files.

LIFE-1332 also does not supply fixed cleanup paths or age thresholds, a verified service rollback command per service, or exact device metric readers. Skills 2, 4 and 5 name those gaps and must stop when the required target/path/rollback/reader is unknown. Do not infer paths or broaden host permissions.
