"""`fidelity_read`: the gateway tool for the Fidelity reader (gate 47G, Jim Dec 28 2026). Read only, off by default.

Same answer for Jim's Claude chat and ChatGPT chat (the only two grants), whoever asks. Actions: `read` (the default: balances,
holdings and investment transactions of the accounts Jim agreed to), `accounts` (which of them are agreed or removed, by alias),
`sync` (record the accounts Jim ticked on Fidelity's own page as agreed) and `remove` (end one account's consent at once).

Kept, durably: only the list of agreed accounts (its provider id, an alias, agreed or removed) in a small file in the gateway's own
state directory, beside watch.json and events.json. Removal is written first and then told to the reader in the same call, so the
data held for that account is dropped before the call returns, and every read starts from the file. Financial data is never stored
or logged: nothing here writes an amount, ticker or date anywhere, and there is no logging. Secrets come from the gateway's own
credentials by name, never from Doppler (the gateway has no Doppler access). `FIDELITY_READ=on` is the kill switch; unset or any
other value answers `disabled` before any provider call. Answers are fixed words on failure, never provider text."""

import json
import os
import re
import tempfile
import threading
from datetime import datetime, timezone
from decimal import Decimal

from lifeos.platform import fidelity_read as fr

OPS = {
    "fidelity_read": (
        "Read-only Fidelity (through Plaid) for the accounts Jim agreed to: balances, holdings and investment transactions, each with its source and age; stale or incomplete is said, never hidden. action=read (default), accounts (agreed or removed, by alias), sync (record the accounts Jim ticked on Fidelity's own page) or remove (account=<alias>: ends consent at once). Off unless switched on; never moves money, trades or pays. Answers are the same for every caller.",
        {"action": ("str", False), "account": ("str", False)},
    ),
}
ACTIONS = ("read", "accounts", "sync", "remove")
ALIAS = re.compile(r"^account_[1-9][0-9]{0,2}$")
STATE_FILE = "/var/lib/lifeos-buzz-mcp/fidelity.json"
LOCK = threading.RLock()  # one change of the list at a time


