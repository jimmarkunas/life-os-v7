#!/bin/bash
# LIFE-315 (Jim, Nov 5, 2026: "SOUL files: GitHub master"): put the role files in this repo (hermes/roles/<name>/SOUL.md) on the Oracle host, where Hermes loads them.
#   sudo bash deploy_roles.sh            DRY RUN (default): shows, per file, the current and the repo hash and whether it would change. Writes nothing.
#   sudo bash deploy_roles.sh --apply    backs up every file it will replace into /root/hermes-roles-<time CT>/, installs the repo copy (owner hermes, mode 0600), reads each back.
#   sudo bash deploy_roles.sh --notion-dir DIR [--apply]   same, but every role's text comes from its Notion page (LIFE-1144 step 2; see the block below).
# Options for tests: --home DIR (the .hermes folder), --backup DIR. It prints names, sizes and hashes only, never file text. It restarts NOTHING: Hermes reads a role file when a session
# starts (UNVERIFIED for sessions already open). It never touches USER.md, memories, config, keys or state; skills only through --target hermes-skills (below).
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
HOME_DIR=/var/lib/hermeseval/home/.hermes
APPLY=no; BACKUP=""; TARGET=hermes; PAGE_TEXT=""; PAGE_SHA=""; NOTION_DIR=""; SKILLS_DIR=""; ONLY_HOMES=""
while [ $# -gt 0 ]; do
  case "$1" in
    --apply) APPLY=yes ;;
    --home) HOME_DIR=${2:?}; shift ;;
    --backup) BACKUP=${2:?}; shift ;;
    --target) TARGET=${2:?}; shift ;;
    --page-text) PAGE_TEXT=${2:?}; shift ;;
    --sha) PAGE_SHA=${2:?}; shift ;;
    --notion-dir) NOTION_DIR=${2:?}; shift ;;
    --skills-dir) SKILLS_DIR=${2:?}; shift ;;
    --only-homes) ONLY_HOMES=${2:?}; shift ;;
    *) echo "unknown argument: $1"; exit 2 ;;
  esac
  shift
done
# LIFE-1145 (OpenClaw role from Notion): --target openclaw renders the OpenClaw `main` AGENTS.md from its Notion role page. Same shape as above, same rules:
#   bash deploy_roles.sh --target openclaw --page-text FILE --sha SHA256 [--home DIR]           DRY RUN (default)
#   bash deploy_roles.sh --target openclaw --page-text FILE --sha SHA256 [--home DIR] --apply   timestamped backup beside the file, install, read back
# FILE is the page text exactly as buzz_read source_read returned it (complete: true) and SHA256 is that read's content_sha256: the script refuses unless they match, so a stale,
# partial or edited fetch is never applied. The page holds one fenced block; the block is the file. It restarts NOTHING (a new OpenClaw session reads the file; a restart is Jim's separate decision).
if [ "$TARGET" = openclaw ]; then
  h12() { sha256sum "$1" | cut -c1-12; }
  OC_HOME=/home/ubuntu/.openclaw/workspace; [ "$HOME_DIR" = /var/lib/hermeseval/home/.hermes ] || OC_HOME=$HOME_DIR
  OC_MAX=19000   # the proven loader cap is 20000 characters per file (agents.defaults.bootstrapMaxChars); 1000 kept as headroom
  OC_SECRET='sk-[A-Za-z0-9]{10,}|nsec1[a-z0-9]{20,}|BEGIN [A-Z ]*PRIVATE KEY|(api[_-]?key|password|token|secret)[[:space:]]*[:=][[:space:]]*[^[:space:]]{6,}'
  [ -f "$PAGE_TEXT" ] && [ -n "$PAGE_SHA" ] || { echo "REFUSED: --page-text FILE and --sha (the read's content_sha256) are both required"; exit 2; }
  [ "$(sha256sum "$PAGE_TEXT" | cut -d' ' -f1)" = "$PAGE_SHA" ] || { echo "REFUSED: page text does not match --sha (stale, partial or edited read)"; exit 1; }
  OC_BUILD=$(mktemp -d); trap 'rm -rf "$OC_BUILD"' EXIT; OC_NEW="$OC_BUILD/AGENTS.md"
  python3 -I - "$PAGE_TEXT" "$OC_NEW" <<'PY' || { echo "REFUSED: the page is not exactly one fenced block"; exit 1; }
