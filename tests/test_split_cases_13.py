from tests.platform.test_gate import *  # noqa: F403,F405


class Incident(unittest.TestCase):
    OPEN, CLOSE = ("T", "B", "page"), ("R", "", "info")

    def sync(self, api, signal, push, now=None):
        old = gate._api
        gate._api = api
        try:
            return gate.sync_incident("lbl", "title", "body", signal, self.OPEN, self.CLOSE, push=push, now=now or NOW)
        finally:
            gate._api = old

    def test_a_new_incident_pushes_first_then_opens_the_issue(self):
        order, api = [], FakeGitHub()
        inner = api.__call__
        result = self.sync(
            lambda path, method="GET", body=None: (
                order.append(f"{method} {path.split('?')[0]}"),
                inner(path, method, body),
            )[1],
            True,
            lambda *a: (order.append("push"), True)[1],
        )
        self.assertEqual((result, order.index("push") < order.index("POST issues")), ("opened", True))
        self.assertEqual(api.calls[-1][2]["labels"], ["lbl"])

    def test_a_push_that_is_not_accepted_leaves_the_incident_open_and_retryable(self):
        api = FakeGitHub()
        self.assertEqual(self.sync(api, True, lambda *a: False), "opened")
        self.assertEqual(api.calls[-1][2]["labels"], ["lbl", gate.PENDING])

    def test_a_pending_incident_is_pushed_again_and_the_label_cleared_only_when_accepted(self):
        pending = {"number": 7, "labels": [{"name": "lbl"}, {"name": gate.PENDING}]}
        failed, api = [], FakeGitHub([pending])
        self.assertEqual(self.sync(api, True, lambda *a: False), "retried")
        self.assertEqual(api.writes(), [])  # still pending: the next run tries again
        api = FakeGitHub([pending])
        self.assertEqual(self.sync(api, True, lambda *a: True), "retried")
        self.assertEqual(api.writes(), [("DELETE", "issues/7/labels/push-pending")])

    def test_an_open_incident_is_not_pushed_again(self):
        pushed, api = [], FakeGitHub([{"number": 7, "labels": [{"name": "lbl"}]}])
        self.assertIsNone(self.sync(api, True, lambda *a: pushed.append(a) or True))
        self.assertEqual((pushed, api.writes()), ([], []))  # dedupe: no timestamps, no reminder

    @staticmethod
    def issue(opened_h, quiet_h, labels=("lbl",)):
        stamp = lambda h: (NOW - dt.timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
        return {
            "number": 7,
            "labels": [{"name": n} for n in labels],
            "created_at": stamp(opened_h),
            "updated_at": stamp(quiet_h),
        }

    def test_an_incident_still_true_after_three_quiet_hours_re_pages_and_records_it(self):
        pushed, api = [], FakeGitHub([self.issue(opened_h=7, quiet_h=3)])
        self.assertEqual(self.sync(api, True, lambda *a: pushed.append(a) or True), "reminded")
        self.assertEqual(
            pushed, [("Still open: T", "B Still open after 7 h.", "page")]
        )  # same key and severity as the first page
        self.assertEqual(api.writes(), [("POST", "issues/7/comments")])  # the comment restarts the clock

    def test_no_reminder_inside_the_window_or_when_the_signal_is_unchanged_or_recovered(self):
        for signal, quiet in ((True, 2.9), (None, 10)):  # unchanged = recovering: never nags
            pushed, api = [], FakeGitHub([self.issue(opened_h=12, quiet_h=quiet)])
            self.assertIsNone(self.sync(api, signal, lambda *a, pushed=pushed: pushed.append(a) or True))
            self.assertEqual((pushed, api.writes()), ([], []))
        pushed, api = [], FakeGitHub([self.issue(opened_h=12, quiet_h=10)])
        self.assertEqual(
            self.sync(api, False, lambda *a: pushed.append(a) or True), "closed"
        )  # recovered: the recovery push only
        self.assertEqual(pushed, [self.CLOSE])

    def test_an_info_incident_is_never_re_paged(self):
        """the deploy-drift incident (INFO) re-paged every 3 hours for 76 hours."""
        pushed, api = [], FakeGitHub([self.issue(opened_h=76, quiet_h=10)])
        old = gate._api
        gate._api = api
        try:
            got = gate.sync_incident(
                "lbl",
                "title",
                "body",
                True,
                ("T", "B", "info"),
                ("C", "R", "info"),
                push=lambda *a: pushed.append(a) or True,
                now=NOW,
            )
        finally:
            gate._api = old
        self.assertIsNone(got)
        self.assertEqual((pushed, api.writes()), ([], []))

    def test_a_failing_incident_is_not_re_paged_once_a_tick_has_passed(self):
        pushed, api = [], FakeGitHub([self.issue(opened_h=19, quiet_h=3.5, labels=(gate.FAIL_LABEL,))])
        runs = [ago(0.5, "success", rid=1), ago(2, rid=2), ago(3, rid=3), ago(4, rid=4)]
        old = (gate._api, gate._push)
        gate._api = lambda path, *a, **k: {"workflow_runs": runs} if "workflows/hourly" in path else api(path, *a, **k)
        gate._push = lambda *a: pushed.append(a[0]) or True
        try:
            gate.watch(NOW, checkin=False)
        finally:
            gate._api, gate._push = old
        self.assertNotIn("Still open: V7 hourly runs failing repeatedly", pushed)

    def test_a_refused_reminder_writes_nothing_so_the_next_run_tries_again(self):
        api = FakeGitHub([self.issue(opened_h=5, quiet_h=4)])
        self.assertEqual(
            self.sync(api, True, lambda *a: False), "reminded"
        )  # muted, switched off, flood cap or ntfy down
        self.assertEqual(api.writes(), [])

    def test_a_pending_incident_is_retried_not_reminded(self):
        pushed, api = [], FakeGitHub([self.issue(opened_h=5, quiet_h=4, labels=("lbl", gate.PENDING))])
        self.assertEqual(self.sync(api, True, lambda *a: pushed.append(a) or True), "retried")
        self.assertEqual(pushed, [self.OPEN])

    def test_watch_re_pages_a_long_stall_once_per_window(self):
        runs, pushed = [ago(10, "success", rid=1)], []
        api = FakeGitHub([self.issue(opened_h=8, quiet_h=3.5, labels=(gate.LABEL,))])
        old = (gate._api, gate._push)
        gate._api = lambda path, *a, **k: {"workflow_runs": runs} if "workflows/hourly" in path else api(path, *a, **k)
        gate._push = lambda *a: pushed.append(a) or True
        try:
            gate.watch(NOW)
        finally:
            gate._api, gate._push = old
        self.assertIn(
            (
                "Still open: V7 pipeline stalled",
                "No hourly run has succeeded for 2.5 hours. Check cron-job.org and the Actions tab. Still open after 8 h.",
                "page",
                "pipeline_stalled",
            ),
            pushed,
        )

    def test_recovery_pushes_once_and_closes_the_issue(self):
        pushed, api = [], FakeGitHub([{"number": 7, "labels": [{"name": "lbl"}]}])
        self.assertEqual(self.sync(api, False, lambda *a: pushed.append(a) or True), "closed")
        self.assertEqual((pushed, api.writes()), ([self.CLOSE], [("PATCH", "issues/7")]))

    def test_recovery_with_nothing_open_and_an_unchanged_signal_do_nothing(self):
        pushed = []
        for signal, issues in ((False, []), (None, [{"number": 7, "labels": []}])):
            api = FakeGitHub(issues)
            self.assertIsNone(self.sync(api, signal, lambda *a: pushed.append(a) or True))
            self.assertEqual(api.writes(), [])
        self.assertEqual(pushed, [])

    def test_watch_pages_on_repeated_failures_even_when_other_runs_succeed(self):
        pushed, api = [], FakeGitHub()
        runs = [ago(1, "success", rid=1), ago(2, rid=2), ago(9, rid=3), ago(20, rid=4)]
        old = (gate._api, gate._push)
        gate._api = lambda path, *a, **k: {"workflow_runs": runs} if "workflows/hourly" in path else api(path, *a, **k)
        gate._push = lambda *a: pushed.append(a[0]) or True
        try:
            self.assertEqual(gate.watch(NOW), 0)
        finally:
            gate._api, gate._push = old
        self.assertEqual(pushed, ["V7 hourly runs failing repeatedly"])
