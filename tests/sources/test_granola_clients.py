import unittest
from unittest import mock

from lifeos.interview import granola_match
from lifeos.platform.notion.notion_adapter import NotionError
from lifeos.sources.interview import granola_auto as ga
from lifeos.sources.interview import granola_clients as gc
from tests.interview.support import UUID, envelope
from tests.sources.test_granola_auto import Catalog, go, oracle

AT = chr(64)
CLIENT_PERSON = "pat" + AT + gc.CLIENT_DOMAIN
OWN_PERSON = "jim" + AT + gc.OWN_DOMAIN
PERSONAL = "jim" + AT + "gmail.com"
OTHER_CO = "sam" + AT + "othercompany.example"
SECOND = "00000000-0000-0000-0000-000000001039"
THIRD = "00000000-0000-4000-8000-000000000009"


def meeting(title="Weekly sync", attendees=(), start="2026-10-13T17:30:00Z", mid=UUID):
    return {"id": mid, "start": start, "title": title, "attendees": list(attendees)}


def M(**kw):
    m = meeting(**kw)
    return granola_match.Meeting(m["id"], m["start"], m["title"], "", tuple(m["attendees"]))


class Route(unittest.TestCase):
    def test_a_client_attendee_makes_it_a_client_meeting_whoever_else_is_on_it(self):
        self.assertEqual(
            gc.route(M(attendees=[CLIENT_PERSON, OWN_PERSON, PERSONAL, OTHER_CO])), (gc.CLIENT, "ROUTE_CLIENT_ATTENDEE")
        )

    def test_only_our_own_people_make_it_internal_and_a_personal_mailbox_does_not_count_as_external(self):
        self.assertEqual(gc.route(M(attendees=[OWN_PERSON, PERSONAL])), (gc.INTERNAL, "ROUTE_INTERNAL_ATTENDEE"))

    def test_another_company_on_an_internal_call_is_not_guessed(self):
        self.assertEqual(gc.route(M(attendees=[OWN_PERSON, OTHER_CO])), (None, "ROUTE_OTHER_ATTENDEES"))

    def test_another_company_on_a_call_titled_for_us_is_ours_unless_the_client_is_named(self):
        self.assertEqual(
            gc.route(M(title="Bytalos Team Sync", attendees=[OWN_PERSON, OTHER_CO])),
            (gc.INTERNAL, "ROUTE_INTERNAL_TITLE_GUESTS"),
        )
        self.assertEqual(gc.route(M(title="Bytalos prep for TGP", attendees=[OWN_PERSON, OTHER_CO]))[0], None)

    def test_with_no_attendee_evidence_the_title_decides(self):
        self.assertEqual(gc.route(M(title="TGP discovery call"))[0], gc.CLIENT)
        self.assertEqual(gc.route(M(title="Bytalos product review"))[0], gc.INTERNAL)
        self.assertEqual(gc.route(M(title="Bytalos prep for TGP"))[1], "ROUTE_TITLE_AMBIGUOUS")
        self.assertEqual(gc.route(M(title="Lunch"))[1], "ROUTE_NONE")

    def test_attendees_win_over_the_title(self):
        self.assertEqual(gc.route(M(title="Bytalos internal", attendees=[CLIENT_PERSON]))[0], gc.CLIENT)


def _typed(props):
    out = {}
    for name, value in props.items():
        kind = next(iter(value))
        out[name] = {"type": kind, **value}
    return out


def _matches(row, flt):
    if "and" in flt:
        return all(_matches(row, f) for f in flt["and"])
    prop = row["properties"].get(flt["property"])
    if "rich_text" in flt:
        return gc._plain(prop) == flt["rich_text"]["equals"]
    cond = flt["select"]
    value = gc._plain(prop)
    return value == cond["equals"] if "equals" in cond else bool(value)


