"""Fidelity production reader through Plaid: read-only, one Item, off by default (LOS8-31, Jim Dec 27 2026 2:41 AM CT).

It reads only investment holdings, balances and investment transactions of the Fidelity accounts Jim consented to, one by one.
Nothing here is live: `enabled` is False by default, APPROVED_REFERENCES is empty until Jim approves the exact Doppler names,
no gateway tool calls this module and no client is granted one. Canon (Finance OS, Dec 25 2026): "No new production bank stack
or live connection is authorized yet"; production stays behind gate 47G, so this is prepared code only.

Rules it keeps:
- Fidelity only and at most one production Item: the first Item seen is pinned and any other Item, or another institution, is refused.
- A fixed read-only allowlist (READS) on the pinned production host; no other Plaid product, no transfer, payment or write.
- Per-account consent: a revoked or unlisted account is never requested or returned, and the data already held for it is dropped at once.
- Credentials come only from a resolver asked for APPROVED_REFERENCES names. This module never reads the environment, prints,
  stores or returns a secret; a missing reference answers `reference_missing` with the reference NAME only.
- Errors are fixed words. Provider text, which may hold tokens or account data, is never echoed. No logging at all.
- No store, cursor, scheduler or service: investment transactions are read by date window and offset, and duplicates,
  corrections and removals are tracked in this object's memory only, which a revocation clears.
"""

import json
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

from lifeos.platform.money_summary import MISSING

HOST = "https://production.plaid.com"
READS = ("/accounts/balance/get", "/investments/holdings/get", "/investments/transactions/get")
# Proposed Doppler reference names (LOS8-31); none is approved, so the reader cannot run until Jim approves them here.
REFERENCES = ("PLAID_CLIENT_ID", "PLAID_PRODUCTION_SECRET", "PLAID_FIDELITY_ACCESS_TOKEN")
APPROVED_REFERENCES = frozenset()
FIDELITY = "ins_12"  # Plaid's institution id for Fidelity; Jim checks it in the Plaid Dashboard before go-live
PAGE = 500  # Plaid's largest page of investment transactions
MAX_PAGES = 40
WINDOW_DAYS = 90  # the transaction window; it overlaps the last read, so a late-posted row is still caught, once
TIMEOUT = 20
PRICE_DAYS = 4  # a holding priced more than four days ago (a long weekend) is stale
CODES = frozenset(
    {
        "operation_not_allowed",
        "provider_refused",
        "provider_unreachable",
        "response_invalid",
        "late",
        "stale",
        "not_fidelity",
        "second_item_refused",
        "consent_changed",
    }
)  # the only words a failure may carry; anything else becomes provider_unreachable


def _refused(reason, **more):
    return {"status": "unavailable", "reason": reason, **more}


@dataclass(frozen=True)
class AccountConsent:
    """Jim's explicit consent for one Fidelity account. `revoked` wins over `granted`."""

    account_id: str = field(repr=False)  # a provider id: never in a repr, a log line or an error
    granted: bool
    revoked: bool = False


@dataclass(frozen=True)
class Answer:
    """What a transport hands back: the parsed body and when it arrived (UTC ISO). A real transport fills `received_at` itself."""

    body: dict = field(repr=False)  # raw provider data: never in a repr
    received_at: str


class ReadFailed(Exception):
    """A fixed word only; never provider text. Whatever text it is given, it carries only a word from CODES or a
    `reference_missing:<NAME>` for a NAME in REFERENCES, so a transport cannot smuggle a value out through it."""

    def __init__(self, code=""):
        name = str(code).removeprefix("reference_missing:")
        safe = code in CODES or (str(code).startswith("reference_missing:") and name in REFERENCES)
        super().__init__(code if safe else "provider_unreachable")

    def __repr__(self):
        return f"ReadFailed({self})"


def _when(value):
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _amount(value):
    if value is None or isinstance(value, bool):
        return MISSING
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return MISSING
    return number if number.is_finite() else MISSING


def _currency(row):
    code = row.get("iso_currency_code") if isinstance(row, dict) else None
    return code.upper() if isinstance(code, str) and len(code) == 3 and code.isalpha() else MISSING


