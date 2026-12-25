"""Granola bridge: file each meeting matching exactly one Interview OS round in Notion, catalogue it, purge Oracle.

The round's Full Transcript page gets the notes and summary (when Oracle supplies them) above the transcript and is
read back; the meeting is catalogued in Hostinger (`v7_meeting_catalog`, the dedupe key); only then is it purged
from Oracle, and only if Oracle's `list` reports `caps` with `purge_all`. A meeting matching no round, or several,
is never touched. Dry run unless live. Counts and fixed codes only; the meeting id is stored as a 16-char hash."""

import hashlib
import os
import uuid
from datetime import datetime, timedelta

from lifeos.interview import create, granola_match, granola_oracle, granola_write, notion
from lifeos.interview.granola_bridge import Stop, meetings
from lifeos.interview.models import Ownership
from lifeos.interview.transcript import ContractError, normalize_granz
from lifeos.jobs import store
from lifeos.jira.waiting_on_jim import inbox_client
from lifeos.platform.inbox import inbox_send
from lifeos.platform.names import split_title
from lifeos.platform.notion.notion_adapter import NotionError
from lifeos.platform.runtime import DeadlineExceeded, RunContext
from lifeos.sources.interview import granola_clients
from lifeos.sources.interview import interview_evidence
from lifeos.platform.clock import CT as CENTRAL_ZONE

TZ = CENTRAL_ZONE
PER_RUN = 3
DONE = ("carried", "carried_purged")
NOTE_LIMIT = 60_000
# GRAN_SYNC_FAILED from `show` is one meeting's read; from `sync` or `list` it still stops the run.
PER_MEETING = ("GRAN_NOT_FOUND", "GRAN_OVERSIZE", "GRAN_TIMEOUT", "GRAN_SYNC_FAILED")
STREAK = 3  # read failures in a row with no read between: the helper is the problem, so the run stops
READ_TRIES = 5
RETRY_DAYS = 3
READ_FAILED = tuple(f"read_failed_{n}" for n in range(1, READ_TRIES + 1))  # not in DONE: still to do


def key_of(meeting_id):
    return hashlib.sha256(str(meeting_id).encode()).hexdigest()[:16]


def catalog_done(cursor, keys):
    if not keys:
        return set()
    cursor.execute(
        "SELECT meeting_key FROM v7_meeting_catalog WHERE outcome IN %s AND meeting_key IN %s", (DONE, tuple(keys))
    )
    return {row[0] for row in cursor.fetchall()}


def catalog_failed(cursor, keys, since):
    if not keys:
        return {}
    cursor.execute(
        "SELECT meeting_key, outcome FROM v7_meeting_catalog WHERE outcome IN %s AND carried_at > %s AND meeting_key IN %s",
        (READ_FAILED, since, tuple(keys)),
    )
    return {row[0]: READ_FAILED.index(row[1]) + 1 for row in cursor.fetchall()}


def catalog_save(cursor, key, day, round_key, job_key, outcome, segments, header, purged, now):
    cursor.execute(
        "INSERT INTO v7_meeting_catalog (meeting_key, day, round_key, job_key, outcome, segments, header_written, purged, carried_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) "
        "ON DUPLICATE KEY UPDATE round_key=VALUES(round_key), job_key=VALUES(job_key), outcome=VALUES(outcome), segments=VALUES(segments), header_written=VALUES(header_written), "
        "purged=VALUES(purged), carried_at=VALUES(carried_at)",
        (key, day, round_key, job_key, outcome, int(segments), int(bool(header)), int(bool(purged)), now),
    )


def catalog_has(cursor, key, outcome):
    cursor.execute("SELECT outcome FROM v7_meeting_catalog WHERE meeting_key = %s", (key,))
    row = cursor.fetchone()
    return bool(row) and row[0] == outcome


def rounds_with_parents(client, environ, context):
    scan = notion.parents(client, environ, context)
    if not scan.complete:
        raise Stop("GRAN_PIPELINE_INCOMPLETE")
    found, parent_of = [], {}
    for parent in scan.items:
        company, role = split_title(parent.title)
        if not company.strip():
            continue
        kids = notion.child_scan(client, parent.page_id, context)
        if not kids.complete:
            raise Stop("GRAN_PIPELINE_INCOMPLETE")
        for c in kids.items:
            if c.interview_date:
                found.append(granola_match.Round(c.page_id, c.interview_date, company, role, c.interviewer or ""))
                parent_of[c.page_id] = parent.page_id
    return found, parent_of


