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
        offered += [{**node, "key": "4111111111111111"}, {**node, "source": "fixture:acct-30000"}]
        offered += [{**node, "source_version": "30000"}, {**node, "kind": "Transaction"}]
        for bad in offered:
            with self.assertRaises(gi.Refused) as refused:
                gf.load([bad, *nodes[1:]], links)
            self.assertNotRegex(str(refused.exception), "30000|4111")
        for bad in ({**link, "amount": 30000}, {**link, "true_from": "30000"}, {**link, "source_version": 30000}):
            with self.assertRaises(gi.Refused):
                gf.load(nodes, [bad, *links[1:]])

    def test_a_link_never_joins_personal_and_business(self):
        nodes, links = fx.graph()
        with self.assertRaisesRegex(gi.Refused, "EDGE_CROSSES_WORKSPACES"):
            gf.load(nodes, [{**links[0], "dst": fx.rid("cash")}])
        with self.assertRaisesRegex(gi.Refused, "REAL_DATA_NOT_APPROVED"):
            gf.load([{**nodes[0], "source": "quicken:accounts"}], [])

    def test_no_permission_never_reaches_the_source_and_a_dead_source_is_said(self):
        provider = fx.Provider()
        with self.assertRaisesRegex(gi.Refused, "NOT_ALLOWED"):
            reader((), provider).ask("blockers", "Move to London")
        self.assertEqual(provider.asked, [])

        def down(ws, ids):
            raise OSError

        provider.values = down
        out = reader(("personal",), provider).ask("total", "Flat deposit saved")
        self.assertEqual(out, {"answers": [], "unavailable": ["Personal"]})


if __name__ == "__main__":
    unittest.main()
