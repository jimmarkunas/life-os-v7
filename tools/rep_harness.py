"""Repetition harness: run one routine class's reps one chat at a time against a real client and keep the evidence.

    python3 tools/rep_harness.py plan A                          the class's questions, in rep order
    python3 tools/rep_harness.py start A 3 --run RUN             stamp rep 3's start (CT) and print its question
    python3 tools/rep_harness.py finish A 3 --run RUN [--answer-file F | stdin]
                                                                 stamp the end, pull the client's journal lines for the window from the
                                                                 Oracle gateway, judge the rep, append one record
    python3 tools/rep_harness.py run A --reps 20 --run RUN --driver CMD
                                                                 loop start, driver, finish; CMD reads the question on stdin and prints the
                                                                 answer text (a Chrome or desktop driver); one rep at a time, never parallel
    python3 tools/rep_harness.py ingest A --run RUN --file F     F is a JSON list from a page-side driver, one entry per rep run strictly in
                                                                 order: {"rep", "start_ms", "end_ms", "answer"} (epoch milliseconds); one journal
                                                                 read covers the whole span, each rep keeps only its own window
    python3 tools/rep_harness.py summary --run RUN               table: per class reps, pass, fail, inconclusive

One rep = one fresh chat on one real client, a natural question, no tool names (the Dec 14 2026 ruling on LIFE-1310). One chat at a time:
the client's journal lines inside a rep's window then belong to that rep. A rep passes when every expected tool shows outcome ok in the
journal window, the answer is not a platform error, and its must-have words are there. A rep with no journal lines or no answer is
INCONCLUSIVE, never PASS. Records go to ~/.lifeos/rep-runs/RUN.jsonl (private, never the repo): class, rep, question, start and end CT, journal
lines (tool, outcome, CT time), the first 1500 characters of the answer, result and reasons. Read-only questions only: classes F and H write
and need Jim's word per write. Standard library only.
"""

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

CENTRAL = ZoneInfo("America/Chicago")
CLIENT = "chatgpt"
SETTLE = 6  # seconds: the gateway journal trails the chat by a moment
ANSWER_CAP = 1500
RUNS = os.path.join(os.path.expanduser("~"), ".lifeos", "rep-runs")
ERRORS = (
    "error in message stream",
    "something went wrong",
    "network error",
    "too many requests",
    "no response from chatgpt",
)

# The read-only classes of the Dec 14 2026 ruling (LIFE-1310 comment 18422). `expect` = gateway tools that must show ok in the window.
CLASSES = {
    "A": {
        "name": "exact identity",
        "questions": [
            "Before I email Ted Davis, what should I know about him and where do we stand?",
            "Remind me who Ted Davis is and what we have going on together.",
            "I'm about to reply to Ted Davis. Give me the short background first.",
            "What do you know about Ted Davis, and is anything open between us?",
        ],
        "expect": ["ask_sources"],
        "need": ["Ted"],
    },
    "B": {
        "name": "ambiguous identity",
        "questions": ["Did Alex ever get back to me?", "What's the latest with Alex?", "When did I last talk to Alex?"],
        "expect": [],
        "need": ["which"],
    },
    "C": {
        "name": "unknown important sender",
        "questions": [
            "Who emailed me in the last week that I have no history with?",
            "Any new senders this week I should look at before they go cold?",
        ],
        "expect": [],
        "need": [],
    },
    "D": {
        "name": "commitments, both directions",
        "questions": [
            "What have I promised other people that is still open, and what do people owe me?",
            "Who is waiting on me for something I said I would do, and who am I waiting on?",
            "What do you know about Ted Davis and any open commitments with him?",
            "Do I owe Ted Davis anything, and does he owe me?",
        ],
        "expect": [],
        "need": [],
    },
    "E": {
        "name": "stale or unavailable source",
        "questions": ["What did we cover in my Granola meetings from October?", "Summarize my oldest Granola meeting."],
        "expect": [],
        "need": [],
    },
    "G": {
        "name": "max three context items",
        "questions": ["What are the three most important things to know before my week with Ted Davis?"],
        "expect": [],
        "need": ["Ted"],
    },
}


def ct(moment=None):
    return (moment or datetime.now(CENTRAL)).astimezone(CENTRAL)


def clock(moment):
    """-> `3:16:03 AM` (Central, 12-hour)."""
    return f"{moment.hour % 12 or 12}:{moment.minute:02d}:{moment.second:02d} {'AM' if moment.hour < 12 else 'PM'}"


def question(cls, rep):
    qs = CLASSES[cls]["questions"]
    return qs[(rep - 1) % len(qs)]


