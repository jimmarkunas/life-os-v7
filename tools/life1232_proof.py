"""LIFE-1232 live-proof checker: the four proofs of Jira comment 16856 as snapshots of one Concord task and one verdict each.

    python3 tools/life1232_proof.py snap LIFE-1232 > before.json          # holder, version, liveness and the newest ownership-history rows
    ... do the live step through Buzz (agent_dispatch, agent_cancel, a window's own write) ...
    python3 tools/life1232_proof.py snap LIFE-1232 > after.json
    python3 tools/life1232_proof.py check dead_window  before.json after.json
    python3 tools/life1232_proof.py check one_claim    before.json after.json --window claude-code:ab12cd34
    python3 tools/life1232_proof.py check takeover     before.json after.json --old claude-code:11111111 --receiver claude-code:22222222 \\
        --old-told-stop yes --old-write refused --old-window-open yes
    python3 tools/life1232_proof.py check hand_back    before.json after.json --old claude-code:22222222 --receiver claude-code:11111111
    python3 tools/life1232_proof.py check rollback     before.json after.json --old-code ABSENT_MARKER

A snapshot is read from Concord itself (the gateway's own `inspect_work`, run on Oracle through ssh as opc), never typed. A check prints the holder, the version, the history
numbers it used and `PASS` or `NOT PASS` with the reason, and exits 0 only on PASS. What a check cannot read from Concord (the stop message reaching the old window, its refused write, its
window staying open) is passed in by the operator, printed as `operator-observed` and never counted as proved by Concord. The act-as and takeover interface names are APP-CC2's;
this tool reads only Concord's own ownership history (transition, actor, from, to, reason), so it does not depend on them."""

import argparse
import json
import subprocess
import sys

HOST = "opc@lifeos-edge-01"
REMOTE = r"""cd /tmp && sudo -u concord python3 -c "
import sys, json
sys.path.insert(0, '/opt/lifeos-concord')
import gateway
d = gateway.Mcp('claude-code').call('inspect_work', {'task_id': '%s'})
t = gateway._task(d)
print(json.dumps({'ticket': '%s', 'holder': gateway._task_owner(t), 'version': gateway._version(t), 'status': t.get('status'), 'liveness': gateway._find(d, ('owner_liveness',)),
                  'history': (d.get('ownership_history') or [])[-12:]}))
" """
FIELDS = (
    "id",
    "transition",
    "actorAgentId",
    "fromAgentId",
    "toAgentId",
    "fromVersion",
    "toVersion",
    "reason",
    "createdAt",
)


def snap(ticket, run=subprocess.run):
    """-> the snapshot dict of one ticket, read on Oracle."""
    done = run(["ssh", HOST, REMOTE % (ticket, ticket)], capture_output=True, text=True, timeout=90)
    line = (done.stdout.strip().splitlines() or [""])[-1]
    try:
        out = json.loads(line)
    except ValueError:
        sys.exit(f"snap: no answer from Concord: {(done.stdout + done.stderr)[-300:]}")
    out["history"] = [{k: row.get(k) for k in FIELDS} for row in out.get("history") or []]
    return out


def new_rows(before, after):
    """The history rows added between two snapshots (by id, oldest first)."""
    last = max([r["id"] for r in before.get("history") or [] if isinstance(r.get("id"), int)] or [0])
    return [r for r in after.get("history") or [] if isinstance(r.get("id"), int) and r["id"] > last]


def verdict(name, ok, why, before, after, rows):
    """-> (ok, printed lines): the one result line every check prints."""
    ids = [r["id"] for r in rows]
    line = (
        f"{'PASS' if ok else 'NOT PASS'} {name}: holder {before.get('holder')} v{before.get('version')} -> "
        f"{after.get('holder')} v{after.get('version')}; history {ids[0]}..{ids[-1]} ({len(ids)} rows)"
        if ids
        else f"{'PASS' if ok else 'NOT PASS'} {name}: holder {before.get('holder')} v{before.get('version')} -> {after.get('holder')} v{after.get('version')}; no new history rows"
    )
    return ok, [line, f"  {why}"] + [
        f"  #{r['id']} {r['transition']} by {r['actorAgentId']}: {r['fromAgentId']} -> {r['toAgentId']} v{r['fromVersion']}->v{r['toVersion']} {r['reason'] or ''}".rstrip()
        for r in rows
    ]


def check_dead_window(before, after, **_):
    """(i) The holder before is gone from the claim: nobody holds it, or a different window does, and Concord shows the release steps for the old holder."""
    rows, old = new_rows(before, after), before.get("holder")
    steps = [r for r in rows if r["fromAgentId"] == old and r["transition"] in ("force_reassign", "accept")]
    ok = (
        bool(old) and after.get("holder") != old and bool(steps)
    )  # Concord's own history: the old holder's claim was taken, accepted and released by someone else
    return verdict(
        "dead_window",
        ok,
        f"the old holder {old} no longer holds the claim and Concord shows who ended it",
        before,
        after,
        rows,
    )


