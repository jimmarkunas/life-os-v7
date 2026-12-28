"""Read-only diagnostic: which alerts are open and why. Counts only; writes nothing."""

# Prints: open alert keys (source names only); per source the new jobs in the last 24 hours against the 14-day
# baseline; the jobs stuck_jobs counts, by status; link and Notion page presence; Fit admission and stop reason code;
# the page-body shape publish would send; and the cloud-scored jobs that show another score. With ALERTS_MESSAGE_REF
# (the SHA-256 of one Gmail message id) it returns only that message's trace.
import datetime as dt
import os
import re
import unicodedata

from lifeos.jobs import alerts, funnel, sponsors, store
from lifeos.jobs.fit import stage
from lifeos.platform import clock, codes
from lifeos.platform.fixed_code import fixed

IN_FLIGHT, TERMINAL = ("NEW", "RESOLVED", "READY"), ("PUBLISHED", "CLOSED", "DUPLICATE", "PURGED")
MESSAGE_REF = re.compile(r"[0-9a-f]{64}")
KNOWN_STATUSES = frozenset(IN_FLIGHT + TERMINAL + ("HOLD", "EXCLUDED_FIT", "EXCLUDED_STALE", "EXCLUDED_UNRESOLVED"))
SOURCES = frozenset("dice jobright lensa linkedin-alerts linkedin-search reed".split())
REASONS = codes.public_reasons()


