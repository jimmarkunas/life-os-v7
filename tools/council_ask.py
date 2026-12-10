"""Ask the LIFE OS council one question from a Mac window, as Jim's paired Buzz account.

    python tools/council_ask.py ask  --key KEY --question TEXT   # one tagged message to each council agent
    python tools/council_ask.py read --key KEY                   # one read of what each agent answered

Why a Mac window: the council agents answer only a tag from their owner (Jim's account) and Buzz's Attention watch did not wake them for the
connector. The Buzz CLI bundled with Buzz.app, paired once to the running desktop (`buzz auth desktop pair`),
posts as Jim. The orchestrator dispatches a Mac window with `agent_dispatch`; that window runs this tool, reads the answers and posts the synthesis.

Guards: community `buzz-production` and channel `life-os-llm-council` are fixed here (no flag changes them); one question per KEY (a second `ask` with the same key
refuses before sending); each agent is tagged exactly once; the tool never waits, polls or schedules: `read` is one read, the caller runs it again when it chooses."""

import argparse
import json
import os
import subprocess
import sys

CHANNEL_NAME = "life-os-llm-council"
AGENTS = (
    (
        "Council Auditor",
        "73b7040ad2fdf6e2c817d44fd76077ca2a19e223c5e185693e0964dec63f695f",
        "Check the question against canonical sources (Jira, Notion, the repo) and flag every fact that does not hold.",
    ),
    (
        "Council Challenger",
        "b1ad679ba77042a0ee425ab738df080e8da2cbfca2288589c6c88e4f2934c522",
        "Argue the strongest case against the proposal.",
    ),
)
BUZZ = "/Applications/Buzz.app/Contents/Resources/bin/buzz"
FORMAT = (
    "Answer once, in this channel's main chat (no thread), in at most 300 words. End with one line "
    "'Verdict: agree / disagree / unknown, and why'. Sign with your own name."
)


def marker(key):
    return f"[council:{key}]"


def buzz(*args):
    relay = os.environ.get("RELAY_URL", "").strip().replace("wss://", "https://", 1)
    if not relay.startswith("https://"):
        sys.exit(
            "council_ask: RELAY_URL is not set; set it to the private Buzz relay address (https://<tailnet-host>:3100)"
        )
    env = dict(os.environ, BUZZ_RELAY_URL=relay)
    done = subprocess.run([os.environ.get("BUZZ_BIN", BUZZ), *args], capture_output=True, text=True, env=env)
    if done.returncode:
        sys.exit(f"council_ask: buzz failed ({done.returncode}): {(done.stderr or done.stdout).strip()[-400:]}")
    return json.loads(done.stdout)


def channel():
    found = buzz("channels", "search", "--query", CHANNEL_NAME, "--exact")
    if len(found) != 1:
        sys.exit(f"council_ask: REFUSED: expected exactly one channel named {CHANNEL_NAME}, found {len(found)}")
    return found[0]["channel_id"]


def messages(limit=100):
    return buzz("messages", "get", "--channel", channel(), "--limit", str(limit))


def ask(key, question, agent_name):
    tag = marker(key)
    if any(tag in m.get("content", "") for m in messages()):
        sys.exit(f"council_ask: REFUSED: key {key} was already asked; use a new key for a new question")
    sent = []
    chan = channel()
    for name, pubkey, role in AGENTS:
        text = f"@{name} {tag} {question}\nYour role: {role} {FORMAT}\n— {agent_name}"
        done = buzz("messages", "send", "--channel", chan, "--content", text, "--mention", pubkey)
        sent.append({"agent": name, "event_id": done.get("event_id"), "accepted": done.get("accepted")})
    return sent


def read(key):
    """Each agent's messages posted after its own tagged question for KEY, one read."""
    msgs = sorted(messages(), key=lambda m: m["created_at"])
    asked = {m["created_at"]: m for m in msgs if marker(key) in m.get("content", "")}
    if not asked:
        sys.exit(f"council_ask: no question with key {key} in the channel")
    start = min(asked)
    out = []
    for name, pubkey, _ in AGENTS:
        mine = [m for m in msgs if m["pubkey"] == pubkey and m["created_at"] >= start]
        out.append(
            {
                "agent": name,
                "answers": [{"event_id": m["id"], "at": m["created_at"], "text": m["content"]} for m in mine],
            }
        )
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("ask")
    a.add_argument("--key", required=True)
    a.add_argument("--question", required=True)
    a.add_argument(
        "--agent", default=os.environ.get("LIFEOS_AGENT_NAME", "a Mac window"), help="signature on the question"
    )
    sub.add_parser("read").add_argument("--key", required=True)
    args = ap.parse_args(argv)
    result = ask(args.key, args.question, args.agent) if args.cmd == "ask" else read(args.key)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
