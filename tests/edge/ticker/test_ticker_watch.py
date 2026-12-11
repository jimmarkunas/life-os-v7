from tests.edge.ticker.test_ticker import *  # noqa: F403,F405


class Watch(unittest.TestCase):
    def test_the_switches_come_from_the_store_and_no_checkin_is_sent(self):
        calls, env = [], {}
        github = FakeGitHub({})
        code, _ = ticker.watch(
            TOKEN, TOPIC, github, run=lambda calls=calls, **k: calls.append(k), environ=env, store=STORE
        )
        self.assertEqual((code, calls, github.requests), ("WATCH_DONE", [{"checkin": False}], []))
        self.assertEqual(
            (env["ALERTS_ENABLED"], env["ALERT_SETTINGS"], env["GITHUB_REPOSITORY"], env["NTFY_TOPIC"]),
            ("on", '{"v":1}', "jimmarkunas/life-os-v7", TOPIC),
        )

    def test_with_a_bitwarden_store_the_switches_come_from_it_and_github_is_not_asked_for_them(self):
        calls, env = [], {}
        store = lambda: {"ALERTS_ENABLED": "on", "ALERTS_MUTED_UNTIL": "off", "ALERT_SETTINGS": "{}", "OTHER": "x"}  # noqa: E731
        code, _ = ticker.watch(
            TOKEN, TOPIC, FakeGitHub({}), run=lambda calls=calls, **k: calls.append(k), environ=env, store=store
        )
        self.assertEqual((code, calls), ("WATCH_DONE", [{"checkin": False}]))
        self.assertEqual((env["ALERTS_ENABLED"], env["ALERTS_MUTED_UNTIL"], env["ALERT_SETTINGS"]), ("on", "off", "{}"))
        self.assertNotIn("OTHER", env)

    def test_a_bitwarden_store_that_cannot_be_read_stops_before_the_watchdog_runs_with_no_status(self):
        def broken():
            raise RuntimeError("down")

        calls = []
        self.assertEqual(
            ticker.watch(
                TOKEN, TOPIC, FakeGitHub({}), run=lambda calls=calls, **k: calls.append(k), environ={}, store=broken
            ),
            ("TICKER_VARIABLES_UNREADABLE", None),
        )
        self.assertEqual(calls, [])

    def test_the_bwsalerts_credential_selects_bitwarden(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder)
        for name, value in (("github", TOKEN), ("ntfy", TOPIC), ("bwsalerts", "0.abc.def:ghi")):
            Path(folder, name).write_text(value)
        seen = []
        with (
            mock.patch(
                "lifeos.platform.alert_store.read",
                side_effect=lambda token, **k: seen.append(token) or {"ALERTS_ENABLED": "on"},
            ),
            redirect_stdout(io.StringIO()) as out,
        ):
            self.assertEqual(ticker.main(["dry"], opener=FakeGitHub({}), environ={"CREDENTIALS_DIRECTORY": folder}), 0)
        self.assertEqual((seen, json.loads(out.getvalue())["code"]), (["0.abc.def:ghi"], "TICKER_DRY_OK"))

    def test_without_the_bwsalerts_credential_watch_and_dry_stop_with_a_fixed_code_and_ask_nobody(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder)
        for name, value in (("github", TOKEN), ("ntfy", TOPIC)):
            Path(folder, name).write_text(value)
        for command in ("watch", "dry"):
            github, calls = FakeGitHub({}), []
            with mock.patch("lifeos.platform.alert_store.read") as read, redirect_stdout(io.StringIO()) as out:
                rc = ticker.main(
                    [command],
                    opener=github,
                    run=lambda calls=calls, **k: calls.append(k),
                    environ={"CREDENTIALS_DIRECTORY": folder},
                )
            self.assertEqual(
                (rc, json.loads(out.getvalue())["code"], github.requests, calls),
                (1, "TICKER_NO_CREDENTIAL", [], []),
                command,
            )
            read.assert_not_called()

    def test_the_ticker_has_no_repository_variable_path_for_the_switches(self):
        text = (ROOT / "lifeos/edge/ticker/ticker.py").read_text()
        self.assertNotIn("actions/variables/{name}", text)
        self.assertNotIn("from the repository variables", text)

    def test_a_watchdog_that_cannot_read_github_is_a_fixed_code(self):
        def boom(**k):
            raise urllib.error.URLError("down")

        self.assertEqual(
            ticker.watch(TOKEN, TOPIC, FakeGitHub({}), store=STORE, run=boom, environ={})[0], "TICKER_WATCH_FAILED"
        )

    def test_gate_watch_without_checkin_sends_no_checkin_in_the_digest_hour(self):
        sent, now = [], gate.dt.datetime(2026, 11, 6, gate.DIGEST_HOUR_UTC, 5, tzinfo=gate.dt.timezone.utc)
        old = gate._api
        gate._api = lambda path, *a, **k: (
            {
                "workflow_runs": [
                    {"id": 1, "conclusion": "success", "display_title": "tick", "updated_at": "2026-11-06T13:00:00Z"}
                ]
            }
            if "workflows/" in path
            else []
        )
        try:
            gate.watch(now, push=lambda *a: sent.append(a) or True, checkin=False)
            self.assertEqual(sent, [])
            gate.watch(now, push=lambda *a: sent.append(a) or True)
            self.assertEqual(len(sent), 1)
        finally:
            gate._api = old