import sys
t = open(sys.argv[1], encoding="utf-8").read()
if not t.startswith("```markdown\n") or not t.endswith("\n```") or t.count("\n```") != 1 or t.count("```") != 2:
    sys.exit(1)
open(sys.argv[2], "w", encoding="utf-8", newline="").write(t[len("```markdown\n"):-len("\n```")] + "\n")
PY
  size=$(wc -m < "$OC_NEW" | tr -d ' ')
  [ "$size" -gt 0 ] && [ "$size" -le "$OC_MAX" ] || { echo "REFUSED: rendered role is empty or over $OC_MAX characters ($size)"; exit 1; }
  if grep -E -i -q "$OC_SECRET" "$OC_NEW"; then echo "REFUSED: the rendered role looks like it contains a secret"; exit 1; fi
  DST="$OC_HOME/AGENTS.md"; [ -f "$DST" ] || { echo "REFUSED: no live file at $DST"; exit 1; }
  cur=$(h12 "$DST"); new=$(h12 "$OC_NEW"); state=SAME; [ "$cur" = "$new" ] || state=CHANGED
  echo "== $([ "$APPLY" = yes ] && echo APPLY || echo 'DRY RUN (nothing is written)'): Notion role page -> $DST =="
  printf '  openclaw-main  current=%-12s page=%-12s %s  (%s of %s characters)\n' "$cur" "$new" "$state" "$size" "$OC_MAX"
  if [ "$state" = SAME ]; then echo "== 0 diff: the live file equals the page =="; exit 0; fi
  [ "$APPLY" = yes ] || { echo "== diff: $(diff "$DST" "$OC_NEW" | grep -c '^[<>]') changed line(s) =="; echo "Dry run only. To apply: bash $0 --target openclaw --page-text $PAGE_TEXT --sha $PAGE_SHA --apply"; exit 0; }
  OC_BAK="$DST.bak-life1145-$(date -u +%Y%m%dT%H%M%SZ)"; [ ! -e "$OC_BAK" ] || { echo "REFUSED: backup name exists"; exit 1; }
  cp -p "$DST" "$OC_BAK"
  OC_TMP="$DST.tmp-life1145-$$"; cp -p "$DST" "$OC_TMP"; cat "$OC_NEW" > "$OC_TMP"; chmod --reference="$DST" "$OC_TMP" 2>/dev/null || chmod "$(stat -c %a "$DST" 2>/dev/null || stat -f %Lp "$DST")" "$OC_TMP"
  mv "$OC_TMP" "$DST"
  [ "$(h12 "$DST")" = "$new" ] || { echo "READ-BACK FAILED; restore: cp -p $OC_BAK $DST"; exit 1; }
  echo "  installed openclaw-main ($(h12 "$DST")); read-back OK"
  echo "No restart was done. ROLLBACK: cp -p $OC_BAK $DST"
  exit 0
