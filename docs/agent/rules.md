# Rules (each enforced by a test)

Read when: changing code. Index: [agent-reference.md](../agent-reference.md).

## Rules (each enforced by a test)

- Layers: platform imports nothing; OS packages import only platform; sources may import any OS.
- Public repo: never commit, post or log personal email addresses, full personal names, phone numbers, street or postal addresses, employer or salary details, resume or mailbox content, secrets, or Notion page and database IDs (code, tests, commits, PRs, issues, logs, errors); use example.com and invented names; output is counts and fixed codes (full rule: docs/PRIVACY.md). On a leak: stop, open a removal PR, tell Jim.
- No sending or deleting mail or events (tests forbid DELETE, /send, sendMail, /forward, permanentDelete); moves and writes are read back.
- Fail closed: a full result or an error, never partial. Dry run is the default; writes need live.
- Isolated jobs (Interview, Jira, Outlook) blank every workflow-level secret they do not use.
- Keep diffs small. No new framework or dependency without asking. Stop and report on a schema change.
- **Net size.** A ticket that adds code states the lines it expects to add and remove. The PR's Net size section pastes `python -m lifeos.platform.net_size`; with lifeos/ net above zero it says what is removed or why nothing can be (LIFE-625).
