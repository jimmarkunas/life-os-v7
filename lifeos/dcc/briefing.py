"""The daily briefing in the Command Center: once a day, from 6 AM Central, the card's hourly run asks the Edge Gateway for
`daily_briefing` and writes the answer into one callout of its own.

Nothing is stored: the callout's last line names the day it was written for, so a later run of that day leaves it alone. When
the gateway gives no briefing the callout says so and the next hourly run asks again. Counts and fixed codes only in logs."""

import http.client
import json
import urllib.request

from lifeos.platform import ct_stamp
from lifeos.platform.notion import report_region

NAME, FROM_HOUR = "Daily briefing", 6
WAIT = 60  # seconds for the one read; the gateway reads its sources live


def ask(environ, urlopen=urllib.request.urlopen):
    """-> (answer, "") or (None, a fixed word)."""
    url, token = (environ.get("LIFEOS_MCP_URL") or "").strip(), (environ.get("LIFEOS_MCP_DCC_BRIEFING") or "").strip()
    if not url.startswith("https://") or not token:
        return None, "not_configured"
    call = {"name": "buzz_read", "arguments": {"operation": "daily_briefing", "arguments": {}}}
    request = urllib.request.Request(
        url,
        data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": call}).encode(),
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": "2025-06-18",
            "Authorization": "Bearer " + token,
            "User-Agent": "life-os-v7",
        },
    )
    try:
        with urlopen(request, timeout=WAIT) as reply:
            said = json.loads(json.loads(reply.read())["result"]["content"][0]["text"])
        answer = said.get("data")  # the gateway's envelope: {ok, contract, operation, data}; a refusal has no data
    except (OSError, http.client.HTTPException, ValueError, KeyError, IndexError, TypeError, AttributeError):
        return None, "unreachable"
    if not isinstance(answer, dict) or answer.get("status") not in ("ok", "partial"):
        return None, "no_briefing"
    return answer, ""


def _text(content, **style):
    return {"type": "text", "text": {"content": content[:1800]}, **({"annotations": style} if style else {})}


def _line(kind, *parts):
    return {"object": "block", "type": kind, kind: {"rich_text": list(parts)}}


def _item(item, words):
    """The gateway's own line for one item (reason, date, next step, sources, code), its title in bold."""
    title = str(item.get("title") or "")
    rest = words.partition(". ")[2].removeprefix(title)
    return _line("numbered_list_item", _text(title, bold=True), _text(rest or " (no detail)"))


def block(answer, now):
    """The callout. The day stands in its last line, which is written last: a write that stops halfway is done again."""
    answer = answer or {}
    lines = str(answer.get("text") or "").splitlines()
    items = [_item(item, words) for item, words in zip(answer.get("items") or [], lines)]
    empty = "Nothing new to raise." if answer else "No briefing yet. The next hourly run asks again."
    missing = ", ".join(str(name) for name in answer.get("not_checked") or [])
    last = f"{'Written' if answer else 'Tried'} {ct_stamp.when(now)}"
    children = [
        _line("heading_3", _text(NAME)),
        *(items or [_line("numbered_list_item", _text(empty))]),
        _line("paragraph", _text(last + (f" · Could not be read: {missing}" if missing else ""), color="gray")),
    ]
    return {"object": "block", "type": "callout", "callout": {"rich_text": [], "children": children}}


def find(client, card_id, fail):
    """-> (the briefing's callout or None, its last line)."""
    for held in report_region.children(client, card_id, fail)[1:]:
        if held.get("type") == "callout":
            lines = [report_region.plain(b).strip() for b in report_region.children(client, held["id"], fail)]
            if lines[:1] == [NAME]:
                return held, lines[-1]
    return None, ""


def write(client, card_id, environ, now, live, fail, asked=ask):
    """-> a fixed word for the log. It runs after the card's own rows are written."""
    held, last = find(client, card_id, fail)
    if now.hour < FROM_HOUR or last.startswith(f"Written {now.month}/{now.day} · "):
        return "not_due"
    if not live:
        return "would_ask"
    answer, why = asked(environ)
    if why == "not_configured":
        return why
    scoped = report_region.ScopedClient(client, card_id, fail)
    report_region.children(scoped, card_id, fail)  # it may write only what this card holds
    report_region._sync(scoped, card_id, [held] if held else [], [block(answer, now)], None, fail, True)
    return why or f"written_{len(answer.get('items') or [])}"
