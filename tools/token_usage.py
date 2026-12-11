"""Per-ticket token use from this Mac's Claude Code and Codex logs, as one Notion row (LIFE-1278).

    python3 tools/token_usage.py LIFE-1278        one ticket's row, as JSON: the Notion properties to upsert
    python3 tools/token_usage.py --all            every ticket's row, as a JSON object keyed by ticket
    add --since DATE and/or --until DATE (ISO, UTC unless an offset is given) to count only records in that range;
    `python3 tools/repo_metrics.py --usage [LIFE-n] [--since D] [--until D]` prints the same counts as a table.

Claude: ~/.claude/projects/*life-os-v7*/**/*.jsonl; assistant `message.usage` counted once per message id; the ticket is the LIFE number in the
line's `gitBranch` (a session without one goes to its majority ticket, else "Unattributed"). Est. cost is the API list-price equivalent, not what
the Max plan bills; % of weekly = cost / WEEKLY_CAP_USD (provisional).
Codex: ~/.codex/sessions and archived_sessions; the last `token_count` of each session; the ticket is the most-named LIFE number in the user
messages. Codex's own weekly percent (`rate_limits.secondary`) is split across sessions by token share within each weekly window, so it is approximate.
Only counters, branch names and LIFE numbers are read; no message text is kept or printed. Python 3.9+, standard library only.
"""

import collections
import datetime as dt
import glob
import json
import os
import re
import sys

WEEKLY_CAP_USD = (
    944.0  # provisional API-equivalent cap: about $670 of work when Anthropic reported 71% used (Dec 8 2026)
)
# API list prices, USD per million tokens: (input, output, cache read); cache write is 1.25x input (5 minute) or 2x (1 hour)
PRICES = (
    ("fable-5-2", (8.0, 40.0, 0.20)),
    ("fable-5-1", (10.0, 50.0, 0.20)),
    ("fable-5", (10.0, 50.0, 0.20)),
    ("opus-5-5", (4.0, 20.0, 0.20)),
    ("opus-5", (5.0, 25.0, 0.25)),
    ("opus-4", (5.0, 25.0, 0.25)),
    ("sonnet-5-5", (2.0, 10.0, 0.10)),
    ("sonnet-4", (3.0, 15.0, 0.30)),
    ("haiku-5-5", (0.10, 0.50, 0.01)),
)
DEFAULT_PRICE = (5.0, 25.0, 0.25)
TICKET = re.compile(r"LIFE-(\d+)", re.I)
UNATTRIBUTED = "Unattributed"
JIRA = "https://jimmarkunas.atlassian.net/browse/"


def price_for(model):
    model = (model or "").lower()
    for key, price in PRICES:
        if key in model:
            return price
    return DEFAULT_PRICE


def ticket_in(text):
    m = TICKET.search(text or "")
    return "LIFE-" + m.group(1) if m else None


def message_cost(usage, model):
    """-> (cost USD, input tokens incl. cache, output tokens) of one assistant message's usage."""
    p_in, p_out, p_read = price_for(model)
    cache_write = usage.get("cache_creation_input_tokens") or 0
    split = usage.get("cache_creation") or {}
    w5, w1 = split.get("ephemeral_5m_input_tokens"), split.get("ephemeral_1h_input_tokens")
    if w5 is None and w1 is None:
        w5, w1 = cache_write, 0
    fresh, read, out = (
        usage.get("input_tokens") or 0,
        usage.get("cache_read_input_tokens") or 0,
        usage.get("output_tokens") or 0,
    )
    cost = (fresh * p_in + (w5 or 0) * p_in * 1.25 + (w1 or 0) * p_in * 2.0 + read * p_read + out * p_out) / 1e6
    return cost, fresh + cache_write + read, out


def claude_sessions(lines_by_file):
    """-> {ticket: {cost, input, output, calls, first, last}} from {file: [transcript lines]}."""
    out = {}
    for lines in lines_by_file.values():
        seen, rows, votes = set(), [], collections.Counter()
        for line in lines:
            if '"usage"' not in line and '"gitBranch"' not in line:
                continue
            try:
                o = json.loads(line)
            except ValueError:
                continue
            t = ticket_in(o.get("gitBranch"))
            if t:
                votes[t] += 1
            msg = o.get("message") or {}
            usage = msg.get("usage")
            if not usage or o.get("type") != "assistant":
                continue
            mid = msg.get("id")
            if mid and mid in seen:
                continue
            seen.add(mid)
            rows.append((t, msg.get("model"), usage, o.get("timestamp")))
        fallback = votes.most_common(1)[0][0] if votes else UNATTRIBUTED
        for t, model, usage, ts in rows:
            cost, tin, tout = message_cost(usage, model)
            r = out.setdefault(t or fallback, dict(cost=0.0, input=0, output=0, calls=0, first=None, last=None))
            r["cost"] += cost
            r["input"] += tin
            r["output"] += tout
            r["calls"] += 1
            if ts:
                r["first"] = min(r["first"] or ts, ts)
                r["last"] = max(r["last"] or ts, ts)
    return out


def codex_session(lines):
    """-> dict(ticket, tokens, window, peak) for one Codex session's lines, or None when it has no token_count."""
    votes, last, window, peak = collections.Counter(), None, None, 0.0
    for line in lines:
        if '"token_count"' not in line and '"UserMessage"' not in line:
            continue
        try:
            o = json.loads(line)
        except ValueError:
            continue
        p = o.get("payload") or {}
        if p.get("type") == "token_count" and p.get("info"):
            last = p["info"].get("total_token_usage") or last
            sec = (p.get("rate_limits") or {}).get("secondary")
            if sec and sec.get("resets_at") is not None:
                window, peak = sec["resets_at"] // 7200, max(peak, sec.get("used_percent") or 0.0)
        elif p.get("type") == "item_completed" and (p.get("item") or {}).get("type") == "UserMessage":
            for m in TICKET.findall(json.dumps(p["item"].get("content"))):
                votes["LIFE-" + m] += 1
    if not last:
        return None
    return dict(
        ticket=votes.most_common(1)[0][0] if votes else UNATTRIBUTED,
        tokens=last.get("total_tokens") or 0,
        input=last.get("input_tokens") or 0,
        output=last.get("output_tokens") or 0,
        window=window,
        peak=peak,
    )