class Meetings:
    """The Meetings data source: rows with typed properties and block children, the calls granola_clients makes, and
    Jim's File as choices.
    """

    def __init__(self, schema_ok=True, drop_last=False, fail_append=False):
        self.rows, self.schema_ok, self.drop_last, self.fail_append, self.calls = (
            {},
            schema_ok,
            drop_last,
            fail_append,
            [],
        )

    def call(self, method, path, body=None):
        self.calls.append((method, path))
        if method == "GET" and path.startswith("/data_sources/"):
            props = {name: {"type": kind} for name, kind in gc.SCHEMA.items()}
            if not self.schema_ok:
                props.pop(gc.FILE_AS)
            return {"properties": props}
        if method == "POST" and path == "/pages":
            assert body["parent"] == {"type": "data_source_id", "data_source_id": gc.DATA_SOURCE}
            pid = f"row-{len(self.rows)}"
            self.rows[pid] = {
                "id": pid,
                "properties": _typed(body["properties"]),
                "children": [dict(b, id=f"b{i}") for i, b in enumerate(body.get("children", []))],
            }
            return {"id": pid}
        if method == "PATCH" and path.startswith("/pages/"):
            self.rows[path.split("/")[2]]["properties"].update(_typed(body["properties"]))
            return {}
        if method == "PATCH" and path.startswith("/blocks/") and not path.endswith("/children"):
            block = next(b for r in self.rows.values() for b in r["children"] if b["id"] == path.split("/")[2])
            block.update(body)
            return {}
        if method == "PATCH" and path.endswith("/children"):
            if self.fail_append:
                raise NotionError("NOTION_NETWORK")
            kids = self.rows[path.split("/")[2]]["children"]
            kids.extend(dict(b, id=f"b{len(kids) + i}") for i, b in enumerate(body["children"]))
            return {"results": []}
        if method == "GET" and "/children" in path:
            kids = self.rows[path.split("/")[2]]["children"]
            kids = kids[:-1] if self.drop_last and kids else kids
            return {"results": kids, "has_more": False, "next_cursor": None}
        raise AssertionError((method, path))

    def call_once(self, method, path, body=None, version=None):
        return self.call(method, path, body)

    def query_data_source(self, source_id, body):
        assert source_id == gc.DATA_SOURCE
        return {
            "results": [r for r in self.rows.values() if _matches(r, body["filter"])],
            "has_more": False,
            "next_cursor": None,
        }

    def choose(self, key, choice):
        row = next(r for r in self.rows.values() if gc._plain(r["properties"][gc.KEY]) == key)
        row["properties"][gc.FILE_AS] = {"type": "select", "select": {"name": choice}}
        return row

    def by_status(self, status):
        return [r for r in self.rows.values() if gc._plain(r["properties"][gc.STATUS]) == status]


