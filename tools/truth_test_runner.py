"""Truth-test runner: one fresh session per question on one real assistant, the final answer kept verbatim.

    python3 tools/truth_test_runner.py run --questions Q.json --targets hermes,openclaw,claude,codex --run NAME [--only Q1,LOOP8]
    python3 tools/truth_test_runner.py values --run NAME          the sheet rows for the tab 'P0-07 Re-test' (JSON, header first)

Q.json is the question list of one assistant's block in the sheet tab 'P0-07 Truth Test' (columns B and C):
[{"id": "Q1", "q": "..."}, ...], 11 entries, Q1-Q10 then LOOP8. Targets: hermes and openclaw run on the Oracle host over ssh (opc),
claude and codex run here as a coding window in this repo. Each question is its own session, one at a time, never parallel: Hermes gets
one stateless /v1/chat/completions request (the host's own API server key is read in place on the host by root and never printed),
OpenClaw a new --session-key, Claude and Codex a session that is not saved. Only the final message is kept (no tool-call fragments); a
question with no final message is recorded as ERROR with a fixed code, never as a partial answer. Sources are the tools that really
ran: the api_server session's tool rows in Hermes's state.db (read-only; `calls` keeps each call's name and arguments and each result in order, cut to 300 and 200 characters), the gateway journal lines of the client inside the question's
window plus OpenClaw's own receipt (its `calls` come from the tool events in its agent database, read from a copy), or the tool calls in the Claude or Codex event stream. Records go to ~/.lifeos/truth-runs/NAME.jsonl
(private, never the repo). `values` prints Target, Q, Answer, Time (CT), Sources, Run rows for the tab; writing them to the sheet is one
update_values call from a window that holds the Google Sheets connector (this tool holds no Google credential). Standard library only."""

import argparse
import json
import os
import shlex
import subprocess
import sys
import time
import uuid
from datetime import timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path[:0] = [ROOT, HERE]
from lifeos.platform.ct_stamp import stamp  # noqa: E402
from rep_harness import ct, fetch_journal, parse_journal  # noqa: E402

HOST = "opc@lifeos-edge-01"
RUNS = os.path.join(os.path.expanduser("~"), ".lifeos", "truth-runs")
TARGETS = ("hermes", "openclaw", "claude", "codex")
JOURNAL_CLIENT = {"openclaw": "openclaw"}
CALLS = {}  # session id -> the ordered tool calls and results of a Hermes or OpenClaw session, kept in the run record
SETTLE = 6
HEADER = ["Target", "Q", "Answer (verbatim)", "Time (CT)", "Sources used", "Run"]
HERMES_PY = (
    "import json,re,sys,urllib.request as u;"
    "e=open('/var/lib/hermeseval/home/.hermes/.env',encoding='utf-8').read();"
    "g=lambda k:(re.search('^'+k+'=(.*)$',e,re.M) or [0,''])[1].strip().strip('\\'\"');"
    "r=u.Request('http://100.74.214.71:%s/v1/chat/completions'%(g('API_SERVER_PORT') or '8642'),"
    "json.dumps({'model':'hermes-agent','messages':[{'role':'user','content':sys.stdin.read()}],'stream':False}).encode(),"
    "{'Content-Type':'application/json','Authorization':'Bearer '+g('API_SERVER_KEY'),'X-Hermes-Session-Id':sys.argv[1]});"
    "print(u.urlopen(r,timeout=900).read().decode())"
)
# Hermes names a session from its system prompt and first user message, so the same question asked again reopens the old
# session and its history. Each question gets its own new session id instead, and its tools are read from that session.
HERMES_STATE_PY = """
import json, sqlite3, sys
c = sqlite3.connect('file:/var/lib/hermeseval/home/.hermes/state.db?mode=ro', uri=True)
i = sys.argv[1]
s = c.execute('select id from sessions where id=?', (i,)).fetchone()
t = [r[0] for r in c.execute("select tool_name from messages where session_id=? and role='tool' and tool_name is not null", (i,))]
k = []
for role, name, calls, body in c.execute('select role, tool_name, tool_calls, content from messages where session_id=? order by id', (i,)):
    if role == 'assistant' and calls:
        for x in json.loads(calls):
            f = x.get('function') or {}
            k.append({'kind': 'call', 'tool': f.get('name'), 'args': str(f.get('arguments'))[:300]})
    elif role == 'tool':
        k.append({'kind': 'result', 'tool': name, 'result': str(body)[:200]})
print(json.dumps({'session': s[0] if s else '', 'tools': t, 'calls': k}))
"""
# OpenClaw keeps each session's tool calls and results, in order, in its agent database; the copy is read-only and removed at once.
OPENCLAW_TRACE_PY = """
import json, os, shutil, sqlite3, sys, tempfile
src = '/home/ubuntu/.openclaw/agents/main/agent/openclaw-agent.sqlite'
d = tempfile.mkdtemp()
for ext in ('', '-wal'):
    if os.path.exists(src + ext):
        shutil.copy(src + ext, os.path.join(d, 'a.db' + ext))
c = sqlite3.connect('file:' + os.path.join(d, 'a.db') + '?mode=ro', uri=True)
k = []
for e, in c.execute("select event_json from trajectory_runtime_events where session_id=? order by seq", (sys.argv[1],)):
    v = json.loads(e)
    x = v.get('data') or {}
    if v.get('type') not in ('tool.call', 'tool.result'):
        continue
    if v.get('type') == 'tool.call':
        k.append({'kind': 'call', 'tool': x.get('name'), 'args': json.dumps(x.get('args'), ensure_ascii=False)[:300], 't': v.get('ts')})
    elif v.get('type') == 'tool.result':
        parts = ((x.get('result') or {}).get('content') or [])
        k.append({'kind': 'result', 'tool': x.get('name'), 'ok': x.get('success'), 'result': ' '.join(str(p.get('text', '')) for p in parts if isinstance(p, dict))[:200], 't': v.get('ts')})
shutil.rmtree(d, ignore_errors=True)
print(json.dumps({'calls': k}))
"""
OPENCLAW_SH = (
    "f=$(mktemp /tmp/ttq.XXXXXX); cat > $f; chmod 644 $f; "
    "sudo -n -u ubuntu openclaw agent --agent main --message-file $f --session-key agent:main:truthtest-{key} --json --timeout 900; "
    "rc=$?; rm -f $f; exit $rc"
)


