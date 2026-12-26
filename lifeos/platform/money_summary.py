"""Provider-neutral, read-only transaction totals for money answers."""

from collections import defaultdict
from decimal import Decimal, InvalidOperation

MISSING = "missing"


def _decimal(value):
    if value is None or value == MISSING:
        return None
    if isinstance(value, bool):
        raise ValueError("amount_invalid")
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValueError("amount_invalid") from None
    if not amount.is_finite():
        raise ValueError("amount_invalid")
    return amount


def _total(values, complete, *, absolute=False):
    if not values:
        return Decimal("0") if complete else MISSING
    if any(value is None for value in values):
        return MISSING
    return sum((abs(value) if absolute else value for value in values), Decimal("0"))


def _spending(expenses, refunds, complete):
    if not expenses and not refunds:
        return Decimal("0") if complete else MISSING
    expense_total = _total([_decimal(row.get("amount")) for row in expenses], True) if expenses else Decimal("0")
    refund_total = (
        _total([_decimal(row.get("amount")) for row in refunds], True, absolute=True) if refunds else Decimal("0")
    )
    return MISSING if expense_total == MISSING or refund_total == MISSING else expense_total - refund_total


def summarize_transactions(rows, *, as_of, source, coverage, complete=False):
    """Return separate per-workspace/currency summaries; never combine scopes or currencies.

    Each row has workspace, currency, kind='transaction', status, category and amount. Posted own-account
    transfers also have a shared transfer_id. `complete` means the source says the supplied period
    and account coverage is complete; without that, an empty total is missing, not zero.
    """
    if not isinstance(complete, bool):
        raise ValueError("complete_invalid")

    groups = defaultdict(list)
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("row_invalid")
        workspace = row.get("workspace")
        currency = row.get("currency")
        if not isinstance(workspace, str) or not workspace.strip():
            raise ValueError("workspace_invalid")
        if (
            currency is not None
            and currency != MISSING
            and (not isinstance(currency, str) or len(currency) != 3 or not currency.isalpha())
        ):
            raise ValueError("currency_invalid")
        if row.get("kind") != "transaction":
            raise ValueError("kind_invalid")
        if row.get("status") not in ("posted", "pending", "unknown"):
            raise ValueError("status_invalid")
        if row.get("category") not in ("expense", "income", "refund", "own_transfer", "unknown"):
            raise ValueError("category_invalid")
        if currency == MISSING:
            normalized_currency = MISSING
        else:
            normalized_currency = currency.upper() if currency else MISSING
        groups[(workspace.strip(), normalized_currency)].append(row)

    workspaces = {}
    for (workspace, currency), items in groups.items():
        posted_expenses = [r for r in items if r["status"] == "posted" and r["category"] == "expense"]
        posted_refunds = [r for r in items if r["status"] == "posted" and r["category"] == "refund"]
        pending = [r for r in items if r["status"] == "pending"]
        transfers = [r for r in items if r["status"] == "posted" and r["category"] == "own_transfer"]
        unknown_posted = any(r["status"] in ("posted", "unknown") and r["category"] == "unknown" for r in items)
        unknown_status = any(r["status"] == "unknown" for r in items)
        by_transfer = defaultdict(list)
        invalid_transfer = False
        for row in transfers:
            transfer_id = row.get("transfer_id")
            if not isinstance(transfer_id, str) or not transfer_id:
                invalid_transfer = True
                continue
            by_transfer[transfer_id].append(_decimal(row.get("amount")))

        transfer_amounts = []
        for values in by_transfer.values():
            known = [abs(value) for value in values if value is not None]
            if len(known) != len(values) or len(set(known)) != 1:
                invalid_transfer = True
            else:
                transfer_amounts.append(known[0])

        result = {
            "as_of": as_of if isinstance(as_of, str) and as_of else MISSING,
            "source": source if isinstance(source, str) and source else MISSING,
            "coverage": coverage if isinstance(coverage, str) and coverage else MISSING,
            "complete": complete,
            "posted_spending": (
                MISSING
                if currency == MISSING or unknown_posted or unknown_status
                else _spending(posted_expenses, posted_refunds, complete)
            ),
            "own_transfers": (
                MISSING if invalid_transfer or currency == MISSING else _total(transfer_amounts, complete)
            ),
            "pending_count": len(pending) if complete and not unknown_status else MISSING,
        }
        workspaces.setdefault(workspace, {})[currency] = result
    return workspaces