fi
# LIFE-1330 (roadmap step 8, LIFE-1144 step 4): --target hermes-skills puts the thin shared-skill adapters into every Hermes home as <home>/skills/<id>/SKILL.md.
#   python -m lifeos.platform.skill_adapters --target hermes --out DIR     (on any machine; DIR/<id>/SKILL.md, one per skill in skills.json, no logic)
#   sudo bash deploy_roles.sh --target hermes-skills --skills-dir DIR [--apply]   DRY RUN by default; --apply backs up any file it replaces into /root/hermes-roles-<CT>/ first
# Homes: the main .hermes folder and profiles/claude-hermes, librarian, writer. Same checks as the roles: size cap, secret scan, 0600 hermes:hermes (folders 0700), read-back, no restart,
# printed rollback lines. It touches only skills/<id>/ for the ids in DIR; the skills prompt snapshot is rebuilt by Hermes itself when it sees the files, never written here.
if [ "$TARGET" = hermes-skills ]; then
  [ -d "$SKILLS_DIR" ] || { echo "REFUSED: --skills-dir DIR (the adapter output) is required"; exit 2; }
  SK_SECRET='sk-[A-Za-z0-9]{10,}|nsec1[a-z0-9]{20,}|BEGIN [A-Z ]*PRIVATE KEY|(api[_-]?key|password|token|secret)[[:space:]]*[:=][[:space:]]*[^[:space:]]{6,}'
  h12() { sha256sum "$1" | cut -c1-12; }
  IDS=""; for f in "$SKILLS_DIR"/*/SKILL.md; do [ -f "$f" ] || continue; IDS="$IDS $(basename "$(dirname "$f")")"; done
  [ -n "$IDS" ] || { echo "REFUSED: no <id>/SKILL.md in $SKILLS_DIR"; exit 1; }
  for id in $IDS; do
    f="$SKILLS_DIR/$id/SKILL.md"; size=$(wc -c < "$f")
    [ "$size" -gt 0 ] && [ "$size" -le 2000 ] || { echo "REFUSED: $id is empty or over 2000 bytes"; exit 1; }
    head -1 "$f" | grep -q '^---$' && grep -q "^name: $id\$" "$f" || { echo "REFUSED: $id has no front matter naming it"; exit 1; }
    if grep -E -i -q "$SK_SECRET" "$f"; then echo "REFUSED: $id looks like it contains a secret"; exit 1; fi
  done
  SK_HOMES="main:$HOME_DIR claude-hermes:$HOME_DIR/profiles/claude-hermes librarian:$HOME_DIR/profiles/librarian writer:$HOME_DIR/profiles/writer"
  # LIFE-1331: --only-homes main (comma list of main, claude-hermes, librarian, writer) installs into just those homes; default is all four.
  if [ -n "$ONLY_HOMES" ]; then
    KEPT=""
    for pair in $SK_HOMES; do case ",$ONLY_HOMES," in *",${pair%%:*},"*) KEPT="$KEPT $pair" ;; esac; done
    [ -n "$KEPT" ] || { echo "REFUSED: --only-homes names no known home"; exit 2; }
    for h in $(echo "$ONLY_HOMES" | tr ',' ' '); do case " $SK_HOMES " in *" $h:"*) ;; *) echo "REFUSED: unknown home $h"; exit 2 ;; esac; done
    SK_HOMES=${KEPT# }
  fi
  for pair in $SK_HOMES; do [ -d "${pair#*:}" ] || { echo "REFUSED: no Hermes home at ${pair#*:}"; exit 1; }; done
  echo "== $([ "$APPLY" = yes ] && echo APPLY || echo 'DRY RUN (nothing is written)'): shared-skill adapters -> $HOME_DIR (and its profiles) =="
  changed=0
  for pair in $SK_HOMES; do
    for id in $IDS; do
      dst="${pair#*:}/skills/$id/SKILL.md"; new=$(h12 "$SKILLS_DIR/$id/SKILL.md"); cur=missing; [ -f "$dst" ] && cur=$(h12 "$dst")
      state=SAME; [ "$cur" = "$new" ] || { state=CHANGED; changed=$((changed+1)); }
      printf '  %-14s %-22s current=%-12s adapter=%-12s %s\n' "${pair%%:*}" "$id" "$cur" "$new" "$state"
    done
  done
  echo "== $changed file(s) would change =="
  [ "$APPLY" = yes ] || { echo "Dry run only. To apply: sudo bash $0 --target hermes-skills --skills-dir $SKILLS_DIR --apply"; exit 0; }
  [ "$changed" -gt 0 ] || { echo "Nothing to do."; exit 0; }
  [ -n "$BACKUP" ] || BACKUP=/root/hermes-roles-$(TZ=America/Chicago date +%Y%m%d-%H%M%S)
  install -d -m 0700 "$BACKUP"
  OWNER=""; if [ "$(id -u)" = 0 ] && id hermes >/dev/null 2>&1; then OWNER="-o hermes -g hermes"; fi
  ROLLBACK=""
  for pair in $SK_HOMES; do
    for id in $IDS; do
      src="$SKILLS_DIR/$id/SKILL.md"; dst="${pair#*:}/skills/$id/SKILL.md"
      if [ -f "$dst" ]; then
        [ "$(h12 "$dst")" = "$(h12 "$src")" ] && continue
        install -d -m 0700 "$BACKUP/${pair%%:*}"; cp -p "$dst" "$BACKUP/${pair%%:*}/$id.SKILL.md"
        ROLLBACK="$ROLLBACK
ROLLBACK ${pair%%:*} $id: cp -p $BACKUP/${pair%%:*}/$id.SKILL.md $dst"
      else
        ROLLBACK="$ROLLBACK
ROLLBACK ${pair%%:*} $id: rm $dst && rmdir ${pair#*:}/skills/$id"
      fi
      # shellcheck disable=SC2086
      install $OWNER -d -m 0700 "${pair#*:}/skills/$id"
      # shellcheck disable=SC2086
      install $OWNER -m 0600 "$src" "$dst"
      [ "$(h12 "$dst")" = "$(h12 "$src")" ] || { echo "READ-BACK FAILED for ${pair%%:*} $id; see the rollback lines above"; exit 1; }
      echo "  installed ${pair%%:*} $id ($(h12 "$dst"))"
    done
  done
  echo "== read-back OK: every installed adapter's hash equals the generated hash =="
  echo "No restart was done or needed: Hermes reads skills when a session starts and rebuilds its own skills snapshot."
  printf '%s\n' "$ROLLBACK" | sed '/^$/d'
  exit 0
fi
MAP="main:SOUL.md claude-hermes:profiles/claude-hermes/SOUL.md librarian:profiles/librarian/SOUL.md writer:profiles/writer/SOUL.md"
SECRET='sk-[A-Za-z0-9]{10,}|nsec1[a-z0-9]{20,}|BEGIN [A-Z ]*PRIVATE KEY|(api[_-]?key|password|token|secret)[[:space:]]*[:=][[:space:]]*[^[:space:]]{6,}'
h12() { sha256sum "$1" | cut -c1-12; }
# LIFE-1144 (Jim, Nov 30 2026: "write the Hermes style guide"): one shared chat style, roles/STYLE.md, is appended to every role's SOUL.md
# here, so it is written once and never drifts between roles. The size limit and the hashes apply to the combined file that is installed.
STYLE="$HERE/roles/STYLE.md"
[ -f "$STYLE" ] || { echo "REFUSED: missing roles/STYLE.md"; exit 1; }
BUILD=$(mktemp -d); trap 'rm -rf "$BUILD"' EXIT
# LIFE-1144 (step 2, Jim approved D1 to D6, LIFE-1141 comment 18260): --notion-dir DIR takes every role's text from its Notion page instead of the repo seed. DIR holds, per role,
# <role>.txt (the page text exactly as buzz_read source_read returned it, complete: true) and <role>.sha (that read's content_sha256). The page is one fenced block and the block is the
# role text; STYLE.md is still appended here. The script refuses a role whose text does not match its hash, a page that is not exactly one fenced block, or a missing role: all four or none.
# The repo hermes/roles/*/SOUL.md files are only the migration seeds. All the size, secret, backup, owner, read-back and no-restart checks below apply unchanged.
role_text() {
  if [ -z "$NOTION_DIR" ]; then cat "$HERE/roles/$1/SOUL.md"; return; fi
  python3 -I - "$NOTION_DIR/$1.txt" "$NOTION_DIR/$1.sha" <<'PY'
import hashlib, sys
text_path, sha_path = sys.argv[1], sys.argv[2]
try:
    raw = open(text_path, "rb").read()
    want = open(sha_path).read().strip()
except OSError:
    sys.exit(3)
if hashlib.sha256(raw).hexdigest() != want:
    sys.exit(4)
t = raw.decode("utf-8")
if not t.startswith("```markdown\n") or not t.endswith("\n```") or t.count("\n```") != 1 or t.count("```") != 2:
    sys.exit(5)
sys.stdout.buffer.write((t[len("```markdown\n"):-len("\n```")] + "\n").encode("utf-8"))
PY
}
built() { out="$BUILD/$1.SOUL.md"; [ -f "$out" ] || { role_text "$1" > "$BUILD/$1.role" || { echo "REFUSED: $1 Notion page text missing, not matching its hash, or not one fenced block" >&2; exit 1; }; cat "$BUILD/$1.role"; printf '\n\n'; cat "$STYLE"; } > "$out"; echo "$out"; }
echo "== $([ "$APPLY" = yes ] && echo APPLY || echo 'DRY RUN (nothing is written)'): $([ -n "$NOTION_DIR" ] && echo 'Notion role pages' || echo 'repo roles') -> $HOME_DIR =="
# 1) every repo file must exist, be small, and be free of anything that looks like a secret, before anything is touched
for pair in $MAP; do
  name=${pair%%:*}
  [ -n "$NOTION_DIR" ] || [ -f "$HERE/roles/$name/SOUL.md" ] || { echo "REFUSED: missing repo file for $name"; exit 1; }
  src=$(built "$name") || exit 1
  size=$(wc -c < "$src"); [ "$size" -gt 0 ] && [ "$size" -le 8192 ] || { echo "REFUSED: $name is empty or over 8192 bytes"; exit 1; }
  if grep -E -i -q "$SECRET" "$src"; then echo "REFUSED: $name looks like it contains a secret"; exit 1; fi
