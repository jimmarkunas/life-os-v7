"""A per-caller call limit for the governed MCP: at most LIMIT calls per WINDOW seconds per verified `sub`, and at most
TOTAL calls per WINDOW seconds across every caller, in memory.

A caller over either limit is refused with HTTP 429 before any tool or gate runs; only a count of recent call times per
key (and one count for all keys) is kept, and keys are the server's own verified subjects. LIMIT lets one assistant
identity run six parallel sessions (six times the old 60); TOTAL keeps the whole gateway under a fixed ceiling.
"""

import threading
import time
from collections import defaultdict, deque

LIMIT, TOTAL, WINDOW = 360, 1200, 60.0
_CALLS, _ALL, _LOCK = defaultdict(deque), deque(), threading.Lock()


def _trim(recent, now):
    while recent and now - recent[0] >= WINDOW:
        recent.popleft()


def allow(key, now=None):
    """True when this call is within both limits (and counts it); False when the caller already made LIMIT calls, or all
    callers together made TOTAL calls, in the last WINDOW seconds. A refused call is not counted.
    """
    now = time.monotonic() if now is None else now
    with _LOCK:
        recent = _CALLS[key]
        _trim(recent, now)
        _trim(_ALL, now)
        if len(recent) >= LIMIT or len(_ALL) >= TOTAL:
            return False
        recent.append(now)
        _ALL.append(now)
        return True


def reset():
    with _LOCK:
        _CALLS.clear()
        _ALL.clear()
