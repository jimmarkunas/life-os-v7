# Scoping discipline (policy section 7)

Jim, Nov 29 2026: scoping was spinning (about 290 tickets in nine days, three of nine new tickets cancelled within the hour, review loops). The point is concise, actionable tickets, not a count. Five rules.

## 1. List first, tickets second

An Epic in Scoping gets one scoping list before any child exists: a table of one-line rows (title, outcome, whether it needs a Jim yes), posted as one Epic comment by the Claude agent that owns the scoping. Jim's chat yes naming rows (`yes 1 3 4`) authorizes creating exactly those tickets. No child is created before that yes.

## 2. One author

One scoping author per Epic, claimed in Concord; others do not scope the same Epic in parallel. A ticket cancelled within 24 hours of its creation is named, with its author and one reason line, in the Epic comment.

## 3. Edit, never cancel and recreate

A scope fix is an edit to the existing ticket's description (and title). Cancel only when the outcome is dropped, with one reason line. Never open a replacement for an unreleased ticket. After Jim says `release`, a description edit needs his OK: say what changed in one comment and wait for the yes.

## 4. One review round

ChatGPT reviews each child once, against `docs/jira/review-checklist.md` and the release gate, and lists blocking defects only. A defect is a failed checklist item or gate check. `UNVERIFIED` is not a defect when the ticket has a pre-made default or a dry-run line (section 12). The author fixes the listed defects in one edit. A second round covers only those defects. If one is still contested, one question goes to Jim (chat, with a one-line Agent Inbox item), never a third round. Buzz threads are discussion, not a work queue: two rounds, then the question to Jim.

## 5. Concise, actionable tickets

A ticket is actionable when an agent can build it from the ticket alone with no questions, and concise when nothing in it is history or process.
- **One outcome, one PR.** Split only into separately shippable outcomes. A discussion, a status report or a wait is not a ticket (waits are UAT checks).
- **Title:** one plain line naming the outcome.
- **Description, in this order:** Outcome (one sentence); Before (one or two cited lines); Steps with exact targets (files, pages, fields, numbers); Done when (Given, when, then); Jim must do first; Not in scope; rollback; verifier. Aim for under 2,000 characters; the hard limit stays 4,000 (section 7).
- **Not in the ticket:** review notes, history of earlier drafts, evidence dumps, plans, placeholders, open questions. Evidence and long rationale go in one comment or the Epic's Notion page, linked from the ticket. An open question is a pre-made default or one question to Jim.

Enforcement today is this text and the review checklist; the release gate is unchanged.
