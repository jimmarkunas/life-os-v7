from tests.physmail.test_physmail import *  # noqa: F403,F405
from tests.jobs.test_tick import *  # noqa: F403,F405


class StageTests(unittest.TestCase):
    def setUp(self):
        self.store = FakeStore()
        use_store(self, self.store, stage)

    def run_stage(self, messages=(), live=True, env=None, **kw):
        gmail = kw.pop("gmail", None) or make_gmail(messages)
        counts = stage.run(
            1000,
            live,
            environ=env if env is not None else {"PHYSICAL_MAIL_ANCHOR": "11"},
            gmail=gmail,
            connection=object(),
            now=NOW,
        )
        return counts, gmail

    def test_first_run_needs_the_anchor_then_replays_from_the_anchor_date_and_saves_with_read_back(self):
        counts, gmail = self.run_stage([mail("n1", "New Mail (3)"), actions("a1", "Mail #4801 scanned")])
        self.assertEqual(
            (
                counts["listed"],
                counts["arrivals_new"],
                counts["actions_new"],
                counts["saved"],
                counts["state_unidentified"],
            ),
            (2, 1, 1, 1, 13),
        )
        after = int(state.ANCHOR_AT.timestamp())
        self.assertEqual(gmail.queries, [(f"(from:{events.DOMAIN} OR from:{events.FEDEX_SENDER}) after:{after}", 1000)])
        self.assertEqual(
            (self.store.saves, self.store.row["anchor_count"], self.store.row["accepted_at"]), (1, 11, NOW.isoformat())
        )

    def test_without_state_or_anchor_nothing_is_saved_and_the_failure_is_a_fixed_code(self):
        with self.assertRaises(stage.PhysMailError) as caught:
            self.run_stage([mail("n1", "New Mail (3)")], env={})
        self.assertEqual(str(caught.exception), "PHYSMAIL_NO_STATE")
        self.assertEqual(self.store.saves, 0)

    def test_dry_run_saves_nothing_and_a_second_run_continues_from_the_stored_row_with_an_overlap(self):
        counts, _ = self.run_stage([mail("n1", "New Mail (3)")], live=False)
        self.assertEqual((counts["saved"], self.store.saves), (0, 0))
        self.run_stage([mail("n1", "New Mail (3)")])
        again = make_gmail([mail("n1", "New Mail (3)")])
        counts, _ = self.run_stage(env={}, gmail=again)
        self.assertEqual((counts["arrivals_new"], counts["saved"]), (0, 1))
        floor = max(NOW - stage.OVERLAP, state.ANCHOR_AT)  # the overlap never reaches back before the anchor
        self.assertEqual(
            again.queries[0][0], f"(from:{events.DOMAIN} OR from:{events.FEDEX_SENDER}) after:{int(floor.timestamp())}"
        )

    def test_an_incomplete_listing_or_an_unreadable_message_fails_closed_and_changes_nothing(self):
        self.run_stage([mail("n1", "New Mail (3)")])
        before = copy.deepcopy(self.store.row)
        for gmail in (
            make_gmail([mail("n2", "New Mail (1)")], list_error="GMAIL_LIST_LIMIT_EXCEEDED"),
            make_gmail([mail("n2", "New Mail (1)")], read_error="n2"),
        ):
            with self.assertRaises(stage.PhysMailError):
                self.run_stage(env={}, gmail=gmail)
        self.assertEqual(self.store.row, before)

    def test_a_gmail_failure_names_its_status_and_reason_never_the_url_or_message(self):
        http = GmailError("GET https://gmail.googleapis.com/gmail/v1/users/me -> HTTP 429 rateLimitExceeded")
        self.assertEqual(error_code(http), "HTTP_429_RATELIMITEXCEEDED")
        self.assertEqual(
            error_code(GmailError("GET https://gmail.googleapis.com/gmail/v1/users/me -> HTTP 404 ")), "HTTP_404"
        )
        self.assertEqual(error_code(GmailError("GMAIL_MESSAGE_INCOMPLETE")), "GMAIL_MESSAGE_INCOMPLETE")
        self.assertEqual(error_code(GmailError("GET https://gmail.googleapis.com/x -> timeout")), "GMAIL_ERROR")
        self.run_stage([mail("n1", "New Mail (3)")])
        with self.assertRaises(stage.PhysMailError) as caught:
            self.run_stage(env={}, gmail=make_gmail([mail("n2", "New Mail (1)")], read_error="n2"))
        self.assertEqual(str(caught.exception), "PHYSMAIL_GMAIL_READ_FAILED_GMAIL_MESSAGE_INCOMPLETE")

    def test_a_new_arrival_notice_pushes_to_the_phone_once_with_counts_only(self):
        pushed = []
        with mock.patch(
            "lifeos.platform.alerts.ntfy",
            lambda topic, title, body, severity, post=None, channels=None: pushed.append((topic, title, body)) or True,
        ):
            env = {"PHYSICAL_MAIL_ANCHOR": "11", "NTFY_TOPIC": "t"}
            counts, _ = self.run_stage([mail("n1", "New Mail (3)")], env=env)
            self.assertEqual(
                (counts["notified"], pushed), (True, [("t", "LIFE OS Physical Mail", "3 new mail items received")])
            )
            self.run_stage(
                [mail("n1", "New Mail (3)")], env={"NTFY_TOPIC": "t"}
            )  # the same notice again: no second push
            self.run_stage(
                [actions("a1", "Mail #4801 scanned")], env={"NTFY_TOPIC": "t"}
            )  # an action notice is not a received alert
            self.assertEqual(len(pushed), 1)
            self.run_stage([mail("n2", "New Mail (1)")], env={"NTFY_TOPIC": "t"}, live=False)  # a dry run never pushes
            self.assertEqual(len(pushed), 1)
            self.run_stage([mail("n3", "New Mail (1)")], env={"NTFY_TOPIC": "t"})
            self.assertEqual(pushed[-1][2], "1 new mail item received")
        self.assertNotIn("4801", str(pushed))

    def test_review_evidence_reaches_the_state_not_a_guess(self):
        counts, _ = self.run_stage([actions("r1", "Mail #4801 opened")])
        self.assertEqual((counts["review_new"], counts["state_review"], counts["state_opened"]), (1, 1, 0))

    def test_the_package_never_modifies_labels_or_read_state(self):
        for path in pathlib.Path(stage.__file__).parent.glob("*.py"):
            text = path.read_text()
            for forbidden in (
                "apply_amazon",
                "relabel",
                "batchModify",
                "/modify",
                "label_id",
                "addLabelIds",
                "removeLabelIds",
            ):
                self.assertNotIn(forbidden, text, f"{path.name}: {forbidden}")


