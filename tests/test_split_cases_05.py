from tests.jobs.fit.test_cloud import *  # noqa: F403,F405
from tests.jobs.fit.test_fit import *  # noqa: F403,F405


class CloudFitCanary(Base):
    """canary."""

    CANARY = {**SHADOW, "V7_CLOUD_FIT": "canary", "V7_FIT_GATE": "true"}

    def stage_run(self, environ, endpoint):
        with self.fit_stage(mock.patch.object(edge, "exchange", endpoint)):
            return stage.run(10, True, environ)

    def visible(self, job_id):
        return self.row(job_id, ("score", "decision", "line", "admission", "cloud_status"))

    def published_fit(self, job_id):
        from lifeos.jobs import publish

        with mock.patch.object(publish, "_now", return_value=T):
            rows, _ = publish._pick(self.db, 10, gated=True)
        row = next((r for r in rows if r[0] == job_id), None)
        if row is None:
            return None
        props = publish.properties(
            {
                "title": row[2],
                "company": row[3],
                "url": row[4],
                "source": row[5],
                "provider": row[6],
                "lane": row[7],
                "key": row[1],
                "first_seen": row[8].date() if hasattr(row[8], "date") else row[8],
                "posted": None,
                "fit": row[15],
                "fit_line": row[16],
                "admission": row[17],
                "admission_reason": row[18],
                "eligible": (row[23] or "").split(","),
            }
        )
        return props["LIFE OS Fit"]["number"], props["Why It Fits"]["rich_text"][0]["text"]["content"]

    def test_a_valid_employer_ats_job_gets_its_cloud_score_as_the_visible_fit_and_reaches_the_ledger_properties(self):
        self.job(1)
        endpoint = Endpoint()
        counts = self.stage_run(self.CANARY, endpoint)
        self.assertEqual(
            (counts["cloud_calls"], counts["cloud_ok"], counts["cloud_promoted"], len(endpoint.sent)), (1, 1, 1, 1)
        )
        score, decision, line, admission, cloud_status = self.visible(1)
        self.assertEqual(
            (score, decision, admission, cloud_status), (90, "Go", "ADMIT", "CANARY")
        )  # the fake Oracle judged 90
        self.assertTrue(line.startswith("Cloud Fit 90% (gpt-6-luna): "))
        self.assertEqual(self.row(1, ("cloud_score", "cloud_model")), (90, "gpt-6-luna"))
        self.assertEqual(self.published_fit(1), (90, line))

    def test_a_low_cloud_score_is_judged_by_the_same_floor_and_gate_and_never_published(self):
        self.job(1)
        low = Endpoint(
            lambda data: reply(
                data, judgment_raw=json.dumps({"score": 41, "rationale": "Different discipline.", "confidence": "high"})
            )
        )
        self.assertEqual(self.stage_run(self.CANARY, low)["cloud_promoted"], 1)
        score, decision, _, admission, _ = self.visible(1)
        self.assertEqual((score, decision, admission), (41, "No-Go", "EXCLUDE"))
        self.assertEqual(self.db.raw.execute("SELECT status FROM v7_jobs WHERE id=1").fetchone()[0], "EXCLUDED_FIT")
        self.assertIsNone(self.published_fit(1))

    def test_the_static_scorer_never_overwrites_a_canary_score(self):
        self.job(1)
        self.stage_run(self.CANARY, Endpoint())
        self.db.raw.execute(
            "UPDATE v7_job_descriptions SET fingerprint='changed' WHERE job_id=1"
        )  # a description change would normally re-score
        self.db.raw.execute("UPDATE v7_job_fit SET profile_hash='other' WHERE job_id=1")
        endpoint = Endpoint()
        counts = self.stage_run({**SHADOW, "V7_CLOUD_FIT": "off", "V7_FIT_GATE": "true"}, endpoint)
        self.assertEqual(counts["picked"], 0)
        self.assertEqual(self.visible(1)[0], 90)
        self.assertEqual(endpoint.sent, [])

    def test_no_failure_path_can_produce_a_visible_cloud_score(self):
        bad = {
            "refusal": (self.CANARY, Endpoint(lambda data: refusal(data, "DAILY_LIMIT"))),
            "purge failed": (
                self.CANARY,
                Endpoint(
                    lambda data: reply(
                        data, fixture="REAL", receipt={**json.loads(reply(data))["receipt"], "purge": "failed"}
                    )
                ),
            ),
            "receipt mismatch": (
                self.CANARY,
                Endpoint(lambda data: reply(data, receipt={**json.loads(reply(data))["receipt"], "fallback": True})),
            ),
            "wrong hash": (self.CANARY, Endpoint(lambda data: reply(data, request_hash="0" * 64))),
            "unusable judgment": (self.CANARY, Endpoint(lambda data: reply(data, judgment_raw="not json"))),
            "no reply": (self.CANARY, Endpoint(lambda data: b"")),
            "missing profile reference": ({**self.CANARY, "V7_CLOUD_FIT_PROFILE_REF": ""}, Endpoint()),
            "missing Oracle host": ({**self.CANARY, "IMESSAGE_ALERTS_HOST": ""}, Endpoint()),
        }
        for label, (environ, endpoint) in bad.items():
            self.setUp()
            self.job(1)
            counts = self.stage_run(environ, endpoint)
            score, decision, line, admission, cloud_status = self.visible(1)
            self.assertEqual(counts["cloud_promoted"], 0, label)
            self.assertNotEqual(cloud_status, "CANARY", label)
            self.assertFalse((line or "").startswith("Cloud Fit"), label)
            self.assertNotEqual(score, 90, label)  # the visible Fit is the static scorer's

    def test_a_failed_promotion_after_a_valid_answer_leaves_the_named_failure_not_a_stuck_canary_and_stays_recoverable(
        self,
    ):
        self.job(1)
        self.stage_run({**self.CANARY, "V7_CLOUD_FIT": "off"}, Endpoint())
        static = self.visible(1)[:4]  # what the static scorer alone makes visible
        self.setUp()
        self.job(1)
        endpoint = Endpoint()  # a valid Oracle answer (90) is received and stored
        with mock.patch.object(stage, "promote_cloud", return_value=False):
            counts = self.stage_run(self.CANARY, endpoint)
        self.assertEqual(
            (
                counts["cloud_fit"],
                counts["cloud_calls"],
                counts["cloud_ok"],
                counts["cloud_promoted"],
                len(endpoint.sent),
            ),
            ("DEGRADED(CANARY_PROMOTION_FAILED)", 1, 0, 0, 1),
        )
        self.assertEqual(self.visible(1)[:4], static)  # no visible overwrite
        self.assertEqual(
            self.row(1, ("cloud_status", "cloud_reason")), ("DEGRADED", "CANARY_PROMOTION_FAILED")
        )  # no stuck CANARY
        published = self.published_fit(1)
        self.assertFalse(published and published[1].startswith("Cloud Fit"))
        again = Endpoint()
        self.db.raw.execute("UPDATE v7_job_descriptions SET fingerprint='changed' WHERE job_id=1")
        counts = self.stage_run(self.CANARY, again)
        self.assertEqual((counts["picked"], again.sent), (1, []))  # the static scorer still owns it
        self.db.raw.execute(
            "UPDATE v7_job_fit SET cloud_status=NULL, cloud_reason=NULL WHERE job_id=1"
        )  # an operator clear makes it askable again
        self.assertEqual(self.stage_run(self.CANARY, Endpoint())["cloud_promoted"], 1)
        self.assertEqual(self.visible(1)[0::4], (90, "CANARY"))

    def test_an_answer_the_guarded_write_does_not_store_is_a_named_conflict_never_a_success_or_a_visible_score(self):
        self.job(1)
        self.stage_run({**self.CANARY, "V7_CLOUD_FIT": "off"}, Endpoint())
        static = self.visible(1)[:4]
        self.setUp()
        self.job(1)

        def racing(data):
            self.db.raw.execute("UPDATE v7_job_fit SET cloud_status='SKIPPED', cloud_reason='RACE' WHERE job_id=1")
            return reply(data)

        endpoint = Endpoint(racing)
        counts = self.stage_run(self.CANARY, endpoint)
        self.assertEqual(
            (
                counts["cloud_fit"],
                counts["cloud_calls"],
                counts["cloud_ok"],
                counts["cloud_promoted"],
                len(endpoint.sent),
            ),
            ("DEGRADED(CANARY_WRITE_CONFLICT)", 1, 0, 0, 1),
        )
        self.assertEqual(self.visible(1)[:4], static)  # the static result stays visible
        self.assertEqual(
            self.row(1, ("cloud_status", "cloud_reason", "cloud_score")), ("SKIPPED", "RACE", None)
        )  # never CANARY, nothing of the answer stored
        published = self.published_fit(1)
        self.assertFalse(published and published[1].startswith("Cloud Fit"))

    def test_a_promotion_whose_gate_write_fails_fails_the_tick_loudly_and_the_next_tick_moves_the_job_without_asking_again(
        self,
    ):
        self.job(1)
        low = Endpoint(
            lambda data: reply(
                data, judgment_raw=json.dumps({"score": 41, "rationale": "Different discipline.", "confidence": "high"})
            )
        )
        real = stage._gate

        def broken(cursor, job_id, decision, gate, counts):
            if decision.status == "EXCLUDE":
                raise RuntimeError("store write failed")
            return real(cursor, job_id, decision, gate, counts)

        with mock.patch.object(stage, "_gate", side_effect=broken), self.assertRaises(RuntimeError):
            self.stage_run(self.CANARY, low)  # never reported as success
        self.assertEqual((self.visible(1)[0], self.visible(1)[3], self.visible(1)[4]), (41, "EXCLUDE", "CANARY"))
        self.assertEqual(
            self.db.raw.execute("SELECT status FROM v7_jobs WHERE id=1").fetchone()[0], "READY"
        )  # promoted but not yet gated
        endpoint = Endpoint()
        counts = self.stage_run(self.CANARY, endpoint)
        self.assertEqual((counts["canary_regated"], endpoint.sent), (1, []))
        self.assertEqual(self.db.raw.execute("SELECT status FROM v7_jobs WHERE id=1").fetchone()[0], "EXCLUDED_FIT")
        self.assertIsNone(self.published_fit(1))
        self.assertEqual(self.stage_run(self.CANARY, Endpoint())["canary_regated"], 0)  # idempotent

    def test_a_rejected_candidate_is_never_asked_or_promoted(self):
        self.job(1, url="https://boards.greenhouse.io/acme/jobs/search?q=program+manager")  # the audit would demote it
        endpoint = Endpoint()
        counts = self.stage_run(self.CANARY, endpoint)
        self.assertEqual((counts["cloud_calls"], counts["cloud_promoted"], endpoint.sent), (0, 0, []))
        self.assertEqual(self.visible(1)[4], "SKIPPED")