class Write(unittest.TestCase):
    def test_a_meeting_becomes_one_filed_row_whose_page_holds_the_transcript(self):
        notion = Meetings()
        code, counts = gc.write(notion, gc.CLIENT, M(title="TGP kickoff"), "k1", envelope(), True)
        self.assertEqual((code, counts["readback_ok"]), ("TRANSCRIPT_WRITTEN", 1))
        row = next(iter(notion.rows.values()))
        p = row["properties"]
        self.assertEqual(
            (
                gc._plain(p[gc.TITLE]),
                gc._plain(p[gc.STATUS]),
                gc._plain(p[gc.FILED_TO]),
                gc._plain(p[gc.KEY]),
                p[gc.DATE]["date"]["start"],
                p[gc.LINES]["number"],
            ),
            ("2026-10-13 · TGP kickoff", "Filed", "TGP", "k1", "2026-10-13", 3),
        )

    def test_no_marker_line_shows_on_the_page_and_the_marker_is_read_back_from_its_hidden_link(self):
        notion = Meetings()
        gc.write(notion, gc.CLIENT, M(), "k1", envelope(), True)
        first = notion.rows["row-0"]["children"][0]
        self.assertEqual(gc.notion.text(first), "\u2060")
        self.assertTrue(gc.hidden.refs(first)[0].startswith("v7-transcript:1;accepted="))
        self.assertNotIn("v7-transcript", " ".join(gc.notion.text(b) for b in notion.rows["row-0"]["children"]))

    def test_a_page_written_with_the_visible_marker_is_upgraded_once_in_place_and_stays_filed(self):
        notion = Meetings()
        gc.write(notion, gc.CLIENT, M(), "k1", envelope(), True)
        marker = gc.hidden.refs(notion.rows["row-0"]["children"][0])[0]
        notion.rows["row-0"]["children"][0]["paragraph"] = {
            "rich_text": [{"type": "text", "text": {"content": marker}, "plain_text": marker}]
        }  # the page as it was written before
        self.assertEqual(gc.write(notion, gc.CLIENT, M(), "k1", envelope(), True)[0], "TRANSCRIPT_NOOP")
        self.assertTrue(gc.hidden.refs(notion.rows["row-0"]["children"][0]))
        before = len([c for c in notion.calls if c[0] == "PATCH"])
        self.assertEqual(gc.write(notion, gc.CLIENT, M(), "k1", envelope(), True)[0], "TRANSCRIPT_NOOP")
        self.assertEqual(len([c for c in notion.calls if c[0] == "PATCH"]), before)

    def test_a_replay_changes_nothing(self):
        notion = Meetings()
        gc.write(notion, gc.CLIENT, M(), "k1", envelope(), True)
        before = len([c for c in notion.calls if c[0] in ("POST", "PATCH")])
        code, _ = gc.write(notion, gc.CLIENT, M(), "k1", envelope(), True)
        self.assertEqual((code, len(notion.rows)), ("TRANSCRIPT_NOOP", 1))
        self.assertEqual(len([c for c in notion.calls if c[0] in ("POST", "PATCH")]), before)

    def test_an_unfiled_row_gets_its_transcript_on_the_same_page(self):
        notion = Meetings()
        self.assertEqual(gc.unfiled_row(notion, M(), "k1", True), "created")
        code, _ = gc.write(notion, gc.PERSONAL, M(), "k1", envelope(), True)
        self.assertEqual(
            (code, len(notion.rows), gc._plain(next(iter(notion.rows.values()))["properties"][gc.FILED_TO])),
            ("TRANSCRIPT_WRITTEN", 1, "Personal"),
        )

    def test_a_row_page_holding_something_that_is_not_ours_is_never_touched(self):
        notion = Meetings()
        gc.unfiled_row(notion, M(), "k1", True)
        notion.rows["row-0"]["children"] = [
            {
                "id": "x",
                "type": "paragraph",
                "paragraph": {
                    "rich_text": [
                        {"type": "text", "text": {"content": "Jim wrote this"}, "plain_text": "Jim wrote this"}
                    ]
                },
            }
        ]
        self.assertEqual(gc.write(notion, gc.CLIENT, M(), "k1", envelope(), True)[0], "CLIENT_PAGE_NOT_OURS")
        self.assertEqual(len(notion.rows["row-0"]["children"]), 1)

    def test_a_page_with_our_marker_but_not_the_whole_transcript_is_never_called_done(self):
        notion = Meetings()
        gc.write(notion, gc.CLIENT, M(), "k1", envelope(), True)
        notion.rows["row-0"]["children"].pop()
        self.assertEqual(gc.write(notion, gc.CLIENT, M(), "k1", envelope(), True)[0], "TRANSCRIPT_READBACK_MISMATCH")

    def test_not_live_plans_and_writes_nothing(self):
        notion = Meetings()
        self.assertEqual(gc.write(notion, gc.CLIENT, M(), "k1", envelope(), False)[0], "TRANSCRIPT_PLANNED")
        self.assertFalse([c for c in notion.calls if c[0] in ("POST", "PATCH")])

    def test_a_page_that_does_not_read_back_is_a_mismatch_and_stays_unfiled(self):
        notion = Meetings(drop_last=True)
        self.assertEqual(gc.write(notion, gc.CLIENT, M(), "k1", envelope(), True)[0], "TRANSCRIPT_READBACK_MISMATCH")
        self.assertEqual(len(notion.by_status("Filed")), 0)

    def test_a_failed_append_is_a_write_failure(self):
        notion = Meetings(fail_append=True)
        gc.unfiled_row(notion, M(), "k1", True)
        self.assertEqual(gc.write(notion, gc.CLIENT, M(), "k1", envelope(), True)[0], "TRANSCRIPT_WRITE_FAILED")

    def test_the_target_check_wants_the_columns_the_job_writes(self):
        self.assertEqual(gc.check(Meetings()), "target_ok")
        self.assertEqual(gc.check(Meetings(schema_ok=False)), "target_mismatch")

    def test_unfiled_rows_are_made_once_and_never_in_a_dry_run(self):
        notion = Meetings()
        self.assertEqual(gc.unfiled_row(notion, M(), "k1", False), "planned")
        self.assertEqual(
            (gc.unfiled_row(notion, M(), "k1", True), gc.unfiled_row(notion, M(), "k1", True)), ("created", "exists")
        )
        self.assertEqual(len(notion.rows), 1)


