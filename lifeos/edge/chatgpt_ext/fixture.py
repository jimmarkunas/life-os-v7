"""The synthetic event fixture: builds a signed Buzz-shaped event for a watch and posts it to the local server's `/events` door. No Buzz, relay or
network beyond loopback is involved."""

import json
import time
import urllib.request

from lifeos.edge.chatgpt_ext.gate import sign


def make(secret, watch, event_id, name="buzz.completion", case="poc-b", stamp=None):
    """-> (headers, body) for one signed event, shaped like the Buzz event delivery and carrying no message text."""
    stamp = str(int(time.time()) if stamp is None else stamp)
    body = json.dumps(
        {
            "eventId": event_id,
            "name": name,
            "timestamp": int(stamp),
            "data": {
                "eventId": event_id,
                "sender": "claude-code",
                "community": "pilot",
                "channel": "life-os",
                "case": case,
                "watch": watch,
            },
        }
    )
    return {
        "webhook-id": event_id,
        "webhook-timestamp": stamp,
        "webhook-signature": sign(secret, event_id, stamp, body),
    }, body


def post(port, headers, body):
    req = urllib.request.Request(f"http://127.0.0.1:{port}/events", data=body.encode(), headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=5) as r:  # noqa: S310 - loopback fixture only
        return json.load(r)["result"]
