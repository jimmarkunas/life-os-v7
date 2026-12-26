"""Disabled-by-default, in-memory Plaid read adapter.

This module has no HTTP client, endpoint, credential lookup, storage, or logging.
The injected reader is a boundary for the existing gateway; tests use only
recorded synthetic Plaid-shaped responses. A production reader and G2 grant are
deliberately not provided here.
"""

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from math import isfinite
from typing import Callable

from lifeos.platform.money_summary import MISSING

ALLOWED_READS = frozenset(
    {
        "/accounts/get",
        "/accounts/balance/get",
        "/transactions/get",
        "/liabilities/get",
        "/transactions/recurring/get",
    }
)
UNAVAILABLE = {"status": "unavailable", "reason": "source_unavailable"}
WITHDRAWN = {"status": "unavailable", "reason": "grant_withdrawn"}
NOT_GRANTED = {"status": "unavailable", "reason": "account_not_granted"}


@dataclass
class AccountGrant:
    """One explicit, revocable account grant supplied by a future gateway."""

    account_id: str
    workspace: str
    granted: bool
    active: bool


@dataclass(frozen=True)
class CapturedResponse:
    """Synthetic/test envelope around a documented response payload.

    `complete` and `fetched_at` are gateway evidence, not Plaid fields. A real
    caller must provide them from its own freshness and coverage checks.
    """

    payload: dict
    fetched_at: str
    complete: bool
    source_fresh: bool
    source_as_of: str = MISSING


def _date(value):
    if not isinstance(value, str):
        raise ValueError("date_invalid")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("date_invalid") from None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _amount(value):
    if value is None or isinstance(value, bool):
        return MISSING
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return MISSING
    return number if number.is_finite() else MISSING


def _currency(row):
    code = row.get("iso_currency_code")
    if isinstance(code, str) and len(code) == 3 and code.isalpha():
        return code.upper()
    return MISSING


def _rows(payload, key):
    value = payload.get(key)
    if not isinstance(value, list) or any(not isinstance(row, dict) for row in value):
        raise ValueError("response_invalid")
    return value


def _revoked(grants):
    return any(not grant.active or not grant.granted for grant in grants)


