"""(synthetic fixtures): a reorganized master and its ordered children read back as one verified document."""

import hashlib
import json
import unittest
from datetime import datetime, timedelta, timezone

from lifeos.platform import reconstruction as R
from lifeos.platform import source_lookup as S

NOW = datetime(2026, 12, 1, 21, 0, tzinfo=timezone.utc)
MASTER = "aaaaaaaa-0000-0000-0000-000000000001"
C1, C2, C3 = (f"bbbbbbbb-0000-0000-0000-00000000000{n}" for n in (1, 2, 3))
SER = "notion-markdown/1"


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def manifest_block(manifest):
    return "```json\n" + json.dumps(manifest) + "\n```"


def build(children, segments, join="\n\n", original=None, extra_master="", serializer=SER, **edit):
    """-> (master_text, pages, original_text). `children`: {id: text}. The original is the join of what the segments should yield."""
    markers = "\n".join(f"[child_page {pid} Part]" for pid in children)
    body = "head line\n" + markers + extra_master
    pages = {
        R.page_key(pid): {"id": pid, "modified": NOW - timedelta(hours=1), "text": text}
        for pid, text in children.items()
    }
    return body, pages


def manifest_for(original, segments, join="\n\n", serializer=SER, with_original=True):
    m = {
        "schema": R.SCHEMA,
        "serializer": serializer,
        "unit": "code_points",
        "hash": "sha256",
        "join": join,
        "segments": segments,
    }
    if with_original:
        m["original"] = {"length": len(original), "sha256": sha(original)}
    return m


def run(master_body, manifest, pages, serializer=SER, path=(R.page_key(MASTER),), max_age=timedelta(days=1)):
    text = master_body + "\n" + manifest_block(manifest)

    def read_page(key):
        if key not in pages:
            raise S.LookupError_("unknown_source")
        return pages[key]

    return R.logical_text(text, read_page, serializer, NOW, max_age, path)


def reason(fn, *a, **k):
    with unittest.TestCase().assertRaises((R.ReconstructionError, S.LookupError_)) as raised:
        fn(*a, **k)
    return raised.exception.reason


