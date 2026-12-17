#!/bin/sh
# LIFE-1175 adds buzz_selfcheck.py (the one-line Buzz Production check a start prints).
# LIFE-1150 (SI-04) adds the Mac stdio client (tools/lifeos_mcp_stdio.py -> lifeos_mcp_stdio.py), kept as .rollback only when it differs from what is installed, so a rerun never replaces the original baseline.
# LIFE-1233 adds the lifeos-git wrapper (a started Codex window stages and commits only in its own host-made worktree) and its rules file lifeos-git.rules, rolled back on their own.
# LIFE-1354 adds lifeos-ship (one command ships a window's branch) and lifeos-box (the test box, moved out of lifeos-test so both use it), and one allow rule for lifeos-ship.
# LIFE-1172 adds the lifeos-ssh wrapper and its Codex rules file (lifeos-ssh.rules, written only when the Codex home exists).
# Installs the agent-start Mac scripts from THIS checkout into ~/.lifeos/bin, the one install path a dispatched agent may run
# (Jim, Nov 30 2026: "Allow agent-start install"). Only the files in FILES, only from main, each previous copy kept as <file>.rollback.
#   sh tools/install_agent_start.sh            install, then print `installed <file> <sha>` per file and the live session list
#   sh tools/install_agent_start.sh --rollback put the .rollback copies back
# Refuses on anything but a clean checkout of origin/main, so only reviewed, merged code reaches the Mac.
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SRC="$ROOT/lifeos/edge/agent_start/mac"
BIN="${LIFEOS_AGENT_START_BIN:-$HOME/.lifeos/bin}"
FILES="start-agent mac_base.py mac_list.py mac_report.py mac_name.py mac_wake.py mac_start.py mac_cancel.py mac_checkout.py agent_sessions.py token-guard-settings.json lifeos-ssh buzz_selfcheck.py lifeos-git lifeos-test lifeos-box lifeos-ship"
RULES_DIR="$HOME/.lifeos/agent-start/codex-home/rules"  # LIFE-1172: Codex reads its exec-policy rules from <CODEX_HOME>/rules/*.rules

