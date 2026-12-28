from datetime import datetime, timezone
from unittest.mock import patch

from lifeos.platform.drive_text import asked_words, fit_words, holds_named
from lifeos.platform.graph import graph_tools


def test_second_search_drops_only_framing_and_matches_number_words():
    question = "Going by my garden tracker, which one is already showing three-week seedlings?"
    asked = fit_words(question, asked_words(question))

    assert "3" in asked
    assert "garden" not in asked
    assert "tracker" not in asked
    assert "already" not in asked
    assert holds_named("3-Week Seedling Tracker: seedlings are growing", question)


def test_second_search_keeps_negation_names_and_current_values():
    question = "According to my notes, is Nova not new at 4:30, based on the old log?"
    asked = fit_words(question, asked_words(question))

    assert {"old", "new", "not", "nova", "4:30"} <= asked
    assert holds_named("Nova is not new; the old update is current at 4:30", question)
    assert not holds_named("Nova is new; the old update is current at 4:30", question)


def test_second_search_rejects_wrong_number_old_copy_and_opposite_statement():
    question = "According to my garden tracker, is the new three-week status not ready?"

    assert not graph_tools._drive_fits("4-Week Tracker", "new 4-week status is not ready", question, retried=True)
    assert not graph_tools._drive_fits("Old Tracker", "old 3-week status is not ready", question, retried=True)
    assert not graph_tools._drive_fits("New Tracker", "new 3-week status is ready", question, retried=True)


def test_id_lookup_skips_same_id_without_the_asked_time_and_keeps_newest_order():
    question = "What is the status of Z-7 at 2:00?"
    assert not graph_tools._drive_fits("Plan V2", "Z-7 is open at 3:00", question, ident="Z-7")
    assert graph_tools._drive_fits("Plan", "Z-7 is open at 2:00", question, ident="Z-7")

    rows = [{"name": "Plan V2", "id": "old"}, {"name": "Plan", "id": "new"}]
    assert [row["id"] for row in graph_tools._by_name(rows, question, "Z-7")] == ["old", "new"]


def test_second_search_runs_after_first_results_do_not_fit():
    searched = []

    def search(account, query, limit):
        searched.append(query)
        if len(searched) == 1:
            return {"results": [{"id": "miss", "name": "Old tracker"}]}
        return {"results": [{"id": "fit", "name": "3-Week Seedling Tracker"}]}

    def read(account, file_id, ident, question):
        text = "unrelated shelf record" if file_id == "miss" else "after three weeks, 12 seedlings"
        return {
            "name": "Old tracker" if file_id == "miss" else "3-Week Seedling Tracker",
            "text": text,
            "web_view_link": "https://example.test/file",
            "modified": "2026-12-28T00:00:00Z",
        }

    args = {
        "question": "Going by my garden tracker, how many seedlings after three weeks?",
        "_quiet": True,
        "_client": "synthetic",
    }
    state = {"drive_search": search, "drive_read": read, "access": {}}
    with patch.object(graph_tools, "_drive_allowed", return_value=True):
        answer = graph_tools._asked("drive", args, state, datetime(2026, 12, 28, tzinfo=timezone.utc))

    assert len(searched) == 2
    assert "garden" not in searched[1].casefold()
    assert "3" in searched[1]
    assert answer["facts"]
