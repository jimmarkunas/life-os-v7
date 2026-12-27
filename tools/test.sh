#!/usr/bin/env bash
# LIFE-605: the ONE local test command. It runs what CI (pr-tests.yml) runs: on a branch, the tests the change can affect (tests.testindex select, plus tests/contracts; with no docs/test-index.json it runs everything, LIFE-644); on main or with --all,
# everything in two parallel shards. It finds a Python 3.12 environment by itself, prints the failing test names and a summary line, and exits non-zero on any failure.
#   sh tools/test.sh            the CI selection for the commits on this branch (needs the changes committed: CI also sees commits only)
#   sh tools/test.sh --all      everything, like a merge to main (parallel shards, one per core up to 8)
#   sh tools/test.sh --small-set run the explicitly named tests/small_set.txt selection
#   sh tools/test.sh --quick    the contracts, the repo-wide scanners and the tests that name or mirror each changed file, in parallel (what preflight runs); --quick --list prints them
#   sh tools/test.sh --lint     (scripts/test-local runs it first) auto-format, then the blocking commands of the `lint` job in pr-tests.yml, with CI's own messages
#   sh tools/test.sh --list     only print which Python and which tests it would use
#   sh tools/test.sh --regen    (preflight runs it) write and commit the registry rows a new stage needs, with the same Python; refuses a dirty tree
#   sh tools/test.sh --setup    same as `sh tools/setup-dev.sh`: build or repair ~/.venvs/lifeos-tests from the locked versions (the Mac's own python3 is 3.9; refuses on the Oracle VM)
# Python is looked for in this order: $LIFEOS_PYTHON, the repo .venv (also the main checkout's, for a git worktree), ~/.venvs/lifeos-tests, python3.12, python3.13. It must be 3.12 or newer and import PyYAML.
set -u
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT" || exit 3
mode=select
for arg in "$@"; do
  case "$arg" in
    --all) mode=all ;;
    --small-set) mode=small ;;
    --quick) mode=quick ;;   # LIFE-763: the contracts, the repo-wide scanners and the tests that name or mirror each changed file, in parallel processes; never the whole suite (CI runs that)
    --list) list=1 ;;
    --lint) lint=1 ;;
    --regen) regen=1 ;;
    --setup) setup=1 ;;
    -h|--help) sed -n 2,9p "$0"; exit 0 ;;
    *) echo "test.sh: unknown option $arg (try --help)" >&2; exit 2 ;;
  esac
done

good() { "$1" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)' >/dev/null 2>&1 && "$1" -c 'import yaml' >/dev/null 2>&1; }

if [ "${setup:-}" = 1 ]; then
  exec bash "$ROOT/tools/setup-dev.sh"   # LIFE-743: the one setup command; also installs ruff and coverage from the locks
fi

common="$(git rev-parse --git-common-dir 2>/dev/null)"
PY=""
for candidate in "${LIFEOS_PYTHON:-}" "$ROOT/.venv/bin/python" "$common/../.venv/bin/python" "$HOME/.venvs/lifeos-tests/bin/python" "$(command -v python3.12 2>/dev/null)" /opt/homebrew/bin/python3.12 "$(command -v python3.13 2>/dev/null)"; do
  [ -n "$candidate" ] && [ -x "$candidate" ] && good "$candidate" && { PY="$candidate"; break; }
done
if [ -z "$PY" ]; then
  echo "test.sh: no usable Python found. Needed: Python 3.12 or newer with PyYAML (CI uses 3.12). Looked at: \$LIFEOS_PYTHON, .venv, ~/.venvs/lifeos-tests, python3.12, python3.13." >&2
  echo "test.sh: on the Mac run 'sh tools/setup-dev.sh' once. On the Oracle VM install nothing without Jim's typed yes; name this missing piece to Jim." >&2
  exit 3
fi
version="$("$PY" -c 'import sys; print("%d.%d.%d" % sys.version_info[:3])')"