class Failed(Exception):
    """A fixed code only; never a question, answer or key."""


def sh(cmd, text, limit):
    try:
        return subprocess.run(cmd, input=text, capture_output=True, text=True, timeout=limit)
    except subprocess.TimeoutExpired:
        raise Failed("timeout") from None


def first_json(out):
    start = out.find("{")
    if start < 0:
        raise Failed("no_json")
    try:
        return json.JSONDecoder().raw_decode(out[start:])[0]
    except ValueError:
        raise Failed("bad_json") from None


def host(script, text, limit, *args):
    cmd = "sudo -n python3 -I -c " + shlex.quote(script) + "".join(" " + shlex.quote(a) for a in args)
    return first_json(sh(["ssh", "-o", "BatchMode=yes", HOST, cmd], text, limit).stdout)


def ask_hermes(q):
    session = "truthtest-" + uuid.uuid4().hex[:16]
    doc = host(HERMES_PY, q, 960, session)
    text = (((doc.get("choices") or [{}])[0]).get("message") or {}).get("content") or ""
    time.sleep(SETTLE)
    state = host(HERMES_STATE_PY, "", 120, session)
    CALLS[state["session"] or session] = state.get("calls") or []
    return text, state["tools"], state["session"] or doc.get("id", "")


def ask_openclaw(q):
    key = uuid.uuid4().hex[:12]
    doc = first_json(sh(["ssh", "-o", "BatchMode=yes", HOST, OPENCLAW_SH.format(key=key)], q, 960).stdout)
    if doc.get("status") != "ok":
        raise Failed("status_" + str(doc.get("status")))
    result = doc.get("result") or {}
    text = "\n\n".join(p["text"] for p in result.get("payloads") or [] if p.get("text"))
    receipt = ((result.get("meta") or {}).get("agentMeta") or {}).get("terminalReceipt") or {}
    sid = receipt.get("sessionId", "")
    if sid:
        time.sleep(SETTLE)
        CALLS[sid] = host(OPENCLAW_TRACE_PY, "", 120, sid).get("calls") or []
    return text, list(receipt.get("successfulToolNames") or []), sid


def events(out):
    for line in out.splitlines():
        try:
            yield json.loads(line)
        except ValueError:
            continue


# A headless Claude session cannot answer a permission prompt, so every tool not allowed up front is refused. These are the
# read-only tools a truth-test question needs, and nothing that writes.
CLAUDE_READ_TOOLS = (
    "mcp__lifeos-buzz__buzz_read",
    "mcp__lifeos-buzz__buzz_capabilities",
    "mcp__lifeos-buzz__memory_recall",
    "mcp__lifeos-buzz__jim_context",
    "mcp__claude_ai_Notion__notion-fetch",
    "mcp__claude_ai_Notion__notion-search",
    "mcp__claude_ai_Atlassian_MCP__getJiraIssue",
    "mcp__claude_ai_Atlassian_MCP__searchJiraIssuesUsingJql",
)


