# Assistant instructions: the paste blocks (LIFE-1143)

A **paste block** is the plain text Jim pastes once into an app's own instructions field, because that app has no API for it: Claude (Settings, Profile, personal preferences, and each Project's instructions), ChatGPT (Customize ChatGPT, custom instructions), Muse and Duet (their instructions or system-prompt field). Nothing is deployed for them; the repo copy below is the master, and a changed block is pasted again. Hermes roles are deployed from `hermes/roles/*/SOUL.md` by `hermes/deploy_roles.sh`.

## Shared block: Claude, ChatGPT, Muse, Duet

Pasted once, never edited again: it holds no rule text, so a rule change needs no re-paste. The rules live in `lifeos/platform/assistant_rules.md` (the gateway sends them to every client at connect) and in the Notion page titled LIFE OS — Agent Bootstrap. The block names both by title, so no private Notion ID is published.

```text
LIFE OS: follow the current LIFE OS rules, not a copy. At the start of a task, read the rules the lifeos-buzz connector sent you (its instructions), and the Notion page titled "LIFE OS — Agent Bootstrap" (LIFE OS, Product & Development; not the registry row titled just Agent Bootstrap). If neither can be read, say "unknown" and name the missing source; never guess and never use an older copy of the rules. Sign only what you post to a shared place others read with your own name on its last line (— Claude, — ChatGPT, — Muse or — Duet); never sign replies to me in chat.
```

**Claude account preferences (Claude Chat, Claude Code and Duet share this field; Jim, Dec 4 2026).** The field says Jim assigns each Claude its identity, so its signing sentence is not the list above. Pasted and proved on Duet (a fresh task quoted it word for word and also held the connector rules). Updated Dec 4 2026 with a first-call sentence; a fresh Claude Chat then called the gateway first and quoted the tool-order line exactly, which removes the cold-start limit:

```text
LIFE OS: follow the current LIFE OS rules, not a copy. The rules load only after your first call to the lifeos-buzz connector, so at the start of every task, before answering, call its buzz_capabilities tool first. Then read the rules the connector sent you (its instructions), and the Notion page titled "LIFE OS — Agent Bootstrap" (LIFE OS, Product & Development; not the registry row titled just Agent Bootstrap). If neither can be read, say "unknown" and name the missing source; never guess and never use an older copy of the rules. Sign only what you post to a shared place others read (Jira, Buzz, Notion, a PR, any record) with your own name on its last line. I will give you an identity depending on whether you're Claude Chat Web, Claude Code, etc. Never sign replies to me in chat.
```

**ChatGPT (Customize ChatGPT, custom instructions; Jim, Dec 4 2026).** ChatGPT's connector does not surface the gateway's connect `instructions`, so its block reads the rules file through the governed `source_read`. Pasted over the old LIFE OS block only (the BUZZ/ORCA communication standard that follows it in that field stays), and proved in a fresh chat: it quoted the "Sources and tool order" line from `lifeos/platform/assistant_rules.md` with `complete: true`, said "unknown" for an unavailable source and signed `— ChatGPT`.

```text
LIFE OS: follow the current LIFE OS rules, not a copy. At the start of a task, read the current rules with buzz_read source_read (source github, path lifeos/platform/assistant_rules.md) and the Notion page titled "LIFE OS — Agent Bootstrap" (LIFE OS, Product & Development; not the registry row titled just Agent Bootstrap). If either cannot be read, or the read is not marked complete, say "unknown" and name the missing source; never guess and never use an older copy of the rules. Sign only what you post to a shared place others read with your own name on its last line (— ChatGPT); never sign replies to me in chat.
```

Muse's Buzz client now keeps the connect `instructions`, so Muse's `SOUL.md` holds only the pointer block (Jim, Dec 4 2026).

The rules carry the memory, canonical-source, consent, protected-change and unknown-source requirements (rules 1 to 8) and the goals path. Tool order has one authority, AGENTS.md (Tool order): built-in tools, then connectors installed in the client, then the gateway; Muse and Duet use their native Calendar and Todoist connectors (Jim, Nov 29 2026).

Per-client retrieval (LIFE-1143): a client without the lifeos-buzz connector, or without Notion access, gets "unknown" from the block above, and keeps its existing instructions until the owner step in the LIFE-1143 receipt.

