---
name: money-answers
description: Answer read-only questions about balances, posted spending, bills, liabilities, cash flow, or runway from authorized financial sources.
---

# Money answers

- Use only sources and accounts the asker is authorized to read. Keep Personal, Bytalos, TGP, and any other workspace separate; never combine them into one total.
- Spending includes posted transactions only. Show pending transactions separately and exclude them from spending.
- A posted transfer between the owner's accounts is one transfer, even when both sides appear; do not count it as spending. Treat pending transfers as pending, not completed cash movement. If the posted sides cannot be matched confidently, say the transfer amount is unknown.
- Say `missing` for an absent value. Never turn missing, unavailable, or incomplete coverage into zero. Zero is valid only when the source returned an actual zero or confirmed complete coverage with no matching rows.
- A numeric spending or transfer result with `complete: false` is a partial amount, never a total; label it partial and name what coverage is missing. Missing transaction amounts, unknown pending status, and missing currency or transfer amounts make the affected result `missing`.
- Every answer states the source's as-of date, source name, and coverage (accounts/workspaces and date range). Do not substitute today's date for the source's date.
- Reuse V7's existing financial goal, obligation, income, milestone, and asset definitions; do not create a parallel ledger.
- Bill Tracker remains authoritative for recurring bills, due dates, and paid status. Do not infer that autopay succeeded. Connected providers supply changing balances, transactions, and liabilities; do not create a second ledger.
- If source, date, currency, or coverage is missing, say what is missing. Never write to a financial account or take a payment action.
