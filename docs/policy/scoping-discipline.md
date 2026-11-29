# Scoping discipline (policy section 7)

Jim, Nov 29 2026: scoping was spinning (about 290 tickets in nine days, three of nine new tickets cancelled within the hour, review loops). Five rules, one owner each.

## 1. List first, tickets second

An Epic in Scoping gets one scoping list before any child exists: a table of at most 7 rows, one line each (title, outcome, whether it needs a Jim yes), posted as one Epic comment by the Claude agent that owns the scoping. Jim's chat yes naming rows (`yes 1 3 4`) authorizes creating exactly those tickets. No child is created before that yes.

## 2. Ticket budget

At most 7 children of one Epic are open (not Done or Cancelled) at once; an eighth needs Jim's yes. A ticket cancelled within 24 hours of its creation counts against its author in the Epic comment. One scoping author per Epic, claimed in Concord; others do not scope the same Epic in parallel.

## 3. Edit, never cancel and recreate

A scope fix is an edit to the existing ticket's description (and title). Cancel only when the outcome is dropped, with one reason line. Never open a replacement for an unreleased ticket. After Jim says `release`, a description edit needs his OK: say what changed in one comment and wait for the yes.

## 4. One review round

ChatGPT reviews each child once, against `docs/jira/review-checklist.md` and the release gate, and lists blocking defects only. A defect is a failed checklist item or gate check. `UNVERIFIED` is not a defect when the ticket has a pre-made default or a dry-run line (section 12). The author fixes the listed defects in one edit. A second round covers only those defects. If one is still contested, one question goes to Jim (chat, with a one-line Agent Inbox item), never a third round. Buzz threads are discussion, not a work queue: two rounds, then the question to Jim.

## 5. Short tickets

The description holds Outcome, Before (cited), Steps with targets, Done when, Jim must do first, Not in scope, rollback and verifier. Evidence, logs, long rationale and review notes go in one comment or the Epic's Notion page, linked from the ticket. Aim for under 2,000 characters; the hard limit stays 4,000 (section 7).

Enforcement today is this text and the review checklist; the release gate is unchanged.