class Contract(unittest.TestCase):
    def fixture(self):
        c1 = "# Part one\n\nplain text"
        c2 = "mail <[who@example.org](mailto:who@example.org)> and <[who@example.org](mailto:who@example.org)> end"
        original = c1 + "\n\n" + "mail <who@example.org> and <who@example.org> end"
        body, pages = build({C1: c1, C2: c2}, None)
        segments = [
            {"type": "child", "page_id": C1},
            {"type": "child", "page_id": C2, "transforms": [{"id": "mailto_self_link", "count": 2}]},
        ]
        return body, pages, segments, original

    def test_ordered_children_join_apply_their_normalizations_and_match_the_original_hash(self):
        body, pages, segments, original = self.fixture()
        text, info = run(body, manifest_for(original, segments), pages)
        self.assertEqual(text, original)
        self.assertEqual((info["verified"], info["original_sha256"], len(info["children"])), (True, sha(original), 2))

    def test_the_bold_domain_autolink_collapses_to_the_bare_label_and_only_when_target_equals_label(self):
        linked = "<b>SEE </b>[<b>AB.CD</b>](http://AB.CD)<b> GO </b>[<b>EF.GH</b>](https://EF.GH)<b>.</b>"
        bare = "<b>SEE AB.CD GO EF.GH.</b>"
        self.assertEqual(R.TRANSFORMS["bold_domain_autolink"](linked), (bare, 2))
        deliberate = "</b>[<b>AB.CD</b>](http://other.example)<b>"
        self.assertEqual(R.TRANSFORMS["bold_domain_autolink"](deliberate), (deliberate, 0))
        deliberate_mail = "[a@example.org](mailto:x@example.net)"
        self.assertEqual(R.TRANSFORMS["mailto_self_link"](deliberate_mail), (deliberate_mail, 0))

    def test_retained_master_fragments_and_references_and_the_join_rule(self):
        body, pages = build({C1: "one", C2: "two"}, None, extra_master="\nreference section")
        piece = body[0:9]
        segments = [
            {"type": "master", "start": 0, "end": 9, "sha256": sha(piece)},
            {"type": "child", "page_id": C1},
            {"type": "reference", "page_id": C3},
            {"type": "child", "page_id": C2},
        ]
        original = "\n".join([piece, "one", "two"])
        text, info = run(body, manifest_for(original, segments, join="\n"), pages)
        self.assertEqual((text, info["segments"]), (original, 4))

    def test_nested_logical_child_is_rebuilt_and_a_cycle_is_refused(self):
        inner_body, inner_pages = build({C3: "deep"}, None)
        inner_text = inner_body + "\n" + manifest_block(manifest_for("deep", [{"type": "child", "page_id": C3}]))
        body, pages = build({C1: inner_text}, None)
        pages.update(inner_pages)
        outer = manifest_for("deep", [{"type": "child", "page_id": C1, "logical": True}])
        self.assertEqual(run(body, outer, pages)[0], "deep")
        loop_text = "x\n[child_page %s Part]\n" % MASTER + manifest_block(
            manifest_for("x", [{"type": "child", "page_id": MASTER, "logical": True}])
        )
        pages2 = {R.page_key(C1): {"id": C1, "modified": NOW, "text": loop_text}}
        body2 = "h\n[child_page %s Part]" % C1
        cyc = manifest_for("x", [{"type": "child", "page_id": C1, "logical": True}])
        self.assertEqual(reason(run, body2, cyc, pages2), "reconstruction_invalid")

    def test_depth_is_limited(self):
        body, pages = build({C1: "x"}, None)
        self.assertEqual(
            reason(run, body, manifest_for("x", [{"type": "child", "page_id": C1}]), pages, path=("a", "b", "c")),
            "reconstruction_invalid",
        )

    def test_fails_closed_on_every_gap(self):
        body, pages, segments, original = self.fixture()
        ok = manifest_for(original, segments)
        self.assertEqual(
            reason(run, body, manifest_for(original, segments, with_original=False), pages), "reconstruction_unverified"
        )
        self.assertEqual(reason(run, body, manifest_for(original + "x", segments), pages), "reconstruction_mismatch")
        self.assertEqual(
            reason(run, body, manifest_for(original, segments, serializer="other/1"), pages), "reconstruction_invalid"
        )
        wrong_count = [segments[0], {**segments[1], "transforms": [{"id": "mailto_self_link", "count": 3}]}]
        self.assertEqual(reason(run, body, manifest_for(original, wrong_count), pages), "reconstruction_mismatch")
        unknown = [segments[0], {**segments[1], "transforms": [{"id": "strip_everything", "count": 1}]}]
        self.assertEqual(reason(run, body, manifest_for(original, unknown), pages), "reconstruction_invalid")
        self.assertEqual(reason(run, body, ok, {R.page_key(C1): pages[R.page_key(C1)]}), "unknown_source")
        stray = [segments[0], {"type": "child", "page_id": C3}]  # not a child page of this master
        self.assertEqual(reason(run, body, manifest_for(original, stray), pages), "unauthorized_segment")
        self.assertEqual(reason(run, body, manifest_for(original, [{"type": "oops"}]), pages), "reconstruction_invalid")
        self.assertEqual(
            reason(run, body, manifest_for(original, segments), pages, max_age=timedelta(minutes=5)), "stale_source"
        )
        pinned = [{**segments[0], "revision": "2020-01-01T00:00:00+00:00"}, segments[1]]
        self.assertEqual(reason(run, body, manifest_for(original, pinned), pages), "revision_changed")
        bad_frag = [{"type": "master", "start": 0, "end": 4, "sha256": "0" * 64}]
        self.assertEqual(reason(run, body, manifest_for("head", bad_frag), pages), "reconstruction_mismatch")
        self.assertEqual(
            reason(R.logical_text, "no manifest here", lambda k: None, SER, NOW, timedelta(days=1)), "no_reconstruction"
        )

    def test_two_manifests_are_ambiguous_and_the_block_is_cut_out_of_master_fragments(self):
        m = manifest_block(manifest_for("x", [{"type": "child", "page_id": C1}]))
        self.assertEqual(
            reason(R.logical_text, m + "\n" + m, lambda k: None, SER, NOW, timedelta(days=1)), "reconstruction_invalid"
        )
        body, cut = R._manifest_block("before\n" + m + "\nafter")
        self.assertEqual(cut, "before\nafter")

    def test_the_same_inputs_give_the_same_text_every_time(self):
        body, pages, segments, original = self.fixture()
        first = run(body, manifest_for(original, segments), pages)
        self.assertEqual(first, run(body, manifest_for(original, segments), pages))


