"""Jim's job search reduced to hashed keys: fabricated Job Ledger, Recruiter Outreach and calendar rows only (no real name, email or id)."""

import json
import unittest

from lifeos.platform.graph import graph_index as gi
from lifeos.platform.graph.graph_life_key import id_key
from lifeos.platform.graph.graph_life_sources import GOAL, key, life_records, norm
from lifeos.platform.graph.graph_sources import SourceError

TODAY = "2026-11-30"


def ledger(page_id, company, job, stage="Applied", edited="2026-11-20T10:00:00.000Z", archived=False):
    return {
        "id": page_id,
        "archived": archived,
        "last_edited_time": edited,
        "properties": {
            "Company": {"rich_text": [{"plain_text": company}]},
            "Job": {"title": [{"plain_text": job}]},
            "Stage": {"select": {"name": stage} if stage else None},
        },
    }


def outreach(name, company="", role="", day="2026-11-25"):
    return {
        "id": "o-" + name,
        "properties": {
            "Recruiter": {"title": [{"plain_text": name}]},
            "Company": {"rich_text": [{"plain_text": company}]},
            "Role": {"rich_text": [{"plain_text": role}]},
            "Last Contact": {"date": {"start": day}},
        },
    }


def event(ident, summary, start="2026-12-02T15:00:00-06:00", status="confirmed", description=None):
    return {"id": ident, "summary": summary, "status": status, "start": start, "description": description}


LEDGER = [
    ledger("ledger-row-1", "Acme Robotics, Inc.", "Director of Product"),
    ledger("ledger-row-2", "Globex", "VP Engineering", stage="Interviewing"),
    ledger("ledger-row-3", "Initech", "CTO", stage=None),
    ledger("ledger-row-4", "Hooli", "Head of Data", archived=True),
]
OUTREACH = [
    outreach("Dana Recruiter", "Acme Robotics", "Director of Product"),
    outreach("Sam Search", "Globex"),
    outreach(""),
]
EVENTS = [
    event("e1", "Intro call with Dana Recruiter"),
    event("e2", "Globex panel interview"),
    event("e3", "Dentist"),
    event("e6", "Phone interview, role TBD"),
    event("e4", "Acme Robotics onsite", status="cancelled"),
    event("e5", "Prep", description="Notes for the Acme Robotics loop"),
]


def build():
    excluded = {}
    nodes, edges = life_records(LEDGER, OUTREACH, EVENTS, TODAY, excluded)
    return nodes, edges, excluded


def kinds(nodes):
    out = {}
    for n in nodes:
        out[n["kind"]] = out.get(n["kind"], 0) + 1
    return out


class Records(unittest.TestCase):
    def test_the_pipeline_outreach_and_calendar_become_hashed_nodes_and_typed_edges(self):
        nodes, edges, excluded = build()
        self.assertEqual(
            kinds(nodes),
            {"Company": 2, "Role": 2, "Page": 2, "Goal": 1, "Person": 2, "Meeting": 4, "SourceRef": 3},
        )
        types = {}
        for e in edges:
            types[e["type"]] = types.get(e["type"], 0) + 1
        self.assertEqual(types["AT"], 2)
        self.assertEqual(types["CONTACT_FOR"], 3)  # Dana: company and role; Sam: company
        self.assertEqual(types["ATTENDED"], 1)
        gi.validate_all(nodes, edges)
        self.assertEqual(
            excluded,
            {
                "ledger_no_stage": 1,
                "ledger_no_name": 0,
                "outreach_no_name": 1,
                "calendar_cancelled": 1,
                "calendar_unrelated": 1,
                "calendar_series_occurrences": 0,
            },
        )

    def test_no_company_role_person_title_or_page_id_is_in_the_output(self):
        nodes, edges, _ = build()
        text = json.dumps([[{k: v for k, v in n.items() if k != "name"} for n in nodes], edges]).lower()
        for leaked in ("acme", "globex", "dana", "sam search", "director", "intro call", "dentist", "ledger-row"):
            self.assertNotIn(leaked, text)  # keys, refs and edges stay hashed; a readable name lives only in `name`
        for node in nodes:
            for name, value in node.items():
                if name not in ("kind", "src", "suppressed", "name"):
                    self.assertRegex(value, r"^[0-9a-f]{16}$")
        names = {n["name"].lower() for n in nodes if "name" in n}
        self.assertTrue({"acme robotics", "globex", "job search"} <= names)
        self.assertNotIn("dentist", " ".join(names))  # an unrelated calendar event is still never stored

    def test_the_same_company_hashes_the_same_whatever_its_spelling(self):
        self.assertEqual(key("co", "Acme Robotics, Inc."), key("co", "ACME robotics"))
        self.assertNotEqual(key("co", "Acme"), key("person", "Acme"))
        self.assertEqual(norm("The Globex Corp."), "globex")

    def test_a_calendar_event_is_a_meeting_only_when_it_names_a_pipeline_company_or_a_recruiter_on_file(self):
        nodes, edges, _ = build()
        meet = {n["meet"] for n in nodes if n["kind"] == "Meeting"}
        self.assertEqual(
            len(meet), 4
        )  # e1 (recruiter), e2 (Globex), e5 (Acme in the description), e6 (a job-search word)
        acme, globex = f"Company:{key('co', 'Acme Robotics')}", f"Company:{key('co', 'Globex')}"
        about = {(e["src"], e["dst"]) for e in edges if e["type"] == "ABOUT" and e["src"].startswith("Meeting:")}
        self.assertEqual({dst for _, dst in about if dst.startswith("Company:")}, {acme, globex})
        goal = f"Goal:{key('goal', GOAL)}"
        self.assertEqual(sum(1 for _, dst in about if dst == goal), 4)
        attended = [e for e in edges if e["type"] == "ATTENDED"]
        self.assertEqual(attended[0]["src"], f"Person:{key('person', 'Dana Recruiter')}")
        self.assertEqual(attended[0]["basis"], "inferred")

    def test_a_recruiter_is_tied_to_the_role_only_when_the_pipeline_holds_that_role(self):
        nodes, edges, _ = build()
        dana = f"Person:{key('person', 'Dana Recruiter')}"
        targets = {e["dst"].split(":")[0] for e in edges if e["type"] == "CONTACT_FOR" and e["src"] == dana}
        self.assertEqual(targets, {"Company", "Role"})
        sam = f"Person:{key('person', 'Sam Search')}"
        self.assertEqual(
            {e["dst"].split(":")[0] for e in edges if e["type"] == "CONTACT_FOR" and e["src"] == sam}, {"Company"}
        )

    def test_every_edge_says_where_it_is_from(self):
        _, edges, _ = build()
        for e in edges:
            self.assertEqual(e["ws"], "Personal")
            self.assertIn(e["ref"], ("notion:job-ledger", "notion:recruiter-outreach", "calendar:personal"))
            self.assertIn(e["basis"], ("confirmed", "inferred"))
        edited = next(e for e in edges if e["type"] == "AT")
        self.assertEqual(edited["evidence_at"], "2026-11-20")

    def test_a_row_of_the_wrong_shape_stops_the_read(self):
        with self.assertRaises(SourceError):
            life_records(["not a page"], [], [], TODAY)
        with self.assertRaises(SourceError):
            life_records(LEDGER, OUTREACH, [{"summary": "no id"}], TODAY)

    def test_a_short_company_name_does_not_match_inside_another_word(self):
        excluded = {}
        rows = [ledger("ledger-row-9", "Ad", "Lead")]
        nodes, _ = life_records(rows, [], [event("x", "Meeting with the AD team")], TODAY, excluded)
        self.assertEqual(excluded["calendar_unrelated"], 1)
        self.assertNotIn("Meeting", kinds(nodes))


