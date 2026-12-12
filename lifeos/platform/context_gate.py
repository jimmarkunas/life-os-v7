"""WP4: the confidence gate for context items an assistant may show.

Pure functions. An item needs a citation and a confidence at or above the threshold; at most three items pass per
turn; an item already shown in this conversation, or already holding an Agent Inbox row (same key), is dropped, so a
repeat never shows twice. Nothing here acts: an urgent item becomes one Agent Inbox row with a due time through the
existing `send_to_jim` path; no new route and no phone push (UNVERIFIED until a real push is seen).
"""

import hashlib
import re

MAX_ITEMS = 3
THRESHOLD = 0.7
_SPACE = re.compile(r"\s+")


def item_key(item):
    """One stable key per recommendation or commitment: its kind plus the normalized subject."""
    text = _SPACE.sub(" ", str(item.get("subject") or "").lower()).strip()
    return hashlib.sha256(f"{item.get('kind', '')}|{text}".encode()).hexdigest()[:16]


def gate(items, shown=(), inbox_keys=(), threshold=THRESHOLD, limit=MAX_ITEMS):
    """-> {"items": at most `limit` best items, "dropped": {"low_confidence", "uncited", "repeat"}}.

    `shown` holds keys already shown in this conversation (cross-turn); `inbox_keys` the keys of open Inbox rows."""
    seen, out = set(shown) | set(inbox_keys), []
    dropped = {"low_confidence": 0, "uncited": 0, "repeat": 0}
    for item in sorted(items or [], key=lambda i: -float(i.get("confidence") or 0)):
        key = item_key(item)
        if not item.get("cite"):
            dropped["uncited"] += 1
        elif float(item.get("confidence") or 0) < threshold:
            dropped["low_confidence"] += 1
        elif key in seen:
            dropped["repeat"] += 1
        elif len(out) < limit:
            out.append({**item, "key": key})
            seen.add(key)
    return {"items": out, "dropped": dropped}


def inbox_row(item, due, link=""):
    """The Agent Inbox row for an urgent item. `due` is required: no due time, no urgent row."""
    if not due:
        return None
    return {
        "subject": str(item.get("subject") or "")[:120],
        "urgency": "Now",
        "due": due,
        "link": link or str(item.get("cite") or ""),
        "key": "ctx-" + item_key(item),
    }
