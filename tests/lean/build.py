"""One builder per kind of record. The defaults are data in tests/lean/data/<kind>.json; a test names only the values
that matter to it.
"""

import copy
import json
from datetime import date, datetime
from functools import cache
from pathlib import Path

DATA = Path(__file__).with_name("data")


@cache
def _load(name):
    return json.loads((DATA / f"{name}.json").read_text())


def example(name, key=None):
    """Example data as data: a whole file under tests/lean/data, or one entry of it."""
    value = _load(name)
    return copy.deepcopy(value if key is None else value[key])


def make(kind, **over):
    """A record of `kind` from its defaults, with `over` laid on top (a value of None removes the field)."""
    record = example(kind)
    for key, value in over.items():
        if value is None:
            record.pop(key, None)
        else:
            record[key] = value
    return record


def many(kind, count, key="id", **over):
    """`count` records of `kind`, each with its own `key` ("<default>-1", "<default>-2", ...)."""
    base = make(kind, **over)
    return [{**copy.deepcopy(base), key: f"{base.get(key, kind)}-{n}"} for n in range(1, count + 1)]


def _text(value):
    return [{"type": "text", "plain_text": value, "text": {"content": value, "link": None}}]


def props(title=None, title_name="Name", **values):
    """Notion page properties from plain values: str -> rich_text, int/float -> number, bool -> checkbox, date ->
    date, list -> multi_select, ("select", v) / ("status", v) / ("url", v) / ("relation", [ids]) for the rest, and a
    dict is passed through as the raw property. Spaces in names: props(**{"Next Step": "x"}).
    """
    out = {}
    if title is not None:
        out[title_name] = {"type": "title", "title": _text(title)}
    for name, value in values.items():
        if isinstance(value, dict):
            out[name] = value
        elif isinstance(value, tuple):
            kind, inner = value
            if kind in ("select", "status"):
                out[name] = {"type": kind, kind: None if inner is None else {"name": inner}}
            elif kind == "relation":
                out[name] = {"type": "relation", "relation": [{"id": i} for i in inner], "has_more": False}
            else:
                out[name] = {"type": kind, kind: inner}
        elif isinstance(value, bool):
            out[name] = {"type": "checkbox", "checkbox": value}
        elif isinstance(value, (int, float)):
            out[name] = {"type": "number", "number": value}
        elif isinstance(value, (date, datetime)):
            out[name] = {"type": "date", "date": {"start": value.isoformat()}}
        elif isinstance(value, list):
            out[name] = {"type": "multi_select", "multi_select": [{"name": v} for v in value]}
        elif value is None:
            out[name] = {"type": "rich_text", "rich_text": []}
        else:
            out[name] = {"type": "rich_text", "rich_text": _text(str(value))}
    return out