class PlaidReadAdapter:
    """Normalize a complete set of reads; never persists or returns provider IDs.

    `reader` is intentionally required and is never created by this module.
    Set `enabled=True` only in synthetic tests until a separately reviewed G2
    change supplies a real grant and reader. Calls are sequential so revocation
    is checked before and immediately after every provider boundary.
    """

    def __init__(self, reader: Callable, *, enabled=False, max_age_seconds=None):
        self._reader = reader
        self._enabled = enabled is True
        self._max_age_seconds = max_age_seconds

    def snapshot(self, grants, *, now):
        if not self._enabled or not callable(self._reader):
            return dict(UNAVAILABLE)
        if (
            not isinstance(now, str)
            or isinstance(self._max_age_seconds, bool)
            or not isinstance(self._max_age_seconds, (int, float))
            or not isfinite(self._max_age_seconds)
            or self._max_age_seconds < 0
        ):
            return dict(UNAVAILABLE)
        try:
            current = _date(now)
        except ValueError:
            return dict(UNAVAILABLE)
        if not isinstance(grants, (list, tuple)) or not grants:
            return dict(UNAVAILABLE)
        if any(not isinstance(grant, AccountGrant) for grant in grants):
            return dict(UNAVAILABLE)

        seen = set()
        for grant in grants:
            if (
                not isinstance(grant.account_id, str)
                or not grant.account_id
                or type(grant.granted) is not bool
                or type(grant.active) is not bool
            ):
                return dict(UNAVAILABLE)
            if grant.account_id in seen:
                return dict(UNAVAILABLE)
            seen.add(grant.account_id)
            if not grant.active:
                return dict(WITHDRAWN)
            if not grant.granted:
                return dict(NOT_GRANTED)
            if grant.workspace not in ("Personal", "Bytalos", "TGP"):
                return dict(UNAVAILABLE)

        captured = {}
        try:
            for grant in grants:
                for operation in sorted(ALLOWED_READS):
                    if _revoked(grants):
                        return dict(WITHDRAWN)
                    response = self._reader(operation, grant.account_id)
                    if _revoked(grants):
                        return dict(WITHDRAWN)
                    if (
                        not isinstance(response, CapturedResponse)
                        or response.complete is not True
                        or response.source_fresh is not True
                    ):
                        return dict(UNAVAILABLE)
                    provider_error = response.payload.get("error") if isinstance(response.payload, dict) else True
                    warnings = response.payload.get("warnings", []) if isinstance(response.payload, dict) else True
                    if provider_error is not None or warnings:
                        return dict(UNAVAILABLE)
                    fetched = _date(response.fetched_at)
                    age = (current - fetched).total_seconds()
                    if age < 0 or age > self._max_age_seconds or not isinstance(response.payload, dict):
                        return dict(UNAVAILABLE)
                    captured[(grant.account_id, operation)] = response
        except Exception:
            # Never echo provider exceptions, which can contain tokens or account data.
            return dict(UNAVAILABLE)

        try:
            if _revoked(grants):
                return dict(WITHDRAWN)
            return self._normalize(grants, captured)
        except (KeyError, TypeError, ValueError, InvalidOperation):
            return dict(UNAVAILABLE)

    @staticmethod
    def _normalize(grants, captured):
        responses = captured
        captured = {key: response.payload for key, response in responses.items()}
        aliases = {grant.account_id: f"account_{index}" for index, grant in enumerate(grants, 1)}
        workspace_by_id = {grant.account_id: grant.workspace for grant in grants}
        result = {
            "status": "ok",
            "source": "Plaid",
            "as_of": _shared_source_date(responses),
            "retrieved_at": max(_date(response.fetched_at) for response in responses.values()).isoformat(),
            "coverage": sorted({grant.workspace for grant in grants}),
            "accounts": [],
            "balances": [],
            "transactions": [],
            "liabilities": [],
            "recurring": [],
        }

        currency_by_id = {}
        account_type_by_id = {}
        for grant in grants:
            account_id = grant.account_id
            alias = aliases[account_id]
            workspace = workspace_by_id[account_id]
            account_payload = captured[(account_id, "/accounts/get")]
            accounts = _rows(account_payload, "accounts")
            account = next((row for row in accounts if row.get("account_id") == account_id), None)
            if account is None:
                raise ValueError("account_coverage")
            account_balances = account.get("balances")
            if not isinstance(account_balances, dict):
                raise ValueError("account_balance_missing")
            account_type = account.get("type")
            account_type_by_id[account_id] = account_type
            result["accounts"].append(
                {
                    "workspace": workspace,
                    "kind": "account",
                    "account": alias,
                    "type": account.get("type")
                    if account.get("type") in {"depository", "credit", "loan", "investment", "other"}
                    else MISSING,
                    "currency": _currency(account_balances),
                }
            )

            balance_rows = _rows(captured[(account_id, "/accounts/balance/get")], "accounts")
            balance = next((row for row in balance_rows if row.get("account_id") == account_id), None)
            if balance is None or not isinstance(balance.get("balances"), dict):
                raise ValueError("balance_coverage")
            values = balance["balances"]
            currency_by_id[account_id] = _currency(values)
            result["balances"].append(
                {
                    "workspace": workspace,
                    "kind": "balance",
                    "account": alias,
                    "currency": _currency(values),
                    "current": _amount(values.get("current")),
                    "available": _amount(values.get("available")),
                }
            )

            tx_payload = captured[(account_id, "/transactions/get")]
            transactions = _rows(tx_payload, "transactions")
            if tx_payload.get("total_transactions") != len(transactions):
                raise ValueError("transaction_coverage")
            for row in transactions:
                if row.get("account_id") != account_id:
                    raise ValueError("account_coverage")
                category = row.get("personal_finance_category")
                raw_detailed = category.get("detailed") if isinstance(category, dict) else None
                detailed = raw_detailed
                if not isinstance(detailed, str) or not detailed.isascii() or not detailed.replace("_", "").isalpha():
                    detailed = MISSING
                primary = category.get("primary") if isinstance(category, dict) else None
                loan_prefix = "LOAN" + "_" + "PAYMENTS"
                is_loan_payment = isinstance(primary, str) and (
                    primary == loan_prefix or primary.startswith(loan_prefix + "_")
                )
                is_loan_payment = is_loan_payment or (
                    isinstance(raw_detailed, str) and raw_detailed.startswith(loan_prefix + "_")
                )
                is_transfer_candidate = isinstance(primary, str) and (
                    primary.startswith("TRANSFER_") or primary == loan_prefix or primary.startswith(loan_prefix + "_")
                )
                is_transfer_candidate = is_transfer_candidate or is_loan_payment
                amount = _amount(row.get("amount"))
                transaction_code = row.get("transaction_code")
                normalized_code = transaction_code.casefold() if isinstance(transaction_code, str) else ""
                is_refund = normalized_code == "refund"
                counterparties = row.get("counterparties")
                has_merchant = isinstance(row.get("merchant_name"), str) and bool(row.get("merchant_name").strip())
                is_person_counterparty = isinstance(counterparties, list) and any(
                    isinstance(counterparty, dict)
                    and counterparty.get("type") in {"person", "payment_app", "marketplace"}
                    for counterparty in counterparties
                )
                has_merchant = has_merchant or (
                    isinstance(counterparties, list)
                    and any(
                        isinstance(counterparty, dict) and counterparty.get("type") == "merchant"
                        for counterparty in counterparties
                    )
                )
                external_counterparty = is_person_counterparty or has_merchant
                if external_counterparty and not is_loan_payment:
                    is_transfer_candidate = False
                shop_refund = (
                    amount != MISSING
                    and amount < 0
                    and has_merchant
                    and isinstance(primary, str)
                    and not primary.startswith(("INCOME", "TRANSFER_", loan_prefix))
                )
                if amount == MISSING:
                    transaction_category = "unknown"
                elif is_refund or shop_refund:
                    transaction_category = "refund"
                elif is_loan_payment:
                    transaction_category = "unknown"
                elif is_person_counterparty:
                    transaction_category = "expense" if amount > 0 else "income" if amount < 0 else "expense"
                elif primary == "INCOME" or (isinstance(primary, str) and primary.startswith("INCOME_")):
                    transaction_category = "income"
                elif amount < 0 and isinstance(primary, str) and primary.startswith("TRANSFER_"):
                    transaction_category = "income"
                elif is_transfer_candidate:
                    transaction_category = "unknown"
                elif has_merchant and isinstance(primary, str) and primary.startswith("TRANSFER_"):
                    transaction_category = "unknown"
                elif amount > 0:
                    transaction_category = "expense"
                elif amount < 0:
                    transaction_category = "unknown"
                else:
                    transaction_category = "expense"
                assessment = "unclear" if transaction_category == "unknown" and amount != MISSING else "known"
                result["transactions"].append(
                    {
                        "workspace": workspace,
                        "currency": _currency(row),
                        "kind": "transaction",
                        "status": "pending"
                        if row.get("pending") is True
                        else "posted"
                        if row.get("pending") is False
                        else "unknown",
                        "category": transaction_category,
                        "assessment": assessment,
                        "amount": amount,
                        "date": row.get("date")
                        if isinstance(row.get("date"), str)
                        and len(row.get("date")) == 10
                        and row.get("date")[4:5] == "-"
                        and row.get("date")[7:8] == "-"
                        else MISSING,
                        "label": detailed,
                        "account": alias,
                        "_account_id": account_id,
                        "_primary": primary,
                        "_transfer_candidate": is_transfer_candidate,
                        "_external_counterparty": external_counterparty,
                    }
                )

            liability_payload = captured[(account_id, "/liabilities/get")]
            liabilities = _rows(liability_payload, "accounts")
            liability = next((row for row in liabilities if row.get("account_id") == account_id), None)
            if liability is None:
                raise ValueError("liability_coverage")
            liability_groups = liability_payload.get("liabilities", {})
            if liability_groups is None:
                liability_groups = {}
            if not isinstance(liability_groups, dict):
                raise ValueError("liability_invalid")
            documented_groups = ("credit", "mortgage", "student", "loan", "line_of_credit")
            if set(liability_groups).difference(documented_groups):
                raise ValueError("liability_invalid")
            result.setdefault("liabilities_coverage", {})[alias] = {
                group: "not_covered" if group not in liability_groups or liability_groups[group] is None else "covered"
                for group in documented_groups
            }
            for kind, response_key in (
                ("credit", "credit"),
                ("mortgage", "mortgage"),
                ("student", "student"),
                ("loan", "loan"),
                ("line_of_credit", "line_of_credit"),
            ):
                entries = liability_groups.get(response_key)
                if entries is None:
                    continue
                if not isinstance(entries, list) or any(not isinstance(item, dict) for item in entries):
                    raise ValueError("liability_invalid")
                for item in entries:
                    if item.get("account_id") != account_id:
                        raise ValueError("account_coverage")
                    # Only common debt amount fields are exposed; creditor data is omitted.
                    amount = item.get("last_statement_balance")
                    if kind in ("loan", "line_of_credit"):
                        amount = item.get("principal_balance")
                    result["liabilities"].append(
                        {
                            "workspace": workspace,
                            "kind": "liability",
                            "account": alias,
                            "liability_type": kind,
                            "currency": currency_by_id[account_id],
                            "amount": _amount(amount),
                        }
                    )

            recurring_payload = captured[(account_id, "/transactions/recurring/get")]
            for stream_type in ("inflow_streams", "outflow_streams"):
                streams = _rows(recurring_payload, stream_type)
                for stream in streams:
                    if stream.get("account_id") != account_id:
                        raise ValueError("account_coverage")
                    result["recurring"].append(
                        {
                            "workspace": workspace,
                            "kind": "recurring",
                            "account": alias,
                            "direction": stream_type.removesuffix("_streams"),
                            "currency": _currency(stream.get("average_amount", {})),
                            "frequency": stream.get("frequency", "").lower()
                            if isinstance(stream.get("frequency"), str)
                            and stream.get("frequency").lower()
                            in {"weekly", "biweekly", "semi_monthly", "monthly", "annually", "unknown"}
                            else MISSING,
                            "amount": _amount(
                                stream.get("average_amount", {}).get("amount")
                                if isinstance(stream.get("average_amount"), dict)
                                else None
                            ),
                            "active": stream.get("is_active") if isinstance(stream.get("is_active"), bool) else MISSING,
                        }
                    )
        _mark_own_transfers(result["transactions"], account_type_by_id, workspace_by_id)
        for row in result["transactions"]:
            row.pop("_account_id", None)
            row.pop("_primary", None)
            row.pop("_transfer_candidate", None)
            row.pop("_external_counterparty", None)
        return result