def https_transport(path, body, *, opener=urllib.request.urlopen):
    """POST one allowlisted read to the pinned host. -> Answer. Any failure is ReadFailed with a fixed word."""
    if path not in READS:
        raise ReadFailed("operation_not_allowed")
    request = urllib.request.Request(
        HOST + path, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}, method="POST"
    )
    try:
        with opener(request, timeout=TIMEOUT) as reply:
            parsed = json.loads(reply.read().decode("utf-8"))
    except urllib.error.HTTPError:
        raise ReadFailed("provider_refused") from None
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        raise ReadFailed("provider_unreachable") from None
    if not isinstance(parsed, dict):
        raise ReadFailed("response_invalid")
    return Answer(parsed, datetime.now(timezone.utc).isoformat())


class FidelityReader:
    """One Fidelity Item, read-only. `transport(path, body) -> Answer`; `resolve(name) -> str or None` gives a secret by reference name."""

    def __init__(
        self,
        transport,
        resolve,
        *,
        enabled=False,
        approved=APPROVED_REFERENCES,
        max_age_seconds=900,
        max_read_seconds=60,
        max_spread_seconds=30,
    ):
        self._transport, self._resolve = transport, resolve
        self._enabled = enabled is True
        self._approved = frozenset(approved)
        self._max_age, self._max_read, self._max_spread = max_age_seconds, max_read_seconds, max_spread_seconds
        self._consents, self._granted = (), ()  # the consent list of the read under way, and what it allowed
        self._item = None  # the one Item this reader may ever read, pinned at its first answer
        self._held = {}  # account_id -> {"alias", "transactions": {id: row}}; memory only

    # consent -----------------------------------------------------------------------------------------------------------
    @staticmethod
    def _allowed(consents):
        if not isinstance(consents, (list, tuple)):
            return None
        seen, allowed = set(), []
        for consent in consents:
            if (
                not isinstance(consent, AccountConsent)
                or not isinstance(consent.account_id, str)
                or not consent.account_id
            ):
                return None
            if consent.account_id in seen:
                return None
            seen.add(consent.account_id)
            if consent.granted is True and consent.revoked is False:
                allowed.append(consent.account_id)
        return allowed

    def forget(self, consents):
        """Drop at once what is held for every account that is revoked or no longer listed. -> how many accounts were dropped."""
        allowed = set(self._allowed(consents) or [])
        gone = [account for account in self._held if account not in allowed]
        for account in gone:
            del self._held[account]
        return len(gone)

    def held(self, consents):
        """The transactions held from earlier reads, only for accounts consented now. Revoked or unlisted ones are dropped first."""
        self.forget(consents)
        return {
            entry["alias"]: sorted(entry["transactions"].values(), key=lambda row: row["date"])
            for entry in self._held.values()
        }

    # reading -----------------------------------------------------------------------------------------------------------
    def _secrets(self):
        values = {}
        for name in REFERENCES:
            if name not in self._approved:
                raise ReadFailed(f"reference_missing:{name}")
            try:
                value = self._resolve(name)
            except Exception:  # noqa: BLE001 - a resolver error may carry a value; say only that it is missing
                value = None
            if not isinstance(value, str) or not value.strip():
                raise ReadFailed(f"reference_missing:{name}")
            values[name] = value.strip()
        return values

    def _still_granted(self):
        if set(self._allowed(self._consents) or []) != set(self._granted):
            raise ReadFailed("consent_changed")

    def _call(self, path, secrets, accounts, started, now, **extra):
        """-> (body, received). Consent is checked again right before and right after every provider call."""
        self._still_granted()
        body = {
            "client_id": secrets["PLAID_CLIENT_ID"],
            "secret": secrets["PLAID_PRODUCTION_SECRET"],
            "access_token": secrets["PLAID_FIDELITY_ACCESS_TOKEN"],
            **{k: v for k, v in extra.items() if k != "options"},
            "options": {"account_ids": list(accounts), **extra.get("options", {})},
        }
        try:
            answer = self._transport(path, body)
        except ReadFailed:
            raise
        except Exception:  # noqa: BLE001 - provider exceptions can contain tokens or account data
            raise ReadFailed("provider_unreachable") from None
        self._still_granted()
        if not isinstance(answer, Answer) or not isinstance(answer.body, dict):
            raise ReadFailed("response_invalid")
        if answer.body.get("error_code") or answer.body.get("error"):
            raise ReadFailed("provider_refused")
        received = _when(answer.received_at)
        if received < started or (received - started).total_seconds() > self._max_read:
            raise ReadFailed("late")  # an answer after the read's own deadline is not used
        if (now - received).total_seconds() > self._max_age:
            raise ReadFailed("stale")
        item = answer.body.get("item")
        if not isinstance(item, dict) or not isinstance(item.get("item_id"), str):
            raise ReadFailed("response_invalid")
        if item.get("institution_id") != FIDELITY:
            raise ReadFailed("not_fidelity")
        if self._item is None:
            self._item = item["item_id"]
        elif item["item_id"] != self._item:
            raise ReadFailed("second_item_refused")
        return answer.body, received

    def read(self, consents, *, now, started=None):
        """-> {"status": "ok" | "partial", ...} for the consented accounts, or {"status": "unavailable", "reason": word}.
        `now` and `started` are UTC ISO times; `started` is when this read began (default `now`)."""
        if not self._enabled:
            return _refused("disabled")
        allowed = self._allowed(consents)
        if allowed is None:
            return _refused("consent_invalid")
        self.forget(consents)
        if not allowed:
            return _refused("no_consented_account")
        self._consents, self._granted = consents, tuple(allowed)
        try:
            current = _when(now)
            begun = _when(started or now)
            secrets = self._secrets()
            result = self._read(allowed, consents, secrets, begun, current)
            self._still_granted()  # consent changed during the read: nothing from it is used
        except ReadFailed as failed:
            return _refused(str(ReadFailed(str(failed))))
        except (KeyError, TypeError, ValueError, InvalidOperation):
            return _refused("response_invalid")
        finally:
            self.forget(
                consents
            )  # every way out, a withdrawal included, drops what is held for an account no longer consented
            self._consents, self._granted = (), ()
        return result

    def _read(self, allowed, consents, secrets, started, now):
        aliases = {account: self._held[account]["alias"] for account in allowed if account in self._held}
        used = {int(alias.split("_")[1]) for alias in aliases.values()}
        for account in allowed:  # a new account gets a number no held account uses
            if account not in aliases:
                number = next(n for n in range(1, len(allowed) + len(used) + 2) if n not in used)
                used.add(number)
                aliases[account] = f"account_{number}"
        partial = []
        balance_body, received_balances = self._call("/accounts/balance/get", secrets, allowed, started, now)
        balances = []
        for row in balance_body.get("accounts") or []:
            if row.get("account_id") not in aliases:
                continue  # an account Jim did not consent to is never returned
            values = row.get("balances") if isinstance(row.get("balances"), dict) else {}
            updated = values.get("last_updated_datetime")
            try:
                stale = isinstance(updated, str) and (now - _when(updated)).total_seconds() > self._max_age
            except ValueError:
                updated, stale = None, False
            if stale:
                partial.append("balances_stale")
            balances.append(
                {
                    "account": aliases[row["account_id"]],
                    "type": row.get("type") if row.get("type") in ("investment", "depository", "other") else MISSING,
                    "currency": _currency(values),
                    "current": _amount(values.get("current")),
                    "available": _amount(values.get("available")),
                    "as_of": updated if isinstance(updated, str) else MISSING,
                    "stale": stale,
                }
            )
        if len(balances) != len(allowed):
            partial.append("balances")

        holdings_body, received_holdings = self._call("/investments/holdings/get", secrets, allowed, started, now)
        tickers = {
            s.get("security_id"): s.get("ticker_symbol")
            for s in holdings_body.get("securities") or []
            if isinstance(s, dict)
        }
        holdings, covered = [], set()
        for row in holdings_body.get("holdings") or []:
            if row.get("account_id") not in aliases:
                continue
            covered.add(row["account_id"])
            priced = row.get("institution_price_as_of")
            try:
                stale = isinstance(priced, str) and (now.date() - date.fromisoformat(priced[:10])).days > PRICE_DAYS
            except ValueError:
                priced, stale = None, False
            if stale and "holdings_stale" not in partial:
                partial.append("holdings_stale")
            holdings.append(
                {
                    "account": aliases[row["account_id"]],
                    "ticker": tickers.get(row.get("security_id"))
                    if isinstance(tickers.get(row.get("security_id")), str)
                    else MISSING,
                    "quantity": _amount(row.get("quantity")),
                    "value": _amount(row.get("institution_value")),
                    "cost_basis": _amount(row.get("cost_basis")),
                    "currency": _currency(row),
                    "price_as_of": priced if isinstance(priced, str) else MISSING,
                    "stale": stale,
                }
            )
        listed = {row.get("account_id") for row in holdings_body.get("accounts") or [] if isinstance(row, dict)}
        if not set(allowed) <= listed:
            partial.append("holdings")

        transactions, counts, complete, received_transactions = self._transactions(
            allowed, aliases, secrets, started, now
        )
        if not complete:
            partial.append("transactions")
        self._still_granted()
        received = {"balances": received_balances, "holdings": received_holdings, "transactions": received_transactions}
        if (max(received.values()) - min(received.values())).total_seconds() > self._max_spread:
            partial.append("mixed_times")  # the three answers are too far apart to be one picture
        partial = list(dict.fromkeys(partial))
        return {
            "status": "partial" if partial else "ok",
            **({"partial": partial} if partial else {}),
            "source": "Plaid (Fidelity)",
            "retrieved_at": min(received.values()).isoformat(),  # the picture is as old as its oldest part
            "received": {name: when.isoformat() for name, when in received.items()},
            "accounts": len(allowed),
            "balances": balances,
            "holdings": holdings,
            "transactions": transactions,
            "transaction_counts": counts,
        }

    def _transactions(self, allowed, aliases, secrets, started, now):
        end = now.date()
        start = end - timedelta(days=WINDOW_DAYS)
        rows, total, offset, last = {}, None, 0, None
        for _ in range(MAX_PAGES):
            body, last = self._call(
                "/investments/transactions/get",
                secrets,
                allowed,
                started,
                now,
                start_date=start.isoformat(),
                end_date=end.isoformat(),
                options={"count": PAGE, "offset": offset},
            )
            page = body.get("investment_transactions")
            if not isinstance(page, list) or not isinstance(body.get("total_investment_transactions"), int):
                raise ReadFailed("response_invalid")
            total = body["total_investment_transactions"]
            for row in page:
                ident = row.get("investment_transaction_id") if isinstance(row, dict) else None
                if not isinstance(ident, str) or row.get("account_id") not in aliases:
                    continue
                rows[ident] = row  # a row repeated on two pages, or twice on one, counts once; the last copy wins
            offset += len(page)
            if not page or offset >= total:
                break
        complete = total is not None and len(rows) == total and offset >= total
        counts = {"read": len(rows), "new": 0, "corrected": 0, "removed": 0}
        window = {}
        for account in allowed:
            entry = self._held.setdefault(account, {"alias": aliases[account], "transactions": {}})
            window[account] = entry
        for ident, row in rows.items():
            shaped = {
                "account": aliases[row["account_id"]],
                "date": row.get("date") if isinstance(row.get("date"), str) and len(row.get("date")) == 10 else MISSING,
                "type": row.get("type")
                if row.get("type") in ("buy", "sell", "cancel", "cash", "fee", "transfer")
                else MISSING,
                "subtype": row.get("subtype")
                if isinstance(row.get("subtype"), str) and row.get("subtype").replace(" ", "").isalpha()
                else MISSING,
                "amount": _amount(row.get("amount")),
                "quantity": _amount(row.get("quantity")),
                "currency": _currency(row),
            }
            known = window[row["account_id"]]["transactions"]
            if ident not in known:
                counts["new"] += 1
            elif known[ident] != shaped:
                counts["corrected"] += 1  # the provider corrected it: the newer copy replaces the old one
            known[ident] = shaped
        if complete:  # only a complete read can say that a row inside the window is gone
            for entry in window.values():
                for ident in [
                    i
                    for i, r in entry["transactions"].items()
                    if r["date"] != MISSING and date.fromisoformat(r["date"]) >= start and i not in rows
                ]:
                    del entry["transactions"][ident]
                    counts["removed"] += 1
        listed = [r for account in allowed for r in window[account]["transactions"].values()]
        return sorted(listed, key=lambda r: (r["account"], r["date"])), counts, complete, last
