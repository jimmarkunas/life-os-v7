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
                "community": "buzz-production",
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


def post(port, headers, body, path="/events"):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=body.encode(), headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=5) as r:  # noqa: S310 - loopback fixture only
        return json.load(r)["result"]


def main(argv=None):
    """`send <event_id> [--wrong-watch]`, `revoke <event_id>`: reads the synthetic secret and the newest watch pin from the private state folder."""
    import argparse
    import os

    from lifeos.edge.chatgpt_ext.server import STATE

    parser = argparse.ArgumentParser(description="Synthetic signed Buzz events for the supervised UAT.")
    parser.add_argument("action", choices=("send", "revoke"))
    parser.add_argument("event_id")
    parser.add_argument("--wrong-watch", action="store_true", help="name a pin no chat holds")
    parser.add_argument("--admin-port", type=int, default=8766)
    args = parser.parse_args(argv)
    if args.action == "revoke":
        print(post(args.admin_port, {}, args.event_id, "/revoke"))
        return
    with open(os.path.join(STATE, "secret")) as f:
        secret = f.read().strip()
    with open(os.path.join(STATE, "watches.json")) as f:
        pin = "not-a-real-pin" if args.wrong_watch else json.load(f)[-1]
    print(post(args.admin_port, *make(secret, pin, args.event_id)))


if __name__ == "__main__":
    main()
