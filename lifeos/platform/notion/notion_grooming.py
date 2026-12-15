"""Notion grooming scanner: deterministic and zero-LLM, read-only on Notion, its only write one Agent Inbox item a day.

It judges the credential scanner's metadata-only manifest (ids, parents, times, sizes, credential categories, title
fingerprints, page links, read gaps; never text) and flags credentials, oversized pages, broken page links, duplicate
or missing titles, incomplete reads and, under a freshness policy, stale-fact candidates. It changes no page.

    python -m lifeos.platform.notion.notion_grooming --manifest FILE   # judge a saved manifest: zero Notion reads
    python -m lifeos.platform.notion.notion_grooming                    # incremental scan first (NOTION_AUDIT_STATE)
    add --titles to read the live titles of the listed rows, --live to write the item

Each flag is shown once (NOTION_GROOMING_STATE keeps fingerprints only); key `notion-grooming-<CT date>`, so a rerun
the same day updates the item. An incomplete scan fails closed: nothing written, exit 2. No schedule; Jim starts runs.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from lifeos.platform.inbox import agent_inbox, inbox_send
from lifeos.platform.notion import notion_credential_audit as audit
from lifeos.platform.notion.notion_adapter import Client, NotionError
from lifeos.platform.clock import CT as CENTRAL_ZONE

CT = CENTRAL_ZONE
SENDER = "notion-grooming"
ROWS_MAX = 29  # the inbox table keeps 30 rows, one of them the header
DETAILS_MAX = 12000
TITLE_MAX = 60

# Characters (Jim, Nov 30 2026): under 10k preferred, 10-20k fine, 20-30k review, over 30k remediation, over 100k critical.
SIZE_BANDS = ((100_000, "size_critical"), (30_000, "size_remediation"), (20_000, "size_review"))

# Most serious first; the item lists flags in this order.
CHECKS = {
    "credential": "credential-shaped text ({detail}): move it to Bitwarden, then remove it from the page",
    "read_incomplete": "the scanner could not read all of it ({detail}): check access",
    "size_critical": "{detail} characters (over 100k, critical): split into indexed sections",
    "size_remediation": "{detail} characters (over 30k): split or summarise",
    "broken_link": "links to {detail} trashed or archived page(s)",
    "duplicate_title": "same title as {detail} other page(s): merge, or mark one as superseded",
    "untitled": "page has no title",
    "stale_candidate": "not edited for {detail} days (freshness policy): check its facts are still true",
    "size_review": "{detail} characters (20-30k): review",
}
NOT_CHECKED = {
    "full_width": "Notion's public API does not expose the full-width setting",
    "missing_description": "no description field is defined for pages yet",
    "supersession_and_canonical_authority": "needs the source registry (LIFE-1157/1158); not in the manifest",
    "archive_candidates": "needs an archive rule from Jim; age alone is not proof",
    "attachments": "attachment content is never downloaded",
}
FAIL_CLOSED = audit.INCOMPLETE
NOT_QUEUED = ("size_review",)  # counted every run, never put in the daily item (policy "not_queued" overrides)
REFRESH_MAX = 1000
# Standalone pages saved before titles were fingerprinted are never compared for duplicates until a scan re-reads them;
# each run reads up to this many of their titles (page metadata only), so the backlog drains over a few runs.
BACKFILL_MAX = 2000
BLOCK_READS_MAX = 2000  # block reads per run to find the page a block-nested page sits in  # title re-reads per run for duplicate candidates saved before titles were read once


def _section_keys() -> frozenset[str]:
    """Fingerprints of numbered section titles, so records saved before section pages were marked are recognised too.
    Titles were once read twice over ("01 — Section01 — Section"), so the doubled form is included."""
    names = []
    for n in range(200):
        for num in {f"{n:02d}", str(n)}:
            for dash in "—–-":
                names += [f"{num} {dash} section", f"{num} {dash} transcript section"]
            names += [f"r{r} section {num}" for r in range(1, 10)]
    names += [f"{name} — intact original" for name in names if name.startswith("r")]
    return frozenset(audit.title_digest(w) for name in names for w in (name, name + name))


SECTION_KEYS = _section_keys()
MAX_CALLS, MAX_SECONDS = 20_000, 1_200  # a daily run that would pass either stops and writes nothing


class GroomingError(RuntimeError):
    """Fixed failure codes only."""


@dataclass(frozen=True)
class Flag:
    page: str  # page or data-source id, dashes removed, lower case
    check: str
    detail: str

    @property
    def fingerprint(self) -> str:
        """Stable across runs; the detail is left out for sizes and ages so a page is not flagged again for growing."""
        detail = "" if self.check.startswith("size_") or self.check == "stale_candidate" else self.detail
        return hashlib.sha256(f"{self.page}|{self.check}|{detail}".encode()).hexdigest()[:20]

    def what(self) -> str:
        return CHECKS[self.check].format(detail=self.detail)


def _id(value: str) -> str:
    return str(value or "").replace("-", "").lower()


def _days(stamp: str, now: datetime) -> int | None:
    try:
        moment = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except ValueError:
        return None
    return (now - moment).days if moment.tzinfo else None


def _ancestors(pid: str, parents: dict[str, str]) -> list[str]:
    out, seen = [], set()
    while pid in parents and pid not in seen:
        seen.add(pid)
        pid = parents[pid]
        if pid:
            out.append(pid)
    return out


def evaluate(
    manifest: dict, now: datetime, policy: dict | None = None, missing_titles: list[str] | None = None
) -> tuple[list[Flag], dict]:
    """-> (flags, coverage) from a manifest. Pure: no Notion calls, no text. When `missing_titles` is a list, the ids
    of checked standalone pages that have no title fingerprint are appended to it."""
    if not isinstance(manifest, dict) or not isinstance(manifest.get("pages"), dict):
        raise GroomingError("manifest_invalid")
    pages = {_id(k): v for k, v in manifest["pages"].items() if isinstance(v, dict)}
    live = {k: v for k, v in pages.items() if not v.get("trashed") and not v.get("archived")}
    gone = {k for k, v in pages.items() if v.get("trashed") or v.get("archived")}
    parents = {k: _id(v.get("parent_page") or (v.get("parent") or ["", ""])[1]) for k, v in pages.items()}
    for source_id, source in (manifest.get("data_sources") or {}).items():  # a row's parent is its data source
        if isinstance(source, dict):
            parents.setdefault(_id(source_id), _id((source.get("parent") or ["", ""])[1]))
    freshness = {_id(k): int(v) for k, v in ((policy or {}).get("freshness") or {}).items()}
    protected = {_id(k) for k in ((policy or {}).get("protected") or {})}
    # Creative writing (Jim, Dec 3 2026): a chapter is the smallest unit and is never split further, so pages under a
    # creative root are not size-checked; every other check still applies.
    creative = {_id(k) for k in ((policy or {}).get("creative") or {})}
    accepted = {
        _id(k): set(v) for k, v in ((policy or {}).get("accepted") or {}).items() if isinstance(v, dict)
    }  # page -> checks Jim reviewed and accepted (recorded with his reason in the policy file)
    flags: list[Flag] = []
    titles: dict[tuple[str, str], list[str]] = {}
    without_title_key = standalone_without_title_key = held = sections = creative_pages = 0
    for pid, rec in live.items():
        categories = sorted({c for _, c in rec.get("findings") or []})
        if categories:  # credential holds show on every page, protected or not
            flags.append(Flag(pid, "credential", ", ".join(categories)))
        if protected and protected & {pid, *_ancestors(pid, parents)}:
            held += 1  # historical originals, automated-writer pages, Job Ledger: never judged for shape
            continue
        if rec.get("ok") is False:
            flags.append(Flag(pid, "read_incomplete", "page body"))
        chars = audit.chars_of(rec)
        if creative and creative & {pid, *_ancestors(pid, parents)}:
            creative_pages += 1
        else:
            for limit, check in SIZE_BANDS:
                if chars > limit:
                    flags.append(Flag(pid, check, f"{chars:,}"))
                    break
        broken = [link for link in rec.get("links") or [] if _id(link) in gone]
        if broken:
            flags.append(Flag(pid, "broken_link", str(len(broken))))
        standalone = (rec.get("parent") or [""])[0] in (
            "page_id",
            "workspace",
            "block_id",
        )  # database rows repeat titles by design
        if "title_key" not in rec:
            without_title_key += 1
            if standalone:
                standalone_without_title_key += 1
                if missing_titles is not None:
                    missing_titles.append(pid)
        elif not standalone:
            pass
        elif rec["title_key"] == "":
            flags.append(Flag(pid, "untitled", ""))
        elif rec["title_key"] == "section" or rec["title_key"] in SECTION_KEYS:
            sections += 1
        elif rec["title_key"] != "withheld":
            # Jim, Dec 4 2026: "Same parent only". A name reused under another parent (a "Graphics" folder in each
            # project, one receipt category per tax year) is by design; only same-name siblings are duplicates.
            titles.setdefault((parents.get(pid, ""), rec["title_key"]), []).append(pid)
        if freshness:
            limit = next((freshness[a] for a in [pid, *_ancestors(pid, parents)] if a in freshness), None)
            age = _days(rec.get("edited", ""), now)
            if limit is not None and age is not None and age > limit:
                flags.append(Flag(pid, "stale_candidate", str(age)))
    for same in titles.values():
        if len(same) > 1:
            flags += [Flag(pid, "duplicate_title", str(len(same) - 1)) for pid in same]
    for kind, ident in manifest.get("gaps") or []:
        if kind == "data_source_rows_incomplete":
            flags.append(Flag(_id(ident), "read_incomplete", "database rows"))
    kept = [f for f in flags if f.check not in accepted.get(_id(f.page), ())]
    skipped, flags = len(flags) - len(kept), kept
    order = list(CHECKS)
    flags.sort(key=lambda f: (order.index(f.check), f.page))
    coverage = {
        "pages_in_manifest": len(pages),
        "live_pages_checked": len(live),
        "trashed_or_archived_pages": len(gone),
        "data_sources": len(manifest.get("data_sources") or {}),
        "read_gaps": len(manifest.get("gaps") or []),
        "pages_without_title_fingerprint": without_title_key,
        "standalone_pages_not_compared_for_duplicates": standalone_without_title_key,
        "stale_check": "on" if freshness else "off: no freshness policy set",
        "not_checked": NOT_CHECKED,
        "protected_pages_skipped": held,
        "creative_pages_not_size_checked": creative_pages,
        "accepted_flags_skipped": skipped,
        "numbered_section_pages_not_compared": sections,
        "llm_tokens": 0,
    }
    return flags, coverage


def pick(flags: list[Flag], state: dict, today: str) -> tuple[list[Flag], int]:
    """-> (today's rows, open flags not yet shown). Rows already shown today stay; then the most serious unseen ones."""
    shown = state.get("shown") if isinstance(state.get("shown"), dict) else {}
    rows = [f for f in flags if shown.get(f.fingerprint) == today]
    fresh = [f for f in flags if f.fingerprint not in shown]
    room = max(0, ROWS_MAX - len(rows))
    return rows + fresh[:room], max(0, len(fresh) - room)


def _clean(text: str) -> str:
    one = " ".join(str(text or "").replace("|", "/").replace("[", "(").replace("]", ")").split())
    if not one or audit.scan_text(one, "title") or agent_inbox._SECRET.search(one) or agent_inbox._PERSONAL.search(one):
        return ""
    return one if len(one) <= TITLE_MAX else one[: TITLE_MAX - 1].rstrip() + "…"


def titles_for(client: Any, ids: list[str]) -> dict[str, str]:
    """Live titles of the listed pages only (one read each), credential-filtered; a failed read leaves the id."""
    out = {}
    for pid in ids:
        try:
            page = client.get_page(pid)
        except Exception:
            continue
        if isinstance(page, dict):
            name = _clean(audit.page_title(page))  # same title reading as the credential scanner
            if name and name != "[title unavailable]":
                out[pid] = name
    return out


def render(rows: list[Flag], more: int, open_total: int, now: datetime, names: dict[str, str] | None = None):
    """-> (subject, key, urgency, details) of the day's item."""
    day = now.astimezone(CT)
    names = names or {}
    serious = sum(1 for f in rows if f.check in ("credential", "size_critical"))
    lines = [
        f"{len(rows)} Notion page{'s' if len(rows) != 1 else ''} to look at today, {serious} serious. "
        "The scanner changed nothing; you decide each one."
    ]
    lines.append("| Page | What is wrong |")
    for f in rows:
        label = names.get(f.page) or f"page {f.page[:8]}"
        lines.append(f"| [{label}](https://www.notion.so/{f.page}) | {f.what()} |")
    lines.append("# Details")
    lines.append(
        f"{open_total} open flags in all; {more} more wait for later days. Each flag is shown once; no text was copied."
    )
    subject = f"Notion grooming {day.strftime('%a %b')} {day.day}"
    urgency = "Today" if serious else "This week"
    return subject, f"{SENDER}-{day.strftime('%Y-%m-%d')}", urgency, "\n".join(lines)


def load(path: str) -> dict:
    try:
        with open(path) as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def inbox_client(env) -> Client:
    """The existing Agent Inbox writer (the same integration as send_to_jim); no new token."""
    token = (env.get("NOTION_API_TOKEN") or "").strip()
    if not token:
        raise GroomingError("inbox_token_missing")
    return Client(
        {"NOTION_API_TOKEN": token, "NOTION_INBOX_VIEW_SOURCE": "0" * 32}, source_name="NOTION_INBOX_VIEW_SOURCE"
    )


def refresh_duplicate_titles(manifest: dict, reader: Any, now: datetime, policy: dict | None = None) -> dict[str, dict]:
    """Re-read the titles of duplicate-title candidates fingerprinted before titles were read once, so a split-piece
    name is recognised and a doubled title no longer hides or fakes a duplicate; then read the titles of standalone
    pages that have none yet, so every page is compared. -> {page id: new title fields}."""
    missing: list[str] = []
    flags, _ = evaluate(manifest, now, policy, missing_titles=missing)
    pages = {_id(k): k for k in manifest.get("pages") or {}}
    stale = []
    for f in flags:
        key = pages.get(_id(f.page))
        rec = manifest["pages"].get(key) if key else None
        if f.check == "duplicate_title" and isinstance(rec, dict) and rec.get("title_v") != audit.TITLE_VERSION:
            stale.append(key)
    unread = [pages[pid] for pid in missing if pid in pages]
    fresh: dict[str, dict] = {}
    for key in stale[:REFRESH_MAX] + unread[:BACKFILL_MAX]:
        try:
            page = reader.get_page(key)
        except Exception:
            continue  # unread: the page stays flagged as it was
        if isinstance(page, dict):
            fields = {"title_key": audit.title_key(audit.page_title(page)), "title_v": audit.TITLE_VERSION}
            manifest["pages"][key].update(fields)
            fresh[key] = fields
    return fresh


def resolve_block_parents(manifest: dict, reader: Any) -> dict[str, str]:
    """A page inside a toggle, column or callout has a block for a parent, which breaks the chain to its page (and to
    any protection above it). Walk each such block up to its page once and keep it as parent_page."""
    found: dict[str, str] = {}
    memo: dict[str, str] = {}
    reads = 0
    for key, rec in (manifest.get("pages") or {}).items():
        parent = rec.get("parent") if isinstance(rec, dict) else None
        if not parent or parent[0] != "block_id" or "parent_page" in rec:
            continue
        block, chain, page = parent[1], [], None
        while reads < BLOCK_READS_MAX and len(chain) < 20:
            if block in memo:
                page = memo[block]
                break
            try:
                above = (reader.call("GET", f"/blocks/{block}") or {}).get("parent") or {}
            except Exception:
                break  # unread: tried again next run
            reads += 1
            chain.append(block)
            if above.get("type") == "block_id":
                block = above.get("block_id") or ""
                continue
            page = above.get("page_id") or above.get("database_id") or above.get("data_source_id") or ""
            break
        if page is None:
            continue
        memo.update({b: page for b in chain})
        rec["parent_page"] = found[key] = page
    return found


def run(
    manifest: dict,
    coverage_reasons: list[str],
    live: bool,
    environ=None,
    now: datetime | None = None,
    reader: Any = None,
    writer: Any = None,
    scan: dict | None = None,
) -> tuple[int, dict]:
    """-> (exit code, summary). Fails closed before any write when the scan itself was incomplete."""
    env = os.environ if environ is None else environ
    now = now or datetime.now(timezone.utc)
    started = time.monotonic()
    blocked = [r for r in coverage_reasons if r in FAIL_CLOSED]
    if blocked:
        return 2, {"written": "refused", "reason": "scan_incomplete", "unverified": blocked, "scan": scan or {}}
    policy = load((env.get("NOTION_GROOMING_POLICY") or "").strip()) if env.get("NOTION_GROOMING_POLICY") else {}
    every, coverage = evaluate(manifest, now, policy)
    quiet = set((policy or {}).get("not_queued", NOT_QUEUED))
    flags = [f for f in every if f.check not in quiet]
    state_path = (env.get("NOTION_GROOMING_STATE") or "").strip()
    state = load(state_path) if state_path else {}
    today = now.astimezone(CT).strftime("%Y-%m-%d")
    rows, more = pick(flags, state, today)
    open_prints = {f.fingerprint for f in flags}
    shown = state.get("shown") if isinstance(state.get("shown"), dict) else {}
    already = sum(1 for p in shown if p in open_prints)
    counts: dict[str, int] = {}
    for f in every:
        counts[f.check] = counts.get(f.check, 0) + 1
    summary = {
        "flags_open": len(flags),
        "by_check": counts,
        "counted_not_queued": {c: n for c, n in counts.items() if c in quiet},
        "rows_today": len(rows),
        "already_shown": already,
        "waiting": more,
        "coverage": coverage,
        "scan": scan or {"notion_calls": 0, "source": "saved manifest"},
    }
    if not rows:
        return 0, {**summary, "written": "nothing_new", "seconds": round(time.monotonic() - started, 1)}
    names = titles_for(reader, [f.page for f in rows]) if reader is not None else {}
    subject, key, urgency, details = render(rows, more, len(flags), now, names)
    summary.update({"key": key, "urgency": urgency, "titles_read": len(names)})
    if not live:
        return 0, {
            **summary,
            "written": "dry_run",
            "preview": details,
            "seconds": round(time.monotonic() - started, 1),
        }
    if not state_path:
        raise GroomingError("state_path_missing")  # without it the next run would show the same flags again
    reply = inbox_send.deliver(
        {
            "from": SENDER,
            "subject": subject,
            "urgency": urgency,
            "workspace": "Personal",
            "key": key,
            "details": details,
        },
        writer or inbox_client(env),
        now,
        DETAILS_MAX,
    )
    if not reply.get("ok"):
        return 2, {**summary, "written": "refused", "reason": str(reply.get("reason") or "failed")[:40]}
    # Remember only fingerprints still open, plus today's rows; resolved flags drop out, so a flag that returns is shown again.
    kept = {p: d for p, d in shown.items() if p in open_prints}
    kept.update({f.fingerprint: kept.get(f.fingerprint, today) for f in rows})
    audit.save_state(state_path, {"shown": kept, "last_run": now.isoformat()})
    return 0, {
        **summary,
        "written": "created" if reply.get("created") else "updated",
        "seconds": round(time.monotonic() - started, 1),
    }


def main(argv=None, environ=None, stdout=None) -> int:
    env = os.environ if environ is None else environ
    out = stdout or sys.stdout
    parser = argparse.ArgumentParser(prog="notion_grooming")
    parser.add_argument("--manifest", help="judge this manifest file; no scan and no Notion reads")
    parser.add_argument("--titles", action="store_true", help="read the live titles of today's rows only")
    parser.add_argument("--live", action="store_true", help="write the Agent Inbox item")
    parser.add_argument("--full", action="store_true", help="read every page (the weekly check), not only edits")
    args = parser.parse_args(argv)
    try:
        reader, scan = None, None
        if args.manifest:
            manifest, reasons = load(args.manifest), []
            if not manifest:
                raise GroomingError("manifest_unreadable")
        else:
            clients = audit.scan_clients(env)
            reader = audit.ClientPool(clients) if len(clients) > 1 else clients[0]
            state_path = (env.get("NOTION_AUDIT_STATE") or "").strip()
            if not state_path:
                raise GroomingError("audit_state_missing")
            state = audit.load_state(state_path)
            since = "" if args.full else audit.checkpoint_of(state)
            report = audit.audit_workspace(
                reader,
                workers=3 * len(clients),
                state=state,
                incremental=not args.full,
                max_calls=int(env.get("NOTION_GROOMING_MAX_CALLS") or MAX_CALLS),
                max_seconds=float(env.get("NOTION_GROOMING_MAX_SECONDS") or MAX_SECONDS),
            )
            manifest, reasons = report.manifest, list(report.coverage.unverified)
            fresh: dict[str, dict] = {}
            if not [r for r in reasons if r in FAIL_CLOSED]:
                policy_path = (env.get("NOTION_GROOMING_POLICY") or "").strip()
                fresh = refresh_duplicate_titles(
                    manifest, reader, datetime.now(timezone.utc), load(policy_path) if policy_path else {}
                )
                for key, page in resolve_block_parents(manifest, reader).items():
                    fresh.setdefault(key, {})["parent_page"] = page
                for key, fields in fresh.items():
                    if isinstance((state.get("pages") or {}).get(key), dict):
                        state["pages"][key].update(fields)
            audit.save_state(state_path, state)  # unchanged unless the scan was complete
            scan = {
                "since": since or "everything",
                "notion_calls": report.coverage.api_calls,
                "seconds": report.coverage.elapsed_seconds,
                "pages_read": report.coverage.pages_scanned - report.coverage.pages_unchanged,
                "titles_refreshed": sum(1 for f in fresh.values() if "title_key" in f),
                "block_parents_resolved": sum(1 for f in fresh.values() if "parent_page" in f),
            }
            manifest_path = (env.get("NOTION_AUDIT_MANIFEST") or "").strip()
            if manifest_path and manifest:
                audit.save_state(manifest_path, manifest)
        if args.titles and reader is None:
            clients = audit.scan_clients(env)
            reader = clients[0]
        code, summary = run(
            manifest, reasons, args.live, env, reader=reader if args.titles or not args.manifest else None, scan=scan
        )
    except (GroomingError, NotionError) as error:
        out.write(json.dumps({"error": str(error)[:60], "written": "nothing"}) + "\n")
        return 2
    except Exception:
        out.write('{"error":"grooming_failed","written":"nothing"}\n')
        return 2
    out.write(json.dumps(summary, sort_keys=True) + "\n")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
