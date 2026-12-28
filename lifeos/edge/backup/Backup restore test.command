#!/bin/bash
# One-click, read-only restore check for the newest Mac backup. Never restores files in place.
set -u
umask 077
PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:${PATH:-}"

HOME_DIR=${HOME:-}
SSH_KEY="$HOME_DIR/.ssh/lifeos-macinbox"
REMOTE='macinbox@lifeos-edge-01'
EXPECTED_FILES=45
SOURCE_FILE="$HOME_DIR/.hermes/SOUL.md"
ARCHIVE_MEMBER='hermes/SOUL.md'
SCRIPT_DIR=$(cd -- "$(dirname -- "$0")" 2>/dev/null && pwd -P)
RESULT_FILE="$SCRIPT_DIR/Backup restore test.result"
WORK=''
GNUPGHOME=''
FAIL_REASON='The test did not finish.'
RESULT_WORD='FAIL'
FILE_COUNT=0
CHECKED=0
MATCHES=0
FINISHED=0
KEY_ASKED=0

cleanup() {
    local clean=1
    # Cancel or an interrupt can come after the key was copied: empty the clipboard on every way out.
    if [[ "$KEY_ASKED" == '1' ]]; then
        pbcopy </dev/null 2>/dev/null || clean=0
    fi
    if [[ -n "$GNUPGHOME" && -d "$GNUPGHOME" ]]; then
        gpgconf --homedir "$GNUPGHOME" --kill all >/dev/null 2>&1 || clean=0
    fi
    if [[ -n "$WORK" && -d "$WORK" ]]; then
        rm -rf -- "$WORK" || clean=0
    fi
    WORK=''
    GNUPGHOME=''
    return "$((1 - clean))"
}

write_result_and_dialog() {
    local day message result_tmp result=''
    day=$(date '+%Y-%m-%d' 2>/dev/null) || day='unknown'
    result_tmp="$RESULT_FILE.tmp.$$"
    if ! printf '%s date=%s files=%s checked=%s matches=%s\n' \
        "$RESULT_WORD" "$day" "$FILE_COUNT" "$CHECKED" "$MATCHES" >"$result_tmp" ||
        ! chmod 600 "$result_tmp" || ! mv -f -- "$result_tmp" "$RESULT_FILE"; then
        rm -f -- "$result_tmp" >/dev/null 2>&1
        message='FAIL: the result could not be saved.'
    else
        result=$(cat "$RESULT_FILE" 2>/dev/null) || result='FAIL date=unknown files=0 checked=0 matches=0'
        if [[ "$result" == PASS\ date=* ]]; then
            message='PASS: the backup opens and the file matches.'
        else
            message="FAIL: $FAIL_REASON"
        fi
    fi
    osascript -e 'on run argv
      display dialog (item 1 of argv) buttons {"OK"} default button "OK"
    end run' "$message" >/dev/null 2>&1 || true
    : "$result"
}

finish() {
    local exit_code=${1:-1}
    FINISHED=1
    if ! cleanup; then
        RESULT_WORD='FAIL'
        FAIL_REASON='temporary test files could not be cleared.'
        FILE_COUNT=0
        CHECKED=0
        MATCHES=0
        exit_code=1
    fi
    write_result_and_dialog
    return "$exit_code"
}

on_exit() {
    local code=$?
    trap - EXIT INT TERM HUP
    if [[ "$FINISHED" != '1' ]]; then
        FAIL_REASON='the test ended before cleanup completed.'
        finish 1
    else
        cleanup >/dev/null 2>&1 || true
    fi
    return "$code"
}
trap on_exit EXIT
trap 'FAIL_REASON="the test was interrupted."; finish 1; exit 1' INT TERM HUP

fail() {
    FAIL_REASON=$1
    finish 1
    exit 1
}

ask_key() {
    # A hidden dialog field holds one line only, so the key block comes from the clipboard, which is emptied at once.
    osascript >/dev/null 2>&1 <<'APPLESCRIPT' || return 1
display dialog "1. Open your personal Bitwarden and copy the private GPG key for the LIFE OS Mac backup (the whole block, from BEGIN to END)." & return & return & "2. Then click Continue. The key is used once and never saved." buttons {"Cancel", "Continue"} default button "Continue" cancel button "Cancel"
APPLESCRIPT
    pbpaste
    pbcopy </dev/null
}

ask_passphrase() {
    osascript 2>/dev/null <<'APPLESCRIPT'
try
  set answerDialog to display dialog "This private key has a passphrase. Enter it to open the backup." default answer "" with hidden answer buttons {"Cancel", "Continue"} default button "Continue"
  if button returned of answerDialog is "Cancel" then error number -128
  return text returned of answerDialog
on error number -128
  error number -128
end try
APPLESCRIPT
}

if [[ -z "$HOME_DIR" || -z "$SCRIPT_DIR" ]]; then
    fail 'the Mac home or script folder could not be found.'
fi
for tool in gpg gpgconf sftp osascript python3 pbpaste pbcopy; do
    command -v "$tool" >/dev/null 2>&1 || fail 'a required Mac tool is unavailable.'
done
[[ -f "$SSH_KEY" ]] || fail 'the existing Mac backup connection key is missing.'
[[ -f "$SOURCE_FILE" && ! -L "$SOURCE_FILE" ]] || fail 'the unchanged comparison file is missing.'

listing=$(printf 'cd in\nls -1\n' | sftp -q -i "$SSH_KEY" -o IdentitiesOnly=yes -o BatchMode=yes -o UpdateHostKeys=no \
    -o ConnectTimeout=20 -o ServerAliveInterval=10 -o ServerAliveCountMax=2 -b - "$REMOTE" 2>/dev/null) ||
    fail 'the encrypted backup list could not be read.'