class OracleContract10504(Base):
    """10504: the installed Oracle fit1 front (front.py 8e8d724b…) as V7 sees it."""

    VECTOR = {
        "title": "Technical Program Manager",
        "description": "Synthetic duty: lead delivery of an invented platform migration across five teams.",
        "profile": {"ref": "976d1682938e988e"},
    }

    def receipt(self, **extra):
        from tests.jobs.fit.test_edge import RECEIPT

        return {**RECEIPT, **extra}

    def test_the_request_hash_matches_oracle_for_the_real_shaped_vector(self):
        self.assertEqual(edge.digest(self.VECTOR), "34cf89e0a24582ba05e6df0b710e815f625767384a2ae131e2481445f83c52e4")

    def test_the_frame_nonce_and_read_wait_are_as_contracted(self):
        self.job(1)
        self.job(2, seen=T + datetime.timedelta(hours=1))
        seen = []

        def endpoint(host, data, wait=None):
            seen.append((data, wait))
            return reply(data)

        self.run_cloud(SHADOW, endpoint)
        self.run_cloud(SHADOW, endpoint)
        nonces = []
        for data, wait in seen:
            head, body = data.split(b"\n", 1)
            self.assertEqual(head, b"fit1 %d" % len(body))
            framed = json.loads(body)
            self.assertEqual(set(framed), {"request", "nonce"})
            self.assertRegex(framed["nonce"], r"^[0-9a-f]{32}$")
            self.assertEqual(set(framed["request"]), {"title", "description", "profile"})
            self.assertEqual(framed["request"]["profile"], {"ref": REF})
            self.assertGreaterEqual(wait, 150)
            nonces.append(framed["nonce"])
        self.assertEqual(len(set(nonces)), 2)  # fresh for every request

    def test_busy_without_hash_or_nonce_is_busy_not_a_hash_mismatch(self):
        self.job(1)
        counts = self.run_cloud(
            SHADOW, Endpoint(lambda data: json.dumps({"schema": "lifeos.fit.v1", "status": "BUSY"}).encode())
        )
        self.assertEqual((counts["cloud_fit"], counts["cloud_calls"]), ("DEGRADED(FIT_EDGE_BUSY)", 1))
        self.assertIsNone(self.row(1, ("cloud_status",))[0])  # asked again on a later tick, never a score

    def test_every_installed_refusal_reason_keeps_its_fixed_code_and_never_scores(self):
        for reason in (
            "NOT_ALLOWLISTED",
            "REAL_DISABLED",
            "BRIEF_MISSING",
            "BRIEF_UNSAFE",
            "BRIEF_HASH_MISMATCH",
            "BRIEF_INVALID",
            "PROFILE_MISMATCH",
            "LIMIT_UNCONFIGURED",
            "PURGE_FAILED",
            "NONCE_REPLAYED",
            "COUNTER_UNAVAILABLE",
            "DAILY_LIMIT",
        ):
            self.setUp()
            self.job(1)
            counts = self.run_cloud(SHADOW, Endpoint(lambda data, reason=reason: refusal(data, reason)))
            self.assertEqual(counts["cloud_fit"], f"DEGRADED(FIT_EDGE_REFUSED_{reason})", reason)
            self.assertEqual(self.row(1, ("cloud_status", "cloud_score")), (None, None), reason)

    def test_accepted_real_reply_with_purge_ok_is_stored(self):
        self.job(1)
        counts = self.run_cloud(
            SHADOW, Endpoint(lambda data: reply(data, fixture="REAL", receipt=self.receipt(purge="ok")))
        )
        self.assertEqual(counts["cloud_fit"], "OK")
        self.assertEqual(self.row(1, ("cloud_status", "cloud_score")), ("OK", 90))

    def test_a_failed_purge_is_degraded_keeps_provenance_without_a_score_and_stops(self):
        self.job(1)
        self.job(2, seen=T + datetime.timedelta(hours=1))
        endpoint = Endpoint(lambda data: reply(data, fixture="REAL", receipt=self.receipt(purge="failed")))
        counts = self.run_cloud(SHADOW, endpoint)
        self.assertEqual(
            (counts["cloud_fit"], counts["cloud_ok"], len(endpoint.sent)), ("DEGRADED(FIT_EDGE_PURGE_FAILED)", 0, 1)
        )
        status, reason, score, confidence, rationale, request_hash, model, run_id, fingerprint, at = self.row(1, CLOUD)
        self.assertEqual(
            (status, reason, score, confidence, rationale, model, run_id),
            ("DEGRADED", "FIT_EDGE_PURGE_FAILED", None, None, None, "gpt-6-luna", "run-1234567890"),
        )
        self.assertTrue(request_hash and at)
        self.assertIsNone(self.row(2, ("cloud_status",))[0])

    def test_a_real_reply_without_purge_and_an_unknown_purge_value_are_rejected(self):
        for receipt in (self.receipt(), self.receipt(purge="maybe")):
            self.setUp()
            self.job(1)
            counts = self.run_cloud(
                SHADOW, Endpoint(lambda data, receipt=receipt: reply(data, fixture="REAL", receipt=receipt))
            )
            self.assertEqual(counts["cloud_fit"], "DEGRADED(FIT_EDGE_RECEIPT_REJECTED)")
            self.assertEqual(
                self.row(1, ("cloud_status", "cloud_reason", "cloud_score")),
                ("DEGRADED", "FIT_EDGE_RECEIPT_REJECTED", None),
            )  # never re-asked

    def test_a_synthetic_receipt_without_purge_still_passes(self):
        self.assertIsNone(edge.bad_receipt_field(self.receipt()))
        self.assertNotIn("purge", self.receipt())

    def test_unavailable_malformed_and_timeout_states(self):
        def timed_out(data):
            raise edge.EdgeError("FIT_EDGE_TIMEOUT")

        for answer, code in (
            (lambda data: b"", "FIT_EDGE_NO_REPLY"),
            (lambda data: b"not json", "FIT_EDGE_OFF_CONTRACT"),
            (lambda data: json.dumps({"schema": "other", "status": "OK"}).encode(), "FIT_EDGE_OFF_CONTRACT"),
            (timed_out, "FIT_EDGE_TIMEOUT"),
            (lambda data: reply(data, status="TIMEOUT", judgment_raw=None), "FIT_EDGE_TIMEOUT"),
            (lambda data: reply(data, status="TIMEOUT_ORPHAN", judgment_raw=None), "FIT_EDGE_TIMEOUT_ORPHAN"),
            (lambda data: reply(data, status="ERROR", judgment_raw=None), "FIT_EDGE_ERROR"),
        ):
            self.setUp()
            self.job(1)
            endpoint = Endpoint(answer)
            counts = self.run_cloud(SHADOW, endpoint)
            self.assertEqual(
                (counts["cloud_fit"], len(endpoint.sent)), (f"DEGRADED({code})", 1), code
            )  # one attempt, no retry
            self.assertEqual(
                self.row(1, ("cloud_status", "cloud_reason", "cloud_score")), ("DEGRADED", code, None), code
            )  # a model may have run: never re-asked

    def test_the_call_respects_the_ticks_actual_remaining_alarm(self):
        import signal

        self.job(1)
        previous = signal.signal(signal.SIGALRM, lambda *a: None)
        try:
            for alarm, calls in ((100, 0), (200, 1)):
                signal.alarm(alarm)
                counts = self.run_cloud(SHADOW, Endpoint())
                signal.alarm(0)
                self.assertEqual(counts["cloud_calls"], calls, alarm)
        finally:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, previous)
        self.assertEqual(cloud.CALL_SECONDS, 165)


