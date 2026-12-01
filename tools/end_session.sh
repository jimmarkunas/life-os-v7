#!/bin/sh
# End the dispatched agent session this command runs in (LIFE-1170: one window per ticket).
#   sh tools/end_session.sh            print the Tokens line, then stop this session's agent process
#   sh tools/end_session.sh --dry-run  print what it would stop, stop nothing
# Post the completion or blocker FIRST: nothing runs after this. Only a session the orchestrator started is ended (its command line
# carries lifeos-agent=<name>:<ticket>:<key>); a window Jim started himself is never touched: the answer is `not_dispatched` (exit 3).
set -u
PS="${LIFEOS_END_PS:-/bin/ps}"
HERE="$(cd "$(dirname "$0")" && pwd)"
dry=0; [ "${1:-}" = --dry-run ] && dry=1
pid=$$
n=0
while [ "$n" -lt 12 ] && [ "${pid:-0}" -gt 1 ]; do
  cmd=$("$PS" -o command= -p "$pid" 2>/dev/null) || cmd=""
  first=${cmd%% *}; base=${first##*/}
  case "$base:$cmd" in
    claude:*lifeos-agent=*|codex:*lifeos-agent=*|node:*lifeos-agent=*)
      python3 "$HERE/session_tokens.py" --own --line 2>/dev/null || true
      if [ "$dry" -eq 1 ]; then echo "would_end $pid"; exit 0; fi
      echo "ending $pid"
      kill -TERM "$pid" 2>/dev/null && exit 0
      echo "end_failed $pid"; exit 4 ;;
  esac
  pid=$("$PS" -o ppid= -p "$pid" 2>/dev/null | tr -d ' ')
  n=$((n + 1))
done
echo "not_dispatched (this window was not started by the orchestrator: close it yourself)"
exit 3
