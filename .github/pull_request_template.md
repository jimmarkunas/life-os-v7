Jira: LIFE-

## What changes

## Evidence (exact SHA, input, read-back)

## Local tests and time (policy: docs/policy/local-tests.md)

Local tests: 
Time: total N min, local tests N min, CI waits N min, rework N min
Tokens: N (cache read N)

## Net size (python -m lifeos.platform.net_size)

Paste the command's output. If lifeos/ net is above zero: what this removes, or why nothing can be removed.
The required `net-size` check fails when all lines added exceed all lines removed; the label `new-capability` (a genuine new feature) exempts the PR.

## Sustainability (policy section 2)

Answer each, with evidence or `N/A: <why>`. A reviewer rejects a PR missing applicable proof.

- Reuse and removal: what existing capability this reuses; what it retires.
- Canonical data and change handling: the one source; how a legitimate edit, stale or missing data, a repeat run and recovery are handled (no permanent snapshot hash of a mutable source).
- Maintenance and operating impact: manual upkeep added (should be none); API, token, time, cost or resource change.

## Cross-package change

Does this change edit production code in two or more packages (for example lifeos/jobs and lifeos/platform) for one outcome? If yes, say why the second package had to change. If it is a mechanical sweep, write "sweep" here and put "sweep" in the title. If no, write "no".

## Not proven yet

## Agent

One line, as the last line of this description and of every commit (policy section 3): `Agent: ORCA-CC1`, `Agent: APP-CC2`, `Agent: VSC-CX1` and so on (place, program, number: `sh tools/agent_name.sh`) or `Agent: Jim`.

Agent: 
