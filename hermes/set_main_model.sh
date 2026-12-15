#!/bin/bash
# LIFE-1331 item 2 (Jim: "strongest model on main"): move main's model to the top Claude tier on the existing Claude Subscription provider.
# Today main is on provider openai-codex with its own base_url; claude-hermes already runs the Claude Subscription provider (alias names sonnet, opus, fable, haiku).
# Default model is `opus` (claude-opus-5-5, 1M window). `fable` can bill usage credits on some plans, so it is NOT the default: choose it only with --model fable and Jim's yes on spend.
#   sudo bash set_main_model.sh            DRY RUN (default): shows the current model lines and exactly what would change. Writes nothing.
#   sudo bash set_main_model.sh --apply    backs up config.yaml into /root/hermes-config-<time CT>/, changes model.default, model.provider, model.base_url and enables the provider plugin, reads it back, prints the rollback line.
# Options: --model NAME (default opus), --provider NAME (default claude-subscription-directsdk-experimental), and for tests --home DIR (the .hermes folder), --backup DIR.
# It restarts NOTHING (Hermes reads config.yaml at startup; a restart is a separate step). It keeps every comment (a line edit, not a YAML rewrite), touches no other setting
# (model.context_length and every other section stay as they are), and never prints a key, token, secret or password line.
set -eu
HOME_DIR=/var/lib/hermeseval/home/.hermes; PROVIDER=claude-subscription-directsdk-experimental; MODEL=opus; APPLY=no; BACKUP=""
while [ $# -gt 0 ]; do
  case "$1" in
    --apply) APPLY=yes ;;
    --provider) PROVIDER=${2:?}; shift ;;
    --model) MODEL=${2:?}; shift ;;
    --home) HOME_DIR=${2:?}; shift ;;
    --backup) BACKUP=${2:?}; shift ;;
    *) echo "unknown argument: $1"; exit 2 ;;
  esac
  shift
done
NAME_RX='^[A-Za-z0-9][A-Za-z0-9._/:-]{0,80}$'
echo "$PROVIDER" | grep -Eq "$NAME_RX" && echo "$MODEL" | grep -Eq "$NAME_RX" || { echo "REFUSED: provider or model has odd characters"; exit 1; }
CONF="$HOME_DIR/config.yaml"
[ -f "$CONF" ] || { echo "REFUSED: no $CONF"; exit 1; }
SECRETY='key|token|secret|pass'
echo "== $([ "$APPLY" = yes ] && echo APPLY || echo 'DRY RUN (nothing is written)'): $CONF =="
echo "-- model lines now (key/token/secret/password lines hidden)"
awk '/^model:/{f=1;print;next} f&&/^[^[:space:]#]/{f=0} f&&!/^[[:space:]]*(#|$)/{print}' "$CONF" | grep -viE "$SECRETY" | head -12 | sed 's/^/  /'
echo "-- plugins now"
awk '/^plugins:/{f=1;print;next} f&&/^[^[:space:]#]/{f=0} f&&!/^[[:space:]]*(#|$)/{print}' "$CONF" | head -8 | sed 's/^/  /'
TMP="$CONF.new.$$"
trap 'rm -f "$TMP"' EXIT
python3 - "$CONF" "$TMP" "$PROVIDER" "$MODEL" <<'PY'
import re, sys
src, dst, provider, model = sys.argv[1:5]
lines = open(src).read().split("\n")
def top(i):
    return bool(re.match(r"^[^\s#]", lines[i]))
start = next((i for i, l in enumerate(lines) if l.rstrip() == "model:"), None)
if start is None:
    sys.exit("REFUSED: no model: section in the config; edit it by hand (nothing was changed)")
end = next((i for i in range(start + 1, len(lines)) if top(i)), len(lines))
want = {"default": '"%s"' % model, "provider": '"%s"' % provider, "base_url": "''"}
seen = set()
for i in range(start + 1, end):
    m = re.match(r"^(  )(default|provider|base_url):(\s*)(.*)$", lines[i])
    if m and m.group(2) not in seen:
        key = m.group(2)
        comment = re.search(r"\s+#.*$", m.group(4))
        lines[i] = "  %s: %s%s" % (key, want[key], comment.group(0) if comment else "")
        seen.add(key)