if [ "${lint:-}" = 1 ]; then   # LIFE-1110: what the `lint` job of pr-tests.yml runs, so a lint failure is found before the first push; a test keeps these lines equal to that job
  for candidate in "$PY" "$HOME/.venvs/lifeos-tests/bin/python" "$ROOT/.venv/bin/python" "$common/../.venv/bin/python"; do   # the first environment with the lint tools of the lock (ruff and mypy)
    [ -x "$candidate" ] && "$candidate" -m ruff --version >/dev/null 2>&1 && "$candidate" -m mypy --version >/dev/null 2>&1 && { PY="$candidate"; break; }
  done
  "$PY" -m ruff --version >/dev/null 2>&1 && "$PY" -m mypy --version >/dev/null 2>&1 || { echo "test.sh: no Python with ruff and mypy (the locked versions): run sh tools/setup-dev.sh" >&2; exit 3; }
  export PATH="$(dirname "$PY"):$PATH"
  if ! found="$("$PY" -m ruff format --check --no-cache lifeos tools tests 2>&1)"; then   # CI's own format check; on a miss fix the files so the second run is clean
    "$PY" -m ruff format --no-cache lifeos tools tests >/dev/null
    printf '%s\n' "$found" | grep -v '^warning:' >&2
    echo "lint: CI's format check would have failed on the files above; ruff format has now fixed them. Commit them (git add -u; git commit --amend --no-edit, or a new commit) and rerun." >&2
    exit 1
  fi
  "$PY" -m ruff check --no-cache --select B023,B904,F811,B017 --output-format concise . || exit 1
  "$PY" -m mypy --no-incremental $(cat mypy-blocking.txt) || exit 1
  if command -v node >/dev/null 2>&1; then node --test tools/orca-concord-room/test/worker.test.mjs >/dev/null || { echo "lint: the Concord Room plugin tests failed: node --test tools/orca-concord-room/test/worker.test.mjs" >&2; exit 1; }; else echo "lint: node not found, the Concord Room plugin tests were not run here (CI runs them)"; fi
  echo "lint: ok (format, ruff correctness, blocking mypy$(command -v node >/dev/null 2>&1 && echo ', node tests'))"
  exit 0
fi
[ "${regen:-}" = 1 ] && exec "$PY" "$ROOT/tools/regen.py" --commit   # LIFE-765: what preflight runs so a new stage needs no hand-run regen
if [ "$mode" = all ] && [ -z "${CI:-}" ]; then   # LIFE-1099: the full suite is CI's job; a local run costs minutes CI spends anyway
  echo "test.sh: the full suite is refused locally: push and let CI run it. Targeted tests: sh scripts/test-local" >&2
  exit 4
fi
branch="$(git rev-parse --abbrev-ref HEAD 2>/dev/null)"
cores="$(getconf _NPROCESSORS_ONLN 2>/dev/null || sysctl -n hw.ncpu 2>/dev/null || echo 2)"; [ "$cores" -gt 8 ] && cores=8; [ "$cores" -lt 2 ] && cores=2   # LIFE-763: shards = cores (2 to 8), not a fixed 2
if [ "$mode" = quick ]; then
  export PYTHONPATH="$ROOT${PYTHONPATH:+:$PYTHONPATH}" PATH="$(dirname "$PY"):$PATH"
  qbase="$(git merge-base HEAD origin/main 2>/dev/null || true)"
  [ -n "$qbase" ] || { echo "test.sh: note: no origin/main to compare with; use --all"; exit 3; }
  [ "${list:-}" = 1 ] && { echo "test.sh: python $version at $PY; quick selection:"; exec "$PY" -m tests.quickselect select --base "$qbase"; }
  echo "test.sh: python $version at $PY; running the quick gate (contracts, repo-wide scanners, tests that name or mirror the changed files)"
  exec "$PY" -m tests.quickselect run --base "$qbase" --jobs "$cores"
