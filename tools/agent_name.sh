#!/bin/sh
# Prints which LIFE OS agent this session is: OC, MC01, MC02 (or CODEX), or MC / UNKNOWN when no signal names it exactly.
# The name comes from, in this order (the app decides only when nothing names it):
#   1. LIFEOS_AGENT, a name a start put in this session's environment;
#   2. the Mac helper (~/.lifeos/bin/agent_sessions.py whoami): the marker this session was started with, or the name it registered;
#   3. the app: OC = Claude Code inside VS Code, MC = inside the Claude Mac app. MC cannot tell MC01 from MC02: ask Jim once, then
#      `sh tools/agent_name.sh --register MC02` so Chat lists this window by its real name (Chat never stops a registered window).
# `--register OC|MC01|MC02|CODEX` records the name for this session. Prints UNKNOWN when nothing is known.
bundle="${__CFBundleIdentifier:-}"
entry="${CLAUDE_CODE_ENTRYPOINT:-}"
helper="${LIFEOS_AGENT_HELPER:-$HOME/.lifeos/bin/agent_sessions.py}"
python="${LIFEOS_AGENT_PYTHON:-/usr/bin/python3}"

surface=other
if [ -n "${VSCODE_PID:-}${VSCODE_IPC_HOOK_CLI:-}${VSCODE_IPC_HOOK:-}" ] || [ "${TERM_PROGRAM:-}" = vscode ] \
   || case "$bundle" in com.microsoft.VSCode*) true;; *) false;; esac \
   || case "$entry" in *vscode*) true;; *) false;; esac; then
  app=OC; surface=vscode
elif case "$bundle" in com.anthropic.*) true;; *) false;; esac \
   || case "$entry" in *desktop*) true;; *) false;; esac; then
  app=MC; surface=claude-app
else
  app=UNKNOWN
fi

# this shell's process id and its parents, nearest first (the session is one of them)
pids=""; p=$$; n=0
while [ -n "$p" ] && [ "$p" -gt 1 ] && [ "$n" -lt 25 ]; do
  pids="${pids:+$pids,}$p"
  p=$(ps -o ppid= -p "$p" 2>/dev/null | tr -d ' ')
  n=$((n + 1))
done

if [ "${1:-}" = "--register" ]; then
  want=$(printf '%s' "${2:-}" | tr 'a-z' 'A-Z')
  case "$want" in OC|MC01|MC02|CODEX) ;; *) echo "usage: sh tools/agent_name.sh --register OC|MC01|MC02|CODEX" >&2; exit 2 ;; esac
  [ -f "$helper" ] || { echo "no helper at $helper: this machine does not list sessions" >&2; exit 3; }
  lower=$(printf '%s' "$want" | tr 'A-Z' 'a-z')
  "$python" -I "$helper" register "$lower" "$surface" "$pids"
  exit $?
fi

name=UNKNOWN
case "${LIFEOS_AGENT:-}" in OC|MC01|MC02|CODEX) name="$LIFEOS_AGENT" ;; esac
if [ "$name" = UNKNOWN ] && [ -f "$helper" ]; then
  known=$("$python" -I "$helper" whoami "$pids" 2>/dev/null | tr 'a-z' 'A-Z' | tr -cd 'A-Z0-9')
  case "$known" in OC|MC01|MC02|CODEX) name="$known" ;; esac
fi
[ "$name" = UNKNOWN ] && name="$app"
echo "$name"
echo "signals: bundle=${bundle:-none} entrypoint=${entry:-none} term=${TERM_PROGRAM:-none}" >&2
