"""check=weekly_risk: the newest Weekly Review risk item from the Agent Inbox."""

import unittest
import unittest.mock

from lifeos.platform.graph import graph_tools as gt


class WeeklyRisk(unittest.TestCase):
    """check=weekly_risk returns the newest weekly-risk Agent Inbox row as one cited fact, or says why not."""

    def test_the_newest_item_is_one_cited_fact_and_an_unreadable_inbox_is_degraded(self):
        def rich(text):
            return {"rich_text": [{"plain_text": text}]}

        row = {
            "id": "p",
            "last_edited_time": "t",
            "properties": {
                "Subject": {"title": [{"plain_text": "Risk"}]},
                "Key": rich("weekly-risk-2026-12-11"),
            },
        }
        client = unittest.mock.Mock()
        client.query_data_source.return_value = {"results": [row]}
        client.call.return_value = {
            "results": [
                {"type": "callout", "callout": rich("Relevance: x")},
                {"type": "paragraph", "paragraph": rich("Effort: 15 minutes")},
            ]
        }  # the page body
        with unittest.mock.patch.object(gt.agent_inbox, "locate", return_value="src"):
            got = gt.ask_sources({"question": "weekly risk", "check": "weekly_risk"}, {"inbox_client": client})
        self.assertEqual(
            (got["status"], got["facts"][0]["value"], got["facts"][0]["cite"]["key"]),
            ("OK", "Relevance: x\nEffort: 15 minutes", "weekly-risk-2026-12-11"),
        )
        self.assertEqual(
            client.query_data_source.call_args[0][1]["filter"]["rich_text"], {"starts_with": "weekly-risk-"}
        )
        down = gt.ask_sources({"question": "weekly risk", "check": "weekly_risk"}, {})
        self.assertEqual((down["status"], down["skipped"], down["facts"]), ("DEGRADED", {"inbox": "unavailable"}, []))
