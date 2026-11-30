"""A company, person or goal is asked for by name and hashed to the key the load wrote; a role, meeting or page only by a returned key."""

import unittest

from lifeos.platform import graph_life_sources as life, graph_tools


class Entities(unittest.TestCase):
    def test_a_company_person_or_goal_name_becomes_its_node_key(self):
        for kind, field, name in (
            ("Company", "co", "Acme Robotics, Inc."),
            ("Person", "person", "Dana Recruiter"),
            ("Goal", "goal", "job-search"),
        ):
            self.assertEqual(
                graph_tools._start("graph_related", {"entity": f"{kind}:{name}"}), f"{kind}:{life.key(field, name)}"
            )

    def test_a_role_meeting_or_page_is_known_only_by_its_key(self):
        self.assertEqual(
            graph_tools._start("graph_related", {"entity": "Role:0123456789abcdef"}), "Role:0123456789abcdef"
        )
        for bad in ("Role:Director of Product", "Meeting:standup", "Page:0123456789ABCDEF", "Company:a", "Person:x\ny"):
            with self.assertRaises(graph_tools.GraphError):
                graph_tools._start("graph_related", {"entity": bad})

    def test_ask_sources_accepts_the_same_entities(self):
        for entity in ("Company:Acme Robotics", "Role:0123456789abcdef"):
            self.assertTrue(graph_tools.LIFE_ENTITY.match(entity))
