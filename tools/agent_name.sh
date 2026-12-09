#!/bin/sh
# Prints which LIFE OS window this session is, named by where it runs: <PLACE>-<PROG><N>, for example ORCA-CC1, APP-CC2, VSC-CX1 (PLACE ORCA, APP or
# VSC; PROG CC = Claude Code, CX = Codex; N 1 to 99, given by LIFE OS, never picked by hand), or UNKNOWN when this window has no name yet.
# The name comes from, in this order:
#   1. LIFEOS_AGENT, a name a start put in this session's environment (case does not matter);
#   2. the Mac helper (~/.lifeos/bin/agent_sessions.py whoami): the marker this session was started with, or the name it registered.
# A window Jim opened himself has no name until it asks for one: `sh tools/agent_name.sh --register` takes the lowest free name at this window's place
# (APP from the Claude Mac app, VSC from VS Code, ORCA from Orca) and program (CC, or CX with LIFEOS_PROGRAM=cx); run `sh tools/agent_name.sh` again to read it.
#   `sh tools/agent_name.sh --native notion=native,jira=native,...` records which tools this window has natively (the gateway then answers use_native for them).
# Chat lists a registered window by its name and never stops it. Sign every Jira comment, Buzz post, PR body and `Agent:` trailer with the name in uppercase.
bundle="${__CFBundleIdentifier:-}"
entry="${CLAUDE_CODE_ENTRYPOINT:-}"
helper="${LIFEOS_AGENT_HELPER:-$HOME/.lifeos/bin/agent_sessions.py}"
python="${LIFEOS_AGENT_PYTHON:-/usr/bin/python3}"

place=unknown; surface=other
if [ -n "${VSCODE_PID:-}${VSCODE_IPC_HOOK_CLI:-}${VSCODE_IPC_HOOK:-}" ] || [ "${TERM_PROGRAM:-}" = vscode ] \
   || case "$bundle" in com.microsoft.VSCode*) true;; *) false;; esac \
   || case "$entry" in *vscode*) true;; *) false;; esac; then
  place=vsc; surface=vscode
elif case "$bundle" in com.stablyai.orca*) true;; *) false;; esac || [ -n "${ORCA_AGENT_SESSION_ID:-}" ]; then
  place=orca; surface=orca
elif case "$bundle" in com.anthropic.*) true;; *) false;; esac \
   || case "$entry" in *desktop*) true;; *) false;; esac; then
  place=app; surface=claude-app
fi
# PROG: LIFEOS_PROGRAM (cc or cx) wins; without it a Codex session is told by the thread id Codex puts in its own shell environment
prog=cc
if [ "${LIFEOS_PROGRAM:-}" = cx ] || { [ -z "${LIFEOS_PROGRAM:-}" ] && [ -n "${CODEX_THREAD_ID:-}${CODEX_SESSION_ID:-}" ]; }; then prog=cx; fi

# this shell's process id and its parents, nearest first (the session is one of them)
pids=""; p=$$; n=0
while [ -n "$p" ] && [ "$p" -gt 1 ] && [ "$n" -lt 25 ]; do
  pids="${pids:+$pids,}$p"
  p=$(ps -o ppid= -p "$p" 2>/dev/null | tr -d ' ')
  n=$((n + 1))
done

if [ "${1:-}" = "--register" ]; then
  [ "$place" != unknown ] || { echo "cannot tell where this window runs (Claude app, VS Code or Orca): no name was taken" >&2; exit 2; }
  [ -f "$helper" ] || { echo "no helper at $helper: this machine does not list sessions" >&2; exit 3; }
  answer=$("$python" -I "$helper" register "$place" "$prog" "$surface" "$pids" "${CODEX_THREAD_ID:-}")
  code=$?
  printf '%s\n' "$answer"
  # LIFE-1232: the installed helper links the window in Concord by name and prints the `concord: ...` line itself (a failed link leaves it unlinked; run this command again to retry)
  [ "$code" -eq 0 ] || echo "if every slot is held by a window that is idle and holds no claim, LIFE OS gives that name back at its next session list (a few minutes); run this command again then, or free your own old window with: sh tools/agent_name.sh --free" >&2
  exit $code
fi

if [ "${1:-}" = "--take" ]; then
  # One-line takeover (Jim, Dec 9 2026: "you are VSC-CC1"): this window takes exactly that name, takes over the claims the name's earlier id held, clears the claims of closed windows,
  # and prints one line: `<NAME> <concord id> moved=<n>`. No question is asked; a name another live window holds, or one outside the slots, is refused with one word.
  [ -n "${2:-}" ] || { echo "usage: sh tools/agent_name.sh --take <NAME>" >&2; exit 2; }
  [ "$place" != unknown ] || { echo "cannot tell where this window runs (Claude app, VS Code or Orca): no name was taken" >&2; exit 2; }
  [ -f "$helper" ] || { echo "no helper at $helper: this machine does not list sessions" >&2; exit 3; }
  want=$(printf '%s' "$2" | tr 'A-Z' 'a-z')
  "$python" -I "$helper" takeover "$want" "$pids" "$surface" "${CODEX_THREAD_ID:-}"
  exit $?
