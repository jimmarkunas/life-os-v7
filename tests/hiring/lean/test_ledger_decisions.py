"""The Hiring Decision on a Job Ledger row: the hourly sync of a decision set by hand, and the close / reopen rule."""

import json
import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

from lifeos.hiring import auto_close as A
from lifeos.hiring import decision as D
from lifeos.hiring import decision_sync as S
from lifeos.hiring import models as M
from lifeos.platform.notion.notion_adapter import NotionError
from tests.lean import example, props, rows
from tests.lean.hiring import COMPANY, ROLE, TARGET, ledger, read

NOW = datetime(2026, 11, 25, 10, 0, tzinfo=ZoneInfo("America/Chicago"))
CLOSE = {"action": D.ACTION, "confirmed": True, "id": TARGET, "company": COMPANY, "role": ROLE}
CLOSE |= {"reason": "Employer rejection email confirmed", "op": "op-0123456789"}
MAIL = {"kind": "REJECTED", "match": "role", "exact": True, "received": "2026-11-24T15:00:00+00:00"}


def text(value):  # a history: a number is one valid line of that many characters, a list is one entry per line
    if isinstance(value, int):
        return f'{{"op":"old-{"x" * (value - 13)}"}}'
    return "\n".join(map(json.dumps, value)) if isinstance(value, list) else value


def change(page, over):  # a page's own fields, or its properties as `props` takes them
    for key, value in over.items():
        if key in page:
            page[key] = value
        else:
            page["properties"] |= props(**{key: tuple(value) if isinstance(value, list) else value})


def around(over, service, *more):  # the Ledger with the row laid out, and what happens to it between the reads
    notion, reads = ledger((TARGET, {**over, "history": text(over.get("history", ""))}), *more), []
    notion.meta[notion.source]["properties"] |= service.get("schema", {})
    change(notion.pages[TARGET], service.get("page", {}))
    notion.lose, notion.fail = set(service.get("lose", ())), service.get("fail", {})

    def before(method, path):
        if method == "GET" and "/pages/" in path:
            reads.append(path)
            change(notion.pages[TARGET], service.get("reads", {}).get(str(len(reads)), {}))
            notion.fail_reads = {"/pages/": "NOTION_HTTP_500"} if len(reads) == service.get("unread") else {}

    notion.before = before
    return notion


class LedgerDecision(unittest.TestCase):
    def acted(self, act, given, over, service, live=True):
        """The answer or refusal of one act on the row, and what the row holds afterwards (empty things left out)."""
        notion = around(over, service)
        acts = {
            "close": lambda: D.confirm_rejected(notion, {**CLOSE, **given}, live, NOW),
            "hand": lambda: D.set_hand(notion, {**CLOSE, **given}, given["line"], live),
            "sync": lambda: S.run(notion, live, NOW),
        }
        try:
            answer = [v for v in acts[act]().values()]
        except NotionError as error:
            answer = str(error)
        lines = [json.loads(t) if t[:1] == "{" else t for t in read(notion, D.HISTORY).splitlines()]
        ops = [f"{t.get('op')}:{t.get('outcome')}"[:40] if isinstance(t, dict) else t for t in lines]
        left = [read(notion, D.DECISION), ops, read(notion, D.HAND_SET).splitlines()]
        left += [notion.value(TARGET, S.DECISION_ON), read(notion, S.FRESHNESS), len(notion.writes())]
        return [answer, *[v for v in left if v]]

    def test_each_act_on_a_row_is_written_once_or_refused_with_its_code(self):
        case = lambda name, *given: self.assertEqual(self.acted(*given[:-1]), given[-1])  # noqa: E731
        rows(self, example("hiring_cases", "acts"), case)

    def routed(self, pursuits, want):
        """The one row a decision goes to, or why none is chosen."""
        try:
            return D.route([{"id": i * 32, "company": c, "role": r} for i, c, r in pursuits], want)["id"][:1]
        except NotionError as error:
            return str(error)

    def closed(self, outcome, over, service, live=True, switch="on", others=(), row=()):
        """What a rejection mail does to its own row: due, closed or refused by code, and the row's decision."""
        more = [(n * 32, {"company": c, "role": r}) for n, c, r in others]
        notion = around({"company": "Acme", "role": "Program Manager", **over}, service, *more)
        due = {"key": "k", "company": "Acme", "role": "Program Manager", "outcome": {**MAIL, **outcome}, **dict(row)}
        got = A.run([due, due], {A.SWITCH: switch}, live, NOW, notion, lambda iso: iso[:10])
        return [got["due"], [c["label"] for c in got["closed"]], got["refused"], read(notion, D.DECISION)]

    def listed(self, prior, closed, live=()):
        """The closed rows still shown: each entry is [key, when it closed]."""
        entries = [[{"key": k, "at": at} if k else at for k, at in some] for some in (prior, closed)]
        return [[e["key"], e["at"]] for e in A.shown({"auto_closed": entries[0]}, entries[1], NOW, live)]

    def latest(self, *lines):
        """Jim's hold, next action and sent material, as the last lines of each kind say."""
        lines = M.hand_lines("\n".join(lines))
        return [M.hold_of(lines), M.next_of(lines), [s["text"] for s in M.sent_of(lines)]]

    def test_a_decision_goes_to_one_row_only_and_a_rejection_mail_closes_only_its_own(self):
        case = lambda name, rule, given, want: self.assertEqual(getattr(self, rule)(*given), want)  # noqa: E731
        rows(self, example("hiring_cases", "rules"), case)