## OpenClaw role text (LIFE-1145)

The authored home of the OpenClaw `main` role is one Notion page, "OpenClaw role: AGENTS.md (main)", in Central Assistant Configuration. The page holds exactly one fenced block and the block is the file `/home/ubuntu/.openclaw/workspace/AGENTS.md` on lifeos-edge-01. Only `main` is rendered; `fit`, `fit2`, `fit3` and the SOUL.md, USER.md and IDENTITY.md files are not.

Render with the one existing tool, `hermes/deploy_roles.sh --target openclaw`: read the page with `buzz_read source_read` (it must say `complete: true`), save the text to a file, and pass that file with `--page-text` and the read's `content_sha256` with `--sha`. It refuses a text that does not match the hash, a page that is not one fenced block, more than 19,000 characters (OpenClaw's loader cuts a bootstrap file at 20,000, `agents.defaults.bootstrapMaxChars`), and anything that looks like a secret. The default is a dry run that prints current and page hashes; `--apply` writes a timestamped `AGENTS.md.bak-life1145-<UTC>` beside the file, installs with the file's own owner and mode, reads it back and prints the rollback line. It restarts nothing; a new OpenClaw session reads the file, and a restart is Jim's separate decision.

Rollback: `cp -p` the printed backup over the file, or read the page at its earlier revision with `source_read as_of_revision`, or revert the PR. Skill adapters: `python -m lifeos.platform.skill_adapters --out DIR` writes one thin `SKILL.md` per shared skill in `skills.json` (trigger and the one gateway call, no logic; `skills.json` is unchanged). OpenClaw loads them from `<workspace>/skills` at session start, and they are visible only when `agents.entries.main.skills` names them; that is one `openclaw config set` (never a hand edit) with a backup and before/after hashes.

## Hermes role text (LIFE-1144)

The authored home of the four Hermes role texts is four Notion pages in Central Assistant Configuration: "Hermes role: SOUL.md (main)", "(claude-hermes)", "(librarian)" and "(writer)". Each page holds exactly one fenced block, and the block is that role's `SOUL.md` text only; `hermes/roles/STYLE.md` is still appended by the script. The repo files `hermes/roles/*/SOUL.md` are migration seeds, the page text matched them byte for byte on Dec 14 2026 (`content_sha256` equal), and they stop being authoritative once Jim accepts the cutover.

Render with the one existing tool, `hermes/deploy_roles.sh --notion-dir DIR` (on Oracle, with root): read each page with `buzz_read source_read` (it must say `complete: true`), save the text as `DIR/<role>.txt` and the read's `content_sha256` as `DIR/<role>.sha`, for all four roles. It refuses a role whose text does not match its hash, a page that is not exactly one fenced block, a missing role (all four or none), a file over 8,192 bytes including STYLE.md, and anything that looks like a secret. Without `--apply` it is a dry run that prints current and rendered hashes; `--apply` backs up into `/root/hermes-roles-<CT>/`, installs 0600 `hermes:hermes`, reads each back and prints the `cp -p` rollback lines. It restarts nothing; Hermes reads a role file when a session starts. Rollback: those `cp -p` lines, or `source_read as_of_revision`, or revert the PR.

Hermes skill adapters (LIFE-1330, roadmap step 8): `python -m lifeos.platform.skill_adapters --target hermes --out DIR` writes the same four thin `SKILL.md` files as OpenClaw's, naming the gateway tool the Hermes way (`mcp__lifeos_buzz__buzz_read`); `skills.json` is read, never changed, and no skill logic is copied. `hermes/deploy_roles.sh --target hermes-skills --skills-dir DIR` puts them at `<home>/skills/<id>/SKILL.md` in the main Hermes home and the claude-hermes, librarian and writer profiles (16 files). It is a dry run by default; `--apply` backs up any file it replaces into `/root/hermes-roles-<CT>/`, installs 0600 `hermes:hermes` (folders 0700), reads each back, prints a rollback line per file and restarts nothing. Hermes rebuilds its own `.skills_prompt_snapshot.json` when it sees the new files; nothing writes that file by hand. Rollback: the printed lines (a `cp -p` back, or removing the one folder this added), or revert the PR.