class CardRunTests(unittest.TestCase):
    def setUp(self):
        st, _ = state.apply(state.new_state(11, NOW), [events.extract(actions("a1", "Mail #4801 scanned"))], NOW)
        st["accepted_at"] = NOW.isoformat()
        self.store = FakeStore(st)
        use_store(self, self.store, card)

    def go(self, notion=None, live=True, env=None):
        notion = notion or MailRegions()
        return notion, card.run(0, live, environ={**ENV, **(env or {})}, connection=object(), client=notion, now=NOW)

    def test_live_write_replaces_only_the_old_text_keeps_the_non_text_block_and_every_other_region(self):
        notion = MailRegions()
        before = {
            k: notion.full_tree(k)
            for k in ("jira-callout", "calendar-callout", "bills-callout", "amazon-callout", "attention-callout")
        }
        _, counts = self.go(notion)
        kids = notion.children["mail-callout"]
        self.assertEqual(
            report_region.plain(kids[0]), "Mail Alerts (10/6 · 10:00 AM CT)"
        )  # the stamp is in the heading
        self.assertTrue(report_region.plain(kids[1]).startswith("11 waiting"))
        self.assertEqual(kids[-1]["id"], "mail-table-old")
        self.assertEqual(kids[1]["id"], "mail-status-old")
        self.assertEqual([m for m, _ in notion.log if m == "DELETE"], [])
        self.assertEqual({k: notion.full_tree(k) for k in before}, before)
        self.assertEqual(counts["status"], "fresh")

    def test_dry_run_and_missing_config_write_nothing(self):
        notion, counts = self.go(live=False)
        self.assertEqual([m for m, _ in notion.log if m in ("APPEND", "DELETE", "PATCH")], [])
        self.assertEqual(counts["blocks_written"], 0)
        self.assertEqual(
            card.run(0, True, environ={}, connection=object(), client=MailRegions())["status"], "not_configured"
        )

    def test_a_failed_ingest_writes_the_degraded_line_with_the_last_accepted_state(self):
        notion, counts = self.go(env={"MAIL_SYNC_OUTCOME": "failure"})
        self.assertEqual(
            report_region.plain(notion.children["mail-callout"][0]), "Mail Alerts (DEGRADED at 10/6 · 10:00 AM CT)"
        )
        self.assertTrue(report_region.plain(notion.children["mail-callout"][1]).startswith("Physical Mail sync failed"))
        self.assertEqual(counts["status"], "degraded")

    def test_wrong_target_or_missing_protected_ids_refuse_before_any_write(self):
        for env, code in (
            ({"MAIL_ALERTS_CARD_BLOCK_ID": "bills-callout"}, "MAILALERTS_CARD_NOT_OWNED"),
            ({"MAIL_ALERTS_CARD_BLOCK_ID": "amazon-callout"}, "MAILALERTS_CARD_NOT_OWNED"),
            ({"JIRA_CARD_BLOCK_ID": ""}, "MAILALERTS_PROTECTED_REGION_UNAVAILABLE"),
        ):
            notion = MailRegions()
            with self.assertRaises(card.CardError) as caught:
                self.go(notion, env=env)
            self.assertEqual(str(caught.exception), code)
            self.assertEqual([m for m, _ in notion.log if m in ("APPEND", "DELETE")], [])

    def test_another_cards_write_during_ours_no_longer_fails_the_run(self):
        """the other regions are not compared before and after our write any more, so another card writing at the same
        time cannot fail this one.
        """
        for op in ("PATCH", "APPEND"):  # the in-place rewrite, then the extra lines
            for region in ("calendar-callout", "jira-callout", "bills-callout"):
                self.go(MailRegions(change_on=op, change_region=region))

    def test_a_write_into_another_cards_block_is_refused_before_it_is_sent(self):
        """mutation proof: a writer aimed at Jira's callout fails with the out-of-scope code and Jira's block stays as it
        was.
        """
        notion = MailRegions()
        foreign = notion.children["jira-callout"][0]["id"]
        before = notion.full_tree("jira-callout")

        def buggy_writer(client, block_id, title, module, blocks, existing, kept, old_text, intact, fail, shown=None):
            try:
                client.call(
                    "PATCH",
                    f"/blocks/{foreign}",
                    {"heading_2": {"rich_text": [{"type": "text", "text": {"content": "overwritten"}}]}},
                )
            finally:
                intact()
            return 0

        with mock.patch.object(report_region, "_write_in_place", buggy_writer):
            with self.assertRaises(card.CardError) as caught:
                self.go(notion)
        self.assertEqual(str(caught.exception), "MAILALERTS_WRITE_OUT_OF_SCOPE")
        self.assertEqual(notion.full_tree("jira-callout"), before)

    def test_the_card_never_reads_the_source_or_writes_state(self):
        text = inspect.getsource(card)
        for forbidden in ("Gmail", "save_verified", "STORE.save", "list_ids", "message_record"):
            self.assertNotIn(forbidden, text)


