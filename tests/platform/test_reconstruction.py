"""(synthetic fixtures): a reorganized master and its ordered children read back as one verified document."""

import hashlib
import json
import unittest
from unittest import mock
from datetime import datetime, timedelta, timezone

from lifeos.platform.notion import reconstruction as R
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


def marker(page_id, title):
    """A child page as the reader serializes it: one top-level block whose id is the page's own."""
    return (R.page_key(page_id), "child_page", [f"[child_page {page_id} {title}]"])


def page_of(page_id, blocks, modified=None):
    """A page as the live reader returns it: its text and its own top-level blocks, built from one list so they always agree."""
    top = [{"id": R.page_key(i), "type": kind, "lines": list(lines)} for i, kind, lines in blocks]
    text = "\n".join(line for b in top for line in b["lines"])
    return {
        "id": R.page_key(page_id),
        "title": "T",
        "modified": modified or NOW - timedelta(hours=2),
        "text": text,
        "top": top,
    }


def reason(fn, *a, **k):
    with unittest.TestCase().assertRaises((R.ReconstructionError, S.LookupError_)) as raised:
        fn(*a, **k)
    return raised.exception.reason


class Contract(unittest.TestCase):
    def fixture(self):
        c1 = "# Part one\n\nplain text"
        c2 = "mail <[who@example.com](mailto:who@example.com)> and <[who@example.com](mailto:who@example.com)> end"
        original = c1 + "\n\n" + "mail <who@example.com> and <who@example.com> end"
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
        deliberate_mail = "[a@example.com](mailto:x@example.com)"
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
        manifest = manifest_for(
            original, [{"type": "child", "page_id": C1}, {"type": "child", "page_id": C2}], serializer=S.SERIALIZER
        )
        blocks = [marker(C1, "One"), marker(C2, "Two"), ("m" * 32, "code", [manifest_block(manifest)])]
        pages = {
            R.page_key(MASTER): page_of(MASTER, blocks),
            R.page_key(C1): page_of(C1, [("c1" * 16, "paragraph", [c1])]),
            R.page_key(C2): page_of(C2, [("c2" * 16, "paragraph", [c2])]),
        }

        def notion(key):
            return pages[key]

        return {"notion": notion}, original, pages[R.page_key(MASTER)]["text"]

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

    def test_every_reader_of_the_decision_guide_gets_the_same_whole_text_and_stamp(self):
        fetchers, original, _ = self.fetchers()
        env = {"DECISION_GUIDE": "on", "LIFEOS_NOTION_SATURN_OS_DOCTRINE": MASTER}
        fetchers["resolve"] = lambda name: S._resolve(name, env)
        ask = {"source": "notion", "page_id": "decision guide"}
        one, other = (S.read_source({**ask, "page_id": n}, fetchers, NOW) for n in ("decision guide", "notion:Saturn"))
        self.assertEqual((one["content"], one["view"], one["complete"]), (original, "logical", True))
        self.assertEqual((one["content"], one["guide"]), (other["content"], other["guide"]))
        self.assertIn(sha(original)[:12], one["guide"]["stamp"])
        self.assertIn("unknown", one["guide"]["use"])
        env.pop("LIFEOS_NOTION_SATURN_OS_DOCTRINE")  # the guide is missing: unknown, never another page
        self.assertEqual(reason(S.read_source, ask, fetchers, NOW), "unknown_source")
        env.update(
            DECISION_GUIDE="off", LIFEOS_NOTION_SATURN_OS_DOCTRINE=MASTER
        )  # off: the name is looked up as before
        with mock.patch(
            "lifeos.platform.canon_pages.resolve_page", side_effect=ValueError("route_page_missing")
        ) as old:
            self.assertEqual(reason(S.read_source, ask, fetchers, NOW), "unknown_source")
        old.assert_called_once_with("decision guide", env)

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

    def test_a_child_the_master_does_not_list_is_refused_live_and_strict(self):
        fetchers, _, _ = self.fetchers()
        inner = fetchers["notion"]
        master = inner(R.page_key(MASTER))
        top = [b for b in master["top"] if b["id"] != R.page_key(C2)]
        evil = {**master, "top": top, "text": "\n".join(line for b in top for line in b["lines"])}
        notion = {"notion": lambda key: evil if key == R.page_key(MASTER) else inner(key)}
        args = {"source": "notion", "page_id": MASTER, "view": "logical"}
        self.assertEqual(reason(S.read_source, args, notion, NOW), "section_missing")
        pinned = {**args, "as_of_revision": master["modified"].isoformat()}
        self.assertEqual(reason(S.read_source, pinned, notion, NOW), "unauthorized_segment")


