"""Step 64: the ten locked questions, the amount the loader refuses, and what a missing source looks like."""

import unittest

from lifeos.platform.graph import graph_finance as gf, graph_index as gi
from tests.platform import finance_fixture as fx
from tools import graph_workspace as tool


def reader(grants, provider):
    access = tool.made_up_access(owner=grants)
    return gf.Finance(gf.load(*fx.graph()), provider, "http", {"credential": "owner"}, access=lambda: access)


def answered(grants, ask, subject, field):
    try:
        out = reader(grants, fx.Provider()).ask(ask, subject)
    except gi.Refused as refusal:
        return str(refusal)
    if field == "total":
        return {a["ws"]: a["total"] for a in out["answers"]}
    return {a["ws"]: {row["label"]: row[field] for row in a["rows"]} for a in out["answers"]}


class Finance(unittest.TestCase):
    def test_the_ten_questions(self):
        wrong = []
        for question, grants, ask, subject, field, key in fx.QUESTIONS:
            if answered(grants, ask, subject, field) != key:
                wrong.append(question)
        self.assertEqual((len(fx.QUESTIONS), wrong), (10, []))

    def test_an_amount_offered_to_the_loader_is_refused(self):
        nodes, links = fx.graph()
        node, link = nodes[0], links[0]
        offered = [{**node, name: 30000} for name in ("amount", "balance", "transaction", "account_number", "name")]
        offered += [{**node, "key": "378282246310005a"}, {**node, "source": "fixture:acct-30000"}]
        offered += [{**node, "source_version": "v300"}, {**node, "kind": "Transaction"}]
        for bad in offered:
            with self.assertRaises(gi.Refused) as refused:
                gf.load([bad, *nodes[1:]], links)
            self.assertNotRegex(str(refused.exception), "30000|3782")
        for bad in ({**link, "amount": 30000}, {**link, "true_from": "30000"}, {**link, "source_version": 30000}):
            with self.assertRaises(gi.Refused):
                gf.load(nodes, [bad, *links[1:]])
        self.assertNotIn(node["id"], repr(gf.load([node], [])))

    def test_a_link_never_joins_personal_and_business(self):
        nodes, links = fx.graph()
        with self.assertRaisesRegex(gi.Refused, "EDGE_CROSSES_WORKSPACES"):
            gf.load(nodes, [{**links[0], "dst": fx.rid("cash")}])
        with self.assertRaisesRegex(gi.Refused, "REAL_DATA_NOT_APPROVED"):
            gf.load([{**nodes[0], "source": "quicken:accounts"}], [])

    def test_no_permission_never_reaches_the_source(self):
        provider = fx.Provider()
        with self.assertRaisesRegex(gi.Refused, "NOT_ALLOWED"):
            reader((), provider).ask("blockers", "Move to London")
        self.assertEqual(provider.asked, [])

    def test_one_source_down_is_named_while_the_other_answers(self):
        provider = fx.Provider()
        live = provider.values

        def down_for_personal(ws, ids):
            if ws == "Personal":
                raise OSError
            return live(ws, ids)

        provider.values = down_for_personal
        out = reader(fx.BOTH, provider).ask("funders", "Six months of runway")
        self.assertEqual([a["ws"] for a in out["answers"]], ["Bytalos"])
        self.assertEqual(out["unavailable"], [{"ws": "Personal", "source": "made-up"}])

    def test_only_a_hex_id_or_a_uuid_with_a_letter_is_taken(self):
        node = fx.graph()[0][0]
        for ident in ("1234567890ABCDEF" + "1234567890abcdef", "AAAAAAAA-AAAA-AAAA-AAAA-AAAAAAAAAAAA"):
            self.assertEqual(len(gf.load([{**node, "id": ident}], [])[0]), 1, ident)
        for ident in (
            "Pat Sample Household",
            "4111111111111111",
            "+13125550100",
            "1234567890" * 3 + "12",
            "4111111111111111" + "0" * 15 + "a",  # an account number padded out to 32 hex characters with one letter
        ):
            with self.assertRaisesRegex(gi.Refused, "VALUE_NOT_ALLOWED"):
                gf.load([{**node, "id": ident}], [])

    def test_a_day_with_a_trailing_line_is_refused(self):
        nodes, links = fx.graph()
        with self.assertRaisesRegex(gi.Refused, "VALUE_NOT_ALLOWED"):
            gf.load(nodes, [{**links[0], "seen_on": "2026-12-25\n"}])

    def test_a_label_that_is_not_text_or_an_empty_source_is_unavailable(self):
        provider = fx.Provider()
        down = {"answers": [], "unavailable": [{"ws": "Personal", "source": "made-up"}]}
        self.assertEqual(reader(("personal",), provider).ask("blockers", None), down)
        for nothing in (None, {}):
            provider.values = lambda ws, ids, out=nothing: out
            self.assertEqual(reader(("personal",), provider).ask("blockers", "Move to London"), down)

    def test_a_row_from_the_wrong_workspace_refuses_the_answer(self):
        provider = fx.Provider()
        provider.values = lambda ws, ids: {ids[0]: {"ws": "TGP", "label": "Move to London"}}
        with self.assertRaisesRegex(gi.Failed, "ROW_OUTSIDE_SCOPE"):
            reader(("personal",), provider).ask("blockers", "Move to London")

    def test_a_business_reader_never_asks_for_personal_and_no_label_is_no_match(self):
        provider = fx.Provider()
        reader(("bytalos",), provider).ask("blockers", "Move to London")
        self.assertEqual(provider.asked, ["Bytalos"])
        provider.values = lambda ws, ids: {i: {"ws": ws} for i in ids}
        for asked in ("None", "missing"):
            self.assertEqual(reader(("personal",), provider).ask("blockers", asked)["answers"], [])


if __name__ == "__main__":
    unittest.main()
