# Locked architecture (policy section 8)

The full section 8 of the [Development Policy](../life-os-development-policy.md), moved unchanged.

LIFE OS is one platform with one live implementation per behavior. Flows read as `Acquire → Normalize → Decide → Persist → Present`.
- No framework, dispatcher, adapter layer or shared abstraction for a single consumer; a shared primitive needs two real consumers.
- No second scheduler service, orchestrator, datastore or source of truth without Jim.
- When a replacement works, remove the old path in the same change. Git is the archive.

GitHub Actions in this repository are the only scheduled executor, and the Production Contract approves each schedule. Each scheduled workload has:
- one owner and exactly one writer per target;
- declared dependencies, a provider budget, bounded retries and idempotency;
- a checkpoint with missed- and duplicate-run recovery;
- complete, degraded and incomplete receipts, and a rollback.

V7 must run with ChatGPT unavailable (D54). OpenClaw and Hermes run on the Oracle VM; Mac apps are thin clients. **Oracle access:** agents use `ssh opc@lifeos-edge-01`; `sudo -u ubuntu` reads are read-only; root only for a step the ticket approves; nothing else changes.

**Debug in order:** `trigger → runtime started → code ran → source reached → state persisted → read back`.
- One retry per failure boundary; a second failure stops for diagnosis.
- Two cycles or ten minutes on a simple operation: challenge the design.
- Prefer subtraction.

A Notion view Jim has arranged by hand is canon. Agents never change a view's columns, order, sort or filter unless a ticket names that view and the change.

A request that breaks these rules stops with `ARCHITECTURAL DRIFT DETECTED — NO MUTATION`.