# LIFE-1300: this opt-in path installs only lifeos-pr and its one allow rule. The default
# installer refreshes unrelated agent-start files and settings, so it is not used for this capability.
if [ "${1:-}" = --install-lifeos-pr ]; then
  [ $# -eq 1 ] || { echo "install_agent_start: refused arguments_not_allowed"; exit 2; }
  [ -d "$BIN" ] || { echo "install_agent_start: refused no_bin ($BIN is not set up)"; exit 2; }
  [ -d "$RULES_DIR" ] && [ -f "$RULES_DIR/lifeos-git.rules" ] || { echo "install_agent_start: refused no_existing_orca_rules"; exit 2; }
  if [ -z "${LIFEOS_INSTALL_SKIP_GIT_CHECK:-}" ]; then
    git -C "$ROOT" fetch -q origin main
    for f in lifeos-pr lifeos-git.rules.tmpl; do
      [ -z "$(git -C "$ROOT" status --porcelain -- "$SRC/$f")" ] \
        && [ "$(git -C "$ROOT" rev-parse "HEAD:lifeos/edge/agent_start/mac/$f")" = "$(git -C "$ROOT" rev-parse "origin/main:lifeos/edge/agent_start/mac/$f")" ] \
        || { echo "install_agent_start: refused not_main ($f differs from origin/main)"; exit 3; }
    done
  fi
  rule_template=$(grep 'lifeos-pr' "$SRC/lifeos-git.rules.tmpl")
  pr_rule=$(printf '%s\n' "$rule_template" | sed "s#__HOME__#$HOME#g")
  [ -n "$pr_rule" ] || { echo "install_agent_start: refused no_pr_rule"; exit 3; }
  if grep -F 'lifeos-pr' "$RULES_DIR/lifeos-git.rules" >/dev/null; then
    grep -Fqx "$pr_rule" "$RULES_DIR/lifeos-git.rules" || { echo "install_agent_start: refused rule_conflict"; exit 3; }
    append_pr_rule=0
  else
    append_pr_rule=1
  fi
  if [ -e "$BIN/lifeos-pr" ] && ! cmp -s "$SRC/lifeos-pr" "$BIN/lifeos-pr"; then
    echo "install_agent_start: refused wrapper_exists"; exit 3
  fi
  if [ ! -e "$BIN/lifeos-pr" ]; then
    cp "$SRC/lifeos-pr" "$BIN/.lifeos-pr.new" && chmod 700 "$BIN/.lifeos-pr.new" && mv -f "$BIN/.lifeos-pr.new" "$BIN/lifeos-pr"
  fi
  if [ "$append_pr_rule" = 1 ]; then
    cp -p "$RULES_DIR/lifeos-git.rules" "$RULES_DIR/.lifeos-git.rules.new"
    printf '%s\n' "$pr_rule" >> "$RULES_DIR/.lifeos-git.rules.new"
    mv -f "$RULES_DIR/.lifeos-git.rules.new" "$RULES_DIR/lifeos-git.rules"
  fi
  echo "installed lifeos-pr $(shasum -a 256 "$BIN/lifeos-pr" 2>/dev/null | cut -c1-12 || sha256sum "$BIN/lifeos-pr" | cut -c1-12)"
  echo "installed lifeos-pr allow rule"
  exit 0
fi

[ -d "$BIN" ] || { echo "install_agent_start: refused no_bin ($BIN is not set up; see docs/platform/agent-start.md)"; exit 2; }

if [ "${1:-}" = --rollback ]; then
  for f in $FILES; do  # the token guard settings file (LIFE-1170) and lifeos-ssh (LIFE-1172) are new: with no earlier copy, rolling back removes them
    [ -f "$BIN/$f.rollback" ] || [ "$f" = token-guard-settings.json ] || [ "$f" = lifeos-ssh ] || [ "$f" = buzz_selfcheck.py ] || [ "$f" = lifeos-git ] || [ "$f" = lifeos-test ] || [ "$f" = lifeos-box ] || [ "$f" = lifeos-ship ] || [ "${f#mac_}" != "$f" ] || { echo "install_agent_start: refused no_rollback $f"; exit 2; }
  done
  for f in $FILES; do
    if [ -f "$BIN/$f.rollback" ]; then cp -p "$BIN/$f.rollback" "$BIN/$f"; echo "rolled_back $f"
    else rm -f "$BIN/$f"; echo "removed $f"; fi
  done
  if [ -f "$BIN/lifeos_mcp_stdio.py.rollback" ]; then cp -p "$BIN/lifeos_mcp_stdio.py.rollback" "$BIN/lifeos_mcp_stdio.py"; echo "rolled_back lifeos_mcp_stdio.py"; fi  # the client is never removed: the Buzz server of every window runs it
  if [ -f "$BIN/lifeos_concord_stdio.py.rollback" ]; then cp -p "$BIN/lifeos_concord_stdio.py.rollback" "$BIN/lifeos_concord_stdio.py"; echo "rolled_back lifeos_concord_stdio.py"; fi  # LIFE-1287: never removed: every window's Concord server runs it
  if [ -f "$BIN/atlassian_lite_mcp.py.rollback" ]; then cp -p "$BIN/atlassian_lite_mcp.py.rollback" "$BIN/atlassian_lite_mcp.py"; echo "rolled_back atlassian_lite_mcp.py"; fi  # LIFE-1252: never removed: every started window runs it
  CFG="$HOME/.lifeos/agent-start/codex-home/config.toml"; if [ -f "$CFG.rollback" ]; then cp -p "$CFG.rollback" "$CFG"; echo "rolled_back config.toml"; fi
  if [ -f "$RULES_DIR/lifeos-git.rules.rollback" ]; then cp -p "$RULES_DIR/lifeos-git.rules.rollback" "$RULES_DIR/lifeos-git.rules"; echo "rolled_back lifeos-git.rules"
  else rm -f "$RULES_DIR/lifeos-git.rules"; echo "removed lifeos-git.rules"; fi
  rm -f "$HOME/.lifeos/agent-start/codex-home/shim/ssh"; rm -f "$HOME"/.lifeos/agent-start/codex-home/zdot/.z*; { rmdir "$HOME/.lifeos/agent-start/codex-home/zdot" 2>/dev/null || true; }; rm -f "$RULES_DIR/lifeos-ssh.rules" && echo "removed lifeos-ssh.rules"
  exit 0
fi
[ $# -eq 0 ] || { echo "install_agent_start: only --rollback is an option"; exit 2; }

if [ -z "${LIFEOS_INSTALL_SKIP_GIT_CHECK:-}" ]; then  # tests point at a fake checkout
  git -C "$ROOT" fetch -q origin main
  [ -z "$(git -C "$ROOT" status --porcelain -- "$SRC")" ] || { echo "install_agent_start: refused dirty (local changes in $SRC)"; exit 3; }
  for f in $FILES; do
    [ "$(git -C "$ROOT" rev-parse "HEAD:lifeos/edge/agent_start/mac/$f")" = "$(git -C "$ROOT" rev-parse "origin/main:lifeos/edge/agent_start/mac/$f")" ] \
      || { echo "install_agent_start: refused not_main ($f differs from origin/main; check out main first)"; exit 3; }
  done
  [ -z "$(git -C "$ROOT" status --porcelain -- tools/lifeos_mcp_stdio.py)" ] && [ "$(git -C "$ROOT" rev-parse HEAD:tools/lifeos_mcp_stdio.py)" = "$(git -C "$ROOT" rev-parse origin/main:tools/lifeos_mcp_stdio.py)" ] \
    || { echo "install_agent_start: refused not_main (tools/lifeos_mcp_stdio.py differs from origin/main; check out main first)"; exit 3; }
fi

for f in $FILES; do
  [ -f "$BIN/$f" ] && cp -p "$BIN/$f" "$BIN/$f.rollback"
done
for f in $FILES; do
  tmp="$BIN/.$f.new"
  cp "$SRC/$f" "$tmp" && chmod 700 "$tmp" && mv -f "$tmp" "$BIN/$f"
  echo "installed $f $(shasum -a 256 "$BIN/$f" 2>/dev/null | cut -c1-12 || sha256sum "$BIN/$f" | cut -c1-12)"
done
STDIO_SRC="$ROOT/tools/lifeos_mcp_stdio.py"; STDIO="$BIN/lifeos_mcp_stdio.py"
[ -f "$STDIO_SRC" ] || { echo "install_agent_start: refused no_stdio_source"; exit 3; }
if [ -f "$STDIO" ] && ! cmp -s "$STDIO_SRC" "$STDIO"; then cp -p "$STDIO" "$STDIO.rollback"; fi  # an identical copy (put there by hand, or by an earlier run) keeps its existing baseline
cp "$STDIO_SRC" "$BIN/.lifeos_mcp_stdio.py.new" && chmod 755 "$BIN/.lifeos_mcp_stdio.py.new" && mv -f "$BIN/.lifeos_mcp_stdio.py.new" "$STDIO"
echo "installed lifeos_mcp_stdio.py $(shasum -a 256 "$STDIO" 2>/dev/null | cut -c1-12 || sha256sum "$STDIO" | cut -c1-12)"
# LIFE-1252: the narrow Jira tool server (mcp__atlassian__*) every started window runs from here; same baseline rule as the stdio client, never removed on --rollback
LITE_SRC="$SRC/atlassian_lite_mcp.py"; LITE="$BIN/atlassian_lite_mcp.py"
if [ -z "${LIFEOS_INSTALL_SKIP_GIT_CHECK:-}" ]; then
  [ "$(git -C "$ROOT" rev-parse HEAD:lifeos/edge/agent_start/mac/atlassian_lite_mcp.py)" = "$(git -C "$ROOT" rev-parse origin/main:lifeos/edge/agent_start/mac/atlassian_lite_mcp.py)" ] \
    || { echo "install_agent_start: refused not_main (atlassian_lite_mcp.py differs from origin/main; check out main first)"; exit 3; }
fi
if [ -f "$LITE" ] && ! cmp -s "$LITE_SRC" "$LITE"; then cp -p "$LITE" "$LITE.rollback"; fi
cp "$LITE_SRC" "$BIN/.atlassian_lite_mcp.py.new" && chmod 755 "$BIN/.atlassian_lite_mcp.py.new" && mv -f "$BIN/.atlassian_lite_mcp.py.new" "$LITE"
echo "installed atlassian_lite_mcp.py $(shasum -a 256 "$LITE" 2>/dev/null | cut -c1-12 || sha256sum "$LITE" | cut -c1-12)"
# the Done gate the Jira tool applies (Jim, Dec 15 2026): the shared stdlib rules, installed beside it
GATE_SRC="$ROOT/lifeos/jira/live_proof.py"; GATE="$BIN/live_proof.py"
if [ -z "${LIFEOS_INSTALL_SKIP_GIT_CHECK:-}" ]; then
  [ "$(git -C "$ROOT" rev-parse HEAD:lifeos/jira/live_proof.py)" = "$(git -C "$ROOT" rev-parse origin/main:lifeos/jira/live_proof.py)" ] \
    || { echo "install_agent_start: refused not_main (lifeos/jira/live_proof.py differs from origin/main; check out main first)"; exit 3; }
fi
if [ -f "$GATE_SRC" ]; then
  cp "$GATE_SRC" "$BIN/.live_proof.py.new" && chmod 644 "$BIN/.live_proof.py.new" && mv -f "$BIN/.live_proof.py.new" "$GATE"
  echo "installed live_proof.py $(shasum -a 256 "$GATE" 2>/dev/null | cut -c1-12 || sha256sum "$GATE" | cut -c1-12)"
fi
# LIFE-1287: the Concord stdio wrapper every window's concord-oracle server runs (fills the caller's own Concord id); same baseline rule, never removed on --rollback
CW_SRC="$ROOT/tools/lifeos_concord_stdio.py"; CW="$BIN/lifeos_concord_stdio.py"
[ -f "$CW_SRC" ] || { echo "install_agent_start: refused no_concord_wrapper_source"; exit 3; }
if [ -z "${LIFEOS_INSTALL_SKIP_GIT_CHECK:-}" ]; then
  [ "$(git -C "$ROOT" rev-parse HEAD:tools/lifeos_concord_stdio.py)" = "$(git -C "$ROOT" rev-parse origin/main:tools/lifeos_concord_stdio.py)" ] \
    || { echo "install_agent_start: refused not_main (tools/lifeos_concord_stdio.py differs from origin/main; check out main first)"; exit 3; }
fi
if [ -f "$CW" ] && ! cmp -s "$CW_SRC" "$CW"; then cp -p "$CW" "$CW.rollback"; fi
cp "$CW_SRC" "$BIN/.lifeos_concord_stdio.py.new" && chmod 755 "$BIN/.lifeos_concord_stdio.py.new" && mv -f "$BIN/.lifeos_concord_stdio.py.new" "$CW"
echo "installed lifeos_concord_stdio.py $(shasum -a 256 "$CW" 2>/dev/null | cut -c1-12 || sha256sum "$CW" | cut -c1-12)"
if [ -d "$HOME/.lifeos/agent-start/codex-home" ]; then
  mkdir -p "$RULES_DIR"
  sed "s#__HOME__#$HOME#g" "$SRC/lifeos-ssh.rules.tmpl" > "$RULES_DIR/.lifeos-ssh.rules.new" && mv -f "$RULES_DIR/.lifeos-ssh.rules.new" "$RULES_DIR/lifeos-ssh.rules"
  sed "s#__HOME__#$HOME#g" "$SRC/lifeos-git.rules.tmpl" > "$RULES_DIR/.lifeos-git.rules.new"
  if [ -f "$RULES_DIR/lifeos-git.rules" ] && ! cmp -s "$RULES_DIR/.lifeos-git.rules.new" "$RULES_DIR/lifeos-git.rules"; then
    cp -p "$RULES_DIR/lifeos-git.rules" "$RULES_DIR/lifeos-git.rules.rollback"
  fi
  mv -f "$RULES_DIR/.lifeos-git.rules.new" "$RULES_DIR/lifeos-git.rules"  # LIFE-1303: only the wrapper push prefix is added
  # LIFE-1172: rule prefixes cannot see an attached option (ssh lifeos-edge-01 -oProxyCommand=x), so a dispatched Codex window finds `ssh` first on PATH as a shim that only calls the wrapper
  mkdir -p "$HOME/.lifeos/agent-start/codex-home/shim"
  # Codex runs each command in `zsh -lc`, and the login shell's path_helper moves the shim behind /usr/bin: a ZDOTDIR whose startup files load Jim's own and then put the shim first again keeps it first
  # (Dec 3 2026) the repo's Python 3.12 right after it: the Mac's own python3 is 3.9 and cannot import this repo
  mkdir -p "$HOME/.lifeos/agent-start/codex-home/zdot"
  for zf in .zshenv .zprofile .zlogin .zshrc; do
    printf '[ -r "$HOME/%s" ] && . "$HOME/%s"\nPATH="%s/.lifeos/agent-start/codex-home/shim:%s/Developer/LIFEOS/life-os-v7/.venv/bin:$PATH"; export PATH\n' "$zf" "$zf" "$HOME" "$HOME" > "$HOME/.lifeos/agent-start/codex-home/zdot/$zf"
  done
  printf '#!/bin/sh\nexec "%s/lifeos-ssh" ssh "$@"\n' "$BIN" > "$HOME/.lifeos/agent-start/codex-home/shim/ssh" && chmod 755 "$HOME/.lifeos/agent-start/codex-home/shim/ssh"
  # LIFE-1175: the started Codex window's own config (the Concord MCP entry goes through the wrapper); the template with the home and repo filled in, mode 600, previous copy kept
  CFG="$HOME/.lifeos/agent-start/codex-home/config.toml"
  [ -f "$CFG" ] && cp -p "$CFG" "$CFG.rollback"
  sed -e "s#__HOME__#$HOME#g" -e "s#__REPO__#$HOME/Developer/LIFEOS/life-os-v7#g" "$SRC/codex-home-config.toml" > "$CFG.new" && chmod 600 "$CFG.new" && mv -f "$CFG.new" "$CFG"
  echo "installed config.toml $(shasum -a 256 "$CFG" 2>/dev/null | cut -c1-12 || sha256sum "$CFG" | cut -c1-12)"
  echo "installed lifeos-git.rules $(shasum -a 256 "$RULES_DIR/lifeos-git.rules" 2>/dev/null | cut -c1-12 || sha256sum "$RULES_DIR/lifeos-git.rules" | cut -c1-12)"
  echo "installed lifeos-ssh.rules $(shasum -a 256 "$RULES_DIR/lifeos-ssh.rules" 2>/dev/null | cut -c1-12 || sha256sum "$RULES_DIR/lifeos-ssh.rules" | cut -c1-12)"
fi
SSH_ORIGINAL_COMMAND=list "$BIN/start-agent" 2>&1 || true  # start-agent reads its verb from the ssh forced command, not from argv
