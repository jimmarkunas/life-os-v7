# Tickets, readiness and reporting

Read when: writing, releasing or reporting on a ticket. Index: [agent-reference.md](../agent-reference.md).

## Readiness check

`python -m lifeos.sources.devtools.readiness issue-key LIFE-nnn` (or `issue-mcp FILE KEY` on an unmodified MCP read) refuses a ticket with an invalid key, no Done-when line, an unfinished `Blocks` predecessor, or an unchecked **Jim must do first** item. CI runs `python -m lifeos.sources.devtools.readiness repo` on the source index.

## Tickets and Notion

Epics go `Scoping → Ready → In Progress → Done`; every child carries one label (`ready`, `needs-prep` or `needs-jim`) and only `ready` tickets move to Agent Go. An experiment is one package ticket and PR (policy §7). Claude writes tickets; ChatGPT reviews them.

Notion views Jim arranged by hand are canon: never change columns, order, sort or filter unless a ticket names that view and change.

## Reporting

Counts only; say what you could not verify (real data, live runs). **Times for Jim: Central Time only** (labeled CT, 12-hour; never UTC, not even in brackets; convert log, API and cron times; take it from `python -m lifeos.platform.ct_stamp`).
