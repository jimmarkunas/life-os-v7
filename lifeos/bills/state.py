"""Pure due-state buckets over a saved Bill Tracker snapshot."""

from datetime import date, timedelta

# The supported recurring cycles, exactly; anything else (Lifetime, One Time, "4 Years", none) is not processed
# automatically and is never "stale due".
SUPPORTED_CYCLES = {
    "Weekly",
    "Bi-Weekly",
    "Monthly",
    "45 Days",
    "60 Days",
    "90 Days",
    "Quarterly",
    "180 Days",
    "Yearly",
}


def _day(value):
    if not isinstance(value, str) or not value:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def _recurring(row):
    return row.get("Cycle") in SUPPORTED_CYCLES


def classify(rows, today):
    """The Pay tag (LIFE-978) says how a bill is paid; the old Paid checkbox is hidden and kept only for old rows.
    Overdue holds only bills Jim must act on. An Auto bill past its date is never overdue and never called paid: its
    payment is not confirmed until the next run advances it (LIFE-61)."""
    active_unpaid = [
        row
        for row in rows
        if row.get("Status") == "Active" and row.get("Paid") is False and row.get("Pay") != "Paid" and _recurring(row)
    ]
    past_due = [row for row in active_unpaid if (due := _day(row.get("Due Date"))) is not None and due < today]
    stale_due = [row for row in past_due if row.get("Pay") != "Auto"]
    autopay_unconfirmed = [row for row in past_due if row.get("Pay") == "Auto"]
    due_today = [row for row in active_unpaid if _day(row.get("Next Due")) == today]
    upper = today + timedelta(days=7)
    due_next_7_days = [
        row for row in active_unpaid if (due := _day(row.get("Next Due"))) is not None and today < due <= upper
    ]
    paid = [row for row in rows if row.get("Paid") is True or row.get("Pay") == "Paid"]
    return {
        "stale_due": stale_due,
        "autopay_unconfirmed": autopay_unconfirmed,
        "due_today": due_today,
        "due_next_7_days": due_next_7_days,
        "paid": paid,
    }