class ThroughSourceRead(unittest.TestCase):
    """view=logical on the real read path; a raw read of the same master is unchanged."""

    def fetchers(self):
        c1, c2 = "part one", "part two"
        original = c1 + "\n\n" + c2
        master_body = f"intro\n[child_page {C1} One]\n[child_page {C2} Two]"
        manifest = manifest_for(
            original, [{"type": "child", "page_id": C1}, {"type": "child", "page_id": C2}], serializer=S.SERIALIZER
        )
        master = master_body + "\n" + manifest_block(manifest)
        texts = {R.page_key(MASTER): master, R.page_key(C1): c1, R.page_key(C2): c2}

        def notion(key):
            return {"id": key, "title": "T", "modified": NOW - timedelta(hours=2), "text": texts[key]}

        return {"notion": notion}, original, master

    def test_logical_view_returns_the_verified_document_with_paging_and_raw_is_unchanged(self):
        fetchers, original, master = self.fetchers()
        out = S.read_source({"source": "notion", "page_id": MASTER, "view": "logical"}, fetchers, NOW)
        self.assertEqual((out["content"], out["view"], out["complete"]), (original, "logical", True))
        self.assertEqual(out["content_sha256"], sha(original))
        self.assertEqual([c["page_id"] for c in out["revision"]["children"]], [R.page_key(C1), R.page_key(C2)])
        part = S.read_source({"source": "notion", "page_id": MASTER, "view": "logical", "max_chars": 5}, fetchers, NOW)
        self.assertEqual((part["content"], part["truncated"], part["next_offset"]), ("part ", True, 5))
        raw = S.read_source({"source": "notion", "page_id": MASTER}, fetchers, NOW)
        self.assertEqual((raw["content"], "view" in raw), (master[: S.MAX_TEXT], False))

    def test_bad_views_and_non_notion_sources_and_a_master_without_a_manifest(self):
        fetchers, _, _ = self.fetchers()
        for args in ({"view": "weird"}, {"view": "logical", "source": "github", "path": "a.md"}):
            self.assertEqual(
                reason(
                    S.read_source, {"source": "notion", "page_id": MASTER, **args}, {**fetchers, "github": None}, NOW
                ),
                "bad_request",
            )
        plain = {"notion": lambda key: {"id": key, "title": "T", "modified": NOW, "text": "just text"}}
        self.assertEqual(
            reason(S.read_source, {"source": "notion", "page_id": MASTER, "view": "logical"}, plain, NOW),
            "no_reconstruction",
        )

    def test_a_child_the_master_does_not_list_is_unauthorized_through_the_reader_too(self):
        fetchers, _, master = self.fetchers()
        evil = master.replace(f"[child_page {C2} Two]\n", "")
        texts = {R.page_key(MASTER): evil, R.page_key(C1): "part one", R.page_key(C2): "part two"}
        notion = lambda key: {"id": key, "title": "T", "modified": NOW, "text": texts[key]}
        self.assertEqual(
            reason(S.read_source, {"source": "notion", "page_id": MASTER, "view": "logical"}, {"notion": notion}, NOW),
            "unauthorized_segment",
        )


if __name__ == "__main__":
    unittest.main()
