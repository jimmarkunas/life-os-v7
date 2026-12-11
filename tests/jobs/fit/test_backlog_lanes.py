from tests.jobs.fit.test_backlog import *


class FailureReachesTheRun(Batch):
    """Career TL review of #350 (3b07c08): the batch step is continue-on-error, so its failure must be carried by the
    finish job's lane aggregation
    """

    def workflow(self):
        import pathlib
        import yaml

        data = yaml.safe_load(wftext.logical("hourly"))
        steps = data["jobs"]["manual_fit"]["steps"]  # the manual stages run in their own jobs, the tick in finish
        return (
            data,
            steps,
            next(s for s in steps if s.get("id") == "fit_cloud_backlog"),
            next(s for s in steps if s.get("id") == "lanes"),
        )

    def lanes(self, lanes, outcome):
        import os
        import pathlib
        import re
        import subprocess
        import tempfile

        script = re.sub(
            r"\$\{\{\s*([^}]+?)\s*\}\}",
            lambda m: outcome if m.group(1) == "steps.fit_cloud_backlog.outcome" else "success",
            lanes["run"],
        )
        with tempfile.TemporaryDirectory() as directory:
            output = pathlib.Path(directory, "out")
            done = subprocess.run(
                ["bash", "-e", "-c", script],
                env={**os.environ, "GITHUB_OUTPUT": str(output)},
                capture_output=True,
                text=True,
                check=False,
            )
            return (
                done.returncode,
                done.stdout.strip(),
                next(line for line in output.read_text().splitlines() if line.startswith("failed=")),
            )

    def test_a_failed_batch_fails_the_manual_fit_job_and_names_the_stage_while_a_clean_or_absent_batch_stays_green(
        self,
    ):
        data, steps, step, lanes = self.workflow()
        self.assertTrue(step.get("continue-on-error"))  # later stages still run after a failed batch...
        self.assertIn("python -m lifeos.run fit-cloud-backlog", step["run"])
        self.assertNotIn("|| true", step["run"])  # ...
        self.assertEqual(
            (lanes.get("if"), data["jobs"]["manual_fit"]["outputs"]["failed"]),
            ("${{ always() }}", "${{ steps.lanes.outputs.failed }}"),
        )
        self.assertLess(steps.index(step), steps.index(lanes))
        self.assertEqual(
            self.lanes(lanes, "failure"), (1, "FAILED STAGES: fit_cloud_backlog", "failed=fit_cloud_backlog")
        )
        self.assertEqual(self.lanes(lanes, "success"), (0, "", "failed="))
        self.assertEqual(
            self.lanes(lanes, "skipped"), (0, "", "failed=")
        )  # a tick or any other dispatch never runs the step

    def test_the_stage_exits_1_on_a_degraded_batch_and_0_on_a_clean_one(self):
        import contextlib
        import io
        from lifeos import run as lifeos_run

        for counts, code in (
            ({"cloud_fit": "DEGRADED(LEDGER_SYNC_INCOMPLETE)", "failed": 1}, 1),
            ({"cloud_fit": "DEGRADED(BACKLOG_NOT_AUTHORIZED)", "failed": 1}, 1),
            ({"cloud_fit": "OK", "failed": 0}, 0),
        ):
            out, err = io.StringIO(), io.StringIO()
            with (
                mock.patch.object(backlog, "run", return_value=counts),
                contextlib.redirect_stdout(out),
                contextlib.redirect_stderr(err),
            ):
                self.assertEqual(lifeos_run.main(["fit-cloud-backlog", "--limit", "3", "--live"]), code, counts)
            self.assertEqual(err.getvalue().strip(), "FIT-CLOUD-BACKLOG FAILED: FIT_CLOUD_DEGRADED" if code else "")

    def test_a_real_degraded_batch_reaches_exit_1_end_to_end(self):
        import contextlib
        import io
        import os
        from lifeos import run as lifeos_run

        self.titled(1, "Program Manager A", status="PUBLISHED", page="page-1")
        real = backlog.run
        with (
            mock.patch.object(stage.store, "connect", return_value=self.db),
            mock.patch.object(stage.fit_profile, "load", return_value=PROFILE),
            mock.patch.object(stage.sponsors, "load", return_value=None),
            mock.patch.object(edge, "exchange", Endpoint(measured)),
            mock.patch.object(backlog.ledger, "verify", return_value=backlog.ledger.OK),
            mock.patch.object(backlog.guard, "protection", return_value=None),
            mock.patch.object(backlog.edge, "limits", side_effect=self.report),
            mock.patch.object(backlog.fit_sync, "run", return_value={"due": 1, "synced": 0, "failed": 1}),
            mock.patch.dict(os.environ, ENV),
            mock.patch.object(
                backlog, "run", side_effect=lambda limit, live: real(limit, live, os.environ, client=mock.Mock())
            ),
            contextlib.redirect_stdout(io.StringIO()) as out,
            contextlib.redirect_stderr(io.StringIO()) as err,
        ):
            code = lifeos_run.main(["fit-cloud-backlog", "--limit", "3", "--live"])
        self.assertEqual(
            (code, err.getvalue().strip()), (1, "FIT-CLOUD-BACKLOG FAILED: FIT_CLOUD_DEGRADED")
        )  # the batch's own failure -> exit 1 -> a failed step
        self.assertIn('"cloud_fit": "DEGRADED(LEDGER_SYNC_INCOMPLETE)"', out.getvalue())
        self.assertEqual(self.row(1, ("score", "cloud_status")), (90, "CANARY"))  # the score is kept