class Maintenance(unittest.TestCase):
    """After each tick the Oracle timers' receipts go to the existing writer, never failing the tick."""

    NOW = dt.datetime(2026, 12, 4, 18, 0, tzinfo=dt.timezone.utc)

    @staticmethod
    def systemctl(args, **kwargs):
        text = (
            "Result=success\nExecMainStatus=0\nExecMainExitTimestamp=Fri 2026-12-04 08:38:25 UTC\nActiveState=inactive\n"
            if args[2].endswith(".service")
            else "NextElapseUSecRealtime=Sat 2026-12-05 08:37:40 UTC\n"
        )
        return subprocess.CompletedProcess(args, 0, stdout=text)

    def test_the_receipts_are_the_registry_oracle_timers_bounded_and_carry_no_log_text(self):
        from lifeos.platform import scheduled_jobs as sj  # noqa: PLC0415

        doc = json.loads(ticker.maintenance_receipts(self.systemctl, self.NOW))
        self.assertEqual(doc["at"], "2026-12-04T18:00:00Z")
        registry = {j["unit"] for j in sj.all_jobs() if j["host"] == "oracle" and not j.get("source")}
        self.assertEqual(set(doc["units"]), set(ticker.MAINTENANCE_UNITS))
        self.assertEqual(set(ticker.MAINTENANCE_UNITS), registry)
        self.assertLess(len(json.dumps(doc)), 4000)
        for props in doc["units"].values():
            self.assertLessEqual(set(props), set(ticker.MAINTENANCE_PROPS))

    def test_the_mac_backup_receipt_is_the_newest_archive_time_in_the_inbox_and_nothing_else(self):
        import os  # noqa: PLC0415

        with tempfile.TemporaryDirectory() as inbox:
            self.assertEqual(ticker.mac_backup_receipt(inbox), {})
            for name, when in (
                ("mac-20261122-2300.tar.gz.gpg", 1795000000),
                ("mac-20261205-1209.tar.gz.gpg", 1796500000),
                ("notes.txt", 1797000000),
            ):
                Path(inbox, name).write_text("x")
                os.utime(Path(inbox, name), (when, when))
            got = ticker.mac_backup_receipt(inbox)
            doc = json.loads(ticker.maintenance_receipts(self.systemctl, self.NOW, inbox))
        self.assertEqual(got, {"com.lifeos.mac-backup": {"when": "2026-12-05T19:46:40Z"}})
        self.assertEqual(doc["mac"], got)
        self.assertEqual(ticker.mac_backup_receipt("/no/such/inbox"), {})

    def test_an_unreadable_unit_is_left_out_and_the_dispatch_goes_to_branches_with_the_input(self):
        def run(args, **kwargs):
            if "lifeos-close-release.service" in args:
                raise OSError("down")
            return self.systemctl(args)

        github = FakeGitHub({"branches.yml/dispatches": 204})
        code, status = ticker.maintenance(TOKEN, github, run, self.NOW)
        self.assertEqual((code, status), ("MAINTENANCE_DISPATCHED", 204))
        body = json.loads(github.requests[0].data)
        self.assertEqual(body["ref"], "main")
        self.assertNotIn("lifeos-close-release.timer", json.loads(body["inputs"]["maintenance"])["units"])

    def test_the_receipts_command_prints_the_json_and_sends_nothing(self):
        out = io.StringIO()
        with redirect_stdout(out):
            rc = ticker.main(["receipts"], FakeGitHub({}), None, {}, self.systemctl)
        self.assertEqual(rc, 0)
        self.assertEqual(set(json.loads(out.getvalue())["units"]), set(ticker.MAINTENANCE_UNITS))

    def test_a_refused_or_unreachable_dispatch_is_a_code_and_the_tick_still_succeeds(self):
        self.assertEqual(
            ticker.maintenance(TOKEN, FakeGitHub({"dispatches": 422}), self.systemctl)[0], "MAINTENANCE_REFUSED"
        )
        self.assertEqual(
            ticker.maintenance(TOKEN, FakeGitHub({"dispatches": OSError("x")}), self.systemctl)[0],
            "MAINTENANCE_NETWORK",
        )
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder)
        Path(folder, "github").write_text(TOKEN)
        out = io.StringIO()
        with redirect_stdout(out):
            rc = ticker.main(
                ["tick"], FakeGitHub({"dispatches": 204}), None, {"CREDENTIALS_DIRECTORY": folder}, self.systemctl
            )
        self.assertEqual((rc, json.loads(out.getvalue())["maintenance"]), (0, "MAINTENANCE_DISPATCHED"))

    def folder(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder)
        return folder

    @staticmethod
    def blind(args, **kwargs):
        raise OSError("Transport endpoint is not connected")

    def test_the_root_pre_step_saves_a_snapshot_the_blind_sandboxed_tick_then_sends(self):
        env = {"RUNTIME_DIRECTORY": self.folder()}
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(ticker.main(["snapshot"], FakeGitHub({}), None, env, self.systemctl), 0)
        self.assertEqual(json.loads(out.getvalue())["code"], "SNAPSHOT_WRITTEN")
        now = self.NOW
        github = FakeGitHub({"branches.yml/dispatches": 204})
        ticker.write_snapshot(self.systemctl, env, now)
        self.assertEqual(ticker.maintenance(TOKEN, github, self.blind, now, env)[0], "MAINTENANCE_DISPATCHED")
        sent = json.loads(json.loads(github.requests[0].data)["inputs"]["maintenance"])
        self.assertEqual(set(sent["units"]), set(ticker.MAINTENANCE_UNITS))

    def test_without_a_fresh_snapshot_the_tick_reads_for_itself_and_a_blind_snapshot_is_never_written(self):
        env = {"RUNTIME_DIRECTORY": self.folder()}
        self.assertEqual(ticker.write_snapshot(self.blind, env, self.NOW), "SNAPSHOT_EMPTY")
        self.assertIsNone(ticker.read_snapshot(env, self.NOW))
        ticker.write_snapshot(self.systemctl, env, self.NOW)
        self.assertIsNotNone(ticker.read_snapshot(env, self.NOW))
        later = self.NOW + dt.timedelta(minutes=11)
        self.assertIsNone(ticker.read_snapshot(env, later))
        github = FakeGitHub({"branches.yml/dispatches": 204})
        ticker.maintenance(TOKEN, github, self.systemctl, later, env)
        sent = json.loads(json.loads(github.requests[0].data)["inputs"]["maintenance"])
        self.assertEqual(sent["at"], "2026-12-04T18:11:00Z")
        self.assertEqual(ticker.write_snapshot(self.systemctl, {}, self.NOW), "SNAPSHOT_NO_FOLDER")

    def test_the_tick_unit_runs_the_snapshot_as_root_outside_its_sandbox(self):
        text = (ORACLE / "lifeos-ticker-tick.service").read_text()
        self.assertIn("ExecStartPre=+/usr/bin/python3 -I /opt/lifeos-ticker/ticker.py snapshot", text)
        self.assertIn("RuntimeDirectory=lifeos-ticker-tick", text)
