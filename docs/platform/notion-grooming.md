# Notion grooming scanner (LIFE-1162)

`lifeos/platform/notion/notion_grooming.py` turns the credential scanner's metadata-only manifest into exceptions for Jim. It is deterministic and uses no LLM. It is read-only on Notion. Its only write is one Agent Inbox item per Central date (key `notion-grooming-<date>`, from `notion-grooming`), sent through `inbox_send.deliver`, the send_to_jim path, with no new token.

**Status:** live on Oracle. One systemd timer runs it daily at 9:23 PM CT (V8 Production Contract, platform part, "Notion grooming scan"; Jim, Dec 4 2026). Package and installer: `lifeos/edge/notion_grooming/`.

## What it flags (most serious first)

| Check | Rule |
| --- | --- |
| credential | the page has credential-shaped text (category and place only, never the value) |
| read_incomplete | the page body or a database's rows could not be read completely |
| size_critical / size_remediation / size_review | over 100k / over 30k / 20-30k characters (Jim, Nov 30 2026); never truncated. size_review is counted every run but never put in the daily item (policy `not_queued`) |
| broken_link | a link_to_page or @page mention points at a trashed or archived page |
| duplicate_title, untitled | standalone pages only; database rows and the pages a split leaves ("01 — Section", "R1 section 01", "Continuation 02", "Organization receipt") repeat titles by design. Only same-name pages under the **same parent** are duplicates (Jim, Dec 4 2026: "Same parent only"); a name reused under another parent, such as a "Graphics" folder in each project or one receipt category per tax year, is by design. A candidate whose title was fingerprinted before titles were read once is re-read once and saved. A standalone page with no title fingerprint yet has its title read (up to 2,000 a run, page metadata only); coverage reports `standalone_pages_not_compared_for_duplicates` until none are left |
| stale_candidate | only under a freshness policy (`NOTION_GROOMING_POLICY`, `{"freshness": {page id: days}}`); age alone proves nothing |

Every run summary lists `not_checked`: full width (not in the public API), descriptions, supersession and canonical authority (these need the registry), archive candidates and attachments.

## Run

- `python -m lifeos.platform.notion.notion_grooming --manifest FILE` judges a saved manifest. It makes zero Notion reads and writes nothing.
- With no `--manifest`, it first runs the incremental credential scan (`NOTION_SCAN_TOKEN_*`, `NOTION_AUDIT_STATE`, optional `NOTION_AUDIT_MANIFEST`). A page recorded before title fingerprints existed is read once more. Only pages edited since the last complete run are read again, but the whole trash list is fetched every run (metadata only), because trashing a page does not change its last-edited time. A page restored from the trash without being edited stays marked trashed until it is next edited or a `--full` run. A trashed database is listed but its rows are not queried (Notion refuses them). A page that could not be read last time is read again on the next run, edited or not. A page nested in a block (toggle, column, callout) is linked to the page that block sits in, read once and saved, so protection above it applies.
- `--titles` reads the live titles of the listed rows only, after the credential filter. `--live` writes the item, using `NOTION_API_TOKEN` (the Agent Inbox writer) and `NOTION_GROOMING_STATE`.

## Safety

- **Fails closed.** A failed or incomplete search writes nothing and exits 2.
- **No duplicates.** Each flag is shown once. Fingerprints are kept only after a successful write. A rerun the same day updates the same item. A day with nothing new writes nothing. A backlog shows the 29 most serious flags a day.
- **Rollback.** Delete `NOTION_GROOMING_STATE` to show everything again, or archive the day's item. Notion pages are never changed.

## Dry run, Dec 3 2026

Against the Dec 1 manifest on Oracle: 19,077 pages (14,364 live), 728 flags (29 credential, 17 incomplete reads, 52 critical, 190 over 30k, 440 at 20-30k). It took 0.25 s and 51 MB, with 0 Notion calls and 0 LLM tokens.

## Creative writing (Jim, Dec 3 2026)

Creative and novel-length writing is organized by chapter, and a chapter is the smallest unit: it is never split into smaller pieces, whatever its size. The scan policy lists the creative roots (`creative`, today the Writing page in LIFE OS). Pages under them are not size-checked; every other check still applies. A creative work that was split below chapter level is reorganized back to whole chapters.