class Scoring(unittest.TestCase):
    def test_strong_match_is_go(self):
        r = evaluate("Technical Program Manager", "Beta", GOOD, PROFILE, TODAY)
        self.assertEqual(r.decision, "Go", r.line)
        self.assertGreaterEqual(r.score, GO_THRESHOLD)
        self.assertTrue(r.line.startswith(f"[{r.score}%] Go | Strengths:"))
        self.assertEqual(set(r.buckets), {"Role/Seniority", "Functional", "Technical/Platform", "Delivery complexity"})

    def test_off_profile_posting_is_no_go_with_a_reason(self):
        text = (
            "Responsibilities\n• Build backend services as a software engineer\n• Write Rust and Go services\n\n"
            "Requirements\n• Experience with Rust, Terraform and Kubernetes\n• Experience with Kafka and Spark\n"
            "• Proficiency in distributed systems\n• 5+ years of experience in backend development\n"
        ) + "Filler words here. " * 80
        r = evaluate("Senior Software Engineer", "Beta", text, PROFILE, TODAY)
        self.assertEqual(r.decision, "No-Go")
        self.assertTrue(r.capped)
        self.assertLessEqual(r.score, 40)
        self.assertIn("Capped at 40", r.why)

    def test_committed_correction_is_direct_whatever_its_class(self):
        p = Profile(
            {
                "years": 10,
                "capabilities": [
                    {"id": "x", "label": "x", "class": "unsupported", "terms": ["netsuite"], "committed": True}
                ],
            }
        )
        r = evaluate("Manager", "B", "Requirements\n• Experience with NetSuite\n" + "pad " * 100, p, TODAY)
        self.assertEqual([i[2] for i in r.items if i[1] == "netsuite"], ["direct"])

    def test_inflated_requirement_counts_half(self):
        def weights(years):
            r = evaluate(
                "Manager",
                "B",
                f"Requirements\n• Must have {years}+ years of experience leading programs\n" + "pad " * 100,
                PROFILE,
                TODAY,
            )
            return [i[3] for i in r.items if i[1] == f"{years}+ years"]

        self.assertEqual(weights(10), [2.0])  # REQUIRED counts double
        self.assertEqual(weights(20), [1.0])  # 20 years is inflated: half of that

    def test_optional_gap_hurts_less_than_required_gap(self):
        req = "Requirements\n• Experience with Netsuite\n• Experience with Zorbix\n" + "pad " * 100
        opt = "Requirements\n• Experience with Netsuite\nPreferred\n• Experience with Zorbix\n" + "pad " * 100
        self.assertGreater(evaluate("M", "B", opt, PROFILE, TODAY).score, evaluate("M", "B", req, PROFILE, TODAY).score)

    def test_title_counts_less_than_the_description(self):
        r = evaluate("Wizard Lead", "B", GOOD, PROFILE, TODAY)
        self.assertEqual(r.decision, "Go", r.line)  # an unrecognised title does not sink a matching JD

    def test_exclusion_is_a_gate_not_a_score(self):
        clean = evaluate("Program Manager", "B", GOOD, PROFILE, TODAY)
        r = evaluate("Program Manager", "AcmeCorp Inc", GOOD, PROFILE, TODAY)
        self.assertEqual((r.decision, r.exclusion, r.score), ("No-Go", "acme", clean.score))  # Fit itself is untouched
        self.assertIn("Excluded: named employer", r.line)
        self.assertIn("professional Fit is", r.why)

    def test_a_stray_engineering_requirement_does_not_cap(self):
        r = evaluate(
            "Technical Program Manager",
            "B",
            GOOD + "\nRequirements\n• Experience with software development practices\n",
            PROFILE,
            TODAY,
        )
        self.assertFalse(r.capped)

    def test_dimensions_the_posting_does_not_activate_do_not_lower_fit(self):
        text = (
            "Responsibilities\n• Own the program roadmap\n• Drive program delivery for the team\n"
            + "pad words here " * 40
        )
        r = evaluate("Program Manager", "B", text, PROFILE, TODAY)
        self.assertGreaterEqual(r.score, 90)

    def test_direct_title_specialization_adds_three(self):
        text = "Responsibilities\n• Own the program roadmap\n• Drive program delivery\n" + "pad words here " * 40
        a = evaluate("Program Manager", "B", text, PROFILE, TODAY).score
        b = evaluate("Technical Program Manager", "B", text, PROFILE, TODAY).score
        self.assertEqual(b, min(100, a + 3))

    def test_provider_and_location_cannot_change_fit(self):
        a = evaluate("Program Manager", "B", GOOD, PROFILE, TODAY)
        b = evaluate("Program Manager", "B", GOOD + " Location: onsite in Paris. Salary $40k.", PROFILE, TODAY)
        self.assertEqual((a.score, a.buckets), (b.score, b.buckets))

    def test_too_short_is_unscorable_not_zero(self):
        r = evaluate("Program Manager", "B", "Short.", PROFILE, TODAY)
        self.assertEqual((r.decision, r.score), ("Unscorable", None))

    def test_deterministic_and_inflation_free_of_provider_scores(self):
        a = evaluate("Technical Program Manager", "Beta", GOOD, PROFILE, TODAY)
        self.assertEqual(a.line, evaluate("Technical Program Manager", "Beta", GOOD, PROFILE, TODAY).line)


