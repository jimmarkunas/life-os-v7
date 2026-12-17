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
# LIFE-1333 (Jim, Dec 16 2026: "approved, split it"): a role page is either one fenced block (the block is the whole role file) or a master and reference files:
#   ## AGENTS.md (master)  (SOUL.md for Hermes), then one ```markdown block: the role file itself
#   ## file: reference/<name>.md, then one ```markdown block: that file, beside the role file; as many as needed (source_read drops the "## "; both forms are read)
# Only blank lines may sit between sections. render_page writes OUT/master and OUT/reference/<name>.md and fails on anything else, and on reference/rules.md (kept by hand).
render_page() {
  python3 -I - "$1" "$2" "$3" <<'PY'
import os, re, sys
text, master, out = open(sys.argv[1], encoding="utf-8").read(), sys.argv[2], sys.argv[3]
files = {}
if text.startswith("```markdown\n") and text.endswith("\n```") and text.count("```") == 2:
    files["master"] = text[len("```markdown\n"):-len("\n```")]
else:
    head = re.compile(r"(?:## )?(?:(" + re.escape(master) + r") \(master\)|file: (reference/[a-z0-9][a-z0-9-]*\.md))")
    lines, i = text.split("\n"), 0
    while i < len(lines):
        if not lines[i].strip():
            i += 1
            continue
        m = head.fullmatch(lines[i])
        if not m or lines[i + 1:i + 2] != ["```markdown"] or "```" not in lines[i + 2:]:
            sys.exit(5)
        end = lines.index("```", i + 2)
        body, key = "\n".join(lines[i + 2:end]), "master" if m.group(1) else m.group(2)
        if not body.strip() or "```" in body or key in files or (key == "master") != (not files):
            sys.exit(5)
        files[key], i = body, end + 1
    if "master" not in files or "reference/rules.md" in files:
        sys.exit(5)
os.makedirs(os.path.join(out, "reference"))
for key, body in files.items():
    with open(os.path.join(out, key), "w", encoding="utf-8", newline="") as handle:
        handle.write(body + "\n")
PY
}
# LIFE-1145 (OpenClaw role from Notion): --target openclaw renders the OpenClaw `main` AGENTS.md, and its reference files, from its Notion role page. Same shape as above, same rules:
#   bash deploy_roles.sh --target openclaw --page-text FILE --sha SHA256 [--home DIR]           DRY RUN (default)
#   bash deploy_roles.sh --target openclaw --page-text FILE --sha SHA256 [--home DIR] --apply   timestamped backup beside each file, install, read back
# FILE is the page text exactly as buzz_read source_read returned it (complete: true) and SHA256 is that read's content_sha256: the script refuses unless they match, so a stale,
# partial or edited fetch is never applied. Each file is capped and secret-scanned on its own. A reference file not on the page is left alone. It restarts NOTHING (a new OpenClaw
# session reads the files; a restart is Jim's separate decision). Run it as the workspace owner (sudo -u ubuntu) so new files get that owner.
if [ "$TARGET" = openclaw ]; then
  h12() { sha256sum "$1" | cut -c1-12; }
  OC_HOME=/home/ubuntu/.openclaw/workspace; [ "$HOME_DIR" = /var/lib/hermeseval/home/.hermes ] || OC_HOME=$HOME_DIR
  OC_MAX=19000   # the proven loader cap is 20000 characters per file (agents.defaults.bootstrapMaxChars); 1000 kept as headroom
  OC_SECRET='sk-[A-Za-z0-9]{10,}|nsec1[a-z0-9]{20,}|BEGIN [A-Z ]*PRIVATE KEY|(api[_-]?key|password|token|secret)[[:space:]]*[:=][[:space:]]*[^[:space:]]{6,}'
  [ -f "$PAGE_TEXT" ] && [ -n "$PAGE_SHA" ] || { echo "REFUSED: --page-text FILE and --sha (the read's content_sha256) are both required"; exit 2; }
  [ "$(sha256sum "$PAGE_TEXT" | cut -d' ' -f1)" = "$PAGE_SHA" ] || { echo "REFUSED: page text does not match --sha (stale, partial or edited read)"; exit 1; }
  OC_BUILD=$(mktemp -d); trap 'rm -rf "$OC_BUILD"' EXIT
  render_page "$PAGE_TEXT" AGENTS.md "$OC_BUILD/out" || { echo "REFUSED: the page is not exactly one fenced block, nor a master block with reference files"; exit 1; }
  OC_FILES="AGENTS.md"; for f in "$OC_BUILD"/out/reference/*.md; do [ -f "$f" ] && OC_FILES="$OC_FILES reference/$(basename "$f")"; done
  src_of() { if [ "$1" = AGENTS.md ]; then echo "$OC_BUILD/out/master"; else echo "$OC_BUILD/out/$1"; fi; }
  for rel in $OC_FILES; do
    size=$(wc -m < "$(src_of "$rel")" | tr -d ' ')
    [ "$size" -gt 0 ] && [ "$size" -le "$OC_MAX" ] || { echo "REFUSED: rendered $rel is empty or over $OC_MAX characters ($size)"; exit 1; }
    if grep -E -i -q "$OC_SECRET" "$(src_of "$rel")"; then echo "REFUSED: the rendered $rel looks like it contains a secret"; exit 1; fi
  done
  DST="$OC_HOME/AGENTS.md"; [ -f "$DST" ] || { echo "REFUSED: no live file at $DST"; exit 1; }
  echo "== $([ "$APPLY" = yes ] && echo APPLY || echo 'DRY RUN (nothing is written)'): Notion role page -> $OC_HOME =="
  OC_CHANGED=""
  for rel in $OC_FILES; do
    src=$(src_of "$rel"); cur=missing; [ -f "$OC_HOME/$rel" ] && cur=$(h12 "$OC_HOME/$rel"); new=$(h12 "$src"); state=SAME
    [ "$cur" = "$new" ] || { state=CHANGED; OC_CHANGED="$OC_CHANGED $rel"; }
    printf '  %-44s current=%-12s page=%-12s %s  (%s of %s characters)\n' "$rel" "$cur" "$new" "$state" "$(wc -m < "$src" | tr -d ' ')" "$OC_MAX"
  done
  if [ -z "$OC_CHANGED" ]; then echo "== 0 diff: the live files equal the page =="; exit 0; fi
  if [ "$APPLY" != yes ]; then
    for rel in $OC_CHANGED; do [ -f "$OC_HOME/$rel" ] && echo "== $rel diff: $(diff "$OC_HOME/$rel" "$(src_of "$rel")" | grep -c '^[<>]') changed line(s) =="; done
    echo "Dry run only. To apply: bash $0 --target openclaw --page-text $PAGE_TEXT --sha $PAGE_SHA --apply"; exit 0
  fi
  STAMP=$(date -u +%Y%m%dT%H%M%SZ); ROLLBACK=""
  for rel in $OC_CHANGED; do
    dst="$OC_HOME/$rel"; src=$(src_of "$rel")
    if [ -f "$dst" ]; then
      bak="$dst.bak-life1145-$STAMP"; [ ! -e "$bak" ] || { echo "REFUSED: backup name exists"; exit 1; }
      cp -p "$dst" "$bak"; ROLLBACK="$ROLLBACK
ROLLBACK: cp -p $bak $dst"; mode_ref=$dst
    else
      [ -d "$(dirname "$dst")" ] || install -d -m 0700 "$(dirname "$dst")"
      ROLLBACK="$ROLLBACK
ROLLBACK: rm $dst"; mode_ref=$DST
    fi
    tmp="$dst.tmp-life1145-$$"; cp "$src" "$tmp"; chmod --reference="$mode_ref" "$tmp" 2>/dev/null || chmod "$(stat -c %a "$mode_ref" 2>/dev/null || stat -f %Lp "$mode_ref")" "$tmp"
    chown --reference="$mode_ref" "$tmp" 2>/dev/null || true  # LIFE-1333: the new file keeps the owner of the one it replaces (a root-owned AGENTS.md made OpenClaw fail with EACCES)
    mv "$tmp" "$dst"
    [ "$(h12 "$dst")" = "$(h12 "$src")" ] || { echo "READ-BACK FAILED for $rel; see the rollback lines:$ROLLBACK"; exit 1; }
    echo "  installed $rel ($(h12 "$dst")); read-back OK"
  done
  echo "No restart was done."; printf '%s\n' "$ROLLBACK" | sed '/^$/d'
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
# <role>.txt (the page text exactly as buzz_read source_read returned it, complete: true) and <role>.sha (that read's content_sha256). The page is one fenced block (the role text), or a
# SOUL.md master block plus reference files (LIFE-1333, render_page above); STYLE.md is appended to the role text only. A reference file goes to reference/<name>.md beside that role's
# SOUL.md, where the role reads it on demand with read_file. The script refuses a role whose text does not match its hash, a page in neither form, or a missing role: all four or none.
# The repo hermes/roles/*/SOUL.md files are only the migration seeds. All the size, secret, backup, owner, read-back and no-restart checks below apply to every file, reference files too.
role_text() {
  if [ -z "$NOTION_DIR" ]; then cat "$HERE/roles/$1/SOUL.md"; return; fi
  [ -f "$NOTION_DIR/$1.txt" ] && [ -f "$NOTION_DIR/$1.sha" ] || return 3
  [ "$(sha256sum "$NOTION_DIR/$1.txt" | cut -d' ' -f1)" = "$(tr -d '[:space:]' < "$NOTION_DIR/$1.sha")" ] || return 4
  render_page "$NOTION_DIR/$1.txt" SOUL.md "$BUILD/$1.page" || return 5
  cat "$BUILD/$1.page/master"
}
built() { out="$BUILD/$1.SOUL.md"; [ -f "$out" ] || { role_text "$1" > "$BUILD/$1.role" || { echo "REFUSED: $1 Notion page text missing, not matching its hash, or not one fenced block nor a master with reference files" >&2; exit 1; }; cat "$BUILD/$1.role"; printf '\n\n'; cat "$STYLE"; } > "$out"; echo "$out"; }
echo "== $([ "$APPLY" = yes ] && echo APPLY || echo 'DRY RUN (nothing is written)'): $([ -n "$NOTION_DIR" ] && echo 'Notion role pages' || echo 'repo roles') -> $HOME_DIR =="
# 1) every role file must exist, be small, and be free of anything that looks like a secret, before anything is touched. ITEMS lists every file as "label src dst" (role file first).
ITEMS=""
for pair in $MAP; do
  name=${pair%%:*}; rel=${pair#*:}
  [ -n "$NOTION_DIR" ] || [ -f "$HERE/roles/$name/SOUL.md" ] || { echo "REFUSED: missing repo file for $name"; exit 1; }
  src=$(built "$name") || exit 1
  ITEMS="$ITEMS
$name $src $HOME_DIR/$rel"
  for ref in "$BUILD/$name.page"/reference/*.md; do
    [ -f "$ref" ] || continue
    ITEMS="$ITEMS
$name/reference/$(basename "$ref") $ref $(dirname "$HOME_DIR/$rel")/reference/$(basename "$ref")"
  done
done
ITEMS=$(printf '%s\n' "$ITEMS" | sed '/^$/d')
while read -r label src dst; do
  size=$(wc -c < "$src"); [ "$size" -gt 0 ] && [ "$size" -le 8192 ] || { echo "REFUSED: $label is empty or over 8192 bytes"; exit 1; }
  if grep -E -i -q "$SECRET" "$src"; then echo "REFUSED: $label looks like it contains a secret"; exit 1; fi
done <<EOF
$ITEMS
EOF
# 2) compare
changed=0
while read -r label src dst; do
  cur="missing"; [ -f "$dst" ] && cur=$(h12 "$dst")
  new=$(h12 "$src"); state=SAME; [ "$cur" = "$new" ] || { state=CHANGED; changed=$((changed+1)); }
  printf '  %-14s current=%-12s repo=%-12s %s\n' "$label" "$cur" "$new" "$state"
done <<EOF
$ITEMS
EOF
echo "== $changed file(s) would change =="
[ "$APPLY" = yes ] || { echo "Dry run only. To apply: sudo bash $0 ${NOTION_DIR:+--notion-dir $NOTION_DIR }--apply"; exit 0; }
[ "$changed" -gt 0 ] || { echo "Nothing to do."; exit 0; }
# 3) apply
[ -n "$BACKUP" ] || BACKUP=/root/hermes-roles-$(TZ=America/Chicago date +%Y%m%d-%H%M%S)
install -d -m 0700 "$BACKUP"
OWNER=""; if [ "$(id -u)" = 0 ] && id hermes >/dev/null 2>&1; then OWNER="-o hermes -g hermes"; fi
ROLLBACK=""
while read -r label src dst; do
  [ -f "$dst" ] && [ "$(h12 "$dst")" = "$(h12 "$src")" ] && continue
  case "$label" in */*) keep="$BACKUP/$(echo "$label" | tr '/' '.')" ;; *) keep="$BACKUP/$label.SOUL.md" ;; esac
  if [ -f "$dst" ]; then cp -p "$dst" "$keep"; ROLLBACK="$ROLLBACK
ROLLBACK $label: cp -p $keep $dst"; else ROLLBACK="$ROLLBACK
ROLLBACK $label: rm $dst"; fi
  # shellcheck disable=SC2086
  [ -d "$(dirname "$dst")" ] || install $OWNER -d -m 0700 "$(dirname "$dst")"
  # shellcheck disable=SC2086
  install $OWNER -m 0600 "$src" "$dst"
  [ "$(h12 "$dst")" = "$(h12 "$src")" ] || { echo "READ-BACK FAILED for $label; restore from $BACKUP"; exit 1; }
  echo "  installed $label ($(h12 "$dst"))"
done <<EOF
$ITEMS
EOF
echo "== read-back OK: every installed file's hash equals the repo hash =="
echo "No restart was done or needed for new sessions."
printf '%s\n' "$ROLLBACK" | sed '/^$/d'
exit 0
