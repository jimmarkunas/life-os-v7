# One-time setup (you do this; values cannot be copied between repos)

GitHub never reveals secret values, so they must be pasted again. Variables *can* be copied.

## Secrets (repo Settings -> Secrets and variables -> Actions -> Secrets)
Step 1 needs only the first three. The rest are needed by later steps.

| Secret | Needed by |
|---|---|
| `GMAIL_OAUTH_CLIENT_ID`, `GMAIL_OAUTH_CLIENT_SECRET`, `GMAIL_OAUTH_REFRESH_TOKEN` | step 1 (sweep) |
| `NOTION_API_TOKEN`, `NOTION_JOB_LEDGER_DATA_SOURCE_ID` | step 6 |
| `LIFEOS_ACQ_SSH_PRIVATE_KEY`, `LIFEOS_ACQ_DB_PASSWORD` | step 2 |
| `JOBRIGHT_EMAIL`, `JOBRIGHT_PASSWORD` | step 7 only |

The Gmail refresh token must include the `gmail.modify` scope (the retired system's did).

## Hostinger settings (also SECRETS, not variables)
GitHub variables are **not masked in logs**, and this repo is public, so every Hostinger setting is a secret:
`LIFEOS_ACQ_SSH_HOST`, `LIFEOS_ACQ_SSH_PORT`, `LIFEOS_ACQ_SSH_USER`, `LIFEOS_ACQ_SSH_KNOWN_HOSTS`,
`LIFEOS_ACQ_DB_NAME`, `LIFEOS_ACQ_DB_USER` (plus `LIFEOS_ACQ_SSH_PRIVATE_KEY` and `LIFEOS_ACQ_DB_PASSWORD` above).
The DB host/port are constants in code (loopback through the tunnel).

Add each one at a time in the repo's Settings -> Secrets and variables -> Actions -> Secrets, or with
`gh secret set NAME --repo OWNER/life-os-v7` (paste the value at the prompt; never commit it).

## Turn it on
1. Actions -> hourly -> Run workflow (live = **false**) -> read the dry-run counts.
2. Run again with live = **true**. Re-run: it must report 0 moved.
3. Set repo variable `V7_LIVE` = `true` so the hourly schedule is live.

## Outside timer: the Oracle ticker (LIFE-330, replaces cron-job.org / D31) - because GitHub drops scheduled runs
Two systemd timers on `lifeos-edge-01` (code: `lifeos/edge/ticker`): `lifeos-ticker-tick` starts the hourly pipeline at minute 17 (the same call cron-job.org made, but cron-job.org fired at :00, not :17: while both ran, the :17 tick was cancelled by the 50-minute gate, so delete the cron-job.org job before judging the tick),
and `lifeos-ticker-watch` runs the watchdog's incident checks at :05 :20 :35 :50 (the GitHub watchdog keeps the daily check-in). GitHub's own crons stay as the backup.
1. GitHub -> Settings -> Developer settings -> Personal access tokens -> Fine-grained tokens -> Generate. Resource owner: you. Repository access: **Only select repositories -> life-os-v7**.
   Permissions: **Actions: Read and write**, **Issues: Read and write**, **Variables: Read-only** (nothing else). Expiration: 1 year (put a reminder in your calendar).
2. From your Mac, in an up-to-date checkout of life-os-v7 (copies only the ticker and the eight watchdog modules it runs):
   `tar czf - lifeos/edge/ticker lifeos/platform/{gate/gate,alerts,alert_registry,alert_settings,redact,drift,health,release_proof}.py | ssh opc@lifeos-edge-01 "rm -rf /tmp/lifeos-ticker-src && mkdir /tmp/lifeos-ticker-src && tar xzf - -C /tmp/lifeos-ticker-src && sudo bash /tmp/lifeos-ticker-src/lifeos/edge/ticker/oracle/install-ticker.sh install /tmp/lifeos-ticker-src"`
3. Store the two credentials (pasted into the pipe, never typed on a command line): `pbpaste | ssh opc@lifeos-edge-01 "sudo bash /opt/lifeos-ticker/install-ticker.sh credential github"`
   with the token on the clipboard, then the same with `credential ntfy` and the phone topic on the clipboard.
4. `ssh opc@lifeos-edge-01 "sudo bash /opt/lifeos-ticker/install-ticker.sh dry"` must print `TICKER_DRY_OK`; then `run-now tick` must print `TICK_DISPATCHED`
   (a `tick` run appears in Actions; it cancels itself if another tick ran in the last 50 minutes, which is correct); then `run-now watch` prints `WATCH_DONE`.
5. `... install-ticker.sh enable`, and the next day `... install-ticker.sh verify` (all PASS).
6. Then delete the cron-job.org job and revoke its old token (GitHub -> Fine-grained tokens). Updating later: repeat step 2 (credentials and timers are kept).
`disable` stops both timers; `uninstall` removes the code and units; `forget` removes the two credentials.


## Phone alerts (D53)
1. Install the free **ntfy** app (iPhone or Android) and subscribe to your private topic name (Subscribe to topic; leave the server as ntfy.sh).
2. In GitHub: Settings > Secrets and variables > Actions > New repository secret: name `NTFY_TOPIC`, value = the same topic name. The name is the password: use a long random one and never commit it.
3. Test: Actions > watchdog > Run workflow > tick **Send a test push**. Your phone should buzz within seconds.

## Jira (D54)

### Sprint lifecycle — 7- and 14-day schedules
V7's existing scheduled Jira rollover follows each board's **Jira start/end dates**. A Monday-to-Sunday sprint of 7 days keeps its weekly cadence; one of 14 days uses the existing two-week cadence (including daylight-saving transitions). V7 reuses precisely one next scheduled sprint, moves unfinished issues only after preflight, verifies carry-forward before close, closes the old sprint, starts the next sprint, and verifies the board has exactly one active sprint. It never creates a new 14-day sprint beyond the pre-planned roadmap. Other durations, missing/overlapping future sprints, and ambiguous active states fail closed.

For a new board, add its `PROJECTKEY:boardid` entry to the existing **JIRA_BOARDS GitHub Actions secret** (no new scheduler or workflow). Use `:readonly` until its initial sprint state, issue carry policy and roadmap have been reviewed. When there is no prior expired sprint, V7 can activate exactly one current `future` sprint at its scheduled start. If an expired sprint is still `future` alongside an already-due subsequent sprint, V7 **does not silently activate the latter or move the former's work**. Reconcile the expired sprint and its unfinished work explicitly in Jira first, then remove `:readonly` to opt the board into automatic rollover. Preserve Jira as the scheduling authority and do not edit or create future sprint dates from code.

**Validation:** run the existing `domains.yml` manual Jira `rollover` mode with `live` unticked (dry-run and no Jira writes). Check the expected existing sprint IDs, issue counts, and status, then enable only after review. The next scheduled V7 tick performs the same fail-closed operation. The retired ChatGPT LIFE OS Daily Runs and older workflows of the retired system must not be re-enabled.

Add these four as Actions **secrets** (never variables: this repo is public): `JIRA_BASE_URL` (your Atlassian site address, https://...), `JIRA_EMAIL`, `JIRA_API_TOKEN` (a Jira API token for that account), and `JIRA_BOARDS` (comma-separated `PROJECTKEY:boardid`; add `:all` after a board id to triage every non-Epic item, e.g. `AAA:5,BBB:38:all`; add `:readonly` for a team board you want in the report but not rolled over automatically, e.g. `CCC:60:readonly`). Boards may share a filter: V7 picks each project's own sprint by its name starting with the project key, and carries every unfinished item in a closing sprint forward whichever project it belongs to. Then run the workflow by hand with `jira_snapshot` or `jira_rollover` ticked and **Actually move mail** unticked: both are read-only dry runs and print counts only.

### Jira card in the Daily Report (Phase B)

V7 owns exactly one block on the Daily Report page: the **JIRA Execution** callout. Create a separate Notion integration for the card (name it e.g. "LIFE OS Jira Card") with Read, Update and Insert content capabilities, share only the Daily Report page with it, and add its token as secret `NOTION_JIRA_TOKEN` (the Interview integration stays insert-only and is not used). Add Actions secrets `JIRA_CARD_BLOCK_ID` (that callout's block id), optional `JIRA_CARD_PROJECTS` (comma-separated project keys to show; default the first board) and `JIRA_SITE_URL` (your Atlassian site address, for ticket links). The card is rendered only from the saved snapshot, so run `jira: report` (snapshot then card) with **Actually move mail** ticked to write it; without the tick it reads and checks only. The callout must open with a "JIRA Execution" heading; V7 refuses to touch anything else. Retire any other automation that writes the same callout.

GTV action: add secret `JIRA_GTV_EPIC` (the GTV epic's ticket key, which must belong to the first card project) and optionally `JIRA_GTV_CONTEXT_URL` (the GTV Notion page, shown as a link). The card then shows one unfinished, unblocked action from work under that epic: it stays until done or blocked, otherwise Jira priority, then earliest due date, then Jira rank. With no valid ticket it shows "Create Jira \u2014 define the next GTV action \u00b7 Needs Jira".

Scheduled rollover: every scheduled or tick run checks each non-`:readonly` board; once its sprint has ended and it is Monday midnight (America/Chicago) or later it carries unfinished work forward, closes the old sprint, starts the next and reads each step back. It writes only when the run is live. To stop V7 rolling a board over, add `:readonly` to that board's entry in `JIRA_BOARDS`.

### Outlook (Phase C)

Register one Azure app that signs in both mailboxes (steps are given one at a time in the PR conversation), then add the secret `OUTLOOK_CLIENT_ID` (the app's Application (client) ID). Sign each mailbox in once with the **outlook** workflow: action `auth`, account `personal` or `work`, **live** ticked. The run prints a short code and a Microsoft web address; open the address, enter the code, sign in. The refresh token is saved to the private database, not to a secret. Check with action `probe` (read-only; counts of recent and unread inbox messages per account, by position).

### Outlook calendar to Google (Phase D)

1. In Google Cloud: enable the Google Calendar API, create a service account, create a JSON key.
2. In Google Calendar open your calendar's settings, **Share with specific people**, add the service account's email with **Make changes to events**, and copy the **Calendar ID** (Integrate calendar; for your main calendar it is your own address).
3. Add Actions secrets `GCAL_SERVICE_ACCOUNT_JSON` (the whole key file) and `GCAL_CALENDAR_ID`.
4. Run the **calendar** workflow with **live** unticked first (counts only), then ticked. `CALENDAR_ACCOUNTS` (optional, comma-separated labels, default `personal`) chooses which signed-in mailboxes to add.

### Bills snapshot (read-only Notion)

1. Create a separate Notion integration with read-only access and share only the Bill Tracker data source with it.
2. Add the integration token as the Actions secret `NOTION_BILLS_TOKEN`.
3. Add the Bill Tracker data source ID as the Actions secret `NOTION_BILLS_DATA_SOURCE_ID`.
4. Run the **bills** workflow with **Save snapshot** unticked first; it reads every page and prints counts only. Tick it to save the complete snapshot to the private database.

### Calendar callout

1. Create a callout headed exactly **Calendar** on the Daily Report page.
2. Copy its block ID into the Actions secret `CALENDAR_CARD_BLOCK_ID`; the card reuses the existing `NOTION_JIRA_TOKEN` Daily Report integration.
3. Stop the ChatGPT task from writing the **Calendar** callout; V7 is its sole owner, following the JIRA Execution ownership rule.
4. Add the existing JIRA Execution callout block ID as the Actions secret `JIRA_CARD_BLOCK_ID`; V7 checks it remains unchanged when refreshing Calendar.

### Bills card (the "Bills: This Week" callout)

1. The callout is the existing **Bills: This Week** callout on the Daily LIFE OS Report: its first child must be the heading "Bills: This Week". Copy the callout's block link (the callout itself, not the heading) and put its block ID into the Actions secret `BILLS_CARD_BLOCK_ID`. The card reuses `NOTION_JIRA_TOKEN`, `CALENDAR_CARD_BLOCK_ID` and `JIRA_CARD_BLOCK_ID`; no new integration.
2. Stop any other writer from editing that callout; V7 is the sole owner of its text. The callout keeps its linked Bills table (that is where Paid is ticked): V7 writes one summary line under the heading and never removes or edits the table. Filter the table by relative dates (for example Due Date on or before today plus 7 days), never by fixed dates.
3. Until `BILLS_CARD_BLOCK_ID` exists the stage reports `not_configured` and changes nothing.

### Amazon card (the "Amazon Orders" callout)

1. The callout is the existing **Amazon Orders** callout on the Daily LIFE OS Report (first child: the heading "Amazon Orders"). In Notion, hover the callout's left edge, click the six-dot handle, choose Copy link to block, and put the block ID at the end of the link (32 characters) into the Actions secret `AMAZON_CARD_BLOCK_ID`.
2. The card reuses `NOTION_AMAZON_TOKEN` and `NOTION_AMAZON_DATA_SOURCE_ID` (to read orders), `NOTION_JIRA_TOKEN` (to write the Daily Report) and the Calendar, JIRA and Bills block IDs. No new integration.
3. Until `AMAZON_CARD_BLOCK_ID` exists the stage reports `not_configured` and changes nothing. V7 owns the callout's plain text only; any table or other block you add inside it is left alone.

### Amazon Orders

1. Create a separate Notion integration with Read, Update and Insert content access, and share only the existing Amazon Orders data source with it.
2. Add its token as the Actions secret `NOTION_AMAZON_TOKEN`.
3. Add the existing Amazon Orders data source ID as the Actions secret `NOTION_AMAZON_DATA_SOURCE_ID`.
4. The Amazon Orders stage uses the existing Gmail OAuth secrets; the documented `gmail.modify` scope permits adding the existing Amazon label and removing INBOX.

### Network inspector (NET-1a, read-only)

Measures the LinkedIn connections file by count before anything is stored. It writes nothing to Notion or the database and creates no table.

1. In Notion, open the page that holds the connections CSV (the "LI Connection Database & Integration" page has it attached), choose the three-dot menu, **Connections**, and add the Notion integration whose token is `NOTION_API_TOKEN` (the Jobs integration). This gives it read access to that page only.
2. Add the page's identifier as the Actions secret `NETWORK_HANDOFF_PAGE_ID` (it is an identifier, and this repository is public).
3. Run the **network-inspect** workflow (Actions, Run workflow). The log shows one line of counts: rows, blank and duplicate profile addresses, companies that are not employers, distinct employers, the file's export date and age. It never shows a name, company, address or link.
4. If a newer CSV is attached to the same page, the newest one is used. Only a file Notion itself hosts is read; an external link is refused.

## MegIBOW (D134)
No secret is required: the dashboard page and the MegIBOW Review data source ids are defaults in code (the block is found by its shape). Optional secrets: `MEGIBOW_EXCLUDED_DOMAINS` (comma-separated work/client domains that never count). The Notion integration behind `NOTION_JIRA_TOKEN` must be connected to the dashboard page and the review database. Two Hostinger tables are created on the first live run: `v7_megibow_weeks`, `v7_megibow_overrides`. Dry run: Actions > Domain jobs > Run workflow > MegIBOW, live unticked (counts only).

## Network import (D135)
Actions > network > Run workflow: stage `inspect` (counts of the attached file) or `import` (record it in the approved Hostinger tables). `import` is a dry run (counts only, no database connection) unless "Actually write" is ticked; the live run creates the three `v7_network_*` tables if missing, applies the file in chunks, and prints people/positions totals read back from the database. Running it again on the same file writes nothing.

## Recruiters (RECR-1.2)
Add the Actions secrets `NOTION_RECRUITERS_TOKEN` (the Notion integration shared with the Recruiters data source) and `NOTION_RECRUITERS_DATA_SOURCE_ID` (the data source id). The manual workflow `recruiters.yml` also uses the Gmail, Outlook and private database secrets that MegIBOW already uses. Run it dry first; tick `live` to write. Nothing is scheduled.

## Daily Command Center card (D175)
V7 writes the Daily Command Center callout on the Daily Report (the last card of every tick). Add the callout's block ID as a Bitwarden secret named `DCC_CARD_BLOCK_ID` in the LIFE OS GitHub Actions project (the `dcc` job loads it with the same runtime token as its other secrets; put its Bitwarden id in the loader step of `domains.yml`); the card reuses the existing `NOTION_JIRA_TOKEN` Daily Report integration and reads the other cards' block IDs that already exist. Its first child must be the heading "ChatGPT · Daily Command Center" (renaming it needs `router.DCC_REGION` changed too). Until the secret exists the stage reports `not_configured` and changes nothing. Before the first live run, remove the Command Center section from the ChatGPT task's instructions so only one writer remains. Manual run: `domains.yml` with the `dcc` input (dry run unless Actually write is ticked).

## Fit profile sync (one-time setup, Jim)
No Bitwarden change is needed: the job reads the same store credentials the other store jobs read.
1. Notion: an internal integration with **read access** only, shared with the one sync page ("Fit Profile Sync Block") and nothing else. Put its token in the repository secret `NOTION_FIT_SYNC_TOKEN`.
2. Repository variable `NOTION_FIT_SYNC_PAGE_ID` = the sync page's id.
3. Try it: dispatch `profile-sync` with live unticked and read the code in the log (`SYNC_WOULD_WRITE` means it found an approved, changed block); then dispatch it again with live ticked (`SYNC_WRITTEN`).
4. When ready for it to run after every successful tick, set the repository variable `FIT_PROFILE_SYNC=on`.