class ItemLevelTests(unittest.TestCase):
    def lines(self, st, now=NOW, sync_failed=False):
        blocks, counts = card.render(st, now, sync_failed)
        return [report_region.plain(b) for b in blocks], blocks, counts

    def full(self):
        return piece_state(
            [
                events.extract(mail(mid, subject, "\n".join(f"Mail #{n}: {v}" for n, v in body), at))
                for mid, subject, body, at in [
                    (
                        "c1",
                        "Completed Action Requests",
                        [(n, "Scan completed") for n in SCANNED] + [(n, "Recycle completed") for n in RECYCLED],
                        "2026-10-19T15:00:00+00:00",
                    ),
                    ("c2", "Completed Action Requests", [(SHREDDED, "Shred completed")], "2026-10-19T16:00:00+00:00"),
                    (
                        "c3",
                        "Completed Action Requests",
                        [(FORWARDED, "Forward completed")],
                        "2026-10-20T15:00:00+00:00",
                    ),
                ]
            ]
        )

    def test_the_expected_reconciliation_and_ten_individual_lines(self):
        st = self.full()
        facts = state.summary(st, NOW)
        self.assertEqual(
            (
                facts["identified"],
                facts["opened"],
                facts["done"],
                facts["waiting_tracking"],
                facts["unidentified"],
                facts["review"],
            ),
            (21, 9, 11, 1, 0, 0),
        )
        text, blocks, counts = self.lines(st)
        self.assertEqual(text[0], "10 waiting · 0 need review")
        items = [t for t in text if t.startswith("#")]
        self.assertEqual(len(items), 10)
        self.assertEqual(
            [t.split(" ")[0] for t in items], [f"#{FORWARDED}"] + [f"#{n}" for n in sorted(SCANNED, reverse=True)]
        )  # forwarded first, then newest number first
        self.assertTrue(
            all(b["type"] == "bulleted_list_item" for b in blocks if report_region.plain(b).startswith("#"))
        )
        self.assertEqual(items[1], f"#{SCANNED[-1]}  ·  scanned Oct 19")
        self.assertEqual(counts["listed"], 10)
        self.assertEqual(
            [t for t in text if t[:1] in "🚚📥"],
            [
                "🚚 Forwarded — not delivered until tracking says so (1)",
                "📥 Scanned — decide: forward, shred or recycle (9)",
            ],
        )  # the shared next action is said once per group
        self.assertEqual(text[-1], "Last 7 days: 10 recycled, 1 shredded")  # history sits last, muted

    def test_a_piece_moves_through_scan_forward_and_disposal_as_evidence_arrives(self):
        e = lambda mid, line, at: events.extract(mail(mid, "Completed Action Requests", line, at))
        st = piece_state([e("a", f"Mail #{SCANNED[0]}: Scan completed", "2026-10-05T10:00:00+00:00")])
        self.assertIn(f"#{SCANNED[0]}  ·  scanned Oct 5", self.lines(st)[0])
        st, _ = state.apply(st, [e("b", f"Mail #{SCANNED[0]}: Forward completed", "2026-10-06T10:00:00+00:00")], NOW)
        self.assertTrue(
            any(
                t.startswith(f"#{SCANNED[0]}  ·  forwarded Oct 6  ·  ⚠ Tracking unavailable") for t in self.lines(st)[0]
            )
        )
        st, _ = state.apply(st, [e("c", f"Mail #{SCANNED[0]}: Recycle completed", "2026-10-07T10:00:00+00:00")], NOW)
        self.assertTrue(any(t.startswith(f"#{SCANNED[0]}  ·  last notice") for t in self.lines(st)[0]))
        other = piece_state(
            [
                e("d", f"Mail #{SCANNED[1]}: Scan completed", "2026-10-05T10:00:00+00:00"),
                e("e", f"Mail #{SCANNED[1]}: Recycle completed", "2026-10-06T10:00:00+00:00"),
            ]
        )
        self.assertFalse(any(t.startswith("#") for t in self.lines(other)[0]))
        self.assertIn("Last 7 days: 1 recycled", " ".join(self.lines(other)[0]))

    def test_tracking_is_flagged_when_absent_and_shown_with_its_own_evidence_when_present(self):
        st = self.full()
        text, blocks, _ = self.lines(st)
        flagged = next(t for t in text if t.startswith(f"#{FORWARDED}"))
        self.assertIn("Tracking unavailable — obtain from provider", flagged)
        self.assertIn("not delivered until tracking says so", "\n".join(self.lines(st)[0]))
        self.assertNotIn("Delivered", flagged)  # forward completed is never delivery
        st["chains"][str(FORWARDED)]["tracking"] = {
            "carrier": "ExampleCarrier",
            "number": "TRK0001",
            "url": "https://example.invalid/t/TRK0001",
            "state": "In transit",
        }
        text, blocks, _ = self.lines(st)
        shown = next(t for t in text if t.startswith(f"#{FORWARDED}"))
        self.assertEqual(shown, f"#{FORWARDED}  ·  forwarded Oct 20  ·  ExampleCarrier TRK0001  ·  In transit")
        block = next(b for b in blocks if report_region.plain(b).startswith(f"#{FORWARDED}"))
        self.assertEqual(
            [p["text"]["link"]["url"] for p in block["bulleted_list_item"]["rich_text"] if p["text"].get("link")],
            ["https://example.invalid/t/TRK0001"],
        )
        st["chains"][str(FORWARDED)]["tracking"] = {"carrier": "x", "number": "  "}  # a blank number is no tracking
        self.assertIn("Tracking unavailable", next(t for t in self.lines(st)[0] if t.startswith(f"#{FORWARDED}")))

    def test_tracking_is_recorded_with_its_piece_shown_as_written_and_a_delivery_leaves_the_list(self):
        st = self.full()
        entry = {
            "bundle": "Bundle A",
            "carrier": "ExampleCarrier",
            "service": "Example Overnight",
            "number": "TRK000002",
            "url": "https://example.invalid/t/TRK000002",
        }
        for bad in ({"number": "  "}, {"number": "x"}, {"number": "TRK000002", "url": "http://insecure.invalid"}):
            self.assertFalse(state.record_tracking(st, FORWARDED, bad, "operator", NOW)[1])
        self.assertFalse(
            state.record_tracking(st, SCANNED[0], entry, "operator", NOW)[1]
        )  # only a forwarded piece takes tracking
        self.assertFalse(state.record_tracking(st, "999", entry, "operator", NOW)[1])
        st, recorded = state.record_tracking(st, FORWARDED, entry, "operator", NOW)
        self.assertTrue(recorded)
        self.assertFalse(state.record_tracking(st, FORWARDED, entry, "operator", NOW)[1])  # idempotent
        text, blocks, _ = self.lines(st)
        self.assertEqual(
            next(t for t in text if t.startswith(f"#{FORWARDED}")),
            f"#{FORWARDED}  ·  forwarded Oct 20  ·  Bundle A Example Overnight TRK000002  ·  no delivery status yet",
        )
        st["chains"][str(FORWARDED)]["tracking"]["delivered"] = "2026-10-22"
        text, _, counts = self.lines(st, now=datetime(2026, 10, 23, 15, 0, tzinfo=timezone.utc))
        self.assertFalse(any(t.startswith(f"#{FORWARDED}") for t in text))
        self.assertTrue(text[0].endswith("9 waiting · 0 need review"))
        self.assertEqual(counts["waiting"], 9)
        self.assertEqual(text[-1], "Last 7 days: 10 recycled, 1 shredded, 1 delivered")

    def test_the_portal_link_is_the_notices_own_host_and_the_operator_entry_reaches_the_stage_and_survives_a_rebuild(
        self,
    ):
        st = self.full()
        st["portal"] = "https://box.example.invalid/login?url=%2Fapp%2Fmail%2Fcompleted"
        blocks, _ = card.render(st, NOW)
        link = next(b for b in blocks if report_region.plain(b) == "Open the mailbox portal")
        self.assertEqual(link["paragraph"]["rich_text"][0]["text"]["link"]["url"], "https://box.example.invalid/")
        self.assertEqual(
            stage._entered_tracking(
                {"PHYSICAL_MAIL_TRACKING_ENTRY": f"{FORWARDED} | FedEx | Overnight | 123456789012 | Bundle 1"}
            ),
            (
                str(FORWARDED),
                {
                    "carrier": "FedEx",
                    "service": "Overnight",
                    "number": "123456789012",
                    "bundle": "Bundle 1",
                    "url": "https://www.fedex.com/fedextrack/?trknbr=123456789012",
                },
            ),
        )
        for bad in ("", "x | a | b | c", f"{FORWARDED} | only | three"):
            self.assertIsNone(stage._entered_tracking({"PHYSICAL_MAIL_TRACKING_ENTRY": bad}))

    def test_disposed_and_delivered_pieces_stop_being_mentioned_after_seven_days_but_stay_in_the_history(self):
        st = self.full()
        later = datetime(2026, 11, 25, 15, 0, tzinfo=timezone.utc)
        text = self.lines(st, now=later)[0]
        self.assertFalse(any(t.startswith("Last 7 days") for t in text))
        self.assertEqual(state.disposed(st), {"recycled": 10, "shredded": 1})

    def test_an_unreadable_source_keeps_the_last_accepted_pieces_under_a_degraded_line(self):
        text, _, counts = self.lines(self.full(), sync_failed=True)
        self.assertTrue(text[0].startswith("Physical Mail sync failed"))
        self.assertEqual(sum(1 for t in text if t.startswith("#")), 10)
        self.assertEqual(counts["status"], "degraded")

    def test_a_long_pile_ends_with_a_count_not_a_silent_cut(self):
        many = piece_state(
            [
                events.extract(
                    mail(
                        "big",
                        "Completed Action Requests",
                        "\n".join(f"Mail #{6000000 + i}: Scan completed" for i in range(40)),
                    )
                )
            ],
            anchor=40,
        )
        text, _, counts = self.lines(many)
        self.assertEqual(sum(1 for t in text if t.startswith("#")), card.MAX_ITEMS)
        self.assertIn("+10 more active pieces: open the mailbox portal", text)
        self.assertTrue(text[0].startswith("40 waiting"))

    def test_the_item_lines_are_written_and_read_back_natively_and_the_rest_of_the_page_is_untouched(self):
        use_store(self, FakeStore(self.full()), card)
        notion = MailRegions()
        before = {
            k: notion.full_tree(k)
            for k in ("jira-callout", "calendar-callout", "bills-callout", "amazon-callout", "attention-callout")
        }
        out = card.run(0, True, environ=dict(ENV), connection=object(), client=notion, now=NOW)
        kids = notion.children["mail-callout"]
        self.assertEqual(report_region.plain(kids[0]), "Mail Alerts (10/6 · 10:00 AM CT)")
        written = [report_region.plain(k) for k in kids[1:]]
        self.assertEqual(sum(1 for t in written if t.startswith("#")), 10)
        self.assertEqual(kids[-1]["id"], "mail-table-old")  # Jim's own non-text block stays last
        self.assertEqual({k: notion.full_tree(k) for k in before}, before)
        again = card.run(
            0, True, environ=dict(ENV), connection=object(), client=notion, now=NOW
        )  # idempotent: the same lines, no duplicates
        self.assertEqual([report_region.plain(k) for k in notion.children["mail-callout"][1:]], written)
        self.assertEqual(out["listed"], again["listed"])


