"""Synthetic, local checks for current-canon passage retrieval."""

from datetime import datetime, timezone
import unittest
from unittest.mock import patch

from lifeos.platform.graph import graph_canon_search as canon


NOW = datetime(2026, 12, 26, tzinfo=timezone.utc)
PAGE_A = "a" * 32
PAGE_B = "b" * 32
PAGE_TEST = "c" * 32
PAGE_UNLISTED = "d" * 32


class _Search(unittest.TestCase):
    def test_passages_keep_heading_and_table_rows_separate(self):
        self.assertEqual(
            canon._split("# Decisions\nA decision paragraph.\n\n| Name | Result |\n|---|---|\n| Move | Open |"),
            [
                ("Decisions", "A decision paragraph."),
                ("Decisions", "| Name | Result |"),
                ("Decisions", "| Move | Open |"),
            ],
        )

    def test_notion_block_types_supply_headings_and_rows(self):
        page = {
            "top": [
                {"type": "heading_1", "lines": ["Decisions"]},
                {"type": "paragraph", "lines": ["A current decision."]},
                {"type": "table_row", "lines": ["Move | Open"]},
            ]
        }
        self.assertEqual(
            canon._page_passages(page),
            [("Decisions", "A current decision."), ("Decisions", "Move | Open")],
        )

    def test_warm_uses_routed_pages_and_children_but_omits_test_pages(self):
        pages = {
            PAGE_A: {
                "id": PAGE_A,
                "title": "Fixture A",
                "modified": NOW,
                "text": f"# Access\nCanonical access rule.\n[child_page {PAGE_B} Requirement B]\n"
                f"[child_page {PAGE_TEST} Fixture C]\n[child_page {PAGE_UNLISTED} Notes]",
            },
            PAGE_B: {
                "id": PAGE_B,
                "title": "Requirement B",
                "modified": NOW,
                "text": "# Section B\nSynthetic content.",
            },
            PAGE_TEST: {
                "id": PAGE_TEST,
                "title": "Fixture C",
                "modified": NOW,
                "text": "| question | expected answer |",
            },
            PAGE_UNLISTED: {"id": PAGE_UNLISTED, "title": "Notes", "modified": NOW, "text": "Unrelated text."},
        }
        fetch = lambda ident: pages[ident]
        embed = lambda text, query=False: [1.0, 0.0] if query or "access" in text.casefold() else [0.0, 1.0]
        instance = canon.CanonSearch({}, fetch, embed=embed)
        fake_index = {"routes": [{"key": "platform_canon"}], "role_pages": []}
        with (
            patch.object(canon.canon_pages, "_current_index", return_value=(None, fetch, fake_index, {})),
            patch.object(canon.canon_pages, "resolve_page", return_value={"source": "notion", "page_id": PAGE_A}),
        ):
            instance.warm()
        self.assertEqual(set(instance._pages), {PAGE_A, PAGE_B})
        result = instance.search("sample request alpha", lambda: True)
        self.assertTrue(result["facts"])
        self.assertIn("Access", result["facts"][0]["subject"])
        self.assertEqual(result["revision"]["pages"][0]["last_edited_time"], NOW.isoformat())

    def test_changed_candidate_is_reloaded_and_lexical_fallback_works(self):
        old = {
            "id": PAGE_A,
            "title": "Fixture A",
            "modified": NOW,
            "text": "# Retention\nRecords must not be retained.",
        }
        changed = {**old, "modified": NOW.replace(day=25), "text": "# Retention\nRecords must be retained."}
        pages = {PAGE_A: changed}
        instance = canon.CanonSearch(
            {}, lambda ident: pages[ident], embed=lambda *_a, **_k: (_ for _ in ()).throw(OSError())
        )
        instance._pages = {PAGE_A: old}
        instance._passages = [
            {
                "page_id": PAGE_A,
                "title": old["title"],
                "revision": NOW.isoformat(),
                "section": "Retention",
                "text": "Records must not be retained.",
                "terms": set(canon._words("Retention Records must not be retained")),
                "vector": None,
            }
        ]
        result = instance.search("records", lambda: True)
        self.assertIn("must be retained", result["facts"][0]["value"])
        self.assertEqual(result["revision"]["pages"][0]["last_edited_time"], changed["modified"].isoformat())

    def test_zero_word_overlap_returns_no_lexical_filler(self):
        page = {"id": PAGE_A, "title": "Rules", "modified": NOW, "text": "# Access\nAccess rules"}
        instance = canon.CanonSearch({}, lambda _ident: page, embed=lambda *_a, **_k: [1.0, 0.0])
        instance._passages = [
            {
                "page_id": PAGE_A,
                "title": "Rules",
                "revision": NOW.isoformat(),
                "section": "Access",
                "text": "Access rules",
                "terms": {"access", "rules"},
                "vector": [1.0, 0.0],
            }
        ]
        result = instance.search("sample request gamma", lambda: True)
        self.assertEqual(result["facts"], [])
        self.assertEqual(result["freshness"], "fresh")

    def test_failed_candidate_revalidation_is_unavailable_not_empty(self):
        instance = canon.CanonSearch({}, lambda _ident: None, embed=lambda *_a, **_k: None)
        instance._passages = [
            {
                "page_id": PAGE_A,
                "title": "Fixture A",
                "revision": NOW.isoformat(),
                "section": "Access",
                "text": "records access",
                "terms": {"records", "access"},
                "vector": None,
            }
        ]
        self.assertIsNone(instance.search("records access", lambda: True))

    def test_warm_requires_a_live_grant_before_reading_pages(self):
        calls = []
        instance = canon.CanonSearch({}, lambda _ident: calls.append("page"), embed=lambda *_a, **_k: None)
        with self.assertRaises(PermissionError):
            instance.warm(lambda: False)
        self.assertEqual(calls, [])

    def test_cached_pages_are_not_returned_without_the_callers_grant(self):
        instance = canon.CanonSearch({}, lambda _ident: None, embed=lambda *_a, **_k: None)
        instance._passages = [{"page_id": PAGE_A, "terms": {"access"}, "vector": None}]
        self.assertIsNone(instance.search("access", lambda: False))

    def test_current_canon_removes_a_conflicting_recalled_memory(self):
        result = {
            "used": ["notion", "honcho"],
            "facts": [
                {"source": "notion", "subject": "rule", "value": "records must not be retained"},
                {"source": "honcho", "subject": "memory 1", "value": "records may be retained"},
            ],
            "conflicts": [],
        }
        out = canon.canonical_memory_wins(result, ["records must not be retained"])
        self.assertEqual([fact["source"] for fact in out["facts"]], ["notion"])
        self.assertEqual(out["conflicts"][0]["canonical_source"], "notion")

    def test_current_canon_wins_when_same_polarity_values_differ(self):
        result = {
            "used": ["notion", "honcho"],
            "facts": [
                {"source": "notion", "subject": "fixture", "value": "Retain records for 30 days."},
                {"source": "honcho", "subject": "memory 2", "value": "Retain records for 90 days."},
            ],
            "conflicts": [],
        }
        out = canon.canonical_memory_wins(result, ["Retain records for 30 days."])
        self.assertEqual([fact["source"] for fact in out["facts"]], ["notion"])
        self.assertEqual(out["conflicts"][0]["derived_source"], "honcho")

    def test_current_canon_wins_when_deadline_differs(self):
        result = {
            "used": ["notion", "honcho"],
            "facts": [
                {"source": "notion", "subject": "fixture", "value": "Employees must submit the form by Friday."},
                {"source": "honcho", "subject": "memory 3", "value": "Employees must submit the form by Monday."},
            ],
            "conflicts": [],
        }
        out = canon.canonical_memory_wins(result, ["Employees must submit the form by Friday."])
        self.assertEqual([fact["source"] for fact in out["facts"]], ["notion"])
        self.assertEqual(out["conflicts"][0]["derived_source"], "honcho")

    def test_current_canon_wins_when_categorical_value_differs(self):
        result = {
            "used": ["notion", "honcho"],
            "facts": [
                {"source": "notion", "subject": "fixture", "value": "Use the current plan local option."},
                {"source": "honcho", "subject": "memory 4", "value": "Use the current plan cloud option."},
            ],
            "conflicts": [],
        }
        out = canon.canonical_memory_wins(result, ["Use the current plan local option."])
        self.assertEqual([fact["source"] for fact in out["facts"]], ["notion"])
        self.assertEqual(out["conflicts"][0]["derived_source"], "honcho")

    def test_current_canon_keeps_complementary_requirement(self):
        result = {
            "used": ["notion", "honcho"],
            "facts": [
                {"source": "notion", "subject": "fixture", "value": "Access requires legal review."},
                {"source": "honcho", "subject": "memory 5", "value": "Access requires manager review."},
            ],
            "conflicts": [],
        }
        out = canon.canonical_memory_wins(result, ["Access requires legal review."])
        self.assertEqual(len(out["facts"]), 2)
        self.assertEqual(out["conflicts"], [])

    def test_current_canon_keeps_optional_as_agreeing_with_not_required(self):
        result = {
            "used": ["notion", "honcho"],
            "facts": [
                {"source": "notion", "subject": "fixture", "value": "Approval is not required."},
                {"source": "honcho", "subject": "memory 6", "value": "Approval is optional."},
            ],
            "conflicts": [],
        }
        out = canon.canonical_memory_wins(result, ["Approval is not required."])
        self.assertEqual(len(out["facts"]), 2)
        self.assertEqual(out["conflicts"], [])

    def test_overlapping_memory_is_kept_when_it_does_not_disagree(self):
        result = {
            "used": ["notion", "honcho"],
            "facts": [
                {"source": "notion", "subject": "rule", "value": "Access requires approval."},
                {"source": "honcho", "subject": "memory", "value": "Access requires review."},
            ],
            "conflicts": [],
        }
        out = canon.canonical_memory_wins(result, ["Access requires approval."])
        self.assertEqual(len(out["facts"]), 2)

    def test_neutral_test_page_with_question_and_answer_fields_is_excluded(self):
        self.assertTrue(canon._test_artifact("Notes", "Question: what changed?\nAnswer: fixture text"))
        self.assertTrue(canon._test_artifact("Notes", "1. What changed this week?\nExpected: fixture text"))
        self.assertTrue(canon._test_artifact("Notes", "| Prompt | Evidence |\n|---|---|\n| What changed? | Fixture |"))
        self.assertTrue(canon._test_artifact("Notes", "Answer | Question\nfixture | What changed?"))
        self.assertTrue(canon._test_artifact("Notes", "Input | Expected output\nfixture | value"))
        self.assertTrue(canon._test_artifact("Notes", "Q | A\nWhat changed? | Fixture"))

    def test_synthetic_memory_id_digits_do_not_create_a_numeric_conflict(self):
        result = {
            "used": ["notion", "honcho"],
            "facts": [
                {"source": "notion", "subject": "rule", "value": "Access requires 30 days."},
                {"source": "honcho", "subject": "memory 90", "value": "Access requires 30 days."},
            ],
            "conflicts": [],
        }
        out = canon.canonical_memory_wins(result, ["Access requires 30 days."])
        self.assertEqual(len(out["facts"]), 2)
        self.assertEqual(out["conflicts"], [])

    def test_historical_title_and_top_callout_are_excluded(self):
        self.assertTrue(canon._historical_page({"title": "History of rules", "text": "current"}))
        self.assertTrue(
            canon._historical_page({"title": "Requirements", "top": [{"type": "callout", "lines": ["Superseded"]}]})
        )

    def test_nonpersonal_workspace_markers_are_excluded(self):
        self.assertTrue(canon._outside_workspace(route_key="bytalos_people"))
        self.assertTrue(canon._outside_workspace(role="tgp advisor"))
        self.assertTrue(canon._outside_workspace(text="Workspace: Bytalos\nprivate project"))
        self.assertTrue(canon._outside_workspace(text="Safe prefix\n" + "x" * 1500 + "\nWorkspace: TGP"))
        self.assertFalse(canon._outside_workspace(route_key="personal_goals"))

    def test_linked_page_allowlist_is_narrow(self):
        self.assertTrue(canon._allowed_link_page("REQ-85 Shared access"))
        self.assertTrue(canon._allowed_link_page("V8 Master, Current decisions"))
        self.assertTrue(canon._allowed_link_page("Rules corrections"))
        self.assertTrue(canon._allowed_link_page("People check"))
        self.assertFalse(canon._allowed_link_page("Build checklist"))
        self.assertFalse(canon._allowed_link_page("A rule of thumb"))

    def test_history_sections_and_children_are_not_indexed(self):
        page = {
            "text": "# Current\nCurrent evidence.\n# Previous version\n## 2025\nOld evidence.",
            "top": [
                {"type": "heading_1", "lines": ["Current"]},
                {"type": "paragraph", "lines": ["Current evidence."]},
                {"type": "heading_1", "lines": ["Previous version"]},
                {"type": "heading_2", "lines": ["2025"]},
                {"type": "paragraph", "lines": ["Old evidence."]},
                {"type": "child_page", "lines": [f"[child_page {PAGE_B} Requirement]"]},
            ],
        }
        self.assertEqual(canon._page_passages(page), [("Current", "Current evidence.")])
        self.assertEqual(canon._split(page["text"]), [("Current", "Current evidence.")])
        self.assertEqual(canon._page_links(page), [])

    def test_failed_discovery_is_preserved_as_partial(self):
        page = {"id": PAGE_A, "title": "Requirement", "modified": NOW, "text": "current source"}
        fetch = lambda page_id: page if page_id == PAGE_A else (_ for _ in ()).throw(OSError())
        index = {"routes": [{"key": "platform_canon"}, {"key": "v8_decision"}], "role_pages": []}
        resolve = lambda name, _env: {
            "source": "notion",
            "page_id": PAGE_A if name.endswith("platform_canon") else PAGE_B,
        }
        instance = canon.CanonSearch({}, fetch, embed=lambda *_a, **_k: None)
        with (
            patch.object(canon.canon_pages, "_current_index", return_value=(None, fetch, index, {})),
            patch.object(canon.canon_pages, "resolve_page", side_effect=resolve),
        ):
            pages, partial = instance._discover(lambda: True)
        self.assertEqual(set(pages), {PAGE_A})
        self.assertTrue(partial)

    def test_passage_cap_marks_the_warm_corpus_partial(self):
        pages = {
            PAGE_A: {"id": PAGE_A, "title": "Requirement A", "modified": NOW, "text": "# A\nfirst"},
            PAGE_B: {"id": PAGE_B, "title": "Requirement B", "modified": NOW, "text": "# B\nsecond"},
        }
        instance = canon.CanonSearch({}, lambda _ident: None, embed=lambda *_a, **_k: None)
        with (
            patch.object(canon, "_MAX_PASSAGES", 1),
            patch.object(instance, "_discover", return_value=(pages, False)),
        ):
            instance.warm(lambda: True)
        self.assertTrue(instance._warm_partial)

    def test_loading_is_reported_instead_of_an_empty_answer(self):
        instance = canon.CanonSearch({}, lambda _ident: None, embed=lambda *_a, **_k: None)
        instance._warm_done.clear()
        instance.start_warm = lambda _permitted=None: None
        instance._warm_done.wait = lambda timeout=None: False
        self.assertTrue(instance.search("sample query", lambda: True)["loading"])

    def test_lexical_fallback_returns_uncertain_passages_when_embedding_is_unavailable(self):
        page = {"id": PAGE_A, "title": "Requirement", "modified": NOW, "text": "# Purpose\nA different phrase."}
        instance = canon.CanonSearch({}, lambda _ident: page, embed=lambda *_a, **_k: (_ for _ in ()).throw(OSError()))
        instance._passages = [
            {
                "page_id": PAGE_A,
                "title": "Requirement",
                "revision": NOW.isoformat(),
                "section": "Purpose",
                "text": "A different phrase.",
                "terms": {"different", "phrase"},
                "vector": None,
            }
        ]
        result = instance.search("unrelated phrase", lambda: True)
        self.assertEqual(result["facts"][0]["confidence"], "uncertain")

    def test_missing_passage_vector_is_marked_uncertain_even_when_query_embedding_works(self):
        page = {"id": PAGE_A, "title": "Requirement", "modified": NOW, "text": "# Purpose\nAccess applies."}
        instance = canon.CanonSearch({}, lambda _ident: page, embed=lambda *_a, **_k: [1.0, 0.0])
        instance._semantic_available = True
        instance._passages = [
            {
                "page_id": PAGE_A,
                "title": "Requirement",
                "revision": NOW.isoformat(),
                "section": "Purpose",
                "text": "Access applies.",
                "terms": {"access", "applies"},
                "vector": None,
            }
        ]
        result = instance.search("access applies", lambda: True)
        self.assertEqual(result["facts"][0]["confidence"], "uncertain")

    def test_cold_cache_waits_for_authorized_background_warm(self):
        page = {"id": PAGE_A, "title": "Fixture", "modified": NOW, "text": "# Access\nAccess requires approval."}
        instance = canon.CanonSearch({}, lambda _ident: page, embed=lambda *_a, **_k: None)

        def warm(permitted=None):
            self.assertTrue(permitted())
            instance._passages = [
                {
                    "page_id": PAGE_A,
                    "title": "Fixture",
                    "revision": NOW.isoformat(),
                    "section": "Access",
                    "text": "Access requires approval.",
                    "terms": set(canon._words("Access requires approval")),
                    "vector": None,
                }
            ]

        instance.warm = warm
        result = instance.search("access approval", lambda: True)
        self.assertTrue(result["facts"])

    def test_service_start_warm_waits_for_a_callers_live_grant(self):
        page = {"id": PAGE_A, "title": "Requirement", "modified": NOW, "text": "# Access\nAccess approval."}
        instance = canon.CanonSearch({}, lambda _ident: page, embed=lambda *_a, **_k: None)
        calls = []

        def warm(permitted=None):
            self.assertTrue(permitted())
            calls.append("warm")
            instance._passages = [
                {
                    "page_id": PAGE_A,
                    "title": "Requirement",
                    "revision": NOW.isoformat(),
                    "section": "Access",
                    "text": "Access approval.",
                    "terms": {"access", "approval"},
                    "vector": None,
                }
            ]

        instance.warm = warm
        instance.start_warm(wait_for_permission=True)
        self.assertEqual(calls, [])
        self.assertTrue(instance.search("access approval", lambda: True)["facts"])
        self.assertEqual(calls, ["warm"])

    def test_one_failed_revision_is_reported_as_partial(self):
        pages = {PAGE_A: {"id": PAGE_A, "title": "A", "modified": NOW, "text": "# Access\naccess approval"}}
        instance = canon.CanonSearch({}, lambda ident: pages.get(ident), embed=lambda *_a, **_k: None)
        instance._passages = [
            {
                "page_id": ident,
                "title": ident,
                "revision": NOW.isoformat(),
                "section": "Access",
                "text": "access approval",
                "terms": {"access", "approval"},
                "vector": None,
            }
            for ident in (PAGE_A, PAGE_B)
        ]
        result = instance.search("access approval", lambda: True)
        self.assertTrue(result["facts"])
        self.assertTrue(result["partial"])


if __name__ == "__main__":
    unittest.main()
