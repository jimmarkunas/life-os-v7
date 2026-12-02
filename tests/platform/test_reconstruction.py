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
K1, K2, K3 = ("k1" * 16, "k2" * 16, "k3" * 16)  # kept master blocks
NEW = "ne" * 16


class Live(unittest.TestCase):
    """view=logical as a live read: the current document of an edited page, anchored on block ids, never the original's hash."""

    def make(self, sections=None, kept=None, layout=None, transforms=None, upgraded=True, proof=True, pin=None):
        """A master with child sections C1, C2 (and kept blocks K1/K2 before C1 when `kept`), its manifest and pages.
        -> (pages, fetchers, original). `layout` replaces the master's physical block order (ids), for reorders and additions."""
        sections = sections or {C1: "part one", C2: ASTRO}
        kept = kept or {}
        segments, original_parts = [], []
        if kept:
            text = "\n".join(kept.values())
            segments.append({"type": "master", "start": 0, "end": len(text), "sha256": sha(text)})
            if upgraded:
                segments[-1]["block_ids"] = list(kept)
            original_parts.append(text)
        for pid, text in sections.items():
            seg = {"type": "child", "page_id": pid, "blocks": 1}
            if transforms and pid in transforms:
                seg["transforms"] = transforms[pid]
            if pin and pid == C2:
                seg["revision"] = pin
            segments.append(seg)
            original_parts.append(text)
        original = "\n".join(original_parts)
        manifest = manifest_for(original, segments, join="\n", serializer=S.SERIALIZER, with_original=proof)
        if upgraded:
            manifest["excluded_blocks"] = []
        self.manifest = manifest
        blocks = {k: (k, "paragraph", [v]) for k, v in kept.items()}
        for pid in sections:
            blocks[R.page_key(pid)] = marker(pid, "Section")
        blocks["nav"] = ("na" * 16, "paragraph", [R.NAV_NOTE])
        order = layout or list(blocks)
        top = [blocks[k] for k in order] + [("m" * 32, "code", [manifest_block(manifest)])]
        pages = {R.page_key(MASTER): page_of(MASTER, top, NOW - timedelta(days=200))}
        for pid, text in sections.items():
            pages[R.page_key(pid)] = page_of(pid, [(R.page_key(pid)[:30] + "aa", "paragraph", [text])])
        return pages, {"notion": lambda key: self.get(pages, key)}, original

    @staticmethod
    def get(pages, key):
        if key not in pages:
            raise S.LookupError_("unknown_source")
        return pages[key]

    def read(self, fetchers, **args):
        return S.read_source({"source": "notion", "page_id": MASTER, "view": "logical", **args}, fetchers, NOW)

    def edit(self, pages, key, text, when=None):
        pages[R.page_key(key)] = {
            **pages[R.page_key(key)],
            "text": text,
            "modified": when or NOW - timedelta(minutes=5),
        }

    def test_an_unchanged_document_matches_the_original(self):
        _, fetchers, original = self.make()
        out = self.read(fetchers)
        rec = out["reconstruction"]
        self.assertEqual(
            (out["content"], rec["matches_original"], rec["historical_proof"]), (original, True, "available")
        )

    def test_an_edited_child_with_nested_json_is_the_current_document_and_the_strict_proof_still_refuses(self):
        pages, fetchers, original = self.make()
        edited = ASTRO.replace("Libra", "Scorpio").replace("]}}", ', {"n": 3, "sign": "Sagittarius"}]}}')
        self.edit(pages, C2, edited)
        out = self.read(fetchers)
        self.assertEqual(out["content"], "part one\n" + edited)
        self.assertEqual((out["reconstruction"]["matches_original"], out["reconstruction"]["verified"]), (False, False))
        self.assertEqual(out["reconstruction"]["original_sha256"], sha(original))
        self.assertEqual(out["revision"]["document_last_edited_time"], (NOW - timedelta(minutes=5)).isoformat())
        with self.assertRaises(R.ReconstructionError) as caught:
            R.logical_text(
                pages[R.page_key(MASTER)]["text"], fetchers["notion"], S.SERIALIZER, NOW, timedelta(days=365)
            )
        self.assertEqual(caught.exception.reason, "reconstruction_mismatch")

    def test_added_and_deleted_content_inside_a_section_is_read_as_it_is_now(self):
        for text in ("part one\nan added line", "part"):
            pages, fetchers, _ = self.make()
            self.edit(pages, C1, text)
            self.assertEqual(self.read(fetchers)["content"], text + "\n" + ASTRO)

    def test_reordered_sections_read_in_their_current_order(self):
        pages, fetchers, _ = self.make(layout=[R.page_key(C2), R.page_key(C1), "nav"])
        out = self.read(fetchers)
        self.assertEqual(out["content"], ASTRO + "\npart one")
        self.assertEqual(out["reconstruction"]["matches_original"], False)

    def test_sections_moved_around_kept_text_are_refused_not_guessed(self):
        kept = {K1: "kept intro"}
        _, fetchers, _ = self.make(kept=kept, layout=[K1, R.page_key(C2), R.page_key(C1), "nav"])
        self.assertEqual(reason(self.read, fetchers), "section_order_changed")

    def test_a_link_someone_adds_is_kept_and_migration_repairs_only_decide_the_proof(self):
        repaired = "write to a@example.com"
        artifact = "write to [a@example.com](mailto:a@example.com)"  # the editor's own link, repaired at migration
        steps = {C1: [{"id": "mailto_self_link", "count": 1}]}
        pages, fetchers, original = self.make(sections={C1: repaired, C2: ASTRO}, transforms=steps)
        self.edit(pages, C1, artifact, NOW - timedelta(hours=2))
        out = self.read(fetchers)
        self.assertEqual(out["content"], artifact + "\n" + ASTRO)  # the text as it is: nothing rewritten
        self.assertEqual(
            out["reconstruction"]["matches_original"], True
        )  # the recorded repair still proves it migrated
        added = artifact + "\nand [b@example.com](mailto:b@example.com)"  # a self-link written after migration
        self.edit(pages, C1, added)
        out = self.read(fetchers)
        self.assertIn("[b@example.com](mailto:b@example.com)", out["content"])
        self.assertEqual(out["reconstruction"]["matches_original"], False)

    def test_no_original_hash_is_a_current_document_without_historical_proof(self):
        _, fetchers, original = self.make(proof=False)
        out = self.read(fetchers)
        rec = out["reconstruction"]
        self.assertEqual((out["content"], rec["verified"], rec["matches_original"]), (original, False, None))
        self.assertEqual(rec["historical_proof"], "unavailable")
        pinned = (NOW - timedelta(days=200)).isoformat()
        self.assertEqual(reason(self.read, fetchers, as_of_revision=pinned), "reconstruction_unverified")

    def test_anchored_kept_text_can_be_edited_added_to_reordered_and_removed(self):
        kept = {K1: "kept one", K2: "kept two"}
        base = [K1, K2, R.page_key(C1), R.page_key(C2), "na" * 16]
        pages, fetchers, original = self.make(kept=kept)
        self.assertEqual(self.read(fetchers)["content"], original)
        master = pages[R.page_key(MASTER)]

        def relayout(top):
            pages[R.page_key(MASTER)] = {**master, "top": top, "text": "\n".join(l for b in top for l in b["lines"])}

        by = {b["id"]: b for b in master["top"]}
        relayout([{**by[K1], "lines": ["kept one, edited"]}] + [by[k] for k in base[1:]] + [master["top"][-1]])
        self.assertEqual(self.read(fetchers)["content"].split("\n")[:2], ["kept one, edited", "kept two"])
        added = {"id": NEW, "type": "paragraph", "lines": ["new kept line"]}
        relayout([by[K1], added, by[K2]] + [by[k] for k in base[2:]] + [master["top"][-1]])
        self.assertEqual(self.read(fetchers)["content"].split("\n")[:3], ["kept one", "new kept line", "kept two"])
        relayout([by[K2], by[K1]] + [by[k] for k in base[2:]] + [master["top"][-1]])
        self.assertEqual(self.read(fetchers)["content"].split("\n")[:2], ["kept two", "kept one"])
        relayout([by[K2]] + [by[k] for k in base[2:]] + [master["top"][-1]])
        self.assertEqual(self.read(fetchers)["content"].split("\n")[0], "kept two")
        relayout([by[k] for k in base[:3]] + [added] + [by[k] for k in base[3:]] + [master["top"][-1]])
        self.assertEqual(reason(self.read, fetchers), "live_layout_ambiguous")  # text after a section has no fragment

    def test_a_v1_master_is_anchored_once_while_unchanged_and_refused_once_edited(self):
        kept = {K1: "kept one", K2: "kept two"}
        pages, fetchers, original = self.make(kept=kept, upgraded=False)
        out = self.read(fetchers)
        self.assertEqual((out["content"], out["reconstruction"]["anchors"]), (original, "derived"))
        master = pages[R.page_key(MASTER)]
        top = [{**b, "lines": ["kept one, edited"]} if b["id"] == K1 else b for b in master["top"]]
        pages[R.page_key(MASTER)] = {**master, "top": top, "text": "\n".join(l for b in top for l in b["lines"])}
        self.assertEqual(reason(self.read, fetchers), "needs_anchor_upgrade")  # the one-time legacy exception
        manifest, body = R._manifest_block(master["text"])
        upgraded = R.anchor_manifest(manifest, master["top"], body)  # run once, before the edit, by the page owner
        self.assertEqual([s.get("block_ids") for s in upgraded["segments"]], [[K1, K2], None, None])
        self.assertEqual(upgraded["excluded_blocks"], ["na" * 16])
        top = [
            {**b, "lines": [manifest_block(upgraded)]} if b["type"] == "code" else b
            for b in pages[R.page_key(MASTER)]["top"]
        ]
        pages[R.page_key(MASTER)] = {**master, "top": top, "text": "\n".join(l for b in top for l in b["lines"])}
        self.assertEqual(self.read(fetchers)["content"].split("\n")[0], "kept one, edited")

    def test_an_older_master_with_its_own_lines_needs_the_one_time_upgrade(self):
        pages, fetchers, original = self.make(upgraded=False)
        master = pages[R.page_key(MASTER)]
        top = [{"id": "in" * 16, "type": "paragraph", "lines": ["intro written at migration"]}] + master["top"]
        pages[R.page_key(MASTER)] = {**master, "top": top, "text": "\n".join(l for b in top for l in b["lines"])}
        self.assertEqual(reason(self.read, fetchers), "needs_anchor_upgrade")
        manifest, body = R._manifest_block(pages[R.page_key(MASTER)]["text"])
        upgraded = R.anchor_manifest(manifest, top, body)
        self.assertIn("in" * 16, upgraded["excluded_blocks"])
        top = [{**b, "lines": [manifest_block(upgraded)]} if b["type"] == "code" else b for b in top]
        pages[R.page_key(MASTER)] = {**master, "top": top, "text": "\n".join(l for b in top for l in b["lines"])}
        self.assertEqual(self.read(fetchers)["content"], original)  # the recorded intro stays out, as it was

    def test_a_fragment_that_splits_a_block_or_an_unserializable_master_is_never_anchored(self):
        top = [{"id": K1, "type": "paragraph", "lines": ["kept one"]}]
        manifest = {"segments": [{"type": "master", "start": 0, "end": 4, "sha256": sha("kept")}]}
        for body in ("kept one", "something else"):
            with self.assertRaises(R.ReconstructionError) as caught:
                R.anchor_manifest(manifest, top, body)
            self.assertEqual(caught.exception.reason, "needs_anchor_upgrade")

    def test_missing_unlisted_referenced_and_duplicate_sections(self):
        pages, fetchers, _ = self.make(layout=[R.page_key(C1), "nav"])
        self.assertEqual(reason(self.read, fetchers), "section_missing")
        pages, fetchers, _ = self.make()
        master = pages[R.page_key(MASTER)]
        top = master["top"][:-1] + [{"id": R.page_key(C3), "type": "child_page", "lines": [f"[child_page {C3} New]"]}]
        top += master["top"][-1:]
        pages[R.page_key(MASTER)] = {**master, "top": top, "text": "\n".join(l for b in top for l in b["lines"])}
        self.assertEqual(reason(self.read, fetchers), "unlisted_child")  # never silently left out or taken in
        self.manifest["segments"].append({"type": "reference", "page_id": C3})
        top = [{**b, "lines": [manifest_block(self.manifest)]} if b["type"] == "code" else b for b in top]
        pages[R.page_key(MASTER)] = {**master, "top": top, "text": "\n".join(l for b in top for l in b["lines"])}
        self.assertEqual(self.read(fetchers)["content"], "part one\n" + ASTRO)  # a reference is recorded, not text
        self.manifest["segments"].append({"type": "child", "page_id": C1})
        top = [{**b, "lines": [manifest_block(self.manifest)]} if b["type"] == "code" else b for b in top]
        pages[R.page_key(MASTER)] = {**master, "top": top, "text": "\n".join(l for b in top for l in b["lines"])}
        self.assertEqual(reason(self.read, fetchers), "reconstruction_invalid")

    def test_old_unchanged_sections_are_not_stale_but_an_old_document_is(self):
        pages, fetchers, _ = self.make()
        for key in (C1, C2):
            pages[R.page_key(key)] = {**pages[R.page_key(key)], "modified": NOW - timedelta(days=200)}
        self.assertEqual(reason(self.read, fetchers), "stale_source")
        self.edit(pages, C2, ASTRO, NOW - timedelta(days=1))
        self.assertEqual(self.read(fetchers)["content"], "part one\n" + ASTRO)

    def test_a_pinned_child_is_immutable_and_malformed_or_cyclic_manifests_are_refused(self):
        pages, fetchers, _ = self.make(pin=(NOW - timedelta(hours=2)).isoformat())
        self.assertTrue(self.read(fetchers)["reconstruction"]["matches_original"])
        self.edit(pages, C2, ASTRO, NOW - timedelta(minutes=1))
        self.assertEqual(reason(self.read, fetchers), "revision_changed")
        pages, fetchers, _ = self.make()
        master = pages[R.page_key(MASTER)]
        broken = master["text"].replace('"unit": "code_points"', '"unit": "bytes"')
        pages[R.page_key(MASTER)] = {**master, "text": broken}
        self.assertEqual(reason(self.read, fetchers), "reconstruction_invalid")
        self.assertEqual(
            reason(R.live_text, master, fetchers["notion"], S.SERIALIZER, NOW, (R.page_key(C1),) * 3),
            "reconstruction_invalid",
        )
        self.assertEqual(
            reason(R.live_text, master, fetchers["notion"], S.SERIALIZER, NOW, (R.page_key(MASTER), R.page_key(C1))),
            "reconstruction_invalid",
        )

    def test_reader_refusals_pass_through_and_the_secret_gate_still_applies(self):
        for refusal in ("source_unavailable", "incomplete_source"):  # access denied, block budget spent
            pages, fetchers, _ = self.make()

            def fetch(key, pages=pages, refusal=refusal):
                if key == R.page_key(C2):
                    raise S.LookupError_(refusal)
                return self.get(pages, key)

            self.assertEqual(reason(self.read, {"notion": fetch}), refusal)
        pages, fetchers, _ = self.make()
        self.edit(pages, C2, "token ghp_" + "a" * 36)
        self.assertEqual(reason(self.read, fetchers), "output_has_secret")

    def test_paging_and_assembly_see_one_revision(self):
        pages, fetchers, _ = self.make()
        first = self.read(fetchers, max_chars=5)
        self.edit(pages, C1, "part one, edited between pages")
        self.assertEqual(
            reason(self.read, fetchers, offset=5, max_chars=5, expect_sha256=first["content_sha256"]),
            "revision_changed",
        )
        pages, _, _ = self.make()
        seen = {"n": 0}

        def moving(key):
            got = self.get(pages, key)
            if key == R.page_key(C1):
                seen["n"] += 1
                if seen["n"] > 1:
                    return {**got, "modified": NOW}
            return got

        self.assertEqual(reason(self.read, {"notion": moving}), "revision_changed")

    def test_reads_and_hashing_are_bounded(self):
        pages, _, _ = self.make(kept={K1: "kept one"})
        calls, digests, real = {}, {"n": 0}, R._digest

        def count(key):
            calls[key] = calls.get(key, 0) + 1
            return self.get(pages, key)

        def digest(text):
            digests["n"] += 1
            return real(text)

        R._digest = digest
        try:
            self.read({"notion": count})
        finally:
            R._digest = real
        self.assertEqual(calls[R.page_key(C1)], 2)  # one read to assemble, one revision check
        self.assertEqual(calls[R.page_key(MASTER)], 2)
        self.assertLessEqual(digests["n"], 4)  # no hash sweep over the master: a constant number per read

    def test_a_historical_read_stays_the_strict_proof(self):
        pages, fetchers, _ = self.make()
        self.edit(pages, C1, "part one edited")
        self.assertEqual(
            reason(self.read, fetchers, as_of_revision=(NOW - timedelta(days=200)).isoformat()),
            "reconstruction_mismatch",
        )


if __name__ == "__main__":
    unittest.main()