def check_one_claim(before, after, window=None, **_):
    """(ii) After a delivery to a connected window the claim is held by exactly that one window, and the new rows name only that one receiver."""
    rows = new_rows(before, after)
    takers = {r["toAgentId"] for r in rows if r["transition"] in ("assign", "accept") and r["toAgentId"]}
    ok = bool(window) and after.get("holder") == window and takers == {window}
    return verdict(
        "one_claim",
        ok,
        f"holder must be {window}; every assign/accept in the new rows must go to it (saw {sorted(takers)})",
        before,
        after,
        rows,
    )


def check_takeover(
    before, after, old=None, receiver=None, old_told_stop=None, old_write=None, old_window_open=None, **_
):
    """(iii) The claim moved from `old` to `receiver` with an owner-directed takeover recorded; the three window facts are the operator's."""
    rows = new_rows(before, after)
    moved = [r for r in rows if r["fromAgentId"] == old and "takeover" in str(r.get("reason") or "").lower()]
    seen = {"old_told_stop": old_told_stop, "old_write": old_write, "old_window_open": old_window_open}
    ok = (
        bool(old and receiver)
        and before.get("holder") == old
        and after.get("holder") == receiver
        and bool(moved)
        and old_told_stop == "yes"
        and old_write == "refused"
        and old_window_open == "yes"
    )
    done, lines = verdict(
        "takeover",
        ok,
        f"claim must move {old} -> {receiver} with a recorded takeover; operator-observed: {seen}",
        before,
        after,
        rows,
    )
    return done, lines


def check_hand_back(before, after, old=None, receiver=None, **_):
    """(iii, second half) The same takeover in reverse: the claim returns from `old` (the takeover receiver) to `receiver` (the first holder)."""
    rows = new_rows(before, after)
    moved = [r for r in rows if r["fromAgentId"] == old and "takeover" in str(r.get("reason") or "").lower()]
    ok = bool(old and receiver) and before.get("holder") == old and after.get("holder") == receiver and bool(moved)
    return verdict(
        "hand_back", ok, f"claim must return {old} -> {receiver} with a recorded takeover", before, after, rows
    )


def check_rollback(before, after, old_code=None, gateway_text=None, **_):
    """(iv) After the rollback the installed gateway no longer carries the act-as marker (`old_code`, APP-CC2's name for it) and a window can claim for itself again:
    the new rows show an assign by the window itself (actor equals the receiver)."""
    rows = new_rows(before, after)
    self_claims = [r for r in rows if r["transition"] == "assign" and r["actorAgentId"] == r["toAgentId"]]
    marker_gone = bool(old_code) and old_code not in (gateway_text or "")
    ok = marker_gone and bool(self_claims)
    return verdict(
        "rollback",
        ok,
        f"marker {old_code!r} gone from the installed gateway: {marker_gone}; a window claimed for itself: {bool(self_claims)}",
        before,
        after,
        rows,
    )


CHECKS = {
    "dead_window": check_dead_window,
    "one_claim": check_one_claim,
    "takeover": check_takeover,
    "hand_back": check_hand_back,
    "rollback": check_rollback,
}


def gateway_text(run=subprocess.run):
    done = run(["ssh", HOST, "sudo cat /opt/lifeos-concord/gateway.py"], capture_output=True, text=True, timeout=60)
    return done.stdout


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("snap")
    s.add_argument("ticket")
    c = sub.add_parser("check")
    c.add_argument("name", choices=sorted(CHECKS))
    c.add_argument("before")
    c.add_argument("after")
    c.add_argument("--window")
    c.add_argument("--old")
    c.add_argument("--receiver")
    c.add_argument("--old-told-stop", choices=("yes", "no"))
    c.add_argument("--old-write", choices=("refused", "accepted"))
    c.add_argument("--old-window-open", choices=("yes", "no"))
    c.add_argument("--old-code")
    args = ap.parse_args(argv)
    if args.cmd == "snap":
        print(json.dumps(snap(args.ticket)))
        return 0
    before, after = (json.load(open(p, encoding="utf-8")) for p in (args.before, args.after))
    extra = {}
    if args.name == "rollback":
        extra["gateway_text"] = gateway_text()
    ok, lines = CHECKS[args.name](
        before,
        after,
        window=args.window,
        old=args.old,
        receiver=args.receiver,
        old_told_stop=args.old_told_stop,
        old_write=args.old_write,
        old_window_open=args.old_window_open,
        old_code=args.old_code,
        **extra,
    )
    print("\n".join(lines))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
