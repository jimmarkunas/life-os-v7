"""Read-only Followup table checks and DDL-derived row-format limits."""

import os
import re

from lifeos.inbox import followup_store, schema as inbox_schema
from lifeos.platform import db

TABLES = followup_store.TABLES
NEEDED = ("CREATE", "SELECT", "INSERT", "UPDATE")
KEY_LIMITS = {"dynamic": 3072, "compressed": 3072, "compact": 767, "redundant": 767}
_COLUMN = re.compile(r"(\w+)\s+(CHAR|VARCHAR)\((\d+)\)")
_KEY = re.compile(r"\bKEY\s*(?:\w+\s*)?\(([^)]*)\)")


def plan():
    return list(followup_store.SCHEMA)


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
        for table, statement in zip(TABLES, plan(), strict=True)
    }


def key_bytes():
    """Compute the largest index width per table under utf8mb4."""
    out = {}
    for table, statement in zip(TABLES, plan(), strict=True):
        widths = {}
        for name, kind, size in _COLUMN.findall(statement):
            chars = int(size) * 4
            widths[name] = chars + (0 if kind == "CHAR" else (1 if chars <= 255 else 2))
        keys = [sum(widths[c.strip()] for c in cols.split(",")) for cols in _KEY.findall(statement)]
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
        return {"check": check(cursor), "tables_in_plan": len(plan())}


class SchemaError(RuntimeError):
    """The message is always a fixed code."""


def apply(cursor):
    before = check(cursor)
    if not before["ready"]:
        raise SchemaError("FOLLOWUP_SCHEMA_NOT_READY")
    if before["tables_present"]:
        raise SchemaError("FOLLOWUP_SCHEMA_TABLES_EXIST")
    for statement in plan():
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


__all__ = ["plan", "check", "run", "key_bytes", "column_counts", "TABLES", "SchemaError", "apply", "apply_stage"]