ASTRO = '{"chart": {"sun": "Leo", "houses": [{"n": 1, "sign": "Virgo"}, {"n": 2, "sign": "Libra"}]}}'
K1, K2, NEW, NAV = ("k1" * 16, "k2" * 16, "ne" * 16, "na" * 16)
MIGRATED = (NOW - timedelta(days=200)).isoformat()  # when the manifest block was written
BEFORE = (NOW - timedelta(days=300)).isoformat()
LATER = (NOW - timedelta(days=1)).isoformat()


def block(bid, lines, kind="paragraph", made=BEFORE, edited=None):
    return {"id": bid, "type": kind, "lines": list(lines), "created_time": made, "last_edited_time": edited or made}


class Live(unittest.TestCase):
    """view=logical as a live read: units anchored by block id, order from the recorded arrangement, text exactly as written."""

    def setUp(self):
        self.texts = {C1: "part one", C2: ASTRO}
        self.pages = {}

    def page(self, segments, layout, original_parts=None, proof=True, extra=None):
        """Builds the master (`layout`: its own blocks in physical order; the manifest block is added last) and its sections."""
        original = "\n".join(original_parts) if original_parts is not None else None
        manifest = {
            "schema": R.SCHEMA,
            "serializer": S.SERIALIZER,
            "unit": "code_points",
            "hash": "sha256",
            "join": "\n",
        }
        manifest["segments"] = segments
        if proof and original is not None:
            manifest["original"] = {"length": len(original), "sha256": sha(original)}
        manifest.update(extra or {})
        self.manifest = manifest
        self.layout = list(layout)
        self.publish()
        for pid, text in self.texts.items():
            self.pages.setdefault(R.page_key(pid), page_of(pid, [(R.page_key(pid)[:30] + "aa", "paragraph", [text])]))
        return original

    def publish(self, manifest=None):
        fence = manifest_block(manifest or self.manifest)
        top = self.layout + [block("m" * 32, [fence], "code", MIGRATED)]
        self.pages[R.page_key(MASTER)] = {
            "id": R.page_key(MASTER),
            "title": "T",
            "modified": NOW - timedelta(days=200),
            "text": "\n".join(line for b in top for line in b["lines"]),
            "top": top,
        }

    def fetchers(self):
        def get(key):
            if key not in self.pages:
                raise S.LookupError_("unknown_source")
            return self.pages[key]

        return {"notion": get}

    def read(self, **args):
        return S.read_source({"source": "notion", "page_id": MASTER, "view": "logical", **args}, self.fetchers(), NOW)

    def edit(self, pid, text, when=None):
        key = R.page_key(pid)
        self.pages[key] = {**self.pages[key], "text": text, "modified": when or NOW - timedelta(minutes=5)}

    def sections(self, pin=None, immutable=False):
        seg = [{"type": "child", "page_id": C1, "blocks": 1}, {"type": "child", "page_id": C2, "blocks": 1}]
        if pin:
            seg[1]["revision"] = pin
        if immutable:
            seg[1]["immutable"] = True
        return seg

    def markers(self):
        return [
            block(R.page_key(C1), [f"[child_page {C1} 01]"], "child_page"),
            block(R.page_key(C2), [f"[child_page {C2} 02]"], "child_page"),
        ]

    def nav(self):
        return block(NAV, [R.NAV_NOTE])

    def mixed(self, layout_kind):
        """Kept text, section, kept text, section. `inline`: blocks stand in document order; `batch`: kept text first."""
        k1, k2 = block(K1, ["kept one"]), block(K2, ["kept two"])
        m1, m2 = self.markers()
        segments = [
            {"type": "master", "start": 0, "end": 8, "sha256": sha("kept one"), "block_ids": [K1]},
            {"type": "child", "page_id": C1, "blocks": 1},
            {"type": "master", "start": 9, "end": 17, "sha256": sha("kept two"), "block_ids": [K2]},
            {"type": "child", "page_id": C2, "blocks": 1},
        ]
        layout = [k1, m1, k2, m2, self.nav()] if layout_kind == "inline" else [k1, k2, m1, m2, self.nav()]
        arrangement = [0, 1, 2, 3] if layout_kind == "inline" else [0, 2, 1, 3]
        original = self.page(
            segments,
            layout,
            ["kept one", "part one", "kept two", ASTRO],
            extra={"excluded_blocks": [], "arrangement": arrangement},
        )
        return original, {"k1": k1, "k2": k2, "m1": m1, "m2": m2}

    def relayout(self, *blocks):
        self.layout = list(blocks) + [self.nav()]
        self.publish()

    # previously passed behaviour, on the same contract

    def test_an_unchanged_child_only_document_matches_the_original(self):
        original = self.page(self.sections(), self.markers() + [self.nav()], ["part one", ASTRO])
        out = self.read()
        rec = out["reconstruction"]
        self.assertEqual((out["content"], rec["matches_original"], rec["order"]), (original, True, "native"))

    def test_an_edited_child_with_nested_json_is_the_document_and_the_strict_proof_still_refuses(self):
        original = self.page(self.sections(), self.markers() + [self.nav()], ["part one", ASTRO])
        edited = ASTRO.replace("Libra", "Scorpio")
        self.edit(C2, edited)
        out = self.read()
        self.assertEqual((out["content"], out["reconstruction"]["matches_original"]), ("part one\n" + edited, False))
        self.assertEqual(out["reconstruction"]["original_sha256"], sha(original))
        with self.assertRaises(R.ReconstructionError) as caught:
            R.logical_text(
                self.pages[R.page_key(MASTER)]["text"],
                self.fetchers()["notion"],
                S.SERIALIZER,
                NOW,
                timedelta(days=365),
            )
        self.assertEqual(caught.exception.reason, "reconstruction_mismatch")

    def test_a_child_only_document_follows_its_sections_current_order(self):
        m1, m2 = self.markers()
        self.page(self.sections(), [m2, m1, self.nav()], ["part one", ASTRO])
        self.assertEqual(self.read()["content"], ASTRO + "\npart one")

    def test_a_link_someone_adds_is_kept_and_migration_repairs_only_decide_the_proof(self):
        artifact = "write to [a@example.com](mailto:a@example.com)"
        self.texts[C1] = artifact
        segments = self.sections()
        segments[0]["transforms"] = [{"id": "mailto_self_link", "count": 1}]
        self.page(segments, self.markers() + [self.nav()], ["write to a@example.com", ASTRO])
        out = self.read()
        self.assertEqual((out["content"], out["reconstruction"]["matches_original"]), (artifact + "\n" + ASTRO, True))
        self.edit(C1, artifact + " and [b@example.com](mailto:b@example.com)")
        out = self.read()
        self.assertIn("[b@example.com](mailto:b@example.com)", out["content"])
        self.assertEqual(out["reconstruction"]["matches_original"], False)

    def test_no_original_hash_is_a_current_document_without_historical_proof(self):
        self.page(self.sections(), self.markers() + [self.nav()], ["part one", ASTRO], proof=False)
        rec = self.read()["reconstruction"]
        self.assertEqual(
            (rec["verified"], rec["matches_original"], rec["historical_proof"]), (False, None, "unavailable")
        )
        self.assertEqual(reason(self.read, as_of_revision=MIGRATED), "reconstruction_unverified")

    # finding 1: order is the recorded arrangement, never a stale manifest order

    def test_an_inline_document_reads_its_native_order_in_both_directions(self):
        original, b = self.mixed("inline")
        self.assertEqual((self.read()["content"], self.read()["reconstruction"]["order"]), (original, "native"))
        self.relayout(b["k1"], b["k2"], b["m1"], b["m2"])  # kept text moved up across a section
        self.assertEqual(self.read()["content"], "kept one\nkept two\npart one\n" + ASTRO)
        self.relayout(b["k1"], b["m1"], b["m2"], b["k2"])  # kept text moved down across a section
        self.assertEqual(self.read()["content"], "kept one\npart one\n" + ASTRO + "\nkept two")
        self.relayout(b["m2"], b["k1"], b["m1"], b["k2"])  # a section moved to the top
        self.assertEqual(self.read()["content"].split("\n")[-3:], ["kept one", "part one", "kept two"])
        self.relayout(
            b["k1"], b["m1"], block(NEW, ["new text"], made=LATER), b["m2"]
        )  # kept two removed, new text added
        self.assertEqual(self.read()["content"], "kept one\npart one\nnew text\n" + ASTRO)

    def test_a_batch_document_reads_its_document_order_and_refuses_any_cross_boundary_move(self):
        original, b = self.mixed("batch")
        out = self.read()
        self.assertEqual((out["content"], out["reconstruction"]["order"]), (original, "recorded"))
        for layout in (
            (b["k1"], b["m1"], b["k2"], b["m2"]),  # kept text moved down past a section
            (b["m1"], b["k1"], b["k2"], b["m2"]),  # a section moved up past kept text
            (b["k1"], b["k2"], b["m2"], b["m1"]),  # sections swapped
            (b["k2"], b["k1"], b["m1"], b["m2"]),  # kept fragments swapped
        ):
            self.relayout(*layout)
            self.assertEqual(reason(self.read), "section_order_changed")
        self.relayout(b["k1"], block(NEW, ["new kept line"], made=LATER), b["k2"], b["m1"], b["m2"])
        self.assertEqual(self.read()["content"].split("\n")[:2], ["kept one", "new kept line"])
        self.relayout(b["k1"], b["k2"], b["m1"], b["m2"], block(NEW, ["after the sections"], made=LATER))
        self.assertEqual(reason(self.read), "live_layout_ambiguous")
        self.relayout(b["k1"], b["m1"], b["m2"])  # kept two removed: its fragment is simply empty now
        self.assertEqual(self.read()["content"], "kept one\npart one\n" + ASTRO)

    # finding 2: a one-time upgrade excludes only proven migration-era non-content

    def v1(self, intro_made=BEFORE, intro_edited=None, trailing=None):
        """A batch-shaped v1 page (no anchors, no arrangement): an intro line kept out of the document, kept text, two sections."""
        intro = block("in" * 16, ["intro written before migration"], made=intro_made, edited=intro_edited)
        k1 = block(K1, ["kept one"])
        body_lines = ["intro written before migration", "kept one"]
        start = len(body_lines[0]) + 1
        segments = [
            {"type": "master", "start": start, "end": start + 8, "sha256": sha("kept one")},
            {"type": "child", "page_id": C1, "blocks": 1},
            {"type": "child", "page_id": C2, "blocks": 1},
        ]
        layout = [intro, k1] + self.markers() + [self.nav()] + ([trailing] if trailing else [])
        return self.page(segments, layout, ["kept one", "part one", ASTRO])

    def test_an_unchanged_v1_page_is_anchored_in_memory_with_only_proven_exclusions(self):
        original = self.v1()
        out = self.read()
        self.assertEqual((out["content"], out["reconstruction"]["anchors"]), (original, "derived"))

    def test_unknown_or_later_blocks_are_never_classified_as_exclusions(self):
        self.v1(trailing=block(NEW, ["a line someone added after migration"], made=LATER))
        self.assertEqual(reason(self.read), "needs_anchor_upgrade")
        self.setUp()
        self.v1(intro_edited=LATER)  # a migration-era block edited later: not proven non-content any more
        self.assertEqual(reason(self.read), "needs_anchor_upgrade")
        self.setUp()
        self.v1(intro_made=None)  # no provenance at all
        self.assertEqual(reason(self.read), "needs_anchor_upgrade")

    def test_the_one_time_upgrade_keeps_content_and_evidence_and_leaves_the_page_editable(self):
        original = self.v1()
        master = self.pages[R.page_key(MASTER)]
        manifest, body = R._manifest_block(master["text"])
        with self.assertRaises(R.ReconstructionError):  # age alone never makes the intro non-content
            R.anchor_manifest(manifest, master["top"], body, R._fence(master["text"]))
        self.assertTrue(
            self.read()["reconstruction"]["matches_original"]
        )  # the unchanged original proves the exclusion
        upgraded = R.anchor_manifest(manifest, master["top"], body, R._fence(master["text"]), proven=True)
        self.assertEqual(upgraded["original"], manifest["original"])  # the migration evidence is untouched
        self.assertEqual(upgraded["segments"][0]["block_ids"], [K1])
        self.assertEqual([e["id"] for e in upgraded["excluded_blocks"]], ["in" * 16])
        self.assertEqual(upgraded["arrangement"], [0, 1, 2])
        self.publish(upgraded)
        self.assertEqual((self.read()["content"], self.read()["reconstruction"]["anchors"]), (original, "recorded"))
        self.layout[1] = block(K1, ["kept one, edited"], edited=LATER)
        self.publish(upgraded)
        self.edit(C1, "part one, edited")
        out = self.read()  # editable from now on: no proof gate and no repeated repair once anchors are recorded
        self.assertEqual(out["content"].split("\n")[:2], ["kept one, edited", "part one, edited"])
        self.assertEqual(out["reconstruction"]["matches_original"], False)
        self.layout[0] = block("in" * 16, ["intro, edited"], edited=LATER)
        self.publish(upgraded)
        self.assertEqual(reason(self.read), "live_layout_ambiguous")  # recorded non-content edited: the owner decides

    def test_an_old_authored_block_is_never_excluded_when_the_original_proof_does_not_confirm_it(self):
        intro = block("in" * 16, ["old authored text"])  # written before migration, and part of the migrated document
        k1 = block(K1, ["kept one"])
        start = len("old authored text") + 1
        segments = [
            {"type": "master", "start": start, "end": start + 8, "sha256": sha("kept one")},
            {"type": "child", "page_id": C1, "blocks": 1},
            {"type": "child", "page_id": C2, "blocks": 1},
        ]
        self.page(
            segments, [intro, k1] + self.markers() + [self.nav()], ["old authored text", "kept one", "part one", ASTRO]
        )
        self.assertEqual(
            reason(self.read), "needs_anchor_upgrade"
        )  # excluding it would drop it: matches_original false

    def test_an_exclusion_needs_proof_so_missing_proof_or_a_changed_child_is_refused(self):
        self.v1()
        self.edit(C1, "part one, edited")  # the proof that confirmed the intro is no longer available
        self.assertEqual(reason(self.read), "needs_anchor_upgrade")
        self.setUp()
        self.v1()
        self.manifest.pop("original")  # no recorded original: nothing can confirm the exclusion
        self.publish()
        self.assertEqual(reason(self.read), "needs_anchor_upgrade")

    def test_child_only_and_anchored_pages_need_no_proof_to_stay_editable(self):
        self.page(self.sections(), self.markers() + [self.nav()], ["part one", ASTRO], proof=False)
        self.edit(C2, ASTRO.replace("Leo", "Virgo"))
        self.assertIn("Virgo", self.read()["content"])
        self.setUp()
        self.mixed("batch")
        self.edit(C1, "part one, edited")
        self.assertEqual(self.read()["content"].split("\n")[1], "part one, edited")

    def test_a_fragment_that_splits_a_block_or_an_unserializable_master_is_never_anchored(self):
        top = [block(K1, ["kept one"])]
        manifest = {"segments": [{"type": "master", "start": 0, "end": 4, "sha256": sha("kept")}]}
        for body in ("kept one", "something else"):
            with self.assertRaises(R.ReconstructionError) as caught:
                R.anchor_manifest(manifest, top, body, "```json\n{}\n```")
            self.assertEqual(caught.exception.reason, "needs_anchor_upgrade")

    # finding 3: the manifest is the one parsed manifest block, not any code that names the schema

    def test_a_code_sample_naming_the_schema_is_content_and_two_real_manifests_are_invalid(self):
        sample = block("cd" * 16, ['```python\nSCHEMA = "reconstruction/v1"\n```'], "code")
        k1 = block(K1, ["kept one"])
        segments = [
            {"type": "master", "start": 0, "end": 0, "sha256": "", "block_ids": [K1, "cd" * 16]},
            {"type": "child", "page_id": C1, "blocks": 1},
            {"type": "child", "page_id": C2, "blocks": 1},
        ]
        kept = "kept one\n" + sample["lines"][0]
        segments[0].update({"end": len(kept), "sha256": sha(kept)})
        original = self.page(
            segments,
            [k1, sample] + self.markers() + [self.nav()],
            [kept, "part one", ASTRO],
            extra={"excluded_blocks": [], "arrangement": [0, 1, 2]},
        )
        self.assertEqual(self.read()["content"], original)  # the sample stays in the document
        twin = block("tw" * 16, [manifest_block(self.manifest)], "code")
        self.layout.insert(1, twin)
        self.publish()
        self.assertEqual(reason(self.read), "reconstruction_invalid")

    # finding 4: a migration revision is a snapshot; only an explicit pin is immutable

    def test_a_living_child_with_a_migration_revision_stays_editable(self):
        self.page(
            self.sections(pin=(NOW - timedelta(hours=2)).isoformat()),
            self.markers() + [self.nav()],
            ["part one", ASTRO],
        )
        self.edit(C2, ASTRO + " edited")
        out = self.read()
        self.assertEqual(out["content"], "part one\n" + ASTRO + " edited")
        self.assertEqual(out["revision"]["children"][1]["changed_since_migration"], True)
        self.assertEqual(
            reason(self.read, as_of_revision=MIGRATED), "revision_changed"
        )  # the strict proof still pins it

    def test_an_explicitly_immutable_child_such_as_a_transcript_is_refused_once_changed(self):
        self.page(
            self.sections(pin=(NOW - timedelta(hours=2)).isoformat(), immutable=True),
            self.markers() + [self.nav()],
            ["part one", ASTRO],
        )
        self.assertEqual(self.read()["content"], "part one\n" + ASTRO)
        self.edit(C2, ASTRO + " edited")
        self.assertEqual(reason(self.read), "revision_changed")
        self.setUp()
        self.page(self.sections(immutable=True), self.markers() + [self.nav()], ["part one", ASTRO])
        self.assertEqual(reason(self.read), "revision_changed")  # immutable with no revision to hold: refused

    # all four together

    def test_one_mixed_document_with_an_edit_a_move_a_code_sample_and_a_migration_pin(self):
        sample = block("cd" * 16, ['```json\n{"schema": "not-a-manifest", "note": "reconstruction/v1"}\n```'], "code")
        k1, k2 = block(K1, ["kept one"]), block(K2, ["kept two"])
        m1, m2 = self.markers()
        kept2 = "kept two\n" + sample["lines"][0]
        segments = [
            {"type": "master", "start": 0, "end": 8, "sha256": sha("kept one"), "block_ids": [K1]},
            {"type": "child", "page_id": C1, "blocks": 1, "revision": (NOW - timedelta(hours=2)).isoformat()},
            {"type": "master", "start": 9, "end": 9 + len(kept2), "sha256": sha(kept2), "block_ids": [K2, "cd" * 16]},
            {"type": "child", "page_id": C2, "blocks": 1},
        ]
        self.page(
            segments,
            [k1, m1, k2, sample, m2, self.nav()],
            ["kept one", "part one", kept2, ASTRO],
            extra={"excluded_blocks": [], "arrangement": [0, 1, 2, 3]},
        )
        self.edit(C1, "part one, edited")  # a migration-pinned child edited
        self.relayout(
            block(K1, ["kept one, edited"], edited=LATER), k2, sample, m1, m2
        )  # kept text moved up, then edited
        out = self.read()
        self.assertEqual(
            out["content"], "kept one, edited\nkept two\n" + sample["lines"][0] + "\npart one, edited\n" + ASTRO
        )
        self.assertEqual((out["reconstruction"]["matches_original"], out["reconstruction"]["order"]), (False, "native"))

    # structure, consistency and cost

    def test_missing_unlisted_referenced_and_duplicate_sections(self):
        m1, m2 = self.markers()
        self.page(self.sections(), [m1, self.nav()], ["part one", ASTRO])
        self.assertEqual(reason(self.read), "section_missing")
        self.setUp()
        new_page = block(R.page_key(C3), [f"[child_page {C3} New]"], "child_page", made=LATER)
        self.page(self.sections(), [m1, m2, new_page, self.nav()], ["part one", ASTRO])
        self.assertEqual(reason(self.read), "unlisted_child")
        self.manifest["segments"].append({"type": "reference", "page_id": C3})
        self.publish()
        self.assertEqual(self.read()["content"], "part one\n" + ASTRO)  # a reference is recorded, not text
        self.manifest["segments"].append({"type": "child", "page_id": C1})
        self.publish()
        self.assertEqual(reason(self.read), "reconstruction_invalid")

    def test_old_unchanged_sections_are_not_stale_but_an_old_document_is(self):
        self.page(self.sections(), self.markers() + [self.nav()], ["part one", ASTRO])
        for pid in (C1, C2):
            self.pages[R.page_key(pid)] = {**self.pages[R.page_key(pid)], "modified": NOW - timedelta(days=200)}
        self.assertEqual(reason(self.read), "stale_source")
        self.edit(C2, ASTRO, NOW - timedelta(days=1))
        self.assertEqual(self.read()["content"], "part one\n" + ASTRO)

    def test_malformed_and_cyclic_manifests_are_refused(self):
        self.page(self.sections(), self.markers() + [self.nav()], ["part one", ASTRO])
        master = self.pages[R.page_key(MASTER)]
        self.pages[R.page_key(MASTER)] = {**master, "text": master["text"].replace('"code_points"', '"bytes"')}
        self.assertEqual(reason(self.read), "reconstruction_invalid")
        get = self.fetchers()["notion"]
        self.assertEqual(
            reason(R.live_text, master, get, S.SERIALIZER, NOW, (R.page_key(C1),) * 3), "reconstruction_invalid"
        )
        self.assertEqual(
            reason(R.live_text, master, get, S.SERIALIZER, NOW, (R.page_key(MASTER), R.page_key(C1))),
            "reconstruction_invalid",
        )

    def test_reader_refusals_pass_through_and_the_secret_gate_still_applies(self):
        self.page(self.sections(), self.markers() + [self.nav()], ["part one", ASTRO])
        for refusal in ("source_unavailable", "incomplete_source"):
            inner = self.fetchers()["notion"]

            def fetch(key, inner=inner, refusal=refusal):
                if key == R.page_key(C2):
                    raise S.LookupError_(refusal)
                return inner(key)

            self.assertEqual(
                reason(
                    S.read_source, {"source": "notion", "page_id": MASTER, "view": "logical"}, {"notion": fetch}, NOW
                ),
                refusal,
            )
        self.edit(C2, "token ghp_" + "a" * 36)
        self.assertEqual(reason(self.read), "output_has_secret")

    def test_paging_and_assembly_see_one_revision(self):
        self.page(self.sections(), self.markers() + [self.nav()], ["part one", ASTRO])
        first = self.read(max_chars=5)
        self.edit(C1, "part one, edited between pages")
        self.assertEqual(
            reason(self.read, offset=5, max_chars=5, expect_sha256=first["content_sha256"]), "revision_changed"
        )
        inner, seen = self.fetchers()["notion"], {"n": 0}

        def moving(key):
            got = inner(key)
            if key == R.page_key(C1):
                seen["n"] += 1
                if seen["n"] > 1:
                    return {**got, "modified": NOW}
            return got

        self.assertEqual(
            reason(S.read_source, {"source": "notion", "page_id": MASTER, "view": "logical"}, {"notion": moving}, NOW),
            "revision_changed",
        )

    def test_reads_and_hashing_are_bounded(self):
        self.mixed("batch")
        inner, calls, digests, real = self.fetchers()["notion"], {}, {"n": 0}, R._digest

        def count(key):
            calls[key] = calls.get(key, 0) + 1
            return inner(key)

        def digest(text):
            digests["n"] += 1
            return real(text)

        R._digest = digest
        try:
            S.read_source({"source": "notion", "page_id": MASTER, "view": "logical"}, {"notion": count}, NOW)
        finally:
            R._digest = real
        self.assertEqual((calls[R.page_key(C1)], calls[R.page_key(MASTER)]), (2, 2))
        self.assertLessEqual(digests["n"], 4)  # no search over the master: a constant number per read

    def test_a_historical_read_stays_the_strict_proof(self):
        self.page(self.sections(), self.markers() + [self.nav()], ["part one", ASTRO])
        self.edit(C1, "part one edited")
        self.assertEqual(reason(self.read, as_of_revision=MIGRATED), "reconstruction_mismatch")


if __name__ == "__main__":
    unittest.main()