def header_of(shown):
    out = []
    for label, field in (("Summary", "summary"), ("Notes", "notes")):
        text = shown.get(field)
        if isinstance(text, str) and text.strip():
            out.append((label, text[:NOTE_LIMIT]))
    return tuple(out)


def replay_ids(value):
    """Parse a bounded comma-separated list of source meeting ids for a read-only replay."""
    raw = [part.strip() for part in (value or "").split(",") if part.strip()]
    if not raw:
        return ()
    if len(raw) > 2:
        raise ValueError("GRAN_REPLAY_LIMIT")
    try:
        parsed = tuple(str(uuid.UUID(item)) for item in raw)
    except (ValueError, AttributeError):
        raise ValueError("GRAN_REPLAY_ID_INVALID") from None
    if len(set(parsed)) != len(parsed):
        raise ValueError("GRAN_REPLAY_ID_DUPLICATE")
    return parsed


def run(
    limit,
    live,
    environ=os.environ,
    send=granola_oracle.exchange,
    client=None,
    context=None,
    connect=store.connect,
    now=None,
):
    try:
        replay = replay_ids(environ.get("GRANOLA_READONLY_REPLAY_IDS"))
    except ValueError as error:
        return {"code": str(error), "counts": {"failed": 1, "replay": []}}
    if replay and live:
        return {"code": "GRAN_REPLAY_LIVE_FORBIDDEN", "counts": {"failed": 1, "replay": []}}
    counts = {
        "meetings": 0,
        "already": 0,
        "unmatched": 0,
        "client_routed": 0,
        "client_by_instruction": 0,
        "unfiled_created": 0,
        "unfiled_exists": 0,
        "unfiled_planned": 0,
        "unfiled_waiting": 0,
        "triage_filed": 0,
        "triage_deleted": 0,
        "triage_delete_planned": 0,
        "triage_gone": 0,
        "triage_interview_later": 0,
        "carried": 0,
        "purged": 0,
        "left_on_oracle": 0,
        "header": 0,
        "segments": 0,
        "failed": 0,
        "purge_capable": 0,
        "replay": [],
        "replay_passed": 0,
        "replay_failed": 0,
        "replay_catalog_recognized": 0,
        "why": {},
    }
    context = context or RunContext.start(840)
    now = (now or datetime.now(TZ)).astimezone(TZ).replace(tzinfo=None)
    host = (environ.get("IMESSAGE_ALERTS_HOST") or "").strip()

    def why(code):
        counts["why"][code] = counts["why"].get(code, 0) + 1

    def left(code, failed=0):
        counts["failed"] += failed
        counts["left_on_oracle"] += 1
        why(code)

    def purge(meeting, envelope):
        """The whole-meeting purge, only from an Oracle that announced `purge_all`. -> True when Oracle confirmed it."""
        if "purge_all" not in caps:
            left("GRAN_PURGE_ALL_UNSUPPORTED")
            return False
        reply = ask("purge", id=meeting.id, content_sha256=envelope.source_content_sha256, scope="all")
        if reply.get("scope") == "all" and int(reply.get("purged") or 0) >= 1:
            return True
        left("GRAN_PURGE_SCOPE_NOT_CONFIRMED")
        return False

    def ask(op, **fields):
        try:
            return granola_oracle.call(host, op, send=send, **fields)
        except granola_oracle.OracleError as error:
            raise Stop(error.code) from None

    try:
        if not environ.get("NOTION_INTERVIEW_TOKEN") or not environ.get("HIRING_PIPELINE_PAGE_ID"):
            raise Stop("GRAN_TARGET_CONFIG_MISSING")
        client = client or notion.make_client(environ)
        if notion.target_check(client, environ) != "target_ok":
            raise Stop("GRAN_TARGET_NOT_OK")
        synced = ask("sync")
        listed_reply = ask("list")
        caps = {str(c) for c in (listed_reply.get("caps") or ())}
        counts["purge_capable"] = int("purge_all" in caps)
        listed = meetings(listed_reply)
        counts["meetings"] = len(listed)
        counts["sync_documents"], counts["sync_transcripts"] = (
            int(synced.get("documents") or 0),
            int(synced.get("transcripts") or 0),
        )
        keys = {m.id: key_of(m.id) for m in listed}
        with connect() as connection, connection.cursor() as cursor:
            if live:
                store.ensure_schema(connection)
            try:
                done = catalog_done(cursor, list(keys.values()))
                read_tries = catalog_failed(cursor, list(keys.values()), now - timedelta(days=RETRY_DAYS))
            except Exception:  # noqa: BLE001 - a missing table before the first live run reads as nothing carried
                if live:
                    raise
                done, read_tries = set(), {}
        if replay:
            missing = set(replay) - set(keys)
            if missing:
                return {"code": "GRAN_REPLAY_SOURCE_MISSING", "counts": {**counts, "failed": 1}}
            todo = [m for m in listed if m.id in replay]
            counts["replay_catalog_recognized"] = sum(keys[mid] in done for mid in replay)
            if counts["replay_catalog_recognized"] != len(replay):
                return {"code": "GRAN_REPLAY_CATALOG_UNRECOGNIZED", "counts": {**counts, "failed": 1}}
        else:
            todo = [m for m in listed if keys[m.id] not in done]
        counts["already"] = len(listed) - len(todo)
        if replay:
            counts["already"] = counts["replay_catalog_recognized"]
        if not todo:
            return {"code": "GRAN_AUTO_NOTHING_NEW", "counts": counts}
        context.require_time()
        if replay:
            parent_of, matched = {}, {}
        else:
            have, parent_of = rounds_with_parents(client, environ, context)
            matched = granola_match.match(listed, have)
        order = sorted(todo, key=lambda m: m.start, reverse=True)
        order.sort(key=lambda m: keys[m.id] in read_tries)
        carried_now = 0
        read_streak = 0
        meetings_state = []
        filed_as = {"client": granola_clients.CLIENT, "internal": granola_clients.INTERNAL}.get(
            (environ.get("GRAN_UNMATCHED_TO") or "").strip().lower()
        )
        by_key = {keys[m.id]: m for m in listed}

        def record_replay(meeting, result):
            if not replay:
                return
            recognized = keys[meeting.id] in done
            passed = result == "TRANSCRIPT_NOOP"
            counts["replay"].append(
                {"meeting_key": keys[meeting.id], "catalog_recognized": recognized, "result": result}
            )
            counts["replay_passed"] += int(passed)
            counts["replay_failed"] += int(not passed)
            if not passed:
                left(result, 1)

        def meetings_ok():
            if not meetings_state:
                meetings_state.append(granola_clients.check(client))
            return meetings_state[0] == "target_ok"

        def finish(meeting, envelope, header, result, round_key, job_key, after=None):
            nonlocal carried_now
            day = granola_match.central_day(meeting.start)
            with connect() as connection, connection.cursor() as cursor:
                catalog_save(
                    cursor,
                    keys[meeting.id],
                    day,
                    round_key,
                    job_key,
                    "carried",
                    len(envelope.segments),
                    header if result == "TRANSCRIPT_WRITTEN" else (),
                    False,
                    now,
                )
                saved = catalog_has(cursor, keys[meeting.id], "carried")
            if not saved:
                left("GRAN_CATALOG_FAILED", 1)
                return False
            counts["carried"] += 1
            carried_now += 1
            counts["segments"] += len(envelope.segments)
            counts["header"] += int(bool(header) and result == "TRANSCRIPT_WRITTEN")
            if after:
                after()
            if purge(meeting, envelope):
                with connect() as connection, connection.cursor() as cursor:
                    catalog_save(
                        cursor,
                        keys[meeting.id],
                        day,
                        round_key,
                        job_key,
                        "carried_purged",
                        len(envelope.segments),
                        header if result == "TRANSCRIPT_WRITTEN" else (),
                        True,
                        now,
                    )
                counts["purged"] += 1
            return True

        def fetch(meeting):
            nonlocal read_streak
            key = keys[meeting.id]
            if read_tries.get(key, 0) >= READ_TRIES:
                left("GRAN_READ_GIVEN_UP")
                return None
            try:
                shown = ask("show", id=meeting.id)
            except Stop as stop:
                if stop.code == "GRAN_NO_TRANSCRIPT":
                    left(stop.code)
                    if live and not replay:
                        deliver = lambda item: inbox_send.deliver(item, inbox_client(environ))  # noqa: E731
                        if not granola_clients.tell_jim_waiting(deliver, meeting, key):
                            why("GRAN_INBOX_NOT_SENT")
                    return None
                if stop.code not in PER_MEETING:
                    raise
                left(stop.code, int(not replay))
                read_streak += 1
                if live:
                    with connect() as connection, connection.cursor() as cursor:
                        catalog_save(
                            cursor,
                            key,
                            granola_match.central_day(meeting.start),
                            key_of("read_failed"),
                            None,
                            READ_FAILED[min(read_tries.get(key, 0) + 1, READ_TRIES) - 1],
                            0,
                            (),
                            False,
                            now,
                        )
                if read_streak >= STREAK:
                    raise
                return None
            read_streak = 0
            try:
                envelope = normalize_granz(meeting.id, shown.get("json") or "")
            except ContractError as error:
                left(error.code, int(not replay))
                return None
            return envelope, (header_of(shown) if "notes" in caps else ())

        def file_on_meetings(meeting, filed_to):
            if carried_now >= max(1, limit or PER_RUN):
                left("GRAN_AUTO_LATER_RUN")
                return True
            if not meetings_ok():
                left("GRAN_CLIENT_TARGET_NOT_OK")
                return True
            context.require_time()
            got = fetch(meeting)
            if got is None:
                return True
            envelope, header = got
            result, wrote = granola_clients.write(client, filed_to, meeting, keys[meeting.id], envelope, live, header)
            record_replay(meeting, result)
            if not live or result not in ("TRANSCRIPT_WRITTEN", "TRANSCRIPT_NOOP"):
                if not replay:
                    left(result, int(result not in ("TRANSCRIPT_PLANNED",)))
                return True
            return finish(meeting, envelope, header, result, key_of(f"meetings:{filed_to}"), None)

        def carry_client(meeting):
            target, route_code = granola_clients.route(meeting)
            if target is None and route_code == "ROUTE_NONE" and filed_as is not None:
                target = filed_as
                counts["client_by_instruction"] += 1
            if target is None:
                if route_code in ("ROUTE_OTHER_ATTENDEES", "ROUTE_TITLE_AMBIGUOUS"):
                    why(route_code)
                return False
            counts["client_routed"] += 1
            file_on_meetings(meeting, target)
            return True

        def replay_filed_meeting(meeting):
            """Replay only a catalog-recognized meeting whose existing filed row proves its identity and destination."""
            if not meetings_ok():
                record_replay(meeting, "GRAN_REPLAY_TARGET_UNAVAILABLE")
                return
            key = keys[meeting.id]
            try:
                row = granola_clients.find(client, key)
            except NotionError as error:
                code = (
                    "GRAN_REPLAY_ROW_AMBIGUOUS"
                    if str(error) == "MEETINGS_ROW_AMBIGUOUS"
                    else "GRAN_REPLAY_ROW_UNREADABLE"
                )
                record_replay(meeting, code)
                return
            if row is None:
                record_replay(meeting, "GRAN_REPLAY_ROW_NOT_FOUND")
                return
            properties = row.get("properties") if isinstance(row, dict) else None
            if (
                not isinstance(row, dict)
                or not row.get("id")
                or not isinstance(properties, dict)
                or granola_clients._plain(properties.get(granola_clients.KEY)) != key
            ):
                record_replay(meeting, "GRAN_REPLAY_IDENTITY_MISMATCH")
                return
            if granola_clients._plain(properties.get(granola_clients.STATUS)) != granola_clients.FILED:
                record_replay(meeting, "GRAN_REPLAY_ROW_NOT_FILED")
                return
            filed_to = granola_clients._plain(properties.get(granola_clients.FILED_TO))
            if filed_to not in (granola_clients.CLIENT, granola_clients.INTERNAL, granola_clients.PERSONAL):
                record_replay(meeting, "GRAN_REPLAY_DESTINATION_UNKNOWN")
                return
            context.require_time()
            got = fetch(meeting)
            if got is None:
                record_replay(meeting, "GRAN_REPLAY_SOURCE_UNAVAILABLE")
                return
            envelope, header = got
            result, _ = granola_clients.write(client, filed_to, meeting, key, envelope, False, header)
            record_replay(meeting, result)

        def triage():
            """A row marked Unfiled with a File as is filed there; Delete removes the meeting from Oracle. Rows whose meeting is gone are closed."""
            if not meetings_ok():
                return
            for page_id, key, choice in granola_clients.rows_where(client, granola_clients.UNFILED, True):
                meeting = by_key.get(key)
                if meeting is None:
                    counts["triage_gone"] += 1
                    if live:
                        granola_clients.set_status(client, page_id, granola_clients.DELETED)
                    continue
                if keys[meeting.id] in done:
                    continue
                if choice == "Interview":
                    counts["triage_interview_later"] += 1
                    continue
                if choice == "Delete":
                    context.require_time()
                    got = fetch(meeting)
                    if got is None:
                        continue
                    if not live:
                        counts["triage_delete_planned"] += 1
                        continue
                    if purge(meeting, got[0]):
                        granola_clients.set_status(client, page_id, granola_clients.DELETED)
                        counts["triage_deleted"] += 1
                    continue
                if choice in (granola_clients.CLIENT, granola_clients.INTERNAL, granola_clients.PERSONAL):
                    before = counts["carried"]
                    file_on_meetings(meeting, choice)
                    counts["triage_filed"] += counts["carried"] - before
                    done.add(keys[meeting.id])

        listed_unfiled = []
        if not replay:
            triage()
        if replay:
            for meeting in order:
                replay_filed_meeting(meeting)
        for meeting in order:
            if replay:
                continue
            if not replay and keys[meeting.id] in done:
                continue
            code, round_id = matched[meeting.id]
            if code != "MATCH":
                if code == "MATCH_NONE" and carry_client(meeting):
                    continue
                counts["unmatched"] += 1
                left(code)
                listed_unfiled.append(meeting)
                continue
            if carried_now >= max(1, limit or PER_RUN):
                left("GRAN_AUTO_LATER_RUN")
                continue
            context.require_time()
            if notion.ownership(client, round_id, "round") != Ownership.MACHINE:
                left("GRAN_ROUND_NOT_MACHINE")
                continue
            got = fetch(meeting)
            if got is None:
                continue
            envelope, header = got
            result, wrote = granola_write.write(client, round_id, envelope, live, header)
            record_replay(meeting, result)
            if not live or result not in ("TRANSCRIPT_WRITTEN", "TRANSCRIPT_NOOP"):
                if not replay:
                    left(result, int(result not in ("TRANSCRIPT_PLANNED",)))
                continue
            job_key = None
            try:
                job_key = (interview_evidence.facts(client, parent_of[round_id], context) or (None,))[0]
            except (NotionError, KeyError):
                job_key = None
            finish(
                meeting,
                envelope,
                header,
                result,
                key_of(round_id),
                job_key,
                after=lambda round_id=round_id: create.link_transcript(client, round_id, True, {}),
            )
        if not replay and listed_unfiled and meetings_ok():
            for meeting in listed_unfiled:
                outcome = granola_clients.unfiled_row(client, meeting, keys[meeting.id], live)
                counts["unfiled_" + outcome] += 1
                if live and outcome != "planned":
                    # the Agent Inbox needs the Jira job's Notion token, not the interview one; tell_jim absorbs a missing token
                    sent = granola_clients.tell_jim(
                        lambda i: inbox_send.deliver(i, inbox_client(environ)), meeting, keys[meeting.id]
                    )
                    counts.update(inbox_sent=counts.get("inbox_sent", 0) + 1) if sent else why("GRAN_INBOX_NOT_SENT")
        elif not replay and listed_unfiled:
            why("GRAN_CLIENT_TARGET_NOT_OK")
        if not replay and meetings_state and meetings_state[0] == "target_ok":
            counts["unfiled_waiting"] = len(granola_clients.rows_where(client, granola_clients.UNFILED, False))
        if replay:
            recorded = {entry["meeting_key"] for entry in counts["replay"]}
            for meeting_id in replay:
                if keys[meeting_id] not in recorded:
                    counts["replay"].append(
                        {
                            "meeting_key": keys[meeting_id],
                            "catalog_recognized": keys[meeting_id] in done,
                            "result": "GRAN_REPLAY_NOT_PROCESSED",
                        }
                    )
                    counts["replay_failed"] += 1
                    counts["failed"] += 1
            return {
                "code": "GRAN_REPLAY_DONE" if counts["replay_passed"] == len(replay) else "GRAN_REPLAY_PARTIAL",
                "counts": counts,
            }
        return {"code": "GRAN_AUTO_DONE", "counts": counts}
    except Stop as stop:
        counts["failed"] += 1
        return {"code": stop.code, "counts": counts}
    except (NotionError, DeadlineExceeded, KeyError, TypeError, ValueError):
        counts["failed"] += 1
        return {"code": "GRAN_NOTION_FAILED", "counts": counts}
    except Exception:  # noqa: BLE001 - a fixed code, never the exception text (its message can carry hosts)
        counts["failed"] += 1
        return {"code": "GRAN_CATALOG_FAILED", "counts": counts}


def stage(limit, live, environ=os.environ):
    out = run(limit, live, environ=environ)
    return {"code": out["code"], **out["counts"]}