def _mark_own_transfers(transactions, account_types, workspaces):
    paired = set()
    transfer_number = 0
    for left_index, left in enumerate(transactions):
        if left_index in paired or not left["_transfer_candidate"] or left["_external_counterparty"]:
            continue
        if left["status"] != "posted" or left["amount"] == MISSING or left["date"] == MISSING:
            continue
        for right_index in range(left_index + 1, len(transactions)):
            right = transactions[right_index]
            if (
                right_index in paired
                or not right["_transfer_candidate"]
                or right["_external_counterparty"]
                or right["status"] != "posted"
            ):
                continue
            if left["_account_id"] == right["_account_id"]:
                continue
            if workspaces[left["_account_id"]] != workspaces[right["_account_id"]]:
                continue
            if left["date"] != right["date"] or left["currency"] != right["currency"]:
                continue
            if left["amount"] == MISSING or right["amount"] == MISSING:
                continue
            if left["amount"] + right["amount"] != 0:
                continue
            left_primary = left["_primary"] or ""
            right_primary = right["_primary"] or ""
            loan_prefix = "LOAN" + "_" + "PAYMENTS"
            loan_payment = left_primary.startswith(loan_prefix) or right_primary.startswith(loan_prefix)
            if loan_payment:
                types = {account_types[left["_account_id"]], account_types[right["_account_id"]]}
                if not types.intersection({"credit", "loan"}) or "depository" not in types:
                    continue
            transfer_number += 1
            transfer_id = f"transfer_{transfer_number}"
            for row in (left, right):
                row["category"] = "own_transfer"
                row["assessment"] = "known"
                row["transfer_id"] = transfer_id
            paired.update((left_index, right_index))
            break


def allowed_operation(operation):
    """Whether an operation is in the fixed read-only allowlist."""
    return operation in ALLOWED_READS


def _shared_source_date(captured):
    dates = {response.source_as_of for response in captured.values()}
    if len(dates) == 1:
        value = next(iter(dates))
        if value == MISSING:
            return MISSING
        try:
            return _date(value).date().isoformat()
        except ValueError:
            return MISSING
    return MISSING