class KeepListRolesAreRedecided(Batch):
    """A role put on Jim's keep list AFTER the cloud had scored and excluded it is re-decided from its stored cloud score
    by the current lane policy
    """

    def excluded(self, job_id, title, company="Revolut Ltd", score=58):
        self.titled(job_id, title, status="EXCLUDED_FIT", admission="EXCLUDE", cloud_status="CANARY")
        self.db.raw.execute(
            "UPDATE v7_jobs SET company=?, lane='Scale-Up', location_text='London · office · United Kingdom', route_evidence='Scale-up:POSITIVE',"
            " source='web:su-example-ltd', unresolved_reason='lane_exclude' WHERE id=?",
            (company, job_id),
        )
        self.db.raw.execute(
            "UPDATE v7_job_fit SET cloud_score=?, cloud_confidence='high', cloud_rationale='Aligned on delivery ownership.', cloud_model='gpt-6-luna',"
            " admission_reason=? WHERE job_id=?",
            (score, f"Fit {score} below 60", job_id),
        )

    def redecide(self):
        counts = {"gated": 0, "revived": 0}
        with mock.patch.object(stage.store, "connect", return_value=self.db):
            with self.db.cursor() as cursor:
                return stage.repromote_kept(cursor, PROFILE, T.date(), True, counts, None)

    def test_a_keep_list_role_excluded_under_the_old_policy_goes_back_to_review_with_its_score_untouched(self):
        self.excluded(1, "Product Owner (UX)")
        self.assertEqual(self.redecide(), (1, 0))
        score, admission, reason, cloud_status = self.row(1, ("score", "admission", "admission_reason", "cloud_status"))
        self.assertEqual((score, admission, cloud_status), (58, "REVIEW", "CANARY"))
        self.assertIn("keep list", reason)
        self.assertEqual(self.db.raw.execute("SELECT status FROM v7_jobs WHERE id=1").fetchone()[0], "READY")
        self.assertEqual(self.redecide(), (0, 0))  # decided once: nothing is left to re-decide

    def test_a_role_the_audit_excluded_after_it_was_published_is_put_back_for_publishing(self):
        """audit.py leaves a trashed-page job as EXCLUDED_FIT / 'excluded_fit' with no page id"""
        self.excluded(1, "Product Owner (UX)")
        self.db.raw.execute("UPDATE v7_jobs SET unresolved_reason='excluded_fit', notion_page_id=NULL WHERE id=1")
        self.assertEqual(self.redecide(), (1, 0))
        self.assertEqual(self.row(1, ("admission",)), ("REVIEW",))
        self.assertEqual(
            self.db.raw.execute("SELECT status, unresolved_reason FROM v7_jobs WHERE id=1").fetchone(),
            ("READY", "requeued_fit"),
        )

    def test_an_audit_excluded_role_that_the_policy_still_excludes_stays_excluded(self):
        self.excluded(1, "Product Owner (UX)")
        self.db.raw.execute(
            "UPDATE v7_jobs SET unresolved_reason='excluded_fit', location_text='Lagos, Nigeria' WHERE id=1"
        )
        self.redecide()
        self.assertEqual(self.row(1, ("admission",)), ("EXCLUDE",))
        self.assertEqual(self.db.raw.execute("SELECT status FROM v7_jobs WHERE id=1").fetchone()[0], "EXCLUDED_FIT")

    def test_roles_not_on_the_keep_list_are_never_touched(self):
        self.excluded(1, "Product Owner (Crypto)")
        self.excluded(2, "Product Owner (UX)", company="Acme Ltd")
        self.assertEqual(self.redecide(), (0, 0))
        for job_id in (1, 2):
            self.assertEqual(self.row(job_id, ("admission", "cloud_status")), ("EXCLUDE", "CANARY"))
            self.assertEqual(
                self.db.raw.execute("SELECT status FROM v7_jobs WHERE id=?", (job_id,)).fetchone()[0], "EXCLUDED_FIT"
            )

    def test_a_published_or_applied_page_is_never_revived(self):
        self.excluded(1, "Product Owner (UX)")
        self.db.raw.execute("UPDATE v7_jobs SET notion_page_id='page-1' WHERE id=1")
        self.assertEqual(self.redecide(), (0, 0))
        self.assertEqual(self.row(1, ("admission",)), ("EXCLUDE",))

    def test_the_fit_stage_does_it_only_when_live_and_gated(self):
        self.excluded(1, "Product Owner (UX)")
        env = {**ENV, "V7_CLOUD_FIT": "off"}
        with self.fit_stage():
            self.assertNotIn("kept_redecided", stage.run(10, False, env))
            self.assertNotIn("kept_redecided", stage.run(10, True, {**env, "V7_FIT_GATE": "false"}))
            self.assertEqual(self.row(1, ("admission",)), ("EXCLUDE",))
            counts = stage.run(10, True, env)
        self.assertEqual((counts["kept_redecided"], counts["kept_redecide_failed"], counts["failed"]), (1, 0, 0))
        self.assertEqual(self.row(1, ("admission",)), ("REVIEW",))


