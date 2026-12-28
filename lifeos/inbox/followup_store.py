"""Transactional, scoped Followup persistence with fixed errors and readback checks."""

import json
import os
import re
from contextlib import contextmanager
from lifeos.inbox import schema as inbox_schema
from lifeos.inbox.ledger import digest, stamp
from lifeos.inbox.model import UNRELEASED_WORKSPACES, WORKSPACES
from lifeos.platform.fixed_code import fixed
from lifeos.platform import db
from lifeos.platform.followup_readers import SOURCES

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS v7_followup_threads (
        thread_id CHAR(64) NOT NULL, workspace VARCHAR(20) NOT NULL, account VARCHAR(80) NOT NULL, outcome VARCHAR(120) NOT NULL, klass VARCHAR(16) NOT NULL,
        owner VARCHAR(10) NOT NULL, state VARCHAR(14) NOT NULL, checkpoint_at VARCHAR(24) NOT NULL, checkpoint_basis VARCHAR(10) NOT NULL, confidence VARCHAR(6) NOT NULL,
        source_refs VARCHAR(1200) NOT NULL, evidence_fp CHAR(64) NOT NULL, resolution VARCHAR(10) NOT NULL, version INT NOT NULL, first_seen VARCHAR(24) NOT NULL,
        last_accepted VARCHAR(24) NOT NULL,
        PRIMARY KEY (thread_id), KEY ix_followup_thread_scope (workspace, account, resolution)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS v7_followup_checkpoints (
        workspace VARCHAR(20) NOT NULL, account VARCHAR(80) NOT NULL, source VARCHAR(16) NOT NULL, cursor_value VARCHAR(200) NOT NULL, accepted_at VARCHAR(24) NOT NULL,
        PRIMARY KEY (workspace, account, source)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS v7_followup_overrides (
        thread_id CHAR(64) NOT NULL, checkpoint_at VARCHAR(24) NOT NULL, set_by VARCHAR(80) NOT NULL, set_at VARCHAR(24) NOT NULL, PRIMARY KEY (thread_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS v7_followup_suppressions (
        thread_id CHAR(64) NOT NULL, fingerprint CHAR(64) NOT NULL, reason VARCHAR(10) NOT NULL, at VARCHAR(24) NOT NULL, PRIMARY KEY (thread_id, fingerprint)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS v7_followup_payload (
        scope_key VARCHAR(190) NOT NULL, payload MEDIUMTEXT NOT NULL, generated_at VARCHAR(32) NOT NULL, state VARCHAR(16) NOT NULL,
        PRIMARY KEY (scope_key)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
)
TABLES = tuple(statement.split("EXISTS ")[1].split(" ")[0] for statement in SCHEMA)
CLASSES = ("waiting", "owed", "value_add", "outcome_thread")
OWNERS = ("jim", "external", "ambiguous")
STATES = ("needs_action", "waiting", "upcoming", "review")
BASES = ("source", "suggested", "")
CONFIDENCE = ("low", "medium", "high")
RESOLUTIONS = ("open", "closed", "dismissed")
PAYLOAD_STATES = ("PASS", "DEGRADED")
PAYLOAD_MAX = 1_000_000  # characters of JSON per payload; the column is MEDIUMTEXT (16 MB)
THREAD_COLUMNS = tuple(re.findall(r"(?:^|,)\s*(\w+)\s+\w+", SCHEMA[0].split("PRIMARY KEY", 1)[0].split("(", 1)[1]))
CONTENT = THREAD_COLUMNS[3:12]


class FollowupRejected(ValueError):
    """The input was refused before anything was written; `str(error)` is a fixed reason word."""


class FollowupStoreError(RuntimeError):
    """`str(error)` is a fixed code (FOLLOWUP_STORE_UNAVAILABLE or FOLLOWUP_READBACK_MISMATCH)."""


def thread_id(workspace, account, identity_key):
    return digest(f"{workspace}|{account}|{identity_key}")


def _need(condition, reason):
    if not condition:
        raise FollowupRejected(reason)


def _scope(workspace, account):
    _need(workspace not in UNRELEASED_WORKSPACES, "workspace_not_released")
    _need(workspace in WORKSPACES, "workspace_unknown")
    _need(isinstance(account, str) and 0 < len(account) <= 80, "account_invalid")


def normalize(workspace, account, item):
    _need(isinstance(item, dict), "thread_invalid")
    key = item.get("identity_key")
    _need(isinstance(key, str) and 0 < len(key) <= 200, "identity_invalid")
    _need(item.get("klass") in CLASSES, "class_unknown")
    _need(item.get("owner") in OWNERS, "owner_unknown")
    _need(item.get("state") in STATES, "state_unknown")
    basis, checkpoint = item.get("checkpoint_basis", ""), item.get("checkpoint_at", "")
    _need(basis in BASES, "basis_unknown")
    _need((checkpoint == "") == (basis == ""), "checkpoint_basis_mismatch")
    _need(checkpoint == "" or (len(checkpoint) == 20 and checkpoint.endswith("Z")), "checkpoint_not_utc")
    _need(item.get("confidence") in CONFIDENCE, "confidence_unknown")
    outcome = item.get("outcome", "")
    _need(isinstance(outcome, str) and 0 < len(outcome) <= 120, "outcome_invalid")
    refs = item.get("source_refs") or []
    _need(isinstance(refs, (list, tuple)) and 0 < len(refs) <= 5, "source_refs_invalid")
    _need(
        all(isinstance(r, str) and len(r) <= 200 and r.startswith(("https://", "concord://")) for r in refs),
        "source_ref_invalid",
    )
    fingerprint = item.get("evidence_fp")
    _need(isinstance(fingerprint, str) and len(fingerprint) == 64, "evidence_fp_invalid")
    seen = item.get("seen_at", "")
    _need(seen == "" or (isinstance(seen, str) and len(seen) == 20 and seen.endswith("Z")), "seen_not_utc")
    return {
        "thread_id": thread_id(workspace, account, key),
        "workspace": workspace,
        "account": account,
        "outcome": outcome,
        "klass": item["klass"],
        "owner": item["owner"],
        "state": item["state"],
        "checkpoint_at": checkpoint,
        "checkpoint_basis": basis,
        "confidence": item["confidence"],
        "source_refs": json.dumps(sorted(set(refs)), separators=(",", ":")),
        "evidence_fp": fingerprint,
        **({"seen_at": seen} if seen else {}),  # not a column: it sets first_seen (see `_upsert`)
    }


def scope_key(workspace, account):
    return f"{workspace}|{account}"


class FollowupStore:
    def __init__(self, connect):
        self._connect = connect

    @contextmanager
    def _cursor(self):
        with (
            fixed(Exception, FollowupStoreError, "FOLLOWUP_STORE_UNAVAILABLE"),
            self._connect() as connection,
            connection.cursor() as cursor,
        ):
            yield connection, cursor

    def ensure_schema(self):
        with self._cursor() as (_, cursor):
            for statement in SCHEMA:
                cursor.execute(statement)

    def _read(self, sql, args=(), fetch="all"):
        with self._cursor() as (_, cursor):
            cursor.execute(sql, tuple(args))
            return cursor.fetchone() if fetch == "one" else cursor.fetchall()

    @contextmanager
    def _transaction(self, keep=None):
        with (
            fixed(Exception, FollowupStoreError, "FOLLOWUP_STORE_UNAVAILABLE", keep=keep or ()),
            self._connect() as connection,
        ):
            connection.begin()
            try:
                with connection.cursor() as cursor:
                    yield cursor
                connection.commit()
            except BaseException:
                connection.rollback()
                raise

    def accept(self, workspace, account, source, items, cursor_value, now, complete=True):
        """Atomically upsert threads and optionally advance a fully-read source cursor."""
        _scope(workspace, account)
        _need(source in SOURCES, "source_not_approved")
        _need(isinstance(cursor_value, str) and len(cursor_value) <= 200, "cursor_invalid")
        rows = [normalize(workspace, account, item) for item in items]
        _need(len({r["thread_id"] for r in rows}) == len(rows), "duplicate_thread")
        stamped = stamp(now)
        out = {"written": 0, "unchanged": 0, "suppressed": 0, "cursor_advanced": False}
        expected = []
        with self._transaction(FollowupStoreError) as cursor:
            for row in rows:
                wanted = self._upsert(cursor, row, stamped, out)
                if wanted:
                    expected.append(wanted)
            for wanted in expected:
                cursor.execute(
                    f"SELECT {', '.join(THREAD_COLUMNS)} FROM v7_followup_threads WHERE thread_id=%s AND workspace=%s AND account=%s",
                    (wanted["thread_id"], workspace, account),
                )
                found = cursor.fetchone()
                if not found or any(
                    dict(zip(THREAD_COLUMNS, found, strict=True))[k] != wanted[k]
                    for k in CONTENT + ("thread_id", "resolution")
                ):
                    raise FollowupStoreError("FOLLOWUP_READBACK_MISMATCH")
            if complete:
                self._advance(cursor, workspace, account, source, cursor_value, stamped)
                out["cursor_advanced"] = True
        return out

    def _upsert(self, cursor, row, stamped, out):
        cursor.execute(
            f"SELECT {', '.join(THREAD_COLUMNS)} FROM v7_followup_threads WHERE thread_id=%s", (row["thread_id"],)
        )
        found = cursor.fetchone()
        # first_seen is the day the thread was seen (the meeting day, or the item's own date) when the evidence carries one
        # earlier than this run, else this run's time; a stored row with a later first_seen is moved back to that day
        seen = min(stamped, row.get("seen_at") or stamped)
        if not found:
            full = {**row, "resolution": "open", "version": 1, "first_seen": seen, "last_accepted": stamped}
            cursor.execute(
                f"INSERT INTO v7_followup_threads ({', '.join(THREAD_COLUMNS)}) VALUES ({', '.join(['%s'] * len(THREAD_COLUMNS))})",
                [full[c] for c in THREAD_COLUMNS],
            )
            out["written"] += 1
            return full
        current = dict(zip(THREAD_COLUMNS, found, strict=True))
        if seen < current["first_seen"]:
            cursor.execute(
                "UPDATE v7_followup_threads SET first_seen=%s WHERE thread_id=%s AND first_seen=%s",
                (seen, row["thread_id"], current["first_seen"]),
            )
            current["first_seen"] = seen
        reopen = False
        if current["resolution"] != "open":
            cursor.execute(
                "SELECT 1 FROM v7_followup_suppressions WHERE thread_id=%s AND fingerprint=%s",
                (row["thread_id"], row["evidence_fp"]),
            )
            if cursor.fetchone():
                out["suppressed"] += 1
                return None
            reopen = True
        if not reopen and all(current[k] == row[k] for k in CONTENT):
            out["unchanged"] += 1
            return {**current}
        fields = CONTENT + ("resolution", "last_accepted", "version")
        changes = {
            **{k: row[k] for k in CONTENT},
            "resolution": "open",
            "last_accepted": stamped,
            "version": current["version"] + 1,
        }
        assignments = ", ".join(f"{key}=%s" for key in fields)
        cursor.execute(
            f"UPDATE v7_followup_threads SET {assignments} WHERE thread_id=%s AND version=%s",
            [changes[k] for k in fields] + [row["thread_id"], current["version"]],
        )
        if cursor.rowcount != 1:
            raise FollowupStoreError("FOLLOWUP_STORE_UNAVAILABLE")
        out["written"] += 1
        return {**current, **changes}

    @staticmethod
    def _advance(cursor, workspace, account, source, cursor_value, stamped):
        cursor.execute(
            "INSERT INTO v7_followup_checkpoints (workspace, account, source, cursor_value, accepted_at) "
            "VALUES (%s,%s,%s,%s,%s) ON DUPLICATE KEY UPDATE cursor_value=VALUES(cursor_value), accepted_at=VALUES(accepted_at)",
            (workspace, account, source, cursor_value, stamped),
        )

    def resolve(self, workspace, account, identity_key, resolution, evidence_fp, now):
        _scope(workspace, account)
        _need(resolution in ("closed", "dismissed"), "resolution_unknown")
        _need(isinstance(evidence_fp, str) and len(evidence_fp) == 64, "evidence_fp_invalid")
        tid = thread_id(workspace, account, identity_key)
        with self._transaction() as cursor:
            cursor.execute(
                "INSERT IGNORE INTO v7_followup_suppressions (thread_id, fingerprint, reason, at) VALUES (%s,%s,%s,%s)",
                (tid, evidence_fp, resolution, stamp(now)),
            )
            cursor.execute(
                "UPDATE v7_followup_threads SET resolution=%s, version=version+1, last_accepted=%s WHERE thread_id=%s AND workspace=%s AND account=%s AND resolution='open'",
                (resolution, stamp(now), tid, workspace, account),
            )
            changed = cursor.rowcount == 1
        return changed

    def set_override(self, workspace, account, identity_key, checkpoint_at, set_by, now):
        _scope(workspace, account)
        _need(
            isinstance(checkpoint_at, str) and len(checkpoint_at) == 20 and checkpoint_at.endswith("Z"),
            "checkpoint_not_utc",
        )
        tid = thread_id(workspace, account, identity_key)
        with self._cursor() as (_, cursor):
            cursor.execute(
                "SELECT 1 FROM v7_followup_threads WHERE thread_id=%s AND workspace=%s AND account=%s",
                (tid, workspace, account),
            )
            if not cursor.fetchone():
                return False
            cursor.execute(
                "INSERT INTO v7_followup_overrides (thread_id, checkpoint_at, set_by, set_at) VALUES (%s,%s,%s,%s) "
                "ON DUPLICATE KEY UPDATE checkpoint_at=VALUES(checkpoint_at), set_by=VALUES(set_by), set_at=VALUES(set_at)",
                (tid, checkpoint_at, set_by, stamp(now)),
            )
        return True

    def threads(self, workspace, account):
        _scope(workspace, account)
        rows = self._read(
            f"SELECT {', '.join('t.' + c for c in THREAD_COLUMNS)}, o.checkpoint_at FROM v7_followup_threads t LEFT JOIN v7_followup_overrides o ON o.thread_id = t.thread_id "
            "WHERE t.workspace=%s AND t.account=%s ORDER BY t.thread_id",
            (workspace, account),
        )
        out = []
        for row in rows:
            thread = dict(zip(THREAD_COLUMNS, row[:-1], strict=True))
            override = row[-1]
            thread["effective_checkpoint"] = override or thread["checkpoint_at"]
            thread["checkpoint_basis_effective"] = "override" if override else thread["checkpoint_basis"]
            thread["source_refs"] = json.loads(thread["source_refs"])
            out.append(thread)
        return out

    def cursor_for(self, workspace, account, source):
        _scope(workspace, account)
        row = self._read(
            "SELECT cursor_value, accepted_at FROM v7_followup_checkpoints WHERE workspace=%s AND account=%s AND source=%s",
            (workspace, account, source),
            "one",
        )
        return {"cursor": row[0], "accepted_at": row[1]} if row else None

    def save_payload(self, workspace, account, payload):
        """Validate, upsert, and verify the single payload row for this scope."""
        _scope(workspace, account)
        _need(isinstance(payload, dict), "payload_invalid")
        _need(payload.get("workspace") == workspace and payload.get("account") == account, "payload_scope_mismatch")
        _need(payload.get("state") in PAYLOAD_STATES, "payload_state_invalid")
        generated = payload.get("generated_at")
        _need(isinstance(generated, str) and 0 < len(generated) <= 32, "payload_time_invalid")
        try:
            text = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        except (TypeError, ValueError):
            raise FollowupRejected("payload_invalid") from None
        _need(len(text) <= PAYLOAD_MAX, "payload_too_large")
        with self._cursor() as (_, cursor):
            cursor.execute(
                "INSERT INTO v7_followup_payload (scope_key, payload, generated_at, state) VALUES (%s,%s,%s,%s) "
                "ON DUPLICATE KEY UPDATE payload=VALUES(payload), generated_at=VALUES(generated_at), state=VALUES(state)",
                (scope_key(workspace, account), text, generated, payload["state"]),
            )
        if self.load_payload(workspace, account) != json.loads(text):
            raise FollowupStoreError("FOLLOWUP_READBACK_MISMATCH")
        return True

    def load_payload(self, workspace, account):
        _scope(workspace, account)
        row = self._read(
            "SELECT payload, generated_at, state FROM v7_followup_payload WHERE scope_key=%s",
            (scope_key(workspace, account),),
            "one",
        )
        if not row:
            return None
        try:
            payload = json.loads(row[0])
        except ValueError:
            raise FollowupStoreError("FOLLOWUP_READBACK_MISMATCH") from None
        if not isinstance(payload, dict) or payload.get("generated_at") != row[1] or payload.get("state") != row[2]:
            raise FollowupStoreError("FOLLOWUP_READBACK_MISMATCH")
        return payload


KEY_LIMITS = {"dynamic": 3072, "compressed": 3072, "compact": 767, "redundant": 767}
_COLUMN = re.compile(r"(\w+)\s+(CHAR|VARCHAR)\((\d+)\)")
_KEY = re.compile(r"\bKEY\s*(?:\w+\s*)?\(([^)]*)\)")


def plan():
    return list(SCHEMA)


def _parts(statement):
    body = statement[statement.index("(") + 1 : statement.rindex(")")]
    parts, depth, current = [], 0, ""
    for char in body:
        depth += (char == "(") - (char == ")")
        if char == "," and depth == 0:
            parts.append(current.strip())
            current = ""
        else:
            current += char
    return parts + [current.strip()]


def column_counts():
    """Count each table's columns from the canonical DDL."""
    return {
        table: sum(1 for part in _parts(statement) if not re.match(r"(PRIMARY|UNIQUE|KEY)\b", part))
        for table, statement in zip(TABLES, SCHEMA, strict=True)
    }


def key_bytes():
    """Compute the largest index width per table under utf8mb4."""
    out = {}
    for table, statement in zip(TABLES, SCHEMA, strict=True):
        widths = {}
        for name, kind, size in _COLUMN.findall(statement):
            chars = int(size) * 4
            widths[name] = chars + (0 if kind == "CHAR" else (1 if chars <= 255 else 2))
        keys = [sum(widths[column.strip()] for column in cols.split(",")) for cols in _KEY.findall(statement)]
        out[table] = max(keys)
    return out


def check(cursor):
    largest = max(key_bytes().values())
    out = {
        "server": None,
        "version": None,
        "row_format": None,
        "tables_present": [],
        "grants": None,
        "largest_key_bytes": largest,
        "key_limit_bytes": None,
        "keys_fit": None,
    }

    def attempt(read, default=None):
        try:
            return read()
        except Exception:  # noqa: BLE001
            return default

    version = attempt(lambda: str(inbox_schema._one(cursor, "SELECT VERSION()") or ""))
    if version is not None:
        out["server"] = "mariadb" if "mariadb" in version.lower() else "mysql"
        found = re.match(r"(\d+)\.(\d+)", version)
        out["version"] = f"{found.group(1)}.{found.group(2)}" if found else None
    out["row_format"] = attempt(lambda: str(inbox_schema._one(cursor, "SELECT @@innodb_default_row_format")).lower())
    if out["row_format"] is not None:
        out["key_limit_bytes"] = KEY_LIMITS.get(out["row_format"])
        out["keys_fit"] = None if out["key_limit_bytes"] is None else largest <= out["key_limit_bytes"]
    out["tables_present"] = attempt(lambda: sorted(str(row[0]) for row in _tables(cursor) if str(row[0]) in TABLES), [])
    out["grants"] = attempt(lambda: inbox_schema._grants(cursor))
    out["ready"] = bool(out["keys_fit"] and out["grants"] and all(out["grants"].values()))
    return out


def _tables(cursor):
    cursor.execute("SHOW TABLES LIKE 'v7\\_followup\\_%'")
    return cursor.fetchall()


def run(limit, live):
    with db.connect() as connection, connection.cursor() as cursor:
        return {"check": check(cursor), "tables_in_plan": len(SCHEMA)}


class SchemaError(RuntimeError):
    """The message is always a fixed code."""


def apply(cursor):
    before = check(cursor)
    if not before["ready"]:
        raise SchemaError("FOLLOWUP_SCHEMA_NOT_READY")
    if before["tables_present"]:
        raise SchemaError("FOLLOWUP_SCHEMA_TABLES_EXIST")
    for statement in SCHEMA:
        cursor.execute(statement)
    after = check(cursor)
    expected, columns, rows = column_counts(), {}, {}
    for table in TABLES:
        cursor.execute(f"SHOW COLUMNS FROM {table}")
        columns[table] = len(cursor.fetchall())
        cursor.execute(f"SELECT COUNT(*) FROM {table}")
        rows[table] = int(cursor.fetchone()[0])
    verified = after["tables_present"] == sorted(TABLES) and columns == expected and not any(rows.values())
    if not verified:
        raise SchemaError("FOLLOWUP_SCHEMA_VERIFY_FAILED")
    return {"created": sorted(TABLES), "columns": columns, "rows": rows, "verified": True}


def apply_stage(limit, live):
    with db.connect() as connection, connection.cursor() as cursor:
        if os.environ.get("SCHEMA_CONFIRM") != "APPLY":
            return {"dry_run": True, "check": check(cursor)}
        return apply(cursor)


PRUNE_AGE_HOURS = 24  # the Followup run refreshes every personal scope it still serves each hour
PRUNE_MAX = 10


def prune_stage(limit, live):
    """Personal Followup payload rows no run has refreshed for 24 hours (an account no longer configured): counts and ages
    only, never a scope name. Deletes those rows only when SCHEMA_CONFIRM is DELETE (Jim, Dec 16 2026), at most ten, and
    reads the table back; threads, checkpoints and every fresh payload stay."""
    from datetime import datetime, timezone  # noqa: PLC0415

    now = datetime.now(timezone.utc)
    with db.connect() as connection, connection.cursor() as cursor:
        cursor.execute("SELECT scope_key, generated_at FROM v7_followup_payload WHERE LEFT(scope_key,9)='personal|'")
        rows = cursor.fetchall()
        old, ages, unreadable = [], [], 0
        for key, generated in rows:
            try:
                at = datetime.fromisoformat(str(generated))
            except ValueError:
                unreadable += 1
                continue
            if at.tzinfo is None:
                unreadable += 1
                continue
            age = (now - at).total_seconds() / 3600
            if age > PRUNE_AGE_HOURS:
                old.append((key, generated))
                ages.append(round(age, 1))
        out = {"personal_rows": len(rows), "old": len(old), "old_age_hours": sorted(ages), "unreadable": unreadable}
        if os.environ.get("SCHEMA_CONFIRM") != "DELETE":
            return {"dry_run": True, **out}
        if len(old) > PRUNE_MAX:
            raise SchemaError("FOLLOWUP_PRUNE_TOO_MANY")
        deleted = 0
        for key, generated in old:
            cursor.execute("DELETE FROM v7_followup_payload WHERE scope_key=%s AND generated_at=%s", (key, generated))
            deleted += cursor.rowcount
        cursor.execute("SELECT COUNT(*) FROM v7_followup_payload WHERE LEFT(scope_key,9)='personal|'")
        left = int(cursor.fetchone()[0])
    if deleted != len(old) or left != len(rows) - deleted:
        raise SchemaError("FOLLOWUP_PRUNE_VERIFY_FAILED")
    return {**out, "deleted": deleted, "personal_rows_left": left}


__all__ = [
    "FollowupStore",
    "FollowupRejected",
    "FollowupStoreError",
    "SCHEMA",
    "TABLES",
    "SOURCES",
    "thread_id",
    "scope_key",
    "normalize",
    "KEY_LIMITS",
    "plan",
    "column_counts",
    "key_bytes",
    "check",
    "run",
    "SchemaError",
    "apply",
    "apply_stage",
]
