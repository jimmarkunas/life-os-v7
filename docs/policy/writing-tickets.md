# Writing tickets (policy section 7)

The full section 7 of the [Development Policy](../life-os-development-policy.md), moved unchanged; the two paragraphs that were already here follow it. These headings are guidance: only `Access needed` is checked before Agent Go (LIFE-1334).

The field list is [`docs/jira/issue-schema.v1.json`](jira/issue-schema.v1.json). A ticket can be pasted into Claude Code and built with no questions:

- **Statement:** a Story as `As a [user], I want [capability], so that [benefit].`, or a Task or Bug as one bounded outcome.
- **Before-state and exact targets:** files, pages, fields, numbers.
- **Done when:** one `Given … when … then …` line, or one bullet, per behavior. A tick without cited proof is not Done.
- **Jim must do first:** see §4.
- **Not in scope.**
- **Who verifies,** by reading or clicking, never by running commands.
- **Access needed:** each grant, write right or tick permission with Jim's approval comment id, or `none` (the release gate refuses it missing).
- **Live proof** at close: `Release:`, `Time:`, `Event:` on the running system (the Done gate refuses it missing).

Keep the description under 4,000 characters; one ticket is one PR. Reference secrets by identifier only. Link the Notion requirement instead of copying it. The description beats comments: a scope change is an edit to the description, never a comment alone.

**Replacing cancelled work, and new or changed UI:** [`policy/writing-tickets.md`](policy/writing-tickets.md). **Scoping (Jim, Nov 29 2026):** list first, concise actionable tickets, edit never recreate, one review round: [`policy/scoping-discipline.md`](policy/scoping-discipline.md).

**Hierarchy:** LIFE Epic → Task → Sub-task.
- Every ticket sits under an epic; Bugs go under LIFE-615.
- Every ticket has exactly one Component (its owning OS) and the matching Fix Version `<component> X.Y.Z`. These are filled automatically (LIFE-741). Agents never invent releases.
- Done and Cancelled issues keep their parents.

**Epic lifecycle (Jim, Nov 21, 2026):** `Scoping → Ready → In Progress → Done`. A new outcome starts as a LIFE Epic in Scoping; Claude writes, ChatGPT reviews its children, each with one label (`ready`, `needs-prep`, `needs-jim`). Only `ready` tickets move to Agent Go. Discovery answers are read back before the next question: [detail](policy/scoping-discipline.md).
- **New Epics and experiments (Jim, Nov 27, 2026):** an experimental outcome is one package Task and PR (candidate POCs, integrated proof, conditional promotion), not research then verdict tickets; research-only requests keep those: [detail](policy/integrated-delivery.md).

---

Moved here from `docs/life-os-development-policy.md` section 7 with no change in meaning. Read it when a ticket replaces cancelled work or changes UI.

**Reuse, never redo:** a ticket that replaces cancelled work reads the old tickets' comments, PRs and data first. Its Before section cites what already exists (merged PRs, live data, stored identifiers, Done evidence) and its steps resume from there.

**UI first:** for new or changed UI, show the smallest working preview in the real surface (with synthetic data where live data is not authorized), and get Jim's acceptance before expanding the backend. For changed results in an existing UI, show current versus intended output. A UI-free change names its downstream outcome and proof.
