#!/usr/bin/env bash
# LIFE-760: the ONE gate to pass before `git push` and `sh tools/automerge.sh`. LIFE-763: the QUICK gate (now behind --tests), a few seconds to about a minute in parallel processes: every contract test (docstyle, privacy, config registry, settings, workflows, net size,
# ruff advisory, the policy manifest hash), the repo-wide scanners (tests/testindex.py REPO_WIDE) and the tests that name or mirror each changed file (tests/quickselect.py). It runs the whole suite only when the one selector (tests/testindex.py select, the same one PR CI uses) cannot place a change, and counts staged, unstaged and untracked files too; otherwise CI runs it (Jim, Nov 16 2026). One short PASS or FAIL line with seconds.
#   sh tools/preflight.sh          commit first (CI sees commits only); refuses on a dirty tree. CI's fast checks and lint only, about 10 s: no local test run
#   sh tools/preflight.sh --tests  also the selected tests (the quick gate below), only when you want them; CI runs them anyway
#   sh tools/preflight.sh --all    also everything in parallel shards, like a merge to main (only when you want it; CI runs it anyway)
# Dec 15 2026 (LIFE-1354): the default runs no tests. Local test runs were most of an agent's ship time (1,263 tests in 101 to 150 s, again after
# every merge of main) while CI runs the same tests in parallel within a minute, so CI is the only test run; the quick gate is kept behind --tests.
# LIFE-765: before testing it runs tools/regen.py --commit (a new stage's registry rows, one commit of generated files only), so a new stage is its code and its workflow step.
# LIFE-779: it also runs the workflow gate (tools/workflow_gate.py): no new secret, no wider permissions = pre-approved, nothing to ask; otherwise it stops with `[waiting on] Jim: <the one thing>` until LIFEOS_JIM_APPROVED holds the recorded [approvals] line.
# LIFE-908: a stop that is only a wider `permissions` block already recorded as a CHECKED item in the claimed ticket's Jim must do first section passes with no typed yes: the gate reads that ticket's live issue (Jira settings, or the unmodified Atlassian MCP result saved to a file named by LIFEOS_JIRA_READ, at most 15 minutes old). Anything the item does not name still stops.
# LIFE-1354: before the tests it runs CI's trailer, secret-diff and hostname checks (tools/ci_fast_checks.py) and stops in seconds when one fails.
# On PASS it writes the marker <git dir>/lifeos-preflight-ok holding the HEAD sha; tools/automerge.sh refuses to arm auto-merge unless the marker equals the current HEAD (any new commit needs a new preflight).
set -u
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT" || exit 3
marker="$(git rev-parse --absolute-git-dir 2>/dev/null)/lifeos-preflight-ok"
rm -f "$marker"
case "${1:-}" in ''|--tests|--all) ;; -h|--help) sed -n 2,10p "$0"; exit 0 ;; *) echo "preflight.sh: unknown option $1 (try --help)" >&2; exit 2 ;; esac
if [ -n "$(git status --porcelain 2>/dev/null)" ]; then
  echo "preflight: FAIL: uncommitted changes; CI sees commits only. Commit (add files by name), then run again." >&2
  exit 1
fi
if [ -f "$ROOT/tools/regen.py" ]; then   # LIFE-765: a new stage's registry rows are written and committed here, so nobody runs tools/regen.py by hand
  if ! regen_out="$(bash "$ROOT/tools/test.sh" --regen 2>&1)"; then
    echo "preflight: FAIL: tools/regen.py needs you (a stage with a loop and no try needs a verdict, or it could not commit):" >&2
    printf '%s\n' "$regen_out" | tail -n 20 >&2
    exit 1
  fi
  printf '%s\n' "$regen_out" | grep -E '^regen: committed' || true
fi
git fetch -q origin main 2>/dev/null || echo "preflight: note: could not refresh origin/main; selecting against the last fetched copy"
start="$(date +%s)"
# CI's trailer, secret-diff and hostname checks first (tools/ci_fast_checks.py, the same functions CI runs): their failure shows in seconds, before any test.
if ! fast_out="$(python3 "$ROOT/tools/ci_fast_checks.py" --root "$ROOT" 2>&1)"; then
  printf '%s\n' "$fast_out" >&2
  echo "preflight: FAIL in $(( $(date +%s) - start )) s: CI's trailer, secret or hostname check would fail (above); fix it before you push" >&2
  exit 1
fi
printf '%s\n' "$fast_out" | tail -n 1
if ! gate_out="$(bash "$ROOT/tools/test.sh" --workflow-gate 2>&1)"; then   # LIFE-779: the standing pre-approval; a workflow change stops only for a wider permission, a new secret or credential, a deletion or spend
  printf '%s\n' "$gate_out" >&2
  echo "preflight: FAIL: a workflow change needs Jim's yes (the [waiting on] line above). If the ticket's Jim must do first section already records it (checked, naming this path, job and scopes), read the ticket with the Atlassian MCP, save the unmodified result to a file and run: LIFEOS_JIRA_READ=<file> sh tools/preflight.sh. Otherwise ask once, record one [approvals] line, then run: LIFEOS_JIM_APPROVED='<that line>' sh tools/preflight.sh" >&2
  exit 1
fi
printf '%s\n' "$gate_out" | grep -E '^workflow gate: (ok|Jim approved|Jira-approved)' || true
printf '%s\n' "$gate_out" | grep -E '^\[approvals\] ' || true
out="$(mktemp)"; trap 'rm -f "$out"' EXIT
case "${1:-}" in   # the default is CI's lint job (format, ruff, mypy, Node) and no tests: CI runs them
  --all) bash "$ROOT/tools/test.sh" --all > "$out" 2>&1; status=$?; what="fast checks and every test" ;;
  --tests) bash "$ROOT/tools/test.sh" --quick > "$out" 2>&1; status=$?; what="fast checks and the selected tests" ;;
  *) bash "$ROOT/tools/test.sh" --lint > "$out" 2>&1; status=$?; what="CI's fast checks and lint; no local tests, CI runs them" ;;
esac
grep -E '^(test\.sh: (failing|[0-9]+ tests ran|note|no usable)|lint: )' "$out"
seconds=$(( $(date +%s) - start ))
sha="$(git rev-parse HEAD)"
if [ "$status" -eq 0 ]; then
  printf '%s\n' "$sha" > "$marker"
  echo "preflight: PASS $(printf %s "$sha" | cut -c1-8) in ${seconds} s ($what); auto-merge may be armed"
  exit 0
fi
echo "preflight: FAIL (exit $status) in ${seconds} s; full output follows" >&2
tail -n 60 "$out" >&2
exit 1