class Stage(unittest.TestCase):
    def test_lane_decision_for_a_newsletter_job(self):
        from lifeos.jobs.fit import stage

        base = (1, "Technical Program Manager", "Beta", GOOD, "fp", "Newsletter")
        remote = stage.score_rows(
            [base + ("Remote - United States", "$120K/yr - $150K/yr", None, date(2026, 9, 30))], PROFILE, TODAY
        )[0]
        self.assertEqual((remote[3].status, remote[4], remote[5]), ("ADMIT", "US Remote", "remote"))
        onsite = stage.score_rows([base + ("Austin, TX (Hybrid)", None, None, date(2026, 9, 30))], PROFILE, TODAY)[0]
        self.assertEqual(onsite[3].status, "EXCLUDE")
        low = stage.score_rows([base + ("Remote", "$60K/yr", None, date(2026, 9, 30))], PROFILE, TODAY)[0]
        self.assertEqual(low[3].status, "EXCLUDE")  # explicit pay below $75K
        stale = stage.score_rows([base + ("Remote", None, date(2026, 8, 1), date(2026, 9, 30))], PROFILE, TODAY)[0]
        self.assertEqual(stale[3].status, "EXCLUDE")  # employer Posting Date beats First Surfaced
        gated = stage.score_rows(
            [(2, "Program Manager", "AcmeCorp Inc", GOOD, "fp", "Newsletter", "Remote", None, None, date(2026, 9, 30))],
            PROFILE,
            TODAY,
        )[0]
        self.assertEqual((gated[3].status, gated[2].decision), ("EXCLUDE", "No-Go"))

    def test_a_keep_list_credit_manager_product_role_is_not_excluded_by_the_financial_risk_title_rule(self):
        from lifeos.jobs.fit import stage

        london = (
            "Scale-Up",
            "London \u00b7 office \u00b7 United Kingdom",
            None,
            None,
            date(2026, 9, 30),
            "Scale-up:POSITIVE",
            "web:su-revolut-ltd",
        )
        kept = stage.score_rows([(1, "Credit Manager (Product)", "Revolut Ltd", GOOD, "fp") + london], PROFILE, TODAY)[
            0
        ]
        self.assertNotEqual(kept[3].status, "EXCLUDE")
        self.assertEqual(kept[2].exclusion, "finance_risk_domain")  # the rule still fires on the Fit result
        for title, company in (("Credit Manager (Risk)", "Revolut Ltd"), ("Credit Manager (Product)", "Acme Ltd")):
            other = stage.score_rows([(2, title, company, GOOD, "fp") + london], PROFILE, TODAY)[0]
            self.assertEqual(other[3].status, "EXCLUDE", (title, company))

    def test_a_thin_page_on_a_scale_up_boards_own_source_is_admitted_when_the_title_fits_and_never_excluded_for_fit(
        self,
    ):
        """The same page from any other source is judged as before."""
        from lifeos.jobs.fit import stage

        thin = "We are hiring a delivery lead to join our team in London. " * 4
        row = lambda source: (
            7,
            "Delivery Lead",
            "Example Ltd",
            thin,
            "fp",
            "Scale-Up",
            "London \u00b7 office \u00b7 United Kingdom",
            None,
            None,
            date(2026, 9, 30),
            "Scale-up:POSITIVE",
            source,
        )
        for score, want in ((40, "REVIEW"), (90, "ADMIT")):
            kept = stage.score_rows([row("web:su-example-ltd")], PROFILE, TODAY, fit={7: score})[0]
            self.assertEqual(kept[3].status, want, score)
        self.assertEqual(
            stage.score_rows([row("web:su-example-ltd")], PROFILE, TODAY, fit={7: 40})[0][3].reason,
            "Fit 40 below 72 (on Jim's keep list)",
        )
        other = stage.score_rows([row("web:greenhouse-example")], PROFILE, TODAY, fit={7: 40})[0]
        self.assertEqual(other[3].status, "EXCLUDE")

    def test_score_rows_is_pure_and_missing_profile_is_a_noop(self):
        from lifeos.jobs.fit import stage

        out = stage.score_rows([(1, "Technical Program Manager", "Beta", GOOD, "fp")], PROFILE, TODAY)
        self.assertEqual((out[0][0], out[0][2].decision), (1, "Go"))
        self.assertEqual(
            (out[0][3].status, out[0][3].reason), ("ADMIT", "remote assumed")
        )  # no office requirement: remote presumed
        self.assertEqual(stage.run(10, False, environ={})["profile"], "missing")