missing = [k for k in want if k not in seen]
if missing:
    sys.exit("REFUSED: model.%s not found in the config; edit it by hand (nothing was changed)" % ", model.".join(missing))
pstart = next((i for i, l in enumerate(lines) if l.rstrip() == "plugins:"), None)
if pstart is None:
    sys.exit("REFUSED: no plugins: section; edit it by hand (nothing was changed)")
pend = next((i for i in range(pstart + 1, len(lines)) if top(i)), len(lines))
en = next((i for i in range(pstart + 1, pend) if lines[i].rstrip() == "  enabled:"), None)
if en is None:
    sys.exit("REFUSED: plugins.enabled is not a block list; edit it by hand (nothing was changed)")
listed = []
j = en + 1
while j < pend and re.match(r"^    - ", lines[j]):
    listed.append(lines[j][6:].strip())
    j += 1
if provider not in listed:
    lines.insert(j, "    - " + provider)
open(dst, "w").write("\n".join(lines))
import os, shutil
shutil.copymode(src, dst)
st = os.stat(src)
try:
    os.chown(dst, st.st_uid, st.st_gid)
except PermissionError:
    pass
PY
echo "-- would change to:"
diff <(grep -viE "$SECRETY" "$CONF") <(grep -viE "$SECRETY" "$TMP") | grep '^[<>]' | sed 's/^/  /' || true
if [ "$APPLY" != yes ]; then echo "Dry run only. To apply, add --apply. Nothing is restarted either way."; exit 0; fi
STAMP=$(TZ=America/Chicago date +%Y%m%d-%H%M%S)
[ -n "$BACKUP" ] || BACKUP="/root/hermes-config-$STAMP"
mkdir -p "$BACKUP"; chmod 700 "$BACKUP"; cp -p "$CONF" "$BACKUP/config.yaml"
mv -f "$TMP" "$CONF"
echo "  backed up to $BACKUP/config.yaml and changed the model lines"
RESULT=$(python3 - "$CONF" "$BACKUP/config.yaml" "$PROVIDER" "$MODEL" <<'PY'
import sys
conf, old, provider, model = sys.argv[1:5]
try:
    import yaml
except Exception:
    yaml = None
if yaml:
    new = yaml.safe_load(open(conf)); was = yaml.safe_load(open(old))
    ok = (new["model"]["default"], new["model"]["provider"], new["model"]["base_url"]) == (model, provider, "") and provider in new["plugins"]["enabled"]
    for k in ("default", "provider", "base_url"):
        new["model"].pop(k); was["model"].pop(k, None)
    new["plugins"]["enabled"] = [p for p in new["plugins"]["enabled"] if p != provider]
    was["plugins"]["enabled"] = [p for p in was["plugins"]["enabled"] if p != provider]
    print("yaml-ok" if ok and new == was else "yaml-MISMATCH")
else:
    text = open(conf).read()
    print("text-ok" if ('default: "%s"' % model) in text and ('provider: "%s"' % provider) in text and ("    - " + provider) in text else "text-MISMATCH")
PY
)
case "$RESULT" in
  yaml-ok) echo "== read-back OK: the file parses as YAML, model is $MODEL on $PROVIDER with the plugin enabled, and every other setting is unchanged ==" ;;
  text-ok) echo "== read-back OK (text check only: no YAML parser for python3 on this host); the lines are there ==" ;;
  *) echo "READ-BACK FAILED ($RESULT). ROLLBACK NOW: cp -p $BACKUP/config.yaml $CONF"; exit 1 ;;
esac
echo "Nothing was restarted. Hermes reads config.yaml at startup; next, as its own step: sudo systemctl restart hermes-eval-backend, then start a new chat on main."
echo "ROLLBACK: cp -p $BACKUP/config.yaml $CONF"
