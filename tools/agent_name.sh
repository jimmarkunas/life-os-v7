#!/bin/sh
# Prints this window's name, for example VSC-CC1, or UNKNOWN. LIFE OS has one list of names, kept by the connector (repository life-os-v8,
# connector/agents.py); a session is told its name in its first line, and that line is enough. Sign every Jira comment, Buzz post, PR body and
# `Agent:` trailer with it. LIFEOS_AGENT, when it is set, wins.
name="${LIFEOS_AGENT:-}"
if [ -z "$name" ]; then
  pids=""; p=$$; n=0
  while [ -n "$p" ] && [ "$p" -gt 1 ] && [ "$n" -lt 25 ]; do
    pids="${pids:+$pids,}$p"; p=$(ps -o ppid= -p "$p" 2>/dev/null | tr -d ' '); n=$((n + 1))
  done
  helper="${LIFEOS_AGENT_HELPER:-$HOME/.lifeos/bin/v8_agents.py}"
  [ ! -f "$helper" ] || name=$("${LIFEOS_AGENT_PYTHON:-/usr/bin/python3}" -I "$helper" whoami "$pids" "${CODEX_THREAD_ID:-}" 2>/dev/null)
fi
case "$name" in ''|*[!A-Za-z0-9_.-]*|-*|.*|_*) name=UNKNOWN ;; esac
[ "${#name}" -le 40 ] || name=UNKNOWN
printf '%s\n' "$name" | tr 'a-z' 'A-Z'