fi

if [ "${1:-}" = "--ping" ]; then
  # Window to window (Jim, Dec 8 2026: "you can't ping each other"): this window sends a short message to the live window NAME through the Mac helper's `deliver`, the same
  # socket path agent_dispatch uses, with no relay. `--ping NAME` sends the ping; `--ping NAME --ack <tag>` is the one-line answer. Prints the helper's one answer line.
  [ -n "${2:-}" ] || { echo "usage: sh tools/agent_name.sh --ping <NAME> [--ack <tag>]" >&2; exit 2; }
  [ -f "$helper" ] || { echo "no helper at $helper: this machine does not list sessions" >&2; exit 3; }
  from=$(sh "$0" | sed -n 1p)
  case "$from" in UNKNOWN|"") echo "this window has no name yet: run sh tools/agent_name.sh --register first" >&2; exit 2;; esac
  to=$(printf '%s' "$2" | tr 'A-Z' 'a-z')
  note=$(mktemp "${TMPDIR:-/tmp}/lifeos-ping.XXXXXX") || exit 2
  if [ "${3:-}" = "--ack" ] && [ -n "${4:-}" ]; then
    printf '(ack %s) PONG from %s: I am live and idle. Nothing to do.\n' "$4" "$from" > "$note"
  else
    tag=$(od -An -N4 -tx1 /dev/urandom | tr -d ' \n')
    printf '(ping %s from %s) This is a ping, not a task. Reply by running exactly: sh tools/agent_name.sh --ping %s --ack %s  Then stop; change nothing else.\n' "$tag" "$from" "$from" "$tag" > "$note"
    echo "tag $tag"
  fi
  "$python" -I "$helper" deliver "$to" "$note" -
  code=$?
  rm -f "$note"
  exit $code
fi

if [ "${1:-}" = "--free" ]; then
  # Give up THIS window's own name (a window Jim opened and registered; one started from LIFE OS keeps its name until it ends). The process keeps running, unnamed, and a
  # fresh chat then takes the name. Nothing about any other window changes; run `sh tools/agent_name.sh --register` to take a name again.
  [ -f "$helper" ] || { echo "no helper at $helper: this machine does not list sessions" >&2; exit 3; }
  "$python" -I "$helper" free-self "$pids" "${CODEX_THREAD_ID:-}"
  exit $?
fi

if [ "${1:-}" = "--concord-id" ]; then
  # Print the Concord agent id of this session, derived (never chosen) from the runtime's own session id the way Concord names it: `<kind>:` plus the first 8 hex of the
  # SHA-256 of the session id. Pass it as agent_id to every Concord call in any window, Codex or Claude Code: Concord runs over ssh on Oracle and cannot see the session, and a claim made under the plain window name (for example vsc-cc1) is invisible to the id-based rules (LIFE-1287).
  if [ -n "${CODEX_THREAD_ID:-}" ]; then kind=codex; sid="$CODEX_THREAD_ID"
  elif [ -n "${CLAUDE_CODE_SESSION_ID:-}" ]; then kind=claude-code; sid="$CLAUDE_CODE_SESSION_ID"
  else echo "no session id in this environment" >&2; exit 2; fi
  printf '%s:%s\n' "$kind" "$(printf '%s' "$sid" | shasum -a 256 | cut -c1-8)"
  exit 0
fi

if [ "${1:-}" = "--native" ]; then
  # Record what this window can do with its own installed tools: sh tools/agent_name.sh --native notion=native,jira=native,github=none (native | native_denied | none per category: notion jira github google todoist buzz). Run again when a native call is refused.
  [ -n "${2:-}" ] || { echo "usage: sh tools/agent_name.sh --native notion=native,jira=native" >&2; exit 2; }
  [ -f "$helper" ] || { echo "no helper at $helper: this machine does not list sessions" >&2; exit 3; }
  "$python" -I "$helper" native "$pids" "$2"
  exit $?
fi

name=UNKNOWN
# Orca numbers are dynamic; VS Code and the Claude app have four fixed, reusable slots (Jim, Dec 5 2026). Any other name is history, never a live name.
valid() { case "$1" in ORCA-C[CX][1-9]|ORCA-C[CX][1-9][0-9]|APP-CC1|APP-CC2|VSC-CC1|VSC-CX1) return 0 ;; *) return 1 ;; esac; }
env_name=$(printf '%s' "${LIFEOS_AGENT:-}" | tr 'a-z' 'A-Z')
if valid "$env_name"; then name="$env_name"; fi
if [ "$name" = UNKNOWN ] && [ -f "$helper" ]; then
  known=$("$python" -I "$helper" whoami "$pids" "${CODEX_THREAD_ID:-}" 2>/dev/null | tr 'a-z' 'A-Z' | tr -cd 'A-Z0-9-')
  if valid "$known"; then name="$known"; fi
fi
echo "$name"
if [ "$name" = UNKNOWN ]; then
  echo "this window has no name yet: run  sh tools/agent_name.sh --register  and then this command again" >&2
fi
echo "signals: bundle=${bundle:-none} entrypoint=${entry:-none} term=${TERM_PROGRAM:-none} place=$place" >&2
