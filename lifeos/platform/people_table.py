"""The people table: every people source writes its own rows here, and the graph refresh reads only this table.

Why it exists: the refresh used to read six sources inside one 900 s job, so one slow source (Gmail) or one stale
source (LinkedIn) blocked or emptied the rest. Now each source has its own small job and cache that replaces only that
source's rows and records its own last success; the refresh reads the table and never calls a source.

Tables (created with the rest of the store by `lifeos.jobs.store.ensure_schema`, in the existing Hostinger database):
  v7_people         source, seq, name, email, day, row_json, fresh_ct: one row per source row; fresh_ct is when that source last
                    succeeded, as Central wall-clock time
  v7_people_source  source, state (ok, partial, stale, error), reason, error, last_success_ct, last_attempt_ct, row_count, detail

A failed job leaves the source's last good rows in place and records the failure; only a success replaces them.
Private data stays in the store: only counts, states, reasons and times leave.
"""

import json
from datetime import date, datetime

from lifeos.platform.clock import CT as CENTRAL_ZONE

TABLE, STATUS = "v7_people", "v7_people_source"
SOURCES = ("gmail", "calendar", "granola", "memory", "linkedin", "contacts")
CT = CENTRAL_ZONE
CREATE = f"""CREATE TABLE IF NOT EXISTS {TABLE} (
        source VARCHAR(16) NOT NULL,
        seq INT NOT NULL,
        name VARCHAR(255) NOT NULL,
        email VARCHAR(255) NOT NULL,
        day DATE NULL,
        row_json MEDIUMTEXT NOT NULL,
        fresh_ct DATETIME NOT NULL,
        PRIMARY KEY (source, seq),
        KEY ix_people_email (email)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"""
CREATE_STATUS = f"""CREATE TABLE IF NOT EXISTS {STATUS} (
        source VARCHAR(16) NOT NULL PRIMARY KEY,
        state VARCHAR(8) NOT NULL,
        reason VARCHAR(40) NOT NULL,
        error VARCHAR(40) NOT NULL,
        last_success_ct DATETIME NULL,
        last_attempt_ct DATETIME NOT NULL,
        row_count INT NOT NULL,
        detail VARCHAR(255) NOT NULL
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"""
CHUNK = 1000


def now_ct():
    """-> the current Central wall-clock time, without a zone (the form the tables hold)."""
    return datetime.now(CT).replace(tzinfo=None)


def _day(value):
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


class Table:
    """The two tables above. Every call opens its own connection; a store fault raises (the caller names it)."""

    def __init__(self, connect=None):
        if connect is None:
            from lifeos.platform import db  # noqa: PLC0415 - the driver is needed only when a real store is used

            connect = db.connect
        self._connect = connect
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(CREATE)
            cursor.execute(CREATE_STATUS)

    def replace(self, source, rows, detail="", reason="", state="ok", now=None):
        """Replace this source's rows with `rows` in one transaction and record the success. Other sources are untouched."""
        at = now or now_ct()
        with self._connect() as connection:
            connection.begin()
            try:
                with connection.cursor() as cursor:
                    cursor.execute(f"DELETE FROM {TABLE} WHERE source = %s", (source,))
                    for start in range(0, len(rows), CHUNK):
                        cursor.executemany(
                            f"INSERT INTO {TABLE} (source, seq, name, email, day, row_json, fresh_ct) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                            [
                                (
                                    source,
                                    start + i,
                                    str(row.get("name", ""))[:255],
                                    str(row.get("email", ""))[:255],
                                    _day(row.get("day")),
                                    json.dumps(row, sort_keys=True),
                                    at,
                                )
                                for i, row in enumerate(rows[start : start + CHUNK])
                            ],
                        )
                    self._status(cursor, source, state, reason, "", at, at, len(rows), detail)
                connection.commit()
            except Exception:
                connection.rollback()
                raise

    def record(self, source, state, reason="", error="", detail="", now=None):
        """Record a run that did not replace the rows (error, or stale data). The last success and the held rows stay."""
        at = now or now_ct()
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(f"SELECT last_success_ct, row_count FROM {STATUS} WHERE source = %s", (source,))
            held = cursor.fetchone() or (None, 0)
            self._status(cursor, source, state, reason, error, held[0], at, held[1], detail)

    @staticmethod
    def _status(cursor, source, state, reason, error, success, attempt, count, detail):
        cursor.execute(
            f"INSERT INTO {STATUS} (source, state, reason, error, last_success_ct, last_attempt_ct, row_count, detail) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) ON DUPLICATE KEY UPDATE state = VALUES(state), reason = VALUES(reason), "
            "error = VALUES(error), last_success_ct = VALUES(last_success_ct), last_attempt_ct = VALUES(last_attempt_ct), "
            "row_count = VALUES(row_count), detail = VALUES(detail)",
            (source, state, reason[:40], error[:40], success, attempt, count, detail[:255]),
        )

    def statuses(self):
        """-> {source: {state, reason, error, last_success_ct, last_attempt_ct, rows, detail}}."""
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"SELECT source, state, reason, error, last_success_ct, last_attempt_ct, row_count, detail FROM {STATUS}"
            )
            return {
                s: {
                    "state": st,
                    "reason": r,
                    "error": e,
                    "last_success_ct": ok,
                    "last_attempt_ct": tried,
                    "rows": n,
                    "detail": d,
                }
                for s, st, r, e, ok, tried, n, d in cursor.fetchall()
            }

    def rows(self):
        """-> {source: [row dict, ...]} in the order each source wrote them."""
        held = {}
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(f"SELECT source, row_json FROM {TABLE} ORDER BY source, seq")
            for source, payload in cursor.fetchall():
                held.setdefault(source, []).append(json.loads(payload))
        return held