class RebuildTests(unittest.TestCase):
    def setUp(self):
        self.store = FakeStore()
        use_store(self, self.store, stage)

    def old_row(self):
        """What the flat parser left: the same anchor, the chains it did see, and the notices it sent to review."""
        st, _ = state.apply(
            state.new_state(ANCHOR, NOW),
            [
                events.extract(actions("c2", f"Mail #{SHREDDED}: Shred completed", at="2026-10-19T16:00:00+00:00")),
                events.extract(actions("c3", f"Mail #{FORWARDED}: Forward completed", at="2026-10-20T15:00:00+00:00")),
                events.extract(actions("c1", "Mail #5000001 and #5000002 scanned", at="2026-10-19T15:00:00+00:00")),
            ],
            NOW,
        )
        st["accepted_at"], st["through"] = NOW.isoformat(), NOW.isoformat()
        st.pop("replay", None)
        return st

    def go(self, notices=None, live=True, env=None):
        gmail = make_html_gmail(notices or census())
        counts = stage.run(1000, live, environ=env or {}, gmail=gmail, connection=object(), now=NOW)
        return counts, gmail

    def test_the_whole_census_is_replayed_from_the_anchor_and_replaces_the_row_only_after_proof(self):
        self.store.row = self.old_row()
        old = copy.deepcopy(self.store.row)
        counts, gmail = self.go(env={"PHYSICAL_MAIL_EXPECT": "21,9,11,1,0,0"})
        self.assertEqual(
            (
                counts["rebuild"],
                counts["saved"],
                counts["state_identified"],
                counts["state_opened"],
                counts["state_done"],
                counts["state_waiting_tracking"],
                counts["state_unidentified"],
                counts["state_review"],
            ),
            (1, 1, 21, 9, 11, 1, 0, 0),
        )
        self.assertEqual(self.store.row["replay"], state.REPLAY)
        self.assertEqual(self.store.row["prior"], old)
        self.assertNotIn("prior", self.store.row["prior"])
        self.assertEqual(self.store.row["review"], [])
        self.assertTrue(all(gmail.keep))  # the stage asked for lines
        self.assertNotIn("notified", counts)  # a rebuild never pushes old arrivals to the phone

    def test_the_second_run_is_an_ordinary_overlap_run_and_changes_nothing(self):
        self.store.row = self.old_row()
        self.go()
        after = copy.deepcopy(self.store.row)
        counts, gmail = self.go()
        self.assertEqual((counts["rebuild"], counts["actions_new"], counts["review_new"]), (0, 0, 0))
        self.assertEqual(
            {k: v for k, v in self.store.row.items() if k not in ("taken_at", "accepted_at", "through")},
            {k: v for k, v in after.items() if k not in ("taken_at", "accepted_at", "through")},
        )
        self.assertTrue(any("after:" in q for q, _ in gmail.queries))

    def test_a_candidate_that_does_not_match_jims_tally_or_loses_a_number_is_rejected_and_the_row_stays(self):
        self.store.row = self.old_row()
        old = copy.deepcopy(self.store.row)
        with self.assertRaises(stage.PhysMailError) as error:
            self.go(env={"PHYSICAL_MAIL_EXPECT": "21,9,12,0,0,0"})
        self.assertIn("REBUILD_REJECTED", str(error.exception))
        self.assertEqual((self.store.saves, self.store.row), (0, old))
        fewer = [n for n in census() if n[0] != "c3"]
        with self.assertRaises(stage.PhysMailError):
            self.go(notices=fewer)
        self.assertEqual((self.store.saves, self.store.row), (0, old))
        with self.assertRaises(stage.PhysMailError) as bad:
            self.go(env={"PHYSICAL_MAIL_EXPECT": "1,2"})
        self.assertIn("EXPECT_INVALID", str(bad.exception))

    def test_an_unreadable_message_or_a_dry_run_changes_nothing(self):
        self.store.row = self.old_row()
        old = copy.deepcopy(self.store.row)
        gmail = make_html_gmail(census(), read_error="c2")
        with self.assertRaises(stage.PhysMailError):
            stage.run(1000, True, environ={}, gmail=gmail, connection=object(), now=NOW)
        counts, _ = self.go(live=False)
        self.assertEqual((counts["saved"], counts["rebuild"], counts["state_review"]), (0, 1, 0))
        self.assertEqual((self.store.saves, self.store.row), (0, old))

    def test_a_first_run_is_already_a_full_replay_and_needs_no_rebuild(self):
        counts, _ = self.go(env={"PHYSICAL_MAIL_ANCHOR": str(ANCHOR)})
        self.assertEqual((counts["rebuild"], counts["state_identified"], counts["saved"]), (0, 21, 1))
        self.assertEqual(self.store.row["replay"], state.REPLAY)
        self.assertNotIn("prior", self.store.row)

    def test_tracking_recorded_on_a_piece_survives_the_rebuild_and_a_one_off_entry_is_saved_with_it(self):
        self.store.row = self.old_row()
        self.store.row["chains"][str(FORWARDED)] = {
            "events": {"c3:FORWARD": ["2026-10-20T15:00:00+00:00", "FORWARD"]},
            "tracking": {"number": "TRK000003", "carrier": "ExampleCarrier"},
        }
        self.go()
        self.assertEqual(self.store.row["chains"][str(FORWARDED)]["tracking"]["number"], "TRK000003")
        self.go(
            env={"PHYSICAL_MAIL_TRACKING_ENTRY": f"{FORWARDED} | ExampleCarrier | Overnight | TRK000004 | Bundle 2"}
        )
        self.assertEqual(self.store.row["chains"][str(FORWARDED)]["tracking"]["number"], "TRK000004")
        self.assertEqual(self.store.row["chains"][str(FORWARDED)]["tracking"]["source"], "operator")


