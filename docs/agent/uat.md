# Close-out, UAT tickets and waiting

Read when: you merge, close a ticket, or have only a wait left. Index: [agent-reference.md](../agent-reference.md).

- Moving a ticket to Agent Go is the approval. Merge on same-head green CI, make it live, prove it on its first run or a synthetic check, then move the ticket to Done yourself; Jim reopens it or files a Bug.
- A build ticket closes when merged, live and first-proved. <!-- rule:build-done -->
- Any check that only waits (natural runs, a 24-hour or 7-day soak, a scheduled time, Jim's Human UAT) becomes its own Task under the Bug Epic LIFE-615 titled `UAT for LIFE-nnn: <what is checked> (not before <time> CT)`. It carries label `uat` plus exactly one of `ready` or `needs-jim`, Component and Fix Version copied, status Agent Go, and the build ticket, Executing agent, Verifier, Not before (CT), Check steps, Done when and "If it fails: file a Bug under LIFE-615". Comment its key on the build ticket. <!-- rule:uat-ticket -->
- Anything only Jim can do belongs in the ticket's **Jim must do first** section before release.
- **Never idle on a clock.** A predecessor whose change is merged and live counts as started-through for its successors. When the only thing left on it is a wait (natural runs, 24-hour receipts, seven-day trials, Jim's UAT), build and prove the successor now, and move the successor to Done only after the predecessor is Done. <!-- rule:never-idle -->
- A ticket that only waits is a UAT ticket, not your session; a successor starts once its predecessor is Done. <!-- rule:waiting-ticket -->
- When nothing is buildable, end with one table: each open ticket, what it waits on, and when.