class KeptPromotion(unittest.TestCase):
    def test_only_kept_and_title_watch_jobs_are_promoted_from_resolved(self):
        from lifeos.jobs.fit import stage

        rows = [
            (
                1,
                "Revolut Ltd",
                "Product Designer (Platform)",
                "web:su-revolut-ltd",
                True,
                True,
                "REVIEW",
                False,
                "RESOLVED",
                None,
            ),
            (
                2,
                "Revolut Ltd",
                "Software Engineer",
                "web:su-revolut-ltd",
                True,
                True,
                "REVIEW",
                False,
                "RESOLVED",
                None,
            ),
            (3, "Otto Car", "Anything", "web:titlewatch:su-otto", True, True, "REVIEW", False, "RESOLVED", None),
            (4, "Other", "Product Designer (Platform)", "lensa", True, True, "REVIEW", False, "RESOLVED", None),
            (
                5,
                "Revolut Ltd",
                "Operations Manager (Revenue)",
                "web:su-revolut-ltd",
                False,
                False,
                "REVIEW",
                False,
                "RESOLVED",
                None,
            ),
            (
                6,
                "Revolut Ltd",
                "Partnerships Manager (Lifestyle)",
                "web:su-revolut-ltd",
                True,
                True,
                "REVIEW",
                True,
                "RESOLVED",
                None,
            ),
            (
                7,
                "Revolut Ltd",
                "Operations Manager (Revenue)",
                "web:su-revolut-ltd",
                True,
                False,
                "REVIEW",
                False,
                "READY",
                None,
            ),
            (
                8,
                "Sixfold",
                "Product Manager",
                "discover",
                True,
                True,
                "REVIEW",
                False,
                "RESOLVED",
                "listing",
            ),  # a listing lead is promoted like a title-watch find
            (9, "Sixfold", "Product Manager", "discover", True, True, "REVIEW", False, "RESOLVED", None),
        ]  # a discover job with a real employer link is not
        updated = []

        class Cur:
            def execute(self, sql, params=()):
                if sql.startswith("UPDATE"):
                    updated.append(params[1])

            def fetchall(self):
                return rows

        out = stage.promote_kept(Cur())
        self.assertEqual([u for u in updated if isinstance(u, int)], [1, 3, 8])
        self.assertEqual((out["promoted"], out["kept_resolved"], out["no_link"], out["has_page"]), (3, 5, 1, 1))