def run(meetings, notion, catalog=None, live=True, value="", limit=3, **kw):
    seen = []
    catalog = catalog or Catalog()
    from tests.sources import test_granola_auto as t

    with mock.patch.object(t, "ENV", {**t.ENV, "GRAN_UNMATCHED_TO": value}):
        out = go(
            oracle(meetings, sink=seen, **kw), notion, catalog, live=live, rounds=(), limit=limit, patch_meetings=False
        )
    return out, seen, catalog


def compact(notion, row_id, parts=2, damage=None, filler=0, counts=False):
    """The Meetings row as the block-native batch leaves it: marker and source kept, the transcript blocks in ordered child pages,
    a navigation note and a reconstruction manifest. `damage` may change the pieces before they are written."""
    import json

    from lifeos.platform.notion import block_batch as B

    row = notion.rows[row_id]
    blocks = row["children"]
    for block in blocks:
        for part in (block.get(block["type"]) or {}).get("rich_text") or []:
            part.setdefault("plain_text", (part.get("text") or {}).get("content", ""))
    lines = lambda items: [line for block in items for line in B._lines_of(block, lambda _: [])]
    kept, moved = blocks[:2], blocks[2:]
    size = -(-len(moved) // parts)
    chunks = [moved[at : at + size] for at in range(0, len(moved), size)]
    text = "\n".join(lines(blocks))
    end = len("\n".join(lines(kept)))
    manifest = {
        "schema": "reconstruction/v1",
        "serializer": "lifeos-plain/1",
        "unit": "code_points",
        "hash": "sha256",
        "join": "\n",
        "original": {"length": len(text), "sha256": B._digest(text)},
        "segments": [{"type": "master", "start": 0, "end": end, "sha256": B._digest("\n".join(lines(kept)))}]
        + [
            {"type": "child", "page_id": f"child{i}", **({"blocks": len(chunk)} if counts else {})}
            for i, chunk in enumerate(chunks)
        ],
    }
    pages = {}
    for i, chunk in enumerate(chunks):
        blank = {"type": "paragraph", "paragraph": {"rich_text": []}}
        pages[f"child{i}"] = [dict(blank, id=f"f{i}x{k}") for k in range(filler)] + [
            dict(b, id=f"c{i}x{n}") for n, b in enumerate(chunk)
        ]
    refs = [
        {"type": "child_page", "id": f"child{i}", "has_children": True, "child_page": {"title": f"0{i + 1}"}}
        for i in range(len(chunks))
    ]
    note = {
        "type": "paragraph",
        "id": "note1",
        "paragraph": {"rich_text": [{"type": "text", "text": {"content": B.NOTE}, "plain_text": B.NOTE}]},
    }
    code = {
        "type": "code",
        "id": "man1",
        "code": {
            "language": "json",
            "rich_text": [
                {"type": "text", "text": {"content": json.dumps(manifest)}, "plain_text": json.dumps(manifest)}
            ],
        },
    }
    state = {"pages": pages, "refs": refs, "note": note, "code": code, "manifest": manifest, "kept": kept}
    if damage:
        damage(state)
    row["children"] = state["kept"] + state["refs"] + [state["note"], state["code"]]
    for name, kids in state["pages"].items():
        notion.rows[name] = {"id": name, "properties": {}, "children": kids}
    return state


def written(key="k1"):
    notion = Meetings()
    gc.write(notion, gc.CLIENT, M(), key, envelope(), True)
    return notion


def writes(notion):
    return len([c for c in notion.calls if c[0] in ("POST", "PATCH")])


class Compacted(unittest.TestCase):
    """A meeting row whose transcript was moved into ordered child pages is still the writer's own filed row."""

    def test_a_replay_of_a_compacted_row_is_a_noop_that_writes_nothing(self):
        notion = written()
        compact(notion, "row-0")
        before = writes(notion)
        self.assertEqual(gc.write(notion, gc.CLIENT, M(), "k1", envelope(), True)[0], "TRANSCRIPT_NOOP")
        self.assertEqual(writes(notion), before)

    def test_the_readback_of_a_compacted_row_equals_the_readback_of_the_intact_row(self):
        notion = written()
        intact = gc._read_back(notion, "row-0")
        compact(notion, "row-0", parts=3)
        again = gc._read_back(notion, "row-0")
        self.assertEqual(again[:3], intact[:3])  # marker, transcript lines and the full block count
        self.assertEqual(again[3]["id"], intact[3]["id"])  # the first block is the page's own, kept in place

    def test_an_intact_unsplit_row_is_unchanged_and_still_filed_by_the_same_path(self):
        notion = written()
        self.assertEqual(gc.write(notion, gc.CLIENT, M(), "k1", envelope(), True)[0], "TRANSCRIPT_NOOP")

    def test_a_count_difference_is_never_waved_through(self):
        notion = written()

        def extra(state):  # a divider reads as no text, so the hash holds but the block count does not
            state["pages"]["child0"].append({"type": "divider", "id": "d1", "divider": {}})

        compact(notion, "row-0", damage=extra)
        before = writes(notion)
        self.assertEqual(gc.write(notion, gc.CLIENT, M(), "k1", envelope(), True)[0], "TRANSCRIPT_READBACK_MISMATCH")
        self.assertEqual(writes(notion), before)

    def test_every_broken_compaction_fails_closed_without_a_write(self):
        def lost_child(state):
            state["refs"].pop()

        def changed(state):
            block = state["pages"]["child0"][0]
            block["paragraph"]["rich_text"][0]["plain_text"] = "changed words"

        def bad_json(state):
            state["code"]["code"]["rich_text"][0]["plain_text"] = '{"schema": "reconstruction/v1", '

        def wrong_hash(state):
            import json

            state["manifest"]["original"]["sha256"] = "0" * 64
            text = json.dumps(state["manifest"])
            state["code"]["code"]["rich_text"][0]["plain_text"] = text

        def second_manifest(state):
            state["refs"].append(dict(state["code"], id="man2"))

        def foreign_kept_block(state):
            state["kept"].append(
                {
                    "type": "paragraph",
                    "id": "x1",
                    "paragraph": {"rich_text": [{"type": "text", "text": {"content": "extra"}, "plain_text": "extra"}]},
                }
            )

        for name, damage in (
            ("child missing", lost_child),
            ("changed transcript", changed),
            ("invalid manifest", bad_json),
            ("mismatched manifest", wrong_hash),
            ("two manifests", second_manifest),
            ("blocks the manifest does not account for", foreign_kept_block),
        ):
            with self.subTest(name):
                notion = written()
                compact(notion, "row-0", damage=damage)
                before = writes(notion)
                self.assertEqual(
                    gc.write(notion, gc.CLIENT, M(), "k1", envelope(), True)[0], "TRANSCRIPT_READBACK_MISMATCH"
                )
                self.assertEqual(writes(notion), before)

    def test_the_templates_one_blank_first_block_per_child_is_tolerated_and_nothing_more(self):
        for filler, counts, ok in ((1, False, True), (1, True, True), (2, False, False), (2, True, False)):
            with self.subTest(blank_blocks=filler, counts_recorded=counts):
                notion = written()
                intact = gc._read_back(notion, "row-0")
                compact(notion, "row-0", filler=filler, counts=counts)
                code = gc.write(notion, gc.CLIENT, M(), "k1", envelope(), True)[0]
                self.assertEqual(code, "TRANSCRIPT_NOOP" if ok else "TRANSCRIPT_READBACK_MISMATCH")
                if ok:
                    self.assertEqual(gc._read_back(notion, "row-0")[:3], intact[:3])

    def test_a_recorded_block_count_that_disagrees_is_a_mismatch(self):
        notion = written()

        def wrong(state):
            state["manifest"]["segments"][1]["blocks"] = 99
            import json

            text = json.dumps(state["manifest"])
            state["code"]["code"]["rich_text"][0]["plain_text"] = text

        compact(notion, "row-0", counts=True, damage=wrong)
        self.assertEqual(gc.write(notion, gc.CLIENT, M(), "k1", envelope(), True)[0], "TRANSCRIPT_READBACK_MISMATCH")

    def test_a_marker_that_is_not_this_transcripts_is_not_ours_even_when_the_manifest_is_valid(self):
        notion = written()
        compact(notion, "row-0")
        other = envelope(n=4)
        code = gc.write(notion, gc.CLIENT, M(), "k1", other, True)[0]
        self.assertIn(code, ("CLIENT_PAGE_NOT_OURS", "TRANSCRIPT_READBACK_MISMATCH"))
        self.assertNotEqual(code, "TRANSCRIPT_NOOP")

    def test_a_row_compacted_by_the_real_batch_reads_back_like_the_row_before(self):
        from lifeos.platform.notion import block_batch as B
        from tests.platform import test_block_batch as T

        f = T.make_notion()
        f.page(T.MASTER)
        marker = {
            "type": "paragraph",
            "paragraph": {"rich_text": [gc.hidden.run("v7-transcript:1;accepted=" + "a" * 64)]},
        }
        f.add(T.MASTER, marker)
        f.add(T.MASTER, T.para("Source: Granola transcript via LIFE OS (completeness not verified by the source)."))
        for n in range(30):
            f.add(T.MASTER, T.para(f"00:{n:02d}  You: line {n} " + "w" * 120))
        before = gc._read_back(f, T.MASTER)
        page = B.read_page(f, T.MASTER, B._titles({}))
        item = {
            "page_id": T.MASTER,
            "auto": {"max_chars": 1200},
            "expect_revision": page["revision"],
            "expect_sha256": page["sha256"],
        }
        done = B.run_batch(f, {"allow": [T.MASTER], "items": [item]}, apply=True, remove=True, make_page=f.make_page)[0]
        self.assertEqual(done["state"], "done")
        after = gc._read_back(f, T.MASTER)
        self.assertEqual(after[:3], before[:3])
        self.assertEqual(after[3]["id"], before[3]["id"])
        child = [i for i in f.kids[T.MASTER.replace("-", "")] if f.blocks[i]["type"] == "child_page"][0]
        first = f.kids[child.replace("-", "")][0]
        f.blocks[first]["paragraph"]["rich_text"][0]["plain_text"] = "tampered"
        with self.assertRaises(B.BatchError):
            gc._read_back(f, T.MASTER)


class Auto(unittest.TestCase):
    def test_a_client_titled_meeting_is_filed_on_a_row_catalogued_and_only_then_purged(self):
        notion = Meetings()
        out, seen, catalog = run([meeting(title="TGP discovery")], notion)
        c = out["counts"]
        self.assertEqual(
            (out["code"], c["client_routed"], c["carried"], c["purged"], c["unmatched"], c["failed"]),
            ("GRAN_AUTO_DONE", 1, 1, 1, 0, 0),
        )
        self.assertEqual([op for op, _ in seen], ["sync", "list", "show", "purge"])
        self.assertEqual([s[2] for s in catalog.saved], ["carried", "carried_purged"])
        self.assertEqual(len(notion.by_status("Filed")), 1)

    def test_a_meeting_nothing_can_place_waits_as_an_unfiled_row_and_stays_on_oracle(self):
        notion = Meetings()
        out, seen, catalog = run([meeting(title="Lunch")], notion)
        c = out["counts"]
        self.assertEqual(
            (c["carried"], c["unmatched"], c["unfiled_created"], c["unfiled_waiting"], c["left_on_oracle"]),
            (0, 1, 1, 1, 1),
        )
        self.assertEqual([op for op, _ in seen], ["sync", "list"])
        self.assertEqual((len(notion.by_status("Unfiled")), catalog.rows), (1, {}))
        again, _, _ = run([meeting(title="Lunch")], notion)
        self.assertEqual(
            (again["counts"]["unfiled_created"], again["counts"]["unfiled_exists"], len(notion.rows)), (0, 1, 1)
        )

    def test_an_unplaced_meeting_sends_one_agent_inbox_item_once_and_a_dry_run_sends_none(self):
        sent = []

        def deliver(item, environ=None):
            dup = any(i["key"] == item["key"] for i in sent)
            sent.append(item)
            return {"ok": True, **({"duplicate": 1} if dup else {"created": 1})}

        with mock.patch.object(ga.send_to_jim, "deliver", deliver):
            notion = Meetings()
            first, _, _ = run([meeting(title="Lunch")], notion)
            again, _, _ = run([meeting(title="Lunch")], notion)
            run([meeting(title="Lunch", mid=SECOND)], Meetings(), live=False)
        c1, c2 = first["counts"], again["counts"]
        self.assertEqual((c1["inbox_sent"], c2["inbox_exists"], c1["inbox_failed"]), (1, 1, 0))
        self.assertEqual(len(sent), 2)  # the dry run sent nothing
        self.assertTrue(sent[0]["key"].startswith("granola-unfiled-"))
        self.assertIn("File as", sent[0]["details"])
        self.assertIn("Lunch", sent[0]["subject"])

    def test_an_inbox_that_cannot_be_reached_is_counted_and_the_meeting_still_waits_unfiled(self):
        with mock.patch.object(ga.send_to_jim, "deliver", lambda item, environ=None: {"ok": False, "reason": "config_missing"}):
            notion = Meetings()
            out, _, _ = run([meeting(title="Lunch")], notion)
        self.assertEqual((out["counts"]["inbox_failed"], len(notion.by_status("Unfiled"))), (1, 1))

    def test_jims_choice_files_the_transcript_on_that_row_purges_and_closes_it(self):
        notion = Meetings()
        run([meeting(title="Lunch")], notion)
        notion.choose(ga.key_of(UUID), "Personal")
        out, seen, catalog = run([meeting(title="Lunch")], notion)
        c = out["counts"]
        self.assertEqual((c["triage_filed"], c["carried"], c["purged"], c["failed"], len(notion.rows)), (1, 1, 1, 0, 1))
        row = next(iter(notion.rows.values()))
        self.assertEqual(
            (gc._plain(row["properties"][gc.STATUS]), gc._plain(row["properties"][gc.FILED_TO])), ("Filed", "Personal")
        )
        self.assertEqual([s[2] for s in catalog.saved], ["carried", "carried_purged"])
        self.assertEqual(c["unfiled_waiting"], 0)

    def test_a_choice_of_tgp_or_bytalos_files_it_there(self):
        for choice in ("TGP", "Bytalos"):
            notion = Meetings()
            run([meeting(title="Lunch")], notion)
            notion.choose(ga.key_of(UUID), choice)
            run([meeting(title="Lunch")], notion)
            self.assertEqual(gc._plain(next(iter(notion.rows.values()))["properties"][gc.FILED_TO]), choice)

    def test_delete_removes_the_meeting_from_oracle_keeps_no_transcript_and_marks_the_row(self):
        notion = Meetings()
        run([meeting(title="Lunch")], notion)
        notion.choose(ga.key_of(UUID), "Delete")
        out, seen, catalog = run([meeting(title="Lunch")], notion)
        self.assertEqual(
            (out["counts"]["triage_deleted"], out["counts"]["carried"], [op for op, _ in seen if op == "purge"]),
            (1, 0, ["purge"]),
        )
        row = next(iter(notion.rows.values()))
        self.assertEqual((gc._plain(row["properties"][gc.STATUS]), row["children"]), ("Deleted", []))

    def test_delete_that_oracle_does_not_confirm_leaves_the_row_open(self):
        notion = Meetings()
        run([meeting(title="Lunch")], notion)
        notion.choose(ga.key_of(UUID), "Delete")
        out, _, _ = run([meeting(title="Lunch")], notion, scope="utterances")
        self.assertEqual(
            (out["counts"]["triage_deleted"], out["counts"]["why"].get("GRAN_PURGE_SCOPE_NOT_CONFIRMED")), (0, 1)
        )
        self.assertEqual(len(notion.by_status("Unfiled")), 1)

    def test_a_delete_in_a_dry_run_purges_nothing(self):
        notion = Meetings()
        run([meeting(title="Lunch")], notion)
        notion.choose(ga.key_of(UUID), "Delete")
        out, seen, _ = run([meeting(title="Lunch")], notion, live=False)
        self.assertEqual((out["counts"]["triage_delete_planned"], [op for op, _ in seen if op == "purge"]), (1, []))

    def test_an_interview_choice_waits_for_the_round_picker(self):
        notion = Meetings()
        run([meeting(title="Lunch")], notion)
        notion.choose(ga.key_of(UUID), "Interview")
        out, seen, _ = run([meeting(title="Lunch")], notion)
        self.assertEqual(
            (out["counts"]["triage_interview_later"], out["counts"]["carried"], "purge" in [op for op, _ in seen]),
            (1, 0, False),
        )

    def test_a_row_whose_meeting_is_gone_from_oracle_is_closed(self):
        notion = Meetings()
        run([meeting(title="Lunch"), meeting(title="Other", mid=SECOND, start="2026-10-14T17:30:00Z")], notion)
        notion.choose(ga.key_of(UUID), "TGP")
        out, _, _ = run([meeting(title="Other", mid=SECOND, start="2026-10-14T17:30:00Z")], notion)
        self.assertEqual(out["counts"]["triage_gone"], 1)
        self.assertEqual(len(notion.by_status("Deleted")), 1)

    def test_an_ambiguous_route_is_counted_and_waits_as_an_unfiled_row(self):
        notion = Meetings()
        out, _, _ = run([meeting(title="Bytalos prep for TGP")], notion)
        self.assertEqual(
            (
                out["counts"]["carried"],
                out["counts"]["unfiled_created"],
                out["counts"]["why"].get("ROUTE_TITLE_AMBIGUOUS"),
            ),
            (0, 1, 1),
        )

    def test_a_meetings_table_that_cannot_be_read_leaves_everything_on_oracle(self):
        notion = Meetings(schema_ok=False)
        out, seen, catalog = run(
            [meeting(title="TGP call"), meeting(title="Lunch", mid=SECOND, start="2026-10-14T17:30:00Z")], notion
        )
        c = out["counts"]
        self.assertEqual((c["carried"], c["left_on_oracle"], c["why"].get("GRAN_CLIENT_TARGET_NOT_OK")), (0, 2, 2))
        self.assertNotIn("show", [op for op, _ in seen])
        self.assertEqual((catalog.rows, notion.rows), ({}, {}))

    def test_a_dry_run_plans_rows_and_writes_nothing(self):
        notion = Meetings()
        out, seen, catalog = run(
            [meeting(title="TGP call"), meeting(title="Lunch", mid=SECOND, start="2026-10-14T17:30:00Z")],
            notion,
            live=False,
        )
        c = out["counts"]
        self.assertEqual((c["carried"], c["unfiled_planned"], catalog.saved, notion.rows), (0, 1, [], {}))
        self.assertNotIn("purge", [op for op, _ in seen])

    def test_decisions_and_client_meetings_share_the_per_run_cap(self):
        extra = [
            meeting(title="TGP call", mid=f"00000000-0000-4000-8000-00000000000{i}", start=f"2026-10-13T1{i}:00:00Z")
            for i in range(4)
        ]
        out, _, _ = run(extra, Meetings(), limit=2)
        self.assertEqual((out["counts"]["carried"], out["counts"]["why"].get("GRAN_AUTO_LATER_RUN")), (2, 2))

    def test_the_one_off_instruction_files_unmatched_meetings_as_asked(self):
        notion = Meetings()
        out, _, _ = run(
            [meeting(title="AI Update"), meeting(title="Lunch", mid=SECOND, start="2026-10-14T17:30:00Z")],
            notion,
            value="client",
        )
        c = out["counts"]
        self.assertEqual((c["client_by_instruction"], c["carried"], c["unmatched"]), (2, 2, 0))
        self.assertEqual({gc._plain(r["properties"][gc.FILED_TO]) for r in notion.rows.values()}, {"TGP"})

    def test_the_instruction_never_overrides_a_decision_the_rules_made(self):
        notion = Meetings()
        out, _, _ = run([meeting(title="Bytalos prep for TGP", mid=THIRD)], notion, value="internal")
        self.assertEqual((out["counts"]["carried"], out["counts"]["unfiled_created"]), (0, 1))

    def test_a_meeting_that_matches_a_round_still_goes_to_the_round(self):
        row = granola_match.Round(
            "round-page", "2026-10-13", "Becton Dickinson", "Senior Technical Program Manager", ""
        )
        called = mock.Mock(return_value=("TRANSCRIPT_WRITTEN", {}))
        with mock.patch.object(ga.granola_write, "write", called):
            out = go(
                oracle([meeting(title="Becton Dickinson TGP", attendees=[CLIENT_PERSON])]),
                Meetings(),
                Catalog(),
                rounds=(row,),
                patch_meetings=False,
            )
        self.assertEqual((out["counts"]["client_routed"], called.call_count), (0, 1))


if __name__ == "__main__":
    unittest.main()