fi
if [ "$mode" = small ]; then
  [ -f "$ROOT/tests/small_set.txt" ] || { echo "test.sh: tests/small_set.txt is missing" >&2; exit 3; }
  expected="$(wc -l < "$ROOT/tests/small_set.txt" | tr -d ' ')"
  echo "test.sh: python $version at $PY; running $expected tests from tests/small_set.txt"
  start="$(date +%s)"
  out="$(mktemp "${TMPDIR:-/tmp}/lifeos-small-test.XXXXXX")" || { echo "test.sh: mktemp failed; set TMPDIR to a folder you can write to" >&2; exit 3; }
  trap 'rm -f "$out"' EXIT
  export PYTHONPATH="$ROOT${PYTHONPATH:+:$PYTHONPATH}" PATH="$(dirname "$PY"):$PATH"
  # shellcheck disable=SC2046
  "$PY" -m unittest $(cat "$ROOT/tests/small_set.txt") > "$out" 2>&1; status=$?
  tail -n 30 "$out"
  ran="$(grep -oE '^Ran [0-9]+ tests?' "$out" | tail -n 1 | grep -oE '[0-9]+' || true)"
  elapsed="$(( $(date +%s) - start ))"
  echo "Local tests: ${ran:-0} tests, ${elapsed} s, exit ${status}"
  [ "$status" -eq 0 ] && [ "${ran:-0}" = "$expected" ]
  exit $?
fi
# A full path for mktemp: macOS plain `mktemp` ignores TMPDIR, and a sandbox refuses its default folder. No file, no run: with an empty $selected the cleanup would delete every dot file here.
selected="$(mktemp "${TMPDIR:-/tmp}/lifeos-test.XXXXXX")" && [ -n "$selected" ] || { echo "test.sh: mktemp failed; set TMPDIR to a folder you can write to" >&2; exit 3; }
trap 'rm -f "$selected" "$selected".*' EXIT
if [ "$mode" = all ] || [ "$branch" = main ] || ! git rev-parse --verify -q origin/main >/dev/null 2>&1; then
  echo FULL > "$selected"
else
  base="$(git merge-base HEAD origin/main)"
  [ "$base" = "$(git rev-parse HEAD)" ] && echo FULL > "$selected" || "$PY" -m tests.testindex select --base "$base" > "$selected" 2>/dev/null || echo FULL > "$selected"
fi
if [ "$(head -n 1 "$selected")" = FULL ] && [ -z "${CI:-}" ]; then   # LIFE-1099: the selection came out FULL (a change it cannot place, or no index)
  echo "test.sh: the selector chose the full suite; refused locally, CI runs it. Targeted tests: sh scripts/test-local" >&2
  exit 4
fi
if [ "$(head -n 1 "$selected")" = FULL ]; then what="everything ($cores parallel shards)"; else what="$(wc -l < "$selected" | tr -d ' ') selected test targets"; fi
if [ "$mode" != all ] && [ -n "$(git status --porcelain 2>/dev/null)" ]; then echo "test.sh: note: uncommitted changes are not part of the selection (CI sees commits only); commit first, or use --all"; fi
echo "test.sh: python $version at $PY; running $what"
[ "${list:-}" = 1 ] && exit 0

start="$(date +%s)"; status=0
export PYTHONPATH="$ROOT${PYTHONPATH:+:$PYTHONPATH}" PATH="$(dirname "$PY"):$PATH"
if [ "$(head -n 1 "$selected")" = FULL ]; then
  pids=""; log=""
  for k in $(seq 1 "$cores"); do
    "$PY" -m tests.shard "$k" "$cores" > "$selected.$k" 2>&1 & pids="$pids $!"
    log="$log $selected.$k"
  done
  for pid in $pids; do wait "$pid" || status=$?; done
else
  # shellcheck disable=SC2046
  "$PY" -m unittest $(cat "$selected") > "$selected.1" 2>&1 || status=$?
  log="$selected.1"
fi
# shellcheck disable=SC2086
ran="$(grep -hE '^Ran [0-9]+ tests?' $log | awk '{n += $2} END {print n + 0}')"
# shellcheck disable=SC2086
grep -hE '^(FAIL|ERROR):' $log | sed -E 's/ \(.*//' | sort -u | sed 's/^/test.sh: failing: /'
echo "test.sh: ${ran} tests ran, exit ${status}, $(( $(date +%s) - start )) s ($what)"
exit "$status"