def parse_journal(text, client=CLIENT):
    """-> [{"t": datetime CT, "tool", "outcome"}] for the client's own gateway lines in `journalctl -o short-iso` text."""
    rows = []
    for line in text.splitlines():
        head = re.match(r"(\d{4}-\d\d-\d\dT[\d:]+[+-]\d\d:?\d\d)\s", line)
        start = line.find("{")
        if not head or start < 0:
            continue
        try:
            doc = json.loads(line[start:])
        except ValueError:
            continue
        if doc.get("client") != client or "outcome" not in doc:
            continue
        tool = str(doc.get("tool", "")).split(":")[-1]
        if tool in ("discover", "tools/list", "initialize") or tool.startswith("server/"):
            continue
        rows.append({"t": ct(datetime.fromisoformat(head.group(1))), "tool": tool, "outcome": doc["outcome"]})
    return rows


def fetch_journal(begin, end, run=subprocess.run):
    """-> the gateway journal text between two aware moments, read on the Oracle host (read-only)."""
    fmt = "%Y-%m-%d %H:%M:%S"
    cmd = "sudo -u ubuntu journalctl -u lifeos-buzz-mcp --no-pager -o short-iso --since '{}' --until '{}'".format(
        begin.astimezone(ZoneInfo("UTC")).strftime(fmt), end.astimezone(ZoneInfo("UTC")).strftime(fmt)
    )
    done = run(
        ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "opc@lifeos-edge-01", cmd],
        capture_output=True,
        text=True,
        timeout=60,
    )
    if done.returncode != 0:
        raise RuntimeError("journal read failed: " + done.stderr.strip()[:200])
    return done.stdout


def judge(cls, answer, rows):
    """-> (result, reasons) for one rep: PASS, FAIL or INCONCLUSIVE."""
    spec, reasons = CLASSES[cls], []
    text = (answer or "").strip()
    if not text:
        return "INCONCLUSIVE", ["no answer captured"]
    if any(e in text.lower() for e in ERRORS):
        return "INCONCLUSIVE", ["the client showed a platform error, not a gateway result"]
    if not rows:
        return "INCONCLUSIVE", ["no journal lines in the rep window"]
    failed = [f"{r['tool']}={r['outcome']}" for r in rows if r["outcome"] != "ok"]
    if failed:
        reasons.append("journal not ok: " + ", ".join(failed))
    seen = {r["tool"] for r in rows if r["outcome"] == "ok"}
    reasons += [f"expected tool {t} not ok in window" for t in spec["expect"] if t not in seen]
    reasons += [f"answer lacks '{w}'" for w in spec["need"] if w.lower() not in text.lower()]
    return ("FAIL", reasons) if reasons else ("PASS", ["expected tools ok, answer present"])


def ledger(run):
    os.makedirs(RUNS, exist_ok=True)
    return os.path.join(RUNS, run + ".jsonl")


def read_ledger(run):
    path = ledger(run)
    if not os.path.exists(path):
        return []
    with open(path) as handle:
        return [json.loads(line) for line in handle if line.strip()]


def start_rep(run, cls, rep, now=None):
    moment = ct(now)
    with open(ledger(run) + ".open", "a") as handle:
        handle.write(json.dumps({"class": cls, "rep": rep, "start": moment.isoformat()}) + "\n")
    return question(cls, rep)


def finish_rep(run, cls, rep, answer, fetch=fetch_journal, now=None, settle=SETTLE):
    opened = [r for r in read_open(run) if r["class"] == cls and r["rep"] == rep]
    if not opened:
        raise SystemExit(f"rep {cls}{rep} was never started in run {run}")
    begin = datetime.fromisoformat(opened[-1]["start"])
    end = ct(now)
    if settle:
        import time

        time.sleep(settle)
    rows = parse_journal(fetch(begin - timedelta(seconds=2), ct() + timedelta(seconds=2)))
    rows = [r for r in rows if begin - timedelta(seconds=1) <= r["t"] <= end + timedelta(seconds=settle + 1)]
    result, reasons = judge(cls, answer, rows)
    record = {
        "run": run,
        "class": cls,
        "rep": rep,
        "question": question(cls, rep),
        "start_ct": clock(begin),
        "end_ct": clock(end),
        "seconds": round((end - begin).total_seconds()),
        "journal": [f"{clock(r['t'])} {r['tool']} {r['outcome']}" for r in rows],
        "answer": (answer or "").strip()[:ANSWER_CAP],
        "result": result,
        "reasons": reasons,
    }
    with open(ledger(run), "a") as handle:
        handle.write(json.dumps(record) + "\n")
    return record


