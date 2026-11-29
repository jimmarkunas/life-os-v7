"""One Google sign-in per account for the governed MCP: one refresh token with exactly gmail.modify, drive, calendar.events and calendar.calendarlist.readonly.

Reuses the read-only tool's PKCE link and exact-scope exchange; the account must be on the allowlist (tools/google_rw_allowlist.json). The credential JSON goes only to a stdout pipe (a terminal is refused):
  python3 -m lifeos.platform.google_consent_rw --account personal --allowlist tools/google_rw_allowlist.json | ssh opc@lifeos-edge-01 "sudo /opt/lifeos-buzz-mcp/current/bin/store-credential import google_rw_personal_refresh"
  (bytalos: --account bytalos and google_rw_bytalos_refresh; then place-credentials and a service restart, see docs/buzz-remote-mcp-deploy.md)
"""

import getpass
import http.server
import json
import secrets
import sys
import urllib.request

from lifeos.platform import google_consent as base
from lifeos.platform import google_consent_readonly as readonly

RW_SCOPES = (
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/drive",
    "https://www.googleapis.com/auth/calendar.events",
    "https://www.googleapis.com/auth/calendar.calendarlist.readonly",
)
ENTRY_FIELDS = ("account", "tenant", "label")


def plan(allowlist, account, scopes=None):
    """-> {"outcome": "ok", "scopes": [...], "entry": {...}} or a refusal. No link is built."""
    if not (isinstance(account, str) and account.strip() and isinstance(allowlist, list)):
        return readonly.refuse("DENY_INPUT")
    entries = [
        e
        for e in allowlist
        if isinstance(e, dict)
        and set(e) == set(ENTRY_FIELDS)
        and all(isinstance(e[k], str) and e[k].strip() for k in ENTRY_FIELDS)
        and e["account"] == account
    ]
    if len(entries) != 1:
        return readonly.refuse("DENY_ACCOUNT_AMBIGUOUS")
    if scopes is not None and (not isinstance(scopes, (list, tuple)) or sorted(map(str, scopes)) != sorted(RW_SCOPES)):
        return readonly.refuse("DENY_UNSUPPORTED_ACTION")  # send, delete, any extra or missing scope
    return {"outcome": "ok", "scopes": list(RW_SCOPES), "entry": dict(entries[0])}


def receipt(entry, scopes, outcome, code=None):
    """What may be shown: who, which scopes, and that the credential went to the pipe. Never a secret."""
    return {
        "outcome": outcome,
        "code": code,
        "account": entry["account"] if entry else None,
        "tenant": entry["tenant"] if entry else None,
        "label": entry["label"] if entry else None,
        "scopes_granted": list(scopes),
        "stored": "pipe" if outcome == "stored" else "nothing",
    }


def run(
    allowlist,
    account,
    client_id,
    client_secret,
    stdout,
    tty,
    opener=urllib.request.urlopen,
    server=None,
    catcher=base.catch,
    scopes=None,
    port=0,
):
    if stdout.isatty():
        tty.write(
            "Refused: pipe this into the store-credential import command; the credential is never printed on screen.\n"
        )
        return receipt(None, (), "refused", "DENY_SECRET_EXPOSURE")
    verdict = plan(allowlist, account, scopes)
    if verdict["outcome"] != "ok":
        out = receipt(None, (), "refused", verdict["code"])
        tty.write(json.dumps(out) + "\n")
        return out
    entry, wanted = verdict["entry"], verdict["scopes"]
    server = server or http.server.HTTPServer(("127.0.0.1", port), http.server.BaseHTTPRequestHandler)
    redirect, state, verifier = (
        f"http://127.0.0.1:{server.server_port}",
        secrets.token_urlsafe(24),
        secrets.token_urlsafe(48),
    )
    tty.write(
        "Open this address yourself in the browser on this Mac, sign in as the "
        + entry["label"]
        + " account and click Allow (Gmail drafts and labels, Drive files, Calendar events; it cannot send mail):\n"
        + readonly.link(client_id, redirect, state, verifier, wanted)
        + "\n"
    )
    tty.flush()
    code = catcher(server, state)
    if not code:
        out = receipt(entry, (), "refused", "DENY_PRINCIPAL")
        tty.write(json.dumps(out) + "\n")
        return out
    result = readonly.exchange(client_id, client_secret, code, redirect, verifier, wanted, opener)
    if isinstance(result, dict):
        out = receipt(entry, (), "refused", result["code"])
        tty.write(json.dumps(out) + "\n")
        return out
    credential, granted = result
    stdout.write(credential + "\n")
    stdout.flush()
    out = receipt(entry, granted, "stored")
    tty.write(json.dumps(out) + "\n")
    return out


def main(argv=(), stdout=sys.stdout, tty=None):
    tty = tty or open("/dev/tty", "w")
    arg = lambda name: argv[argv.index(name) + 1] if name in argv and argv.index(name) + 1 < len(argv) else None
    account, path = arg("--account"), arg("--allowlist")
    try:
        with open(path) as handle:
            allowlist = json.load(handle)
    except (TypeError, OSError, ValueError):
        tty.write(json.dumps(receipt(None, (), "refused", "DENY_INPUT")) + "\n")
        return 2
    verdict = plan(allowlist, account)
    if verdict["outcome"] != "ok":
        tty.write(json.dumps(receipt(None, (), "refused", verdict["code"])) + "\n")
        return 1
    client_id = base.input_tty(
        "Client ID of the LIFE OS Gmail Web client (Bitwarden openclaw/gmail/clientId): ", tty
    ).strip()
    client_secret = getpass.getpass("Its client secret (Bitwarden openclaw/gmail/clientSecret; not shown): ").strip()
    port = int(arg("--port") or 0)
    return 0 if run(allowlist, account, client_id, client_secret, stdout, tty, port=port)["outcome"] == "stored" else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