def stuck(cursor, now):
    """The rows stuck_jobs counts as {status|link|page|admission|reason: [count, oldest_hours]}; no job, company or
    URL leaves the store.
    """
    cutoff = now - dt.timedelta(hours=alerts.QUIET_HOURS)
    cursor.execute(
        "SELECT j.status, j.final_apply_url IS NOT NULL, j.notion_page_id IS NOT NULL, COALESCE(f.admission, 'none'), j.unresolved_reason, COUNT(*), MIN(j.updated_at)"
        " FROM v7_jobs j LEFT JOIN v7_job_fit f ON f.job_id=j.id WHERE j.status IN ('READY','RESOLVED') AND j.updated_at < %s GROUP BY 1, 2, 3, 4, 5",
        (cutoff,),
    )
    out = {}
    for status, link, page, admission, reason, count, oldest in cursor.fetchall():
        key = f"{status}|link={int(bool(link))}|page={int(bool(page))}|fit={admission}|{funnel.reason_code(reason)}"
        have = out.get(key, [0, 0])
        out[key] = [have[0] + int(count), max(have[1], int((now - oldest).total_seconds() // 3600))]
    return dict(sorted(out.items()))


def _units(text):
    return len(text.encode("utf-16-le", "surrogatepass")) // 2


def body_shape(blocks):
    """Counts only for the page body publish would send: per block the rich-text length in characters and UTF-16
    units (Notion's 2000 limit may count either), characters Notion can refuse, and whether a block is empty.
    children[2] is reported on its own: it is the one a refusal names.
    """
    out = {
        "blocks": len(blocks),
        "over_2000_chars": 0,
        "over_2000_units": 0,
        "empty": 0,
        "control": 0,
        "nul": 0,
        "surrogate": 0,
        "private_use": 0,
        "max_chars": 0,
        "max_units": 0,
        "child2": None,
    }
    for index, block in enumerate(blocks):
        kind = block["type"]
        items = block[kind]["rich_text"]
        texts = [item["text"]["content"] for item in items]
        chars, units = max(len(t) for t in texts), max(_units(t) for t in texts)
        joined = "".join(texts)
        control = sum(1 for c in joined if unicodedata.category(c) == "Cc" and c not in "\n\t\r" and c != "\x00")
        nul, surrogate = joined.count("\x00"), sum(1 for c in joined if 0xD800 <= ord(c) <= 0xDFFF)
        private = sum(1 for c in joined if unicodedata.category(c) == "Co")
        out["over_2000_chars"] += chars > 2000
        out["over_2000_units"] += units > 2000
        out["empty"] += not joined.strip()
        out["control"] += control
        out["nul"] += nul
        out["surrogate"] += surrogate
        out["private_use"] += private
        out["max_chars"], out["max_units"] = max(out["max_chars"], chars), max(out["max_units"], units)
        if index == 2:
            out["child2"] = {
                "type": kind,
                "items": len(items),
                "chars": chars,
                "units": units,
                "empty": not joined.strip(),
                "control": control,
                "nul": nul,
                "surrogate": surrogate,
                "private_use": private,
            }
    return out


def publish_bodies(cursor):
    from lifeos.jobs import publish  # noqa: PLC0415

    cursor.execute(
        "SELECT d.summary, d.responsibilities, d.requirements, d.qualifications, d.full_text FROM v7_jobs j JOIN v7_job_descriptions d ON d.job_id=j.id"
        " LEFT JOIN v7_job_fit f ON f.job_id=j.id WHERE j.status='READY' AND j.notion_page_id IS NULL AND f.admission IN ('ADMIT', 'REVIEW') ORDER BY j.first_seen LIMIT 5"
    )
    out = []
    for summary, resp, req, qual, full in cursor.fetchall():
        desc = {"summary": summary, "responsibilities": resp, "requirements": req, "qualifications": qual}
        if not any(desc.values()):
            desc["summary"] = (full or "")[:6000]
        out.append(body_shape(publish.body_blocks("diag", desc)))
    return out


CLOUD_AGES = ((7, "0-6"), (30, "7-29"), (60, "30-59"))
CLOUD_DIFFERS = (
    "SELECT j.status, f.admission, f.cloud_score, f.exclusion, f.scored_at, f.cloud_at, f.cloud_jd_fingerprint = d.fingerprint, j.id, j.title, j.company, d.full_text,"
    " d.fingerprint, j.lane, j.location_text, j.salary_text, j.posted_date, j.first_seen, j.route_evidence, j.source FROM v7_job_fit f JOIN v7_jobs j ON j.id = f.job_id"
    " LEFT JOIN v7_job_descriptions d ON d.job_id = j.id WHERE f.cloud_status='CANARY' AND f.cloud_score IS NOT NULL AND (f.score IS NULL OR f.score <> f.cloud_score)"
)


def cloud_scores(connection, now):
    """Jobs marked as cloud-scored that show another score, as counts: by status, the group shown, the group the lane
    rules give the cloud score on the day it was scored, whether the job text is unchanged, and the cloud answer's age.
    """
    out = {"differ": 0, "wrong_group": 0, "by": {}}
    with fixed(Exception, store.StoreError, "ALERT_STATE_QUERY_FAILED"), connection.cursor() as cursor:
        found = _select(cursor, CLOUD_DIFFERS, ())
        register = sponsors.load(connection)
        for status, shown, score, exclusion, scored_at, cloud_at, same_text, *row in found:
            group, text = "unknown", "gone"
            if row[3] is not None:
                text = "same" if same_text else "changed"
                group = stage.decide_row(row, score, exclusion, clock.date_ct(scored_at or now), register)[0].status
            age = (now - cloud_at).days if cloud_at else None
            days = "unknown" if age is None else next((name for top, name in CLOUD_AGES if age < top), "60+")
            key = f"{status}|shown={shown or 'none'}|cloud={group}|text={text}|days={days}"
            out["differ"] += 1
            out["wrong_group"] += group not in ("unknown", shown)
            out["by"][key] = out["by"].get(key, 0) + 1
    return {**out, "by": dict(sorted(out["by"].items()))}


def _select(cursor, sql, args):
    if not sql.lstrip().upper().startswith("SELECT"):
        raise store.StoreError("ALERT_STATE_NOT_READ_ONLY")
    cursor.execute(sql, args)
    return cursor.fetchall()


def trace(message_ref, now=None):
    """One message's vacancies in saved order, read-only, counts only: status, reason code, whether a Ledger page and
    a verification exist, and the outcome finalize would give each. Totals: associations, terminal, blockers.
    """
    if not MESSAGE_REF.fullmatch(message_ref):
        raise store.StoreError("ALERT_STATE_MESSAGE_REF_INVALID")
    with (
        fixed(Exception, store.StoreError, "ALERT_STATE_QUERY_FAILED", keep=store.StoreError),
        store.connect() as connection,
        connection.cursor() as cursor,
    ):
        rows = _select(
            cursor,
            "SELECT s.source, j.id IS NOT NULL, j.status, j.unresolved_reason, j.notion_page_id IS NOT NULL, j.verified_at IS NOT NULL FROM v7_job_sources s"
            " LEFT JOIN v7_jobs j ON j.id = s.job_id WHERE SHA2(s.gmail_message_id, 256) = %s ORDER BY s.id",
            (message_ref,),
        )
    vacancies, blockers = [], {}
    for n, (source, linked, status, reason, page, verified) in enumerate(rows, 1):
        status = status if isinstance(status, str) else None
        why = (
            "unlinked"
            if not linked
            else "malformed"
            if status is None
            else "in_flight"
            if status in IN_FLIGHT
            else "hold"
            if status == "HOLD"
            else "unverified"
            if status == "PUBLISHED" and not verified
            else None
            if status in TERMINAL or status.startswith("EXCLUDED_")
            else "other"
        )
        if why:
            blockers[why] = blockers.get(why, 0) + 1
        code = funnel.reason_code(reason if isinstance(reason, str) else None).replace(" ", "_")
        vacancies.append(
            {
                "n": n,
                "source": source if source in SOURCES else "other",
                "status": status if status in KNOWN_STATUSES else "other" if status else "none",
                "reason": code if code in REASONS else "other",
                "outcome": why or "terminal",
                "ledger_page": bool(page),
                "verified": bool(verified),
            }
        )
    return {
        "observed_at": (now or dt.datetime.now(dt.timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "message_trace": {
            "associations": len(rows),
            "vacancies": vacancies,
            "terminal": len(rows) - sum(blockers.values()),
            "blockers": dict(sorted(blockers.items())),
        },
    }


def run(limit, live):
    message_ref = (os.environ.get("ALERTS_MESSAGE_REF") or "").strip()
    if message_ref:
        return trace(message_ref)
    now = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
    with store.connect() as connection:
        open_alerts = alerts.load_state(connection)
        counts = alerts.gather(connection, now)
        window = now - dt.timedelta(hours=alerts.STOP_WINDOW_HOURS)
        start = window - dt.timedelta(days=alerts.STOP_BASELINE_DAYS)
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT source, SUM(first_seen > %s), SUM(first_seen <= %s), MAX(first_seen) FROM v7_jobs WHERE source IS NOT NULL AND first_seen > %s GROUP BY source",
                (window, window, start),
            )
            sources = {
                name: {
                    "last24h": int(recent or 0),
                    "per_day": round(int(base or 0) / alerts.STOP_BASELINE_DAYS, 1),
                    "latest": str(latest),
                }
                for name, recent, base, latest in cursor.fetchall()
            }
            stuck_rows = stuck(cursor, now)
            bodies = publish_bodies(cursor)
        cloud = cloud_scores(connection, now)
    return {
        "open_alerts": {
            key: {"severity": value["severity"], "last_notified": str(value["last_notified"])}
            for key, value in sorted(open_alerts.items())
        },
        "published_24h": counts["published_24h"],
        "stuck_jobs": counts["stuck_jobs"],
        "sources_failing": counts["sources_failing"],
        "stuck": stuck_rows,
        "publish_bodies": bodies,
        "cloud_scores": cloud,
        "sources": dict(sorted(sources.items())),
    }