def weekly(ident, day, series=None, summary="Weekly Focus Block with Acme Robotics", clock="09:00"):
    row = event(ident, summary, start=f"{day}T{clock}:00-06:00")
    return {**row, **({"recurringEventId": series} if series else {})}


def meetings(nodes):
    return [n for n in nodes if n["kind"] == "Meeting"]


class Series(unittest.TestCase):
    """A recurring event is one Meeting for the series, not one per day. Invented titles only."""

    DAYS = ("2026-11-23", "2026-11-25", "2026-11-30", "2026-12-02", "2026-12-04")

    def test_a_recurring_series_is_one_node_with_its_count_and_next_occurrence(self):
        excluded = {}
        events = [weekly(f"occ{i}", d, series="seriesone") for i, d in enumerate(self.DAYS)]
        nodes, edges = life_records(LEDGER, OUTREACH, events, TODAY, excluded)
        (series,) = meetings(nodes)
        self.assertEqual(series["meet"], id_key("series", "seriesone"))
        self.assertEqual((series["count"], series["next"]), (5, "2026-11-30"))
        self.assertEqual(series["name"], "Weekly Focus Block with Acme Robotics")
        about = {e["dst"].split(":")[0] for e in edges if e["src"] == f"Meeting:{series['meet']}"}
        self.assertEqual(about, {"Goal", "Company", "SourceRef"})
        self.assertEqual(excluded["calendar_series_occurrences"], 5)
        gi.validate_all(nodes, edges)

    def test_a_google_instance_id_names_its_series_without_a_recurring_id(self):
        events = [weekly(f"abc123_{d.replace('-', '')}T150000Z", d) for d in self.DAYS[:2]]
        (series,) = meetings(life_records(LEDGER, OUTREACH, events, TODAY)[0])
        self.assertEqual((series["meet"], series["count"]), (id_key("series", "abc123"), 2))
        self.assertNotIn("next", series)  # every occurrence is past

    def test_the_same_title_at_the_same_time_on_three_days_is_one_series(self):
        events = [weekly(f"blk{i}", d) for i, d in enumerate(self.DAYS[:3])]
        (series,) = meetings(life_records(LEDGER, OUTREACH, events, TODAY)[0])
        self.assertEqual((series["count"], series["next"]), (3, "2026-11-30"))
        self.assertEqual(series["meet"], key("series", "weekly focus block with acme robotics 09:00"))

    def test_a_title_on_two_days_or_at_different_times_stays_one_off_meetings(self):
        events = [
            weekly("x1", "2026-11-23"),
            weekly("x2", "2026-11-25"),
            weekly("y1", "2026-11-23", summary="Acme Robotics interview", clock="09:00"),
            weekly("y2", "2026-11-25", summary="Acme Robotics interview", clock="11:00"),
            weekly("y3", "2026-11-27", summary="Acme Robotics interview", clock="14:00"),
        ]
        found = meetings(life_records(LEDGER, OUTREACH, events, TODAY)[0])
        self.assertEqual(sorted(n["meet"] for n in found), sorted(id_key("meet", e["id"]) for e in events))
        self.assertFalse(any("count" in n or "next" in n for n in found))

    def test_one_off_meetings_are_exactly_as_before_beside_a_series(self):
        alone, _, _ = build()
        events = EVENTS + [weekly(f"occ{i}", d, series="seriesone") for i, d in enumerate(self.DAYS)]
        nodes, _ = life_records(LEDGER, OUTREACH, events, TODAY)
        one_offs = [n for n in meetings(nodes) if "count" not in n]
        self.assertEqual(one_offs, meetings(alone))
        self.assertEqual(len(meetings(nodes)), len(meetings(alone)) + 1)