def codex_tickets(sessions):
    """-> {ticket: {tokens, sessions, pct}}; pct is a fraction of one weekly allowance: each window's peak percent split by token share."""
    totals, peaks = collections.Counter(), {}
    for s in sessions:
        totals[s["window"]] += s["tokens"]
        peaks[s["window"]] = max(peaks.get(s["window"], 0.0), s["peak"])
    out = {}
    for s in sessions:
        r = out.setdefault(s["ticket"], dict(tokens=0, input=0, output=0, sessions=0, pct=0.0))
        r["tokens"] += s["tokens"]
        r["input"] += s["input"]
        r["output"] += s["output"]
        r["sessions"] += 1
        if totals[s["window"]]:
            r["pct"] += peaks[s["window"]] / 100.0 * s["tokens"] / totals[s["window"]]
    return out


def read_lines(path):
    with open(path, errors="ignore") as fh:
        return fh.readlines()


def stamp(value):
    """-> 'YYYY-MM-DDTHH:MM:SS' in UTC from an ISO date or time (a transcript stamp or a --since/--until), or None."""
    if not value:
        return None
    moment = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if moment.tzinfo:
        moment = moment.astimezone(dt.timezone.utc)
    return moment.strftime("%Y-%m-%dT%H:%M:%S")


def collect(home=None, since=None, until=None):
    """-> (Claude by ticket, Codex by ticket), counting only records stamped from `since` up to `until` (both optional).
    A Codex session counts whole when its first record is in range (it has no per-message counts)."""
    home = home or os.path.expanduser("~")
    lo, hi = stamp(since) or "", stamp(until) or "9"

    def inside(line):
        try:
            when = stamp(json.loads(line).get("timestamp"))
        except (ValueError, AttributeError):
            return False
        return bool(when) and lo <= when < hi

    claude = {}
    for path in glob.glob(os.path.join(home, ".claude", "projects", "*life-os-v7*", "**", "*.jsonl"), recursive=True):
        claude[path] = [x for x in read_lines(path) if inside(x)] if (since or until) else read_lines(path)
    codex = []
    for root in ("sessions", "archived_sessions"):
        for path in glob.glob(os.path.join(home, ".codex", root, "**", "*.jsonl"), recursive=True):
            lines = read_lines(path)
            if (since or until) and not (lines and inside(lines[0])):
                continue
            s = codex_session(lines)
            if s:
                codex.append(s)
    return claude_sessions(claude), codex_tickets(codex)


def rows(claude, codex):
    """-> {ticket: Notion properties}; Claude and Codex columns only where that tool touched the ticket."""
    out = {}
    for t in sorted(set(claude) | set(codex)):
        p = {"Ticket": t, "Jira": JIRA + t if t != UNATTRIBUTED else ""}
        c = claude.get(t)
        if c:
            p.update(
                {
                    "Est. cost (USD)": round(c["cost"], 2),
                    "% of weekly allowance": round(c["cost"] / WEEKLY_CAP_USD, 4),
                    "Input tokens": c["input"],
                    "Output tokens": c["output"],
                    "API calls": c["calls"],
                }
            )
            if c["first"]:
                p.update({"date:First active:start": c["first"], "date:First active:is_datetime": 1})
            if c["last"]:
                p.update({"date:Last active:start": c["last"], "date:Last active:is_datetime": 1})
        x = codex.get(t)
        if x:
            p.update(
                {"Codex tokens": x["tokens"], "Codex % of weekly": round(x["pct"], 4), "Codex sessions": x["sessions"]}
            )
        out[t] = p
    return out


def table(claude, codex, only=None):
    """-> printable lines per ticket: Claude input, output, list-price cost; Codex input, output (no price here)."""
    out = ["Ticket | Claude input | Claude output | Claude list-price USD | Codex input | Codex output | Codex cost"]
    for t in sorted(set(claude) | set(codex)):
        if only and t != only:
            continue
        c, x = claude.get(t), codex.get(t)
        cells = ("{:,}".format(c["input"]), "{:,}".format(c["output"]), "{:.2f}".format(c["cost"])) if c else ()
        more = ("{:,}".format(x["input"]), "{:,}".format(x["output"]), "not priced") if x else ()
        out.append(" | ".join((t, *(cells or ("none",) * 3), *(more or ("none",) * 3))))
    return out


def main(argv):
    args = list(argv[1:])
    span = {}
    for flag in ("--since", "--until"):
        if flag in args:
            i = args.index(flag)
            span[flag[2:]] = args[i + 1] if i + 1 < len(args) else ""
            del args[i : i + 2]
    if len(args) != 1 or not (args[0] == "--all" or TICKET.fullmatch(args[0])) or "" in span.values():
        print(__doc__)
        return 2
    table_rows = rows(*collect(**span))
    if args[0] == "--all":
        print(json.dumps(table_rows, indent=1))
        return 0
    key = "LIFE-" + TICKET.fullmatch(args[0]).group(1)
    if key not in table_rows:
        print("no Claude or Codex usage found for " + key, file=sys.stderr)
        return 1
    print(json.dumps(table_rows[key], indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