names=()
while IFS= read -r line; do
    line=${line##*/}
    line=${line%$'\r'}
    [[ "$line" =~ ^mac-[0-9]{8}-[0-9]{4}\.tar\.gz\.gpg$ ]] && names+=("$line")
done <<<"$listing"
unset listing line
[[ ${#names[@]} -gt 0 ]] || fail 'no encrypted backup was found.'
newest=$(printf '%s\n' "${names[@]}" | LC_ALL=C sort | tail -n 1)
unset names

# short path: a GnuPG socket path may hold about 100 characters only
WORK=$(mktemp -d /private/tmp/brt.XXXXXX 2>/dev/null) || fail 'temporary storage could not be created.'
chmod 700 "$WORK" || fail 'temporary storage could not be protected.'
GNUPGHOME="$WORK/gnupg"
mkdir -m 700 "$GNUPGHOME" || fail 'temporary GnuPG storage could not be protected.'
encrypted="$WORK/latest.tar.gz.gpg"
plain="$WORK/opened.tar.gz"
printf 'cd in\nget %s %s\n' "$newest" "$encrypted" |
    sftp -q -i "$SSH_KEY" -o IdentitiesOnly=yes -o BatchMode=yes -o UpdateHostKeys=no -o ConnectTimeout=20 \
        -o ServerAliveInterval=10 -o ServerAliveCountMax=2 -b - "$REMOTE" >/dev/null 2>&1 ||
    fail 'the newest encrypted backup could not be downloaded.'
unset newest
[[ -s "$encrypted" ]] || fail 'the newest encrypted backup was empty.'

KEY_ASKED=1
private_key=$(ask_key) || fail 'private key entry was cancelled.'
[[ "$private_key" == *'-----BEGIN PGP PRIVATE KEY BLOCK-----'* ]] || {
    unset private_key
    fail 'the clipboard did not hold the private GPG key.'
}
printf '%s\n' "$private_key" | gpg --homedir "$GNUPGHOME" --batch --import >/dev/null 2>&1 || {
    unset private_key
    fail 'the private key could not be imported into temporary storage.'
}
unset private_key

status=$(gpg --homedir "$GNUPGHOME" --batch --pinentry-mode error --status-fd 1 \
    --output "$plain" --decrypt "$encrypted" 2>/dev/null)
if [[ $? -ne 0 ]]; then
    # A locked key and a wrong key can fail alike, so compare the key ids: ask for a phrase only when this key fits.
    wanted=$(printf '%s\n' "$status" | awk '$2 == "ENC_TO" { print $3 }')
    held=$(gpg --homedir "$GNUPGHOME" --batch --list-secret-keys --with-colons 2>/dev/null |
        awk -F: '$1 == "sec" || $1 == "ssb" { print $5 }')
    fits=0
    for id in $wanted; do
        [[ $'\n'"$held"$'\n' == *$'\n'"$id"$'\n'* ]] && fits=1
    done
    unset wanted held
    if [[ "$fits" == '1' ]]; then
        unset status
        passphrase=$(ask_passphrase) || fail 'passphrase entry was cancelled.'
        printf '%s' "$passphrase" | gpg --homedir "$GNUPGHOME" --batch --pinentry-mode loopback \
            --passphrase-fd 0 --yes --output "$plain" --decrypt "$encrypted" >/dev/null 2>&1 || {
            unset passphrase
            fail 'the backup could not be opened with that key.'
        }
        unset passphrase
    else
        unset status
        fail 'the backup could not be opened with that key.'
    fi
fi
unset status
[[ -s "$plain" ]] || fail 'the opened backup was empty.'

verify=$(python3 - "$plain" "$SOURCE_FILE" "$ARCHIVE_MEMBER" "$EXPECTED_FILES" 2>/dev/null <<'PY'
import hashlib
import sys
import tarfile

archive, source, member_name, expected = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4])
count = checked = matches = 0
try:
    with tarfile.open(archive, "r:gz") as bundle:
        members = [m for m in bundle.getmembers() if m.isfile()]
        count = len(members)
        if count != expected:
            print(f"FAIL|count|{count}|0|0")
            raise SystemExit(0)
        found = [m for m in members if m.name == member_name]
        if len(found) != 1:
            print(f"FAIL|member|{count}|0|0")
            raise SystemExit(0)
        checked = 1
        with open(source, "rb") as original, bundle.extractfile(found[0]) as backed_up:
            if backed_up is None:
                print(f"FAIL|member|{count}|1|0")
                raise SystemExit(0)
            matches = int(hashlib.sha256(original.read()).digest() == hashlib.sha256(backed_up.read()).digest())
        if matches != 1:
            print(f"FAIL|hash|{count}|1|0")
            raise SystemExit(0)
        print(f"PASS|ok|{count}|1|1")
except SystemExit:
    raise
except Exception:
    print(f"FAIL|unreadable|{count}|{checked}|{matches}")
PY
)
verify_code=$?
if [[ "$verify_code" -ne 0 || -z "$verify" ]]; then
    unset verify
    fail 'the opened backup could not be checked.'
fi
IFS='|' read -r verify_word verify_reason FILE_COUNT CHECKED MATCHES <<<"$verify"
unset verify
if [[ "$verify_word" != 'PASS' ]]; then
    case "$verify_reason" in
        count) FAIL_REASON="the backup contains $FILE_COUNT files; 45 were expected." ;;
        member) FAIL_REASON='the unchanged comparison file is missing or duplicated in the backup.' ;;
        hash) FAIL_REASON='the unchanged comparison file does not match.' ;;
        *) FAIL_REASON='the opened backup could not be read.' ;;
    esac
    fail "$FAIL_REASON"
fi
RESULT_WORD='PASS'
FAIL_REASON=''
finish 0