done
# 2) compare
changed=0
for pair in $MAP; do
  name=${pair%%:*}; rel=${pair#*:}; src=$(built "$name"); dst="$HOME_DIR/$rel"
  cur="missing"; [ -f "$dst" ] && cur=$(h12 "$dst")
  new=$(h12 "$src"); state=SAME; [ "$cur" = "$new" ] || { state=CHANGED; changed=$((changed+1)); }
  printf '  %-14s current=%-12s repo=%-12s %s\n' "$name" "$cur" "$new" "$state"
done
echo "== $changed file(s) would change =="
[ "$APPLY" = yes ] || { echo "Dry run only. To apply: sudo bash $0 ${NOTION_DIR:+--notion-dir $NOTION_DIR }--apply"; exit 0; }
[ "$changed" -gt 0 ] || { echo "Nothing to do."; exit 0; }
# 3) apply
[ -n "$BACKUP" ] || BACKUP=/root/hermes-roles-$(TZ=America/Chicago date +%Y%m%d-%H%M%S)
install -d -m 0700 "$BACKUP"
OWNER=""; if [ "$(id -u)" = 0 ] && id hermes >/dev/null 2>&1; then OWNER="-o hermes -g hermes"; fi
for pair in $MAP; do
  name=${pair%%:*}; rel=${pair#*:}; src=$(built "$name"); dst="$HOME_DIR/$rel"
  [ -f "$dst" ] && [ "$(h12 "$dst")" = "$(h12 "$src")" ] && continue
  [ -f "$dst" ] && cp -p "$dst" "$BACKUP/$name.SOUL.md"
  # shellcheck disable=SC2086
  install $OWNER -m 0600 "$src" "$dst"
  [ "$(h12 "$dst")" = "$(h12 "$src")" ] || { echo "READ-BACK FAILED for $name; restore from $BACKUP"; exit 1; }
  echo "  installed $name ($(h12 "$dst"))"
done
echo "== read-back OK: every installed file's hash equals the repo hash =="
echo "No restart was done or needed for new sessions."
for pair in $MAP; do
  name=${pair%%:*}; rel=${pair#*:}
  [ -f "$BACKUP/$name.SOUL.md" ] && echo "ROLLBACK $name: cp -p $BACKUP/$name.SOUL.md $HOME_DIR/$rel"
done
exit 0
