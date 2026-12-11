from tests.buzz.test_contract import *  # noqa: F403,F405


class Paging(unittest.TestCase):
    def tape(self, events, **kw):
        fake, relay = setup(**kw)
        fake.events += events
        return fake, relay

    def check(self, got, events):
        truth = [e["id"] for e in sorted(events, key=lambda e: (e["created_at"], e["id"]), reverse=True)]
        self.assertEqual(got, truth)

    def test_more_than_120_messages_come_back_exactly_once_in_pages_of_50(self):
        events = [fake_event(i, 1000 + i) for i in range(130)]
        _, relay = self.tape(events)
        seen, pages = walk(relay, channel=CHAN)
        self.check(seen, events)
        self.assertEqual(pages, 3)

    def test_more_than_50_messages_in_one_second_and_scrambled_ties_lose_nothing(self):
        events = (
            [fake_event(i, 5000) for i in range(130)]
            + [fake_event(1000 + i, 4990 + i % 5) for i in range(20)]
            + [fake_event(2000, 5001)]
        )
        fake, relay = self.tape(events)
        calls = [0]

        def scramble(e):
            return hashlib.sha256(f"{calls[0]}{e['id']}".encode()).hexdigest()

        fake.tie = scramble
        seen, cursor = [], None
        for page in range(60):
            calls[0] += 1  # a different tie order on every call
            err, out = read(relay, "get_messages", channel=CHAN, limit=50, **({"cursor": cursor} if cursor else {}))
            self.assertFalse(err, out)
            seen += [m["event_id"] for m in out["data"]]
            cursor = out["next_cursor"]
            if cursor is None:
                break
        self.check(seen, events)

    def test_more_than_50_in_one_second_survives_a_restart_between_every_page(self):
        events = [fake_event(i, 6000) for i in range(130)] + [fake_event(900 + i, 5990 + i) for i in range(10)]
        fake, _ = self.tape(events)
        fake.tie = lambda e: hashlib.sha256(("restart" + e["id"]).encode()).hexdigest()
        seen, cursor = [], None
        for _ in range(40):
            fresh = Relay(
                URLS, {"life-os": KEY_A, "bytalos": KEY_B}, WRITES, fake
            )  # a new process holds nothing from the last page
            err, out = read(fresh, "get_messages", channel=CHAN, limit=40, **({"cursor": cursor} if cursor else {}))
            self.assertFalse(err, out)
            seen += [m["event_id"] for m in out["data"]]
            cursor = out["next_cursor"]
            if cursor is None:
                break
        self.check(seen, events)

    def test_600_events_in_one_second_and_600_in_the_previous_second_are_all_retrieved(self):
        for gap in (1, 3):  # adjacent seconds, and a quiet gap between them
            events = [fake_event(i, 200) for i in range(600)] + [fake_event(1000 + i, 200 - gap) for i in range(600)]
            for tie in (lambda e: 0, lambda e: hashlib.sha256(("scramble" + e["id"]).encode()).hexdigest()):
                fake, relay = self.tape(events)
                fake.tie = tie
                seen, cursor, errors = [], None, []
                for _ in range(80):
                    err, out = read(
                        relay, "get_messages", channel=CHAN, limit=49, **({"cursor": cursor} if cursor else {})
                    )
                    if err:
                        errors.append(out)
                        break
                    seen += [m["event_id"] for m in out["data"]]
                    cursor = out["next_cursor"]
                    if cursor is None:
                        break
                self.assertEqual(errors, [], gap)
                self.check(seen, events)
                self.assertEqual((len(seen), len(set(seen)), cursor), (1200, 1200, None))

    def test_a_second_that_fills_the_whole_window_still_fails_closed_at_the_real_relay_limit(self):
        events = [fake_event(i, 300) for i in range(1001)]
        _, relay = self.tape(events)
        err, out = read(relay, "get_messages", channel=CHAN, limit=49)
        self.assertEqual((err, out["error"], out["max_same_second"]), (True, "page_boundary_unsupported", 1000))
        events = [fake_event(i, 300) for i in range(1001)] + [
            fake_event(5000 + i, 299) for i in range(50)
        ]  # older events must not hide the unreachable tail
        _, relay = self.tape(events)
        seen, cursor, failed = [], None, None
        for _ in range(60):
            err, out = read(relay, "get_messages", channel=CHAN, limit=49, **({"cursor": cursor} if cursor else {}))
            if err:
                failed = out["error"]
                break
            seen += [m["event_id"] for m in out["data"]]
            cursor = out["next_cursor"]
            if cursor is None:
                break
        self.assertEqual(failed, "page_boundary_unsupported")

    def test_the_exact_unsupported_boundary_is_reported_not_skipped(self):
        events = [fake_event(i, 7000) for i in range(60)]
        with mock.patch.object(buzz_relay, "RELAY_MAX", 40):
            _, relay = self.tape(events)
            err, out = read(relay, "get_messages", channel=CHAN, limit=10)
            self.assertEqual((err, out["error"], out["max_same_second"]), (True, "page_boundary_unsupported", 40))
            _, relay = self.tape(events[:35])
            seen, _ = walk(relay, channel=CHAN, limit=10)
            self.check(seen, events[:35])

    def test_duplicates_out_of_order_input_and_empty_pages(self):
        events = [fake_event(i, 100 + (i * 7919) % 13) for i in range(80)]
        random.Random(3).shuffle(events)
        fake, relay = self.tape(events)
        fake.dupes = True
        seen, _ = walk(relay, channel=CHAN, limit=17)
        self.check(seen, events)
        _, empty = self.tape([])
        self.assertEqual(read(empty, "get_messages", channel=CHAN)[1]["data"], [])
        self.assertEqual(
            read(empty, "get_addressed")[1],
            {"ok": True, "contract": "1.0", "operation": "get_addressed", "data": [], "next_cursor": None},
        )

    def test_invalid_foreign_and_expired_cursors_are_refused(self):
        clock = [1_000_000]
        events = [fake_event(i, 1000 + i, [["p", PK_CODE]]) for i in range(30)]
        fake, relay = self.tape(events, clock=lambda: clock[0])
        cursor = read(relay, "get_messages", channel=CHAN, limit=5)[1]["next_cursor"]
        flip = cursor[:-1] + ("0" if cursor[-1] != "0" else "1")
        for bad in (flip, cursor[:10], "x", "", "a.b", cursor + "0", cursor.split(".")[0], "." + cursor.split(".")[1]):
            self.assertEqual(
                read(relay, "get_messages", channel=CHAN, limit=5, cursor=bad)[1]["error"], "invalid_cursor", bad
            )
        self.assertEqual(
            read(relay, "get_messages", channel=OTHER, limit=5, cursor=cursor)[1]["error"], "invalid_cursor"
        )  # bound to its own query
        self.assertEqual(read(relay, "get_addressed", limit=5, cursor=cursor)[1]["error"], "invalid_cursor")
        other = Relay(URLS, {"life-os": bytes([5]) * 32, "bytalos": KEY_B}, WRITES, fake, clock=lambda: clock[0])
        self.assertEqual(
            read(other, "get_messages", channel=CHAN, limit=5, cursor=cursor)[1]["error"], "invalid_cursor"
        )  # and to the identity that asked
        self.assertEqual(read(relay, "get_messages", channel=CHAN, limit=5, cursor=cursor)[0], False)
        clock[0] += buzz_relay.CURSOR_TTL + 1
        self.assertEqual(
            read(relay, "get_messages", channel=CHAN, limit=5, cursor=cursor)[1]["error"], "expired_cursor"
        )

    def test_offline_addressed_messages_are_recovered_across_separate_invocations_without_acknowledging_anything(self):
        events = [fake_event(i, 2000 + i // 3, [["p", PK_CODE]]) for i in range(120)] + [
            fake_event(500 + i, 2100 + i, [["p", PK_CODEX]]) for i in range(7)
        ]
        fake, _ = self.tape(events)
        written = len(fake.events)
        mine, cursor, invocations = [], None, 0
        while True:
            receiver = Relay(URLS, {"life-os": KEY_CODE}, (), fake, recipients=ALIASES)
            err, out = read(receiver, "get_addressed", limit=25, **({"cursor": cursor} if cursor else {}))
            self.assertFalse(err, out)
            mine += [(m["event_id"], m["actor"], m["recipients"]) for m in out["data"]]
            invocations += 1
            cursor = out["next_cursor"]
            if cursor is None:
                break
        self.assertEqual((len(mine), len({m[0] for m in mine}), invocations), (120, 120, 5))
        self.assertEqual(
            {(m[1], tuple(m[2])) for m in mine}, {(ACTOR, (PK_CODE,))}
        )  # original author and recipient kept
        self.assertEqual(len(fake.events), written)  # reading wrote nothing: no inbox, no acknowledgment
        legacy = tool(Relay(URLS, {"life-os": KEY_CODE}, (), fake), "buzz_get_addressed", community="life-os", limit=5)[
            1
        ]
        self.assertEqual(
            (len(legacy["messages"]), isinstance(legacy["next_before"], int)), (5, True)
        )  # the established five-tool behavior is untouched

    def test_a_missing_credential_or_a_foreign_community_cannot_page_history(self):
        fake, relay = setup(keys={"life-os": KEY_A})
        self.assertEqual(read(relay, "get_messages", "bytalos", channel=OTHER)[1]["error"], "key_not_configured")
        self.assertEqual(
            read(relay, "get_messages", "other", channel=CHAN, who=WHO)[1]["error"], "community_not_authorized"
        )

    def test_randomized_traversals_are_always_lossless_and_ordered(self):
        for seed in range(3):
            rng = random.Random(seed)
            n = rng.choice([1, 51, 101, 140])
            events = [fake_event(i, 3000 + rng.choice([0, 0, 0, 1, 2, rng.randrange(40)])) for i in range(n)]
            fake, relay = self.tape(events)
            fake.tie = lambda e, r=rng: r.random()
            seen, _ = walk(relay, channel=CHAN, limit=rng.choice([13, 30, 50]))  # small pages are covered above
            self.check(seen, events)