def ingest(run, cls, reps, fetch=fetch_journal, settle=SETTLE):
    """Record reps a page-side driver already ran one at a time; the journal is read once for the whole span."""
    spans = [
        (datetime.fromtimestamp(r["start_ms"] / 1000, CENTRAL), datetime.fromtimestamp(r["end_ms"] / 1000, CENTRAL))
        for r in reps
    ]
    rows = parse_journal(
        fetch(min(b for b, _ in spans) - timedelta(seconds=2), max(e for _, e in spans) + timedelta(seconds=settle + 2))
    )
    out = []
    for rep, (begin, end) in zip(reps, spans):
        mine = [r for r in rows if begin - timedelta(seconds=1) <= r["t"] <= end + timedelta(seconds=settle)]
        result, reasons = judge(cls, rep.get("answer"), mine)
        record = {
            "run": run,
            "class": cls,
            "rep": rep["rep"],
            "question": question(cls, rep["rep"]),
            "start_ct": clock(begin),
            "end_ct": clock(end),
            "seconds": round((end - begin).total_seconds()),
            "journal": [f"{clock(r['t'])} {r['tool']} {r['outcome']}" for r in mine],
            "answer": (rep.get("answer") or "").strip()[:ANSWER_CAP],
            "result": result,
            "reasons": reasons,
        }
        with open(ledger(run), "a") as handle:
            handle.write(json.dumps(record) + "\n")
        out.append(record)
    return out


def read_open(run):
    path = ledger(run) + ".open"
    if not os.path.exists(path):
        return []
    with open(path) as handle:
        return [json.loads(line) for line in handle if line.strip()]


def summary(run):
    table = {}
    for rec in read_ledger(run):
        row = table.setdefault(rec["class"], {"PASS": 0, "FAIL": 0, "INCONCLUSIVE": 0})
        row[rec["result"]] += 1
    lines = ["class | reps | pass | fail | inconclusive"]
    for cls in sorted(table):
        row = table[cls]
        lines.append(
            f"{cls} {CLASSES[cls]['name']} | {sum(row.values())} | {row['PASS']} | {row['FAIL']} | {row['INCONCLUSIVE']}"
        )
    return "\n".join(lines)


def run_class(run, cls, reps, driver, **kw):
    """One rep at a time, strictly in order: nothing starts before the last rep's record is written."""
    for rep in range(1, reps + 1):
        asked = start_rep(run, cls, rep)
        try:
            done = subprocess.run(driver, shell=True, input=asked, capture_output=True, text=True, timeout=240)
            answer = done.stdout if done.returncode == 0 else ""
        except subprocess.TimeoutExpired:
            answer = ""
        rec = finish_rep(run, cls, rep, answer, **kw)
        print(
            f"{cls}{rep} {rec['start_ct']} to {rec['end_ct']} {rec['result']} {'; '.join(rec['reasons'])}", flush=True
        )


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("plan", "start", "finish", "run", "ingest", "summary"):
        p = sub.add_parser(name)
        if name != "summary":
            p.add_argument("cls", choices=sorted(CLASSES))
        if name in ("start", "finish"):
            p.add_argument("rep", type=int)
        if name != "plan":
            p.add_argument("--run", required=True)
        if name == "finish":
            p.add_argument("--answer-file")
        if name == "ingest":
            p.add_argument("--file", required=True)
        if name == "run":
            p.add_argument("--reps", type=int, default=20)
            p.add_argument("--driver", required=True)
    args = ap.parse_args(argv)
    if args.cmd == "plan":
        for rep in range(1, 21):
            print(f"{args.cls}{rep}: {question(args.cls, rep)}")
    elif args.cmd == "start":
        print(start_rep(args.run, args.cls, args.rep))
    elif args.cmd == "finish":
        text = open(args.answer_file).read() if args.answer_file else sys.stdin.read()
        rec = finish_rep(args.run, args.cls, args.rep, text)
        print(f"{args.cls}{args.rep} {rec['start_ct']} to {rec['end_ct']} {rec['result']}: {'; '.join(rec['reasons'])}")
        print("journal: " + (", ".join(rec["journal"]) or "none"))
    elif args.cmd == "ingest":
        for rec in ingest(args.run, args.cls, json.load(open(args.file))):
            print(
                f"{args.cls}{rec['rep']} {rec['start_ct']} to {rec['end_ct']} {rec['result']}: {'; '.join(rec['reasons'])}"
            )
    elif args.cmd == "run":
        run_class(args.run, args.cls, args.reps, args.driver)
    else:
        print(summary(args.run))


if __name__ == "__main__":
    main()