class FidelityToolError(ValueError):
    """A fixed, safe refusal."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def route(op, args, tenant):
    if op not in OPS:
        raise FidelityToolError("unknown_operation")
    return "personal", "read", "fidelity-read", "buzz"


def _load(path):
    """-> the list [{"id", "alias", "granted", "revoked"}]; missing file is an empty list; an unreadable one is refused."""
    try:
        with open(path, encoding="utf-8") as f:
            rows = json.load(f)
    except FileNotFoundError:
        return []
    except (OSError, ValueError):
        raise FidelityToolError("store_unreadable") from None
    ok = isinstance(rows, list) and all(
        isinstance(r, dict)
        and isinstance(r.get("id"), str)
        and ALIAS.match(str(r.get("alias")))
        and type(r.get("granted")) is bool
        and type(r.get("revoked")) is bool
        for r in rows
    )
    if not ok:
        raise FidelityToolError("store_unreadable")
    return rows


def _save(path, rows):
    """Write the whole list beside the file, then swap it in: a crash never leaves half a list. Mode 0600."""
    directory = os.path.dirname(path) or "."
    try:
        handle, temp = tempfile.mkstemp(dir=directory, prefix=".fidelity-")
        with os.fdopen(handle, "w", encoding="utf-8") as f:
            json.dump(rows, f)
        os.chmod(temp, 0o600)
        os.replace(temp, path)
    except OSError:
        raise FidelityToolError("store_unwritable") from None


def _consents(rows):
    return [fr.AccountConsent(r["id"], r["granted"], r["revoked"]) for r in rows]


def _reader(state):
    if "reader" not in state:
        approved = fr.APPROVED_REFERENCES
        state["reader"] = fr.FidelityReader(
            state.get("transport") or fr.https_transport,
            state["resolve"],
            enabled=state.get("on") is True,
            approved=approved,
        )
    return state["reader"]


def _now(state):
    return state["now"]() if state.get("now") else datetime.now(timezone.utc)


def _show(rows):
    """What Jim may see of the list: the alias and whether it is agreed or removed; never the provider id."""
    return [
        {"account": r["alias"], "state": "removed" if r["revoked"] else "agreed" if r["granted"] else "not_agreed"}
        for r in rows
    ]


def _alias_map(reader, rows):
    """The reader numbers accounts its own way; answers carry the stored alias so `remove` means what Jim reads."""
    held = reader.aliases()  # a copy taken under the reader's own lock
    stored = {r["id"]: r["alias"] for r in rows}
    return {alias: stored[account] for account, alias in held.items() if account in stored}


def _relabel(answer, names):
    for key in ("balances", "holdings", "transactions"):
        for row in answer.get(key) or ():
            if isinstance(row, dict) and row.get("account") in names:
                row["account"] = names[row["account"]]
    return answer


def _plain(value):
    """The reader keeps money as Decimal, which the gateway cannot send: each amount goes out as its exact text."""
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    return str(value) if isinstance(value, Decimal) else value


def _sync(state, rows):
    """Record the accounts Plaid returns for the one Item as agreed (Plaid returns only the ones Jim ticked on Fidelity's page).
    Only the ids are kept; no amount is read out of the answer. A removed account stays removed."""
    resolve = state["resolve"]
    body = {"client_id": resolve("PLAID_CLIENT_ID"), "secret": resolve("PLAID_PRODUCTION_SECRET")}
    body["access_token"] = resolve("PLAID_FIDELITY_ACCESS_TOKEN")
    if not all(isinstance(v, str) and v.strip() for v in body.values()) or not fr.APPROVED_REFERENCES >= set(
        fr.REFERENCES
    ):
        raise FidelityToolError("reference_missing")
    try:
        answer = (state.get("transport") or fr.https_transport)("/accounts/balance/get", body)
        item, listed = answer.body.get("item"), answer.body.get("accounts")
    except (fr.ReadFailed, AttributeError):
        raise FidelityToolError("provider_unreachable") from None
    if not isinstance(item, dict) or item.get("institution_id") != fr.FIDELITY or not isinstance(listed, list):
        raise FidelityToolError("not_fidelity" if isinstance(item, dict) else "response_invalid")
    ids = [a.get("account_id") for a in listed if isinstance(a, dict)]
    if not ids or not all(isinstance(i, str) and i for i in ids):
        raise FidelityToolError("response_invalid")
    known = {r["id"] for r in rows}
    number = max([int(r["alias"].split("_")[1]) for r in rows] + [0])
    for ident in ids:
        if ident not in known:
            number += 1
            known.add(ident)
            rows.append({"id": ident, "alias": f"account_{number}", "granted": True, "revoked": False})
    return rows


def run(op, args, state):
    extra = set(args) - {"action", "account", "_client"}  # `_client` is the signed-in caller, set by the gateway
    action = args.get("action") or "read"
    if op not in OPS or extra or action not in ACTIONS:
        raise FidelityToolError("unknown_operation" if op not in OPS else "invalid_argument")
    if state.get("on") is not True or not state.get("path"):
        return {
            "status": "unavailable",
            "reason": "disabled",
        }  # the kill switch: before any file or provider is touched
    path = state["path"]
    if action == "read":
        for _ in range(3):
            with LOCK:  # only the list is read under the lock; the provider calls run outside it, so a removal never waits for a read
                rows, version = _load(path), state.get("list_version", 0)
                reader = _reader(state)
            try:
                answer = reader.read(_consents(rows), now=_now(state).isoformat(), version=version)
            except fr.StaleList:
                continue  # a newer list was applied meanwhile: reload it, never withdraw an account with the older one
            return _plain(_relabel(answer, _alias_map(reader, rows)))
        return {"status": "unavailable", "reason": "consent_changed"}
    with LOCK:
        rows = _load(path)
        if action == "accounts":
            return {"status": "ok", "accounts": _show(rows)}
        if action == "sync":
            rows = _sync(state, rows)
            _save(path, rows)
            state["list_version"] = state.get("list_version", 0) + 1
            return {"status": "ok", "accounts": _show(rows)}
        alias = args.get("account")
        hit = [r for r in rows if r["alias"] == alias] if isinstance(alias, str) else []
        if not hit:
            raise FidelityToolError("unknown_account")
        hit[0]["revoked"], hit[0]["granted"] = True, False
        state["list_version"] = state.get("list_version", 0) + 1
        _reader(state).forget(
            _consents(rows), state["list_version"]
        )  # first: the reader drops what it holds and stops any read in flight, now
        _save(path, rows)  # then the file; if this fails the call is an error but the account stays removed in memory
        return {"status": "ok", "accounts": _show(rows)}


def wire(environ, state):
    """Off unless FIDELITY_READ=on. The resolver gives a secret by its approved name from the gateway's own credentials, or None."""
    state.pop("reader", None)
    state["on"] = environ.get("FIDELITY_READ") == "on"
    state["path"] = (environ.get("FIDELITY_STATE") or STATE_FILE).strip()
    held = {
        "PLAID_CLIENT_ID": environ.get("PLAID_CLIENT_ID"),
        "PLAID_PRODUCTION_SECRET": environ.get("PLAID_PRODUCTION_SECRET"),
        "PLAID_FIDELITY_ACCESS_TOKEN": environ.get("PLAID_FIDELITY_ACCESS_TOKEN"),
    }
    state["resolve"] = held.get


__all__ = ["OPS", "FidelityToolError", "route", "run", "wire"]