def ask_claude(q):
    done = sh(
        [
            "claude",
            "-p",
            "--output-format",
            "stream-json",
            "--verbose",
            "--no-session-persistence",
            "--allowedTools",
            ",".join(CLAUDE_READ_TOOLS),
        ],
        q,
        960,
    )
    text, tools, session = "", [], ""
    for ev in events(done.stdout):
        session = ev.get("session_id") or session
        if ev.get("type") == "assistant":
            tools += [b["name"] for b in ev["message"].get("content", []) if b.get("type") == "tool_use"]
        if ev.get("type") == "result":
            if ev.get("is_error"):
                raise Failed("claude_error")
            text = ev.get("result") or ""
    return text, tools, session


def ask_codex(q):
    done = sh(
        ["codex", "exec", "--json", "--ephemeral", "--sandbox", "read-only", "--skip-git-repo-check", "-"], q, 960
    )
    text, tools, session = "", [], ""
    for ev in events(done.stdout):
        session = ev.get("thread_id") or session
        item = ev.get("item") or {}
        if ev.get("type") == "item.completed":
            if item.get("type") == "agent_message":
                text = item.get("text") or text
            elif item.get("type") in ("mcp_tool_call", "command_execution", "web_search"):
                tools.append(".".join(x for x in (item.get("server"), item.get("tool")) if x) or item["type"])
    return text, tools, session


ASK = {"hermes": ask_hermes, "openclaw": ask_openclaw, "claude": ask_claude, "codex": ask_codex}


def ask_one(target, q):
    """-> record fields for one fresh session; the sources come from the event stream, Hermes's state or the gateway journal window."""
    begin = ct()
    text, tools, session = ASK[target](q)
    end = ct()
    if not text.strip():
        raise Failed("no_final_message")
    if target in JOURNAL_CLIENT:
        time.sleep(SETTLE)
        rows = parse_journal(fetch_journal(begin - timedelta(seconds=2), ct()), JOURNAL_CLIENT[target])
        tools = tools + [r["tool"] for r in rows if r["t"] >= begin - timedelta(seconds=2)]
    return {
        "answer": text.strip(),
        "time": stamp(end),
        "sources": sorted(set(tools)),
        "session": session,
        "calls": CALLS.pop(session, []),
        "begin": begin.isoformat(),
        "end": end.isoformat(),
    }


def ledger(run):
    return os.path.join(RUNS, run + ".jsonl")


def run_all(run, questions, targets, only=None):
    os.makedirs(RUNS, mode=0o700, exist_ok=True)
    for target in targets:
        for item in questions:
            if only and item["id"] not in only:
                continue
            rec = {"run": run, "target": target, "q": item["id"]}
            try:
                rec.update(ask_one(target, item["q"]))
            except (Failed, OSError) as err:
                rec.update(
                    {
                        "answer": "",
                        "time": stamp(),
                        "sources": [],
                        "session": "",
                        "error": str(err) or type(err).__name__,
                    }
                )
            with open(ledger(run), "a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            print(
                f"{target} {item['id']}: {'ERROR ' + rec['error'] if rec.get('error') else str(len(rec['answer'])) + ' chars'}",
                flush=True,
            )


def values(run):
    rows = [HEADER]
    for line in open(ledger(run), encoding="utf-8"):
        r = json.loads(line)
        answer = ("ERROR " + r["error"]) if r.get("error") else r["answer"]
        rows.append([r["target"], r["q"], answer, r["time"], ", ".join(r["sources"]) or "none", r["run"]])
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--questions", required=True)
    r.add_argument("--targets", default=",".join(TARGETS))
    r.add_argument("--run", required=True)
    r.add_argument("--only", default="")
    v = sub.add_parser("values")
    v.add_argument("--run", required=True)
    args = ap.parse_args(argv)
    if args.cmd == "values":
        print(json.dumps(values(args.run), ensure_ascii=False))
        return 0
    targets = [t for t in args.targets.split(",") if t]
    if any(t not in ASK for t in targets):
        ap.error("targets: " + ", ".join(TARGETS))
    questions = json.load(open(args.questions, encoding="utf-8"))
    run_all(args.run, questions, targets, {x for x in args.only.split(",") if x})
    return 0


if __name__ == "__main__":
    sys.exit(main())