class ExtractionCorrections(unittest.TestCase):
    """(10446 / 10472): five extraction defects left after #334, on invented employers."""

    def test_a_product_manager_title_that_names_product_marketing_is_not_capped(self):
        for title in (
            "Senior Product Manager — Product Marketing Platform",
            "Product Owner, Product Marketing Integrations",
        ):
            r = evaluate(title, "Acme", GOOD, PROFILE, TODAY)
            self.assertFalse(r.capped, title)
        for title in (
            "Product Marketing Manager",
            "Head of Product Marketing",
            "Senior Product Marketer",
            "Director, Product Marketing",
        ):
            r = evaluate(title, "Acme", GOOD, PROFILE, TODAY)
            self.assertTrue(r.capped, title)
            self.assertLessEqual(r.score, 40, title)

    def test_a_product_manager_posting_that_mentions_product_marketing_is_not_a_marketing_profession(self):
        text = (
            "Responsibilities\n• Partner with product marketing on launches\n• Work with product marketing on positioning\n"
            "• Brief product marketing on the roadmap\n• Own the program roadmap and drive delivery across multiple teams\n\n"
            "Requirements\n• 8+ years of experience in program management delivering enterprise software\n"
        )
        self.assertFalse(evaluate("Senior Product Manager", "Acme", text, PROFILE, TODAY).capped)

    def test_a_role_intro_inside_an_employer_about_section_is_kept(self):
        text = (
            "About Northwind\nNorthwind builds commerce and ERP software for retailers.\n"
            "We are seeking a Senior Technical Program Manager to own delivery of our platform migration across multiple teams.\n\n"
            "Responsibilities\n• Own the program roadmap\n"
        )
        units = extract.parse(text)
        intro = next(u for u in units if u.text.startswith("We are seeking"))
        self.assertEqual(intro.section, "summary")
        self.assertEqual(
            next(u for u in units if u.text.startswith("Northwind builds")).section, "skip"
        )  # the employer copy stays out

    def test_a_requirement_bullet_is_never_a_heading(self):
        text = (
            "Requirements\n- Experience launching enterprise software\n- 2+ years of program management\n"
            "- Experience working with cloud-based SOA platforms\n* Experience with NetSuite\n"
        )
        units = extract.parse(text)
        self.assertEqual([u.section for u in units], ["required"] * 4)
        for line in (
            "- Experience launching enterprise software",
            "* Experience with NetSuite",
            "1. Experience with NetSuite",
        ):
            self.assertIsNone(extract._heading(line), line)
        self.assertEqual(extract._heading("**Requirements**"), "required")  # a bold heading is still a heading

    def test_employer_culture_and_perks_are_not_duties(self):
        for line in ("Why you will love working at Northwind", "Why You'll Love Working Here", "Life at Northwind"):
            self.assertEqual(extract._heading(line), "skip", line)
        text = (
            "Requirements\n• 8+ years of experience in program management\n\nWhy you will love working at Northwind\n"
            "• You will get a generous learning budget and 5 years of vesting\n"
        )
        self.assertEqual(
            [u.text for u in extract.requirement_units(extract.parse(text))],
            ["8+ years of experience in program management"],
        )

    def test_an_employer_product_name_in_about_is_not_a_heading(self):
        text = (
            "About Northwind\nNorthwind Experience Manager\nNorthwind Experience Manager helps brands publish content with 5 years of history.\n\n"
            "Requirements\n• 8+ years of experience in program management\n"
        )
        units = extract.parse(text)
        self.assertEqual([u.section for u in units if "Northwind" in u.text], ["skip", "skip"])
        self.assertEqual(
            [u.text for u in extract.requirement_units(units)], ["8+ years of experience in program management"]
        )
        self.assertEqual(extract._heading("Northwind Experience Manager"), "required")