class SideBySide(unittest.TestCase):
    """consecutive independent stages run as threads of the one process when TICK_CONCURRENCY=on"""

    def gate(self):
        import threading

        state = {"now": 0, "max": 0, "lock": threading.Lock(), "log": []}

        def stage(name, pause=0.05, error=None, result=0):
            def run(limit, live):
                import time

                with state["lock"]:
                    state["now"] += 1
                    state["max"] = max(state["max"], state["now"])
                    state["log"].append(("start", name))
                try:
                    time.sleep(pause)
                    if error:
                        raise error
                    return result
                finally:
                    with state["lock"]:
                        state["now"] -= 1
                        state["log"].append(("end", name))

            return run

        return state, stage

    def run_tick(self, plan, stages, **conc):
        import io
        from contextlib import redirect_stderr, redirect_stdout

        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            result = tick.tick(
                False,
                plan=plan,
                stages=stages,
                concurrency={"caps": {"linkedin": 1, "tinyfish": 1, "ats": 8}, "parallel": 4, **conc},
            )
        return result, out.getvalue()

    def test_concurrency_is_always_on_and_a_bad_cap_falls_back_to_the_safe_default(self):
        """approval 5: the TICK_CONCURRENCY switch is gone"""
        for environ in ({}, {"TICK_CONCURRENCY": "off"}, {"TICK_CONCURRENCY": ""}):
            self.assertEqual(
                tick.concurrency_from_env(environ),
                {"caps": {"linkedin": 1, "tinyfish": 1, "jobright": 1, "dice": 1, "ats": 8}, "parallel": 4},
                environ,
            )
        odd = tick.concurrency_from_env(
            {
                "TICK_CAP_LINKEDIN": "0",
                "TICK_CAP_TINYFISH": "99",
                "TICK_CAP_ATS": "x",
                "TICK_CAP_DICE": "3",
                "TICK_MAX_PARALLEL": "2",
            }
        )
        self.assertEqual(
            (
                odd["caps"]["linkedin"],
                odd["caps"]["tinyfish"],
                odd["caps"]["ats"],
                odd["caps"]["dice"],
                odd["parallel"],
            ),
            (1, 1, 8, 3, 2),
        )  # junk never raises a cap

    def test_stages_of_one_group_run_side_by_side_and_a_service_cap_of_one_keeps_two_stages_in_turn(self):
        state, stage = self.gate()
        plan = (
            Step("a", 20, group="G", providers=("jobright",)),
            Step("b", 20, group="G", providers=("dice",)),
            Step("c", 20, group="G", providers=("ats",)),
        )
        result, _ = self.run_tick(plan, {n: stage(n) for n in "abc"}, caps={"jobright": 1, "dice": 1, "ats": 8})
        self.assertEqual((result, state["max"]), ({"a": "ok", "b": "ok", "c": "ok"}, 3))
        state, stage = self.gate()
        plan = (
            Step("a", 20, group="G", providers=("linkedin",)),
            Step("b", 20, group="G", providers=("linkedin",)),
            Step("c", 20, group="G"),
        )
        result, _ = self.run_tick(plan, {n: stage(n) for n in "abc"})
        self.assertEqual(
            (result, state["max"]), ({"a": "ok", "b": "ok", "c": "ok"}, 2)
        )  # a and b share LinkedIn (cap 1): never both

    def test_an_early_step_starts_with_the_run_overlaps_the_fast_path_and_is_done_before_what_followed_its_group(self):
        """`boards` starts at the beginning in its own thread"""
        import threading

        log, lock = [], threading.Lock()
        seen = {
            "fast_done": threading.Event(),
            "boards_started": threading.Event(),
            "boards_saw_fast": [],
            "fast_saw_boards": [],
        }

        def note(event, name):
            with lock:
                log.append((event, name))

        def fast(limit, live):
            note("start", "fast")
            seen["fast_saw_boards"].append(seen["boards_started"].wait(5))
            seen["fast_done"].set()
            note("end", "fast")
            return 0

        def boards(limit, live):
            note("start", "boards")
            seen["boards_started"].set()
            seen["boards_saw_fast"].append(seen["fast_done"].wait(5))
            note("end", "boards")
            return {"ok": 1}

        def other(limit, live):
            note("start", "other")
            note("end", "other")
            return 0

        def after(limit, live):
            note("start", "after")
            note("end", "after")
            return 0

        plan = (
            Step("fast", 20),
            Step("boards", 20, bulk=True, group="B", providers=("ats",), early=True),
            Step("other", 20, bulk=True, group="B", providers=("ats",)),
            Step("after", 20),
        )
        result, _ = self.run_tick(plan, {"fast": fast, "boards": boards, "other": other, "after": after})
        self.assertEqual(
            result, {"fast": "ok", "boards": "ok", "other": "ok", "after": "ok"}
        )  # the same results, in plan order
        self.assertEqual(
            (seen["boards_saw_fast"], seen["fast_saw_boards"]), ([True], [True])
        )  # each was running while the other ran: they overlap
        self.assertLess(
            log.index(("start", "boards")), log.index(("end", "fast"))
        )  # it started before the fast path ended
        self.assertLess(log.index(("end", "boards")), log.index(("start", "after")))
        self.assertLess(
            log.index(("start", "other")), log.index(("start", "after"))
        )  # and the rest of the group still runs before it

    def test_an_early_step_keeps_its_own_outcome_timings_and_budget_and_a_failure_is_one_red_stage(self):
        for error, expected in ((None, "ok"), (RuntimeError("x"), "failed")):

            def boards(limit, live, error=error):
                if error:
                    raise error
                return {"ok": 1}

            plan = (
                Step("fast", 20),
                Step("boards", 20, bulk=True, group="B", providers=("ats",), early=True),
                Step("after", 20),
            )
            seen = []
            result, _ = self.run_tick(
                plan,
                {
                    "fast": lambda limit, live: 0,
                    "boards": boards,
                    "after": lambda limit, live, seen=seen: seen.append(limit) or 0,
                },
            )
            self.assertEqual(
                result, {"fast": "ok", "boards": expected, "after": "ok"}
            )  # a failing early step never stops the next stage
            self.assertEqual(seen, [40])

    def test_an_early_step_with_until_overlaps_the_fast_path_and_is_waited_for_just_before_the_step_it_names(self):
        import threading

        log, lock, gate = [], threading.Lock(), threading.Event()

        def note(event, name):
            with lock:
                log.append((event, name))

        def slow(limit, live):
            note("start", "slow")
            gate.wait(5)
            note("end", "slow")
            return {"ok": 1}

        def publish(limit, live):
            note("start", "publish")
            gate.set()  # the slow early step only ends after publish has started: they overlap
            note("end", "publish")
            return 0

        def enrich(limit, live):
            note("start", "enrich")
            return 0

        plan = (
            Step("slow", 20, group="A", providers=("ats",), early=True, until="enrich"),
            Step("quick", 20, group="A"),
            Step("publish", 20),
            Step("enrich", 20),
        )
        stages = {"slow": slow, "quick": lambda limit, live: 0, "publish": publish, "enrich": enrich}
        result, _ = self.run_tick(plan, stages)
        self.assertEqual(result, {"slow": "ok", "quick": "ok", "publish": "ok", "enrich": "ok"})
        self.assertLess(log.index(("start", "publish")), log.index(("end", "slow")))  # publish no longer waits for it
        self.assertLess(log.index(("end", "slow")), log.index(("start", "enrich")))  # enrich always does

    def test_boards_tick_overlaps_publish_but_enrich_and_every_other_stage_keeps_its_place(self):
        """Jim, Nov 28 2026: publish may start before boards-tick ends; enrich waits for it. The drain pass publishes later."""
        names = [s.name for s in tick.PLAN]
        step = next(s for s in tick.PLAN if s.name == "boards-tick")
        self.assertEqual((step.early, step.until, step.group), (True, "enrich", "A"))
        self.assertLess(names.index("boards-tick"), names.index("audit-ready"))
        self.assertLess(names.index("publish"), names.index("enrich"))
        self.assertLess(
            names.index("finalize"), names.index("drain-publish")
        )  # the drain pass still publishes what it left
        self.assertEqual(
            names,
            [
                "resolve-jobright",
                "resolve-linkedin",
                "linkedin-search",
                "resolve-dice",
                "web",
                "boards-tick",
                "audit-ready",
                "publish",
                "enrich",
                "fit",
                "audit-fresh",
                "publish-fresh",
                "audit",
                "expire-holds",
                "finalize",
                "web-scale-up",
                "web-titlewatch",
                "discover-jobs",
                "sponsors",
                "boards-backfill",
                "drain-audit-ready",
                "drain-publish",
                "drain-enrich",
                "drain-fit",
            ],
        )  # the stage order, before and after: unchanged; only when boards-tick is waited for changed

    def test_an_until_step_that_is_never_reached_is_still_joined_at_the_end_of_the_run(self):
        plan = (Step("slow", 20, group="A", early=True, until="gone"), Step("quick", 20, group="A"), Step("last", 20))
        result, _ = self.run_tick(plan, {n: (lambda limit, live: 0) for n in ("slow", "quick", "last")})
        self.assertEqual(result, {"slow": "ok", "quick": "ok", "last": "ok"})

    def test_early_changes_nothing_when_concurrency_is_off_and_the_real_plan_has_one_early_step(self):
        calls = []
        plan = (Step("fast", 20), Step("boards", 20, bulk=True, group="B", early=True), Step("after", 20))
        stages = {n: (lambda limit, live, n=n: calls.append(n) or 0) for n in ("fast", "boards", "after")}
        tick.tick(False, plan=plan, stages=stages)  # concurrency=None: the old sequential order
        self.assertEqual(calls, ["fast", "boards", "after"])
        self.assertEqual([s.name for s in tick.PLAN if s.early], ["boards-tick", "web-titlewatch", "discover-jobs"])

    def test_the_stage_thread_limit_is_honoured(self):
        state, stage = self.gate()
        plan = tuple(Step(n, 20, group="G") for n in "abcd")
        self.run_tick(plan, {n: stage(n) for n in "abcd"}, parallel=2)
        self.assertEqual(state["max"], 2)

    def test_a_stage_that_fails_is_one_red_stage_and_the_others_finish(self):
        state, stage = self.gate()
        plan = (Step("a", 20, group="G"), Step("b", 20, group="G"), Step("c", 20, group="G"))
        result, out = self.run_tick(plan, {"a": stage("a", error=RuntimeError("x")), "b": stage("b"), "c": stage("c")})
        self.assertEqual(result, {"a": "failed", "b": "ok", "c": "ok"})
        self.assertEqual(
            sorted(line.split(":")[0] for line in out.splitlines() if line.startswith("stage ")),
            ["stage a", "stage b", "stage c"],
        )

    def test_a_stage_over_its_own_budget_is_stopped_and_counted_while_the_others_carry_on(self):
        import time

        state, stage = self.gate()

        def stuck(limit, live):
            while True:
                time.sleep(0.01)

        plan = (Step("slow", 1, group="G"), Step("b", 20, group="G"))
        began = time.monotonic()
        result, _ = self.run_tick(plan, {"slow": stuck, "b": stage("b", pause=0.1)})
        self.assertEqual(result, {"slow": "timeout", "b": "ok"})
        self.assertLess(time.monotonic() - began, 5)

    def test_the_results_equal_a_sequential_run_and_the_order_between_groups_and_plain_steps_is_kept(self):
        state, stage = self.gate()
        plan = (
            Step("a1", 20, group="A"),
            Step("a2", 20, group="A"),
            Step("plain", 20),
            Step("b1", 20, group="B"),
            Step("b2", 20, group="B"),
        )
        stages = {n: stage(n, result=0) for n in ("a1", "a2", "plain", "b1", "b2")}
        concurrent, _ = self.run_tick(plan, stages)
        import io
        from contextlib import redirect_stdout

        with redirect_stdout(io.StringIO()):
            sequential = tick.tick(False, plan=plan, stages=stages)
        self.assertEqual(concurrent, sequential)
        self.assertEqual(
            list(concurrent), ["a1", "a2", "plain", "b1", "b2"]
        )  # plan order, whatever order they finished in
        first = state["log"][:10]
        starts = [n for kind, n in first if kind == "start"]
        self.assertEqual(starts[2], "plain")  # plain starts only after both A stages ended
        self.assertTrue({("end", "a1"), ("end", "a2")} <= set(first[:5]))

    def test_a_bulk_group_stage_is_skipped_when_the_run_has_no_time_left(self):
        state, stage = self.gate()
        plan = (Step("b1", 20, bulk=True, group="B"), Step("b2", 20, bulk=True, group="B"))
        import io
        from contextlib import redirect_stdout

        with redirect_stdout(io.StringIO()):
            result = tick.tick(
                False,
                plan=plan,
                stages={"b1": stage("b1"), "b2": stage("b2")},
                budget=30,
                concurrency={"caps": {}, "parallel": 4},
            )
        self.assertEqual(result, {"b1": "skipped", "b2": "skipped"})

    def test_off_means_the_old_sequential_path_even_for_grouped_steps(self):
        state, stage = self.gate()
        plan = (Step("a", 20, group="G"), Step("b", 20, group="G"))
        import io
        from contextlib import redirect_stdout

        with redirect_stdout(io.StringIO()):
            tick.tick(False, plan=plan, stages={"a": stage("a"), "b": stage("b")})
        self.assertEqual(state["max"], 1)

    def test_the_real_plan_groups_only_the_independent_stages_and_keeps_publish_after_the_inputs(self):
        names = [s.name for s in tick.PLAN]
        group = lambda g: [s.name for s in tick.PLAN if s.group == g]  # noqa: E731
        self.assertEqual({s.group for s in tick.PLAN} - {""}, {"A", "B"})
        caps = tick.concurrency_from_env({})["caps"]
        self.assertEqual(
            {p for s in tick.PLAN for p in s.providers} - set(caps), set()
        )  # every outside service a step names has a cap
        for g in ("A", "B"):  # a group is one unbroken run of the plan
            where = [names.index(n) for n in group(g)]
            self.assertEqual(where, list(range(where[0], where[0] + len(where))))
        for name in (
            "audit-ready",
            "publish",
            "enrich",
            "fit",
            "publish-fresh",
            "audit",
            "finalize",
            "drain-publish",
            "drain-enrich",
            "drain-fit",
        ):
            self.assertEqual(next(s for s in tick.PLAN if s.name == name).group, "")
        self.assertEqual(next(s for s in tick.PLAN if s.name == "discover-jobs").providers, ("tinyfish", "linkedin"))
        for pair in (("resolve-linkedin", "linkedin-search"),):
            self.assertTrue(all("linkedin" in next(s for s in tick.PLAN if s.name == n).providers for n in pair))
