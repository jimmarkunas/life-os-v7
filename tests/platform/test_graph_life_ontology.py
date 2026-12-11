"""The graph's personal kinds (company, role, person, meeting, page, goal) and the edges that join them: keys are 16-character hashes, never a name or text."""

import unittest

from lifeos.platform.graph import graph_index as gi

H = {k: f"{i:016x}" for i, k in enumerate(("co", "role", "person", "meet", "page", "goal"), 1)}
PROV = {"ws": "Personal", "evidence_at": "2026-11-30", "basis": "confirmed", "ref": "notion:job-ledger"}


def nodes():
    return [
        {"kind": "Company", "co": H["co"]},
        {"kind": "Role", "role": H["role"]},
        {"kind": "Person", "person": H["person"]},
        {"kind": "Meeting", "meet": H["meet"]},
        {"kind": "Page", "page": H["page"]},
        {"kind": "Goal", "goal": H["goal"]},
        {"kind": "SourceRef", "src": "notion:job-ledger"},
    ]


def edges():
    c, r, p, m, g, pg = (
        f"{k}:{H[n]}"
        for k, n in (
            ("Company", "co"),
            ("Role", "role"),
            ("Person", "person"),
            ("Meeting", "meet"),
            ("Goal", "goal"),
            ("Page", "page"),
        )
    )
    return [
        {"type": "AT", "src": r, "dst": c, **PROV},
        {"type": "CONTACT_FOR", "src": p, "dst": r, **PROV},
        {"type": "CONTACT_FOR", "src": p, "dst": c, **PROV},
        {"type": "ATTENDED", "src": p, "dst": m, **PROV},
        {"type": "ABOUT", "src": m, "dst": c, **PROV},
        {"type": "ABOUT", "src": m, "dst": g, **PROV},
        {"type": "ABOUT", "src": pg, "dst": r, **PROV},
        {"type": "DOCUMENTED_IN", "src": c, "dst": "SourceRef:notion:job-ledger", **PROV},
    ]


class Personal(unittest.TestCase):
    def test_the_kinds_and_edges_validate_with_their_evidence(self):
        by_id, by_edge = gi.validate_all(nodes(), edges())
        self.assertEqual((len(by_id), len(by_edge)), (7, 8))

    def test_a_name_text_email_or_notion_id_is_never_a_key(self):
        for kind, name, bad in (
            ("Company", "co", "Acme Corp"),
            ("Role", "role", "Senior Engineer"),
            ("Person", "person", "jane@example.com"),
            ("Meeting", "meet", "ab" * 16),
            ("Page", "page", "0123456789ABCDEF"),
            ("Goal", "goal", "job-search"),
        ):
            with self.assertRaises(gi.Refused, msg=bad):
                gi.validate_all([{"kind": kind, name: bad}], [])

    def test_the_new_edges_need_their_evidence_and_the_right_kinds(self):
        for etype in ("AT", "CONTACT_FOR", "ATTENDED", "ABOUT"):
            bare = next(e for e in edges() if e["type"] == etype)
            with self.assertRaisesRegex(gi.Refused, "EDGE_PROVENANCE_REQUIRED"):
                gi.validate_all(nodes(), [{k: v for k, v in bare.items() if k not in gi.PROVENANCE}])
        wrong = {"type": "AT", "src": f"Company:{H['co']}", "dst": f"Role:{H['role']}", **PROV}
        with self.assertRaisesRegex(gi.Refused, "EDGE_ENDPOINT_NOT_ALLOWED"):
            gi.validate_all(nodes(), [wrong])

    def test_calendar_and_granola_are_source_references(self):
        for src in ("calendar:personal", "granola:meeting"):
            gi.validate_all([{"kind": "SourceRef", "src": src}], [])
