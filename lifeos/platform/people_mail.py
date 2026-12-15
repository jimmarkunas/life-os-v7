"""The Gmail people cache: who wrote to or heard from Jim, one row per Gmail message, in the existing Hostinger store.

Why it exists: reading twelve months of Personal Gmail through the gateway takes far longer than one graph refresh may run
(the provider answers about 4 messages a second). The refresh therefore reads only new mail each time and fills the older
months a little more on every run, until the whole window is held. Whoever needs "people from Gmail" reads the graph,
which is built from this cache; the cache is also readable directly with `Cache().load(since_day)` or the two tables below.

Tables (created with the rest of the store by `lifeos.jobs.store.ensure_schema`):
  v7_people_mail        message_id, day (the message's day), people (JSON list of [name, email] from From and To)
  v7_people_mail_cover  k = 'newest' or 'oldest', day: the cache holds every message from `oldest` through `newest`

Private data lives only in the store; nothing from it reaches the repository, a ticket or a log. Counts only leave.
"""

import json
from datetime import date

TABLE, COVER = "v7_people_mail", "v7_people_mail_cover"
CREATE = f"""CREATE TABLE IF NOT EXISTS {TABLE} (
        message_id VARCHAR(40) NOT NULL PRIMARY KEY,
        day DATE NOT NULL,
        people MEDIUMTEXT NOT NULL,
        KEY ix_people_mail_day (day)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"""
CREATE_COVER = f"""CREATE TABLE IF NOT EXISTS {COVER} (
        k VARCHAR(8) NOT NULL PRIMARY KEY,
        day DATE NOT NULL
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"""
MAX_PEOPLE = 200  # one message never stores more than this many people


class Cache:
    """The two tables above. Every call opens its own connection; a store fault raises (the caller names it)."""

    def __init__(self, connect=None):
        if connect is None:
            from lifeos.platform import db  # noqa: PLC0415 - the driver is needed only when a real store is used

            connect = db.connect
        self._connect = connect
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(CREATE)
            cursor.execute(CREATE_COVER)

    def cover(self):
        """-> (newest, oldest) as dates, either None when nothing is held yet."""
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(f"SELECT k, day FROM {COVER}")
            held = {k: day for k, day in cursor.fetchall()}
        return held.get("newest"), held.get("oldest")

    def commit_page(self, messages, newest=None, oldest=None):
        """Store one page of [(message_id, day, [[name, email], ...])] (a message already held is left alone), then move
        the cover. The cover moves only after the messages are stored, so a stop between the two loses nothing."""
        with self._connect() as connection, connection.cursor() as cursor:
            if messages:
                cursor.executemany(
                    f"INSERT IGNORE INTO {TABLE} (message_id, day, people) VALUES (%s, %s, %s)",
                    [(mid, day, json.dumps(people[:MAX_PEOPLE])) for mid, day, people in messages],
                )
            for key, day in (("newest", newest), ("oldest", oldest)):
                if day is not None:
                    cursor.execute(
                        f"INSERT INTO {COVER} (k, day) VALUES (%s, %s) ON DUPLICATE KEY UPDATE day = VALUES(day)",
                        (key, day),
                    )

    def load(self, since_day):
        """-> [(day as date, [[name, email], ...])] for every held message on or after since_day."""
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(f"SELECT day, people FROM {TABLE} WHERE day >= %s ORDER BY day", (since_day,))
            found = cursor.fetchall()
        return [
            (day if isinstance(day, date) else date.fromisoformat(str(day)), json.loads(people))
            for day, people in found
        ]