class ParallelLanes(Batch):
    """a batch keeps up to V7_CLOUD_FIT_PARALLEL calls in flight, one per Oracle lane."""

    TWO = {**ENV, "V7_CLOUD_FIT_PARALLEL": "2"}

    def test_two_calls_are_in_flight_at_once_and_every_job_is_asked_once_and_promoted(self):
        for i in range(1, 6):
            self.titled(i, f"Program Manager {i}", score=90 - i)
        both = threading.Barrier(2, timeout=5)
        arrivals, lock = [], threading.Lock()

        def answer(data):
            with lock:
                arrivals.append(data)
                n = len(arrivals)
            if n <= 2:
                both.wait()
            return reply(
                data,
                receipt={
                    **RECEIPT,
                    "usage": USAGE,
                    "agent": "fit2" if n % 2 == 0 else "fit",
                },  # each lane names its own agent
                judgment_raw=json.dumps(
                    {"score": 90, "rationale": "Aligned on delivery ownership.", "confidence": "high"}
                ),
            )

        endpoint = Endpoint(answer)
        counts = self.batch(10, endpoint, environ=self.TWO)
        self.assertEqual(sorted(self.asked(endpoint)), [f"Program Manager {i}" for i in range(1, 6)])
        self.assertEqual(
            (
                counts["cloud_fit"],
                counts["cloud_calls"],
                counts["cloud_ok"],
                counts["cloud_promoted"],
                counts["failed"],
            ),
            ("OK", 5, 5, 5, 0),
        )
        self.assertEqual([self.status(i) for i in range(1, 6)], ["CANARY"] * 5)
        self.assertEqual(counts["cloud_tokens_total"], 5 * USAGE["total_tokens"])

    def test_busy_from_a_lane_oracle_does_not_have_releases_that_job_and_the_batch_continues_with_fewer_calls(self):
        for i in range(1, 6):
            self.titled(i, f"Program Manager {i}", score=90 - i)
        active, lock = [0], threading.Lock()

        def one_lane(data):
            with lock:
                if active[0]:
                    return refusal(data, status="BUSY")
                active[0] += 1
            time.sleep(0.5)
            with lock:
                active[0] -= 1
            return measured(data)

        counts = self.batch(10, Endpoint(one_lane), environ={**ENV, "V7_CLOUD_FIT_PARALLEL": "3"})
        statuses = [self.status(i) for i in range(1, 6)]
        self.assertEqual(
            (counts["cloud_fit"], counts["failed"], counts["cloud_busy"], counts["cloud_promoted"]), ("OK", 0, 2, 3)
        )
        self.assertEqual((statuses.count("CANARY"), statuses.count(None)), (3, 2))

    def test_a_stop_while_another_call_is_in_flight_records_that_answer_and_sends_nothing_more(self):
        for i in range(1, 5):
            self.titled(i, f"Program Manager {i}", score=90 - i)
        refused, arrivals, lock = threading.Event(), [], threading.Lock()

        def answer(data):
            with lock:
                arrivals.append(data)
                n = len(arrivals)
            if n == 1:
                refused.wait(5)
                time.sleep(0.3)
                return measured(data)
            refused.set()
            return reply(
                data, status="REFUSED", reason="QUOTA_RESERVE", judgment_raw=None, receipt=None, quota=metered(50)
            )

        endpoint = Endpoint(answer)
        counts = self.batch(10, endpoint, environ=self.TWO)
        self.assertEqual(
            (
                len(endpoint.sent),
                counts["cloud_calls"],
                counts["cloud_quota_reserve"],
                counts["cloud_promoted"],
                counts["cloud_fit"],
            ),
            (2, 2, 1, 1, "OK"),
        )
        statuses = [self.status(i) for i in range(1, 5)]
        self.assertEqual((statuses.count("CANARY"), statuses.count(None)), (1, 3))  # the in-flight answer kept

    def test_a_job_failure_in_one_lane_is_recorded_while_the_other_lanes_answer_is_kept(self):
        for i in range(1, 4):
            self.titled(i, f"Program Manager {i}", score=90 - i)
        arrivals, lock = [], threading.Lock()

        def answer(data):
            with lock:
                arrivals.append(data)
                n = len(arrivals)
            if n == 1:
                return reply(data, status="TIMEOUT", judgment_raw=None)
            time.sleep(0.3)
            return measured(data)

        counts = self.batch(10, Endpoint(answer), environ=self.TWO)
        statuses = [self.status(i) for i in range(1, 4)]
        self.assertEqual(
            (counts["cloud_fit"], counts["cloud_failed"], counts["cloud_promoted"]),
            ("DEGRADED(FIT_EDGE_TIMEOUT)", 1, 1),
        )
        self.assertEqual(sorted(s or "-" for s in statuses), ["-", "CANARY", "DEGRADED"])

    def test_a_job_too_large_to_ask_is_recorded_and_counted_but_never_fails_the_batch_or_the_run(self):
        long = GOOD + "".join(
            f"• Own program delivery stream {n} across engineering, data and finance teams\n" for n in range(400)
        )  # a real description, far over the frame
        self.titled(1, "Program Manager 1", score=90, text=long)  # frame refuses it before anything is sent
        for i in (2, 3):
            self.titled(i, f"Program Manager {i}", score=90 - i)
        endpoint = Endpoint(measured)
        counts = self.batch(10, endpoint)
        self.assertEqual((counts["cloud_fit"], counts["cloud_degraded"], counts["failed"]), ("OK", 0, 0))
        self.assertEqual(counts["cloud_job_too_large"], {"FIT_EDGE_REQUEST_TOO_LARGE": 1})  # still reported, by code
        self.assertEqual((counts["cloud_promoted"], len(endpoint.sent)), (2, 2))  # the batch went on with the other two
        self.assertEqual(
            self.row(1, ("cloud_status", "cloud_reason"))[:2], ("DEGRADED", "FIT_EDGE_REQUEST_TOO_LARGE")
        )  # recorded on its row: never re-asked
        self.assertEqual(self.batch(10, Endpoint(measured))["cloud_calls"], 0)  # a second batch asks nobody again

    def test_oracle_refusing_every_job_for_size_stops_after_three_and_degrades_the_run(self):
        for i in range(1, 8):
            self.titled(i, f"Program Manager {i}", score=90 - i)
        endpoint = Endpoint(lambda data: reply(data, status="OVERSIZE", judgment_raw=None))
        counts = self.batch(10, endpoint)
        self.assertEqual(len(endpoint.sent), cloud.SIZE_STOP)  # stopped: only three rows were marked
        self.assertEqual((counts["cloud_fit"], counts["failed"]), ("DEGRADED(FIT_EDGE_ALL_TOO_LARGE)", 1))
        self.assertEqual(counts["cloud_job_too_large"], {"FIT_EDGE_OVERSIZE": cloud.SIZE_STOP})
        self.assertEqual(
            sum(1 for i in range(1, 8) if self.status(i) is None), 7 - cloud.SIZE_STOP
        )  # the rest stay unasked

    def test_a_few_oversize_jobs_among_judged_ones_never_stop_or_degrade(self):
        for i in range(1, 6):
            self.titled(i, f"Program Manager {i}", score=90 - i)
        seen = []

        def answer(data):
            seen.append(data)
            return measured(data) if len(seen) % 2 else reply(data, status="OVERSIZE", judgment_raw=None)

        counts = self.batch(10, Endpoint(answer))
        self.assertEqual((counts["cloud_fit"], counts["failed"], len(seen)), ("OK", 0, 5))
        self.assertEqual(counts["cloud_job_too_large"], {"FIT_EDGE_OVERSIZE": 2})

    def test_two_jobs_too_large_for_v7s_own_frame_alone_never_fail_the_run(self):
        long = GOOD + "".join(
            f"• Own program delivery stream {n} across engineering, data and finance teams\n" for n in range(400)
        )
        for i in (1, 2):
            self.titled(i, f"Program Manager {i}", score=90 - i, text=long)
        counts = self.batch(10, Endpoint(measured))
        self.assertEqual((counts["cloud_fit"], counts["failed"]), ("OK", 0))
        self.assertEqual(counts["cloud_job_too_large"], {"FIT_EDGE_REQUEST_TOO_LARGE": 2})

    def test_the_size_stop_degrades_even_when_a_parallel_lane_was_judged(self):
        for i in range(1, 9):
            self.titled(i, f"Program Manager {i}", score=90 - i)
        seen, lock = [], threading.Lock()

        def answer(data):
            with lock:
                seen.append(data)
                n = len(seen)
            if n == 4:
                time.sleep(0.3)
                return measured(data)  # a lane already in flight answers after the stop
            return reply(data, status="OVERSIZE", judgment_raw=None)

        counts = self.batch(10, Endpoint(answer), environ=self.TWO)
        self.assertEqual((counts["cloud_fit"], counts["failed"]), ("DEGRADED(FIT_EDGE_ALL_TOO_LARGE)", 1))
        self.assertLess(len(seen), 8)

    def batch_with_rejections(self, total, rejected):
        """`total` jobs"""
        for i in range(1, total + 1):
            self.titled(i, f"Program Manager {i}", score=90)
        arrivals = []

        def answer(data):
            arrivals.append(1)
            if len(arrivals) <= rejected:
                return reply(
                    data, receipt={**RECEIPT, "usage": USAGE}, judgment_raw='{"ok": true}'
                )  # not the contracted shape: JUDGMENT_REJECTED
            return measured(data)

        return self.batch(total + 5, Endpoint(answer), environ={**ENV, "V7_CLOUD_FIT_BACKLOG_MAX": str(total + 5)})

    def test_a_few_rejected_judgments_are_counted_but_do_not_fail_the_batch_or_the_run(self):
        for total, rejected in ((10, 1), (10, 3), (40, 4)):  # 1 of 10
            with self.subTest(total=total, rejected=rejected):
                self.setUp()
                counts = self.batch_with_rejections(total, rejected)
                self.assertEqual(
                    (counts["cloud_fit"], counts["cloud_degraded"], counts["cloud_failed"], counts["failed"]),
                    ("OK", 0, 0, 0),
                )
                self.assertEqual((counts["cloud_job_rejected"], counts["cloud_calls"]), (rejected, total))
                self.assertEqual(
                    (counts["cloud_promoted"], self.status(1)), (total - rejected, "DEGRADED")
                )  # recorded on its row, never re-asked

    def test_many_rejected_judgments_still_fail_the_batch(self):
        for total, rejected in (
            (10, 4),
            (20, 4),
            (30, 5),
            (10, 10),
        ):  # 40%, 20%, 17%, 100%: more than 3 and more than 10%
            with self.subTest(total=total, rejected=rejected):
                self.setUp()
                counts = self.batch_with_rejections(total, rejected)
                self.assertEqual(
                    (counts["cloud_fit"], counts["cloud_degraded"], counts["failed"]),
                    ("DEGRADED(FIT_EDGE_JUDGMENT_REJECTED)", 1, 1),
                )
                self.assertEqual((counts["cloud_job_rejected"], counts["cloud_failed"]), (rejected, rejected))

    def test_the_setting_is_one_unless_it_is_a_whole_number_from_1_to_3(self):
        for raw, want in (
            (None, 1),
            ("", 1),
            ("1", 1),
            ("2", 2),
            (" 3 ", 3),
            ("4", 1),
            ("0", 1),
            ("-2", 1),
            ("two", 1),
            ("2.5", 1),
        ):
            self.assertEqual(cloud.parallel({} if raw is None else {"V7_CLOUD_FIT_PARALLEL": raw}), want, raw)
