from tests.workflows.test_workflow import *  # noqa: F403,F405


@unittest.skipIf(yaml is None, "PyYAML not installed")
class ProfileSyncWorkflowTests(unittest.TestCase):
    """The Fit profile sync reads the store credentials from Bitwarden like any store job, writes nothing to Bitwarden,
    and holds one Notion read token for.
    """

    def setUp(self):
        self.root = pathlib.Path(".github/workflows")
        self.text = (self.root / "profile-sync.yml").read_text()
        self.doc = yaml.safe_load(self.text)

    def test_nothing_in_it_can_write_to_bitwarden(self):
        self.assertNotIn("bws secret", self.text)
        self.assertNotIn("sdk-sm/releases", self.text)
        self.assertEqual(re.findall(r"uses:\s*(\S*bws-load)", self.text), ["./.github/actions/bws-load"] * 3)

    def test_only_it_can_see_the_notion_sync_token(self):
        for path in self.root.glob("*.yml"):
            if path.stem != "profile-sync":
                self.assertNotIn("NOTION_FIT_SYNC_TOKEN", wftext.read(path), path.stem)

    def test_it_has_no_schedule_no_top_level_secret_and_runs_one_stage(self):
        on = self.doc.get("on") or self.doc.get(True)
        self.assertEqual(sorted(on), ["workflow_dispatch"])
        self.assertNotIn("schedule", self.text.replace("No schedule of its own", ""))
        self.assertNotIn("env", self.doc)
        self.assertEqual(self.text.count("python -m lifeos.run"), 1)
        self.assertIn("python -m lifeos.run fit-profile-sync", self.text)

    def test_it_is_a_dry_run_unless_ticked_or_following_a_tick_with_the_variable_on(self):
        self.assertFalse(
            self.doc["on"]["workflow_dispatch"]["inputs"]["live"]["default"]
            if "on" in self.doc
            else self.doc[True]["workflow_dispatch"]["inputs"]["live"]["default"]
        )
        job = self.doc["jobs"]["sync"]
        self.assertEqual(job["needs"], ["settings"])
        self.assertIn(
            "needs.settings.outputs.fit_profile_sync == 'on'", job["if"]
        )  # the switch now comes from the V7 settings page...
        self.assertIn("inputs.tick", job["if"])  # a tick-started run needs the switch; a manual one runs at once
        self.assertEqual(
            self.doc["jobs"]["settings"]["outputs"]["fit_profile_sync"],
            "${{ steps.settings.outputs.FIT_PROFILE_SYNC }}",
        )  # ...
        self.assertNotIn("vars.FIT_PROFILE_SYNC", job["if"])


class SweepFailureIsItsOwnLaneTests(unittest.TestCase):
    """it is its own failed lane in the report job's push, while credentials, the gate and the unit tests still block."""

    @classmethod
    def setUpClass(cls):
        try:
            cls.doc = yaml.safe_load(wftext.logical("hourly"))
        except NameError:
            raise unittest.SkipTest("pyyaml unavailable") from None
        cls.steps = cls.doc["jobs"]["prep"]["steps"]

    def test_the_sweep_step_cannot_fail_the_prep_job_and_its_outcome_is_a_prep_output(self):
        sweep = next(s for s in self.steps if s.get("id") == "sweep")
        self.assertTrue(sweep.get("continue-on-error"))
        self.assertIn("python -m lifeos.sources.newsletters.sweep", sweep["run"])
        self.assertNotIn("|| true", sweep["run"])
        self.assertEqual(self.doc["jobs"]["prep"]["outputs"]["sweep"], "${{ steps.sweep.outcome }}")
        self.assertNotIn("continue-on-error", self.doc["jobs"]["prep"])  # only the one step is tolerated, never the job
        for later in self.steps[self.steps.index(sweep) + 1 :]:
            self.assertNotIn("steps.sweep", str(later.get("if", "")), later.get("name"))

    def test_credentials_and_gate_still_fail_prep_and_so_block_finish(self):
        sweep_at = next(i for i, s in enumerate(self.steps) if s.get("id") == "sweep")
        before = self.steps[:sweep_at]
        for prefix in ("Load the migrated credentials", "Gate - skip"):
            step = next(s for s in before if s.get("name", "").startswith(prefix))
            self.assertNotIn("continue-on-error", step, prefix)
        tolerated = [
            s.get("name", "") for s in self.steps[:sweep_at] if s.get("continue-on-error") and not is_parity(s)
        ]
        self.assertEqual(len(tolerated), 2)
        self.assertEqual(
            sum(name.startswith("LIFE-854 - start the employer-board window") for name in tolerated), 0
        )  # ...
        self.assertEqual(sum("tailnet" in name for name in tolerated), 1)
        self.assertEqual(sum(name.startswith("Start the early domains run") for name in tolerated), 1)  # ...
        finish = self.doc["jobs"]["finish"]
        self.assertEqual(finish["needs"], ["prep"])
        self.assertIn("needs.prep.result == 'success'", finish["if"])

    def test_the_report_job_names_a_failed_sweep_as_its_own_lane_and_pushes_once(self):
        import os
        import subprocess

        report = next(s for s in self.doc["jobs"]["report"]["steps"] if "finish job report" in s.get("name", ""))
        self.assertIn("sweep=${{ needs.prep.outputs.sweep }}", report["run"])

        def run(prep="success", sweep="success", finish="success"):
            values = {"needs.prep.result": prep, "needs.prep.outputs.sweep": sweep, "needs.finish.result": finish}
            script = re.sub(r"\$\{\{\s*([^}]+?)\s*\}\}", lambda m: values.get(m.group(1), "success"), report["run"])
            script = script.replace(
                "python3 -m lifeos.platform.alerts push", "echo PUSH"
            )  # the real push is never called from a test
            done = subprocess.run(
                ["bash", "-e", "-c", script],
                env={**os.environ, "STAGES": "", "CODES": ""},
                capture_output=True,
                text=True,
                check=False,
            )
            return done.returncode, done.stdout

        code, out = run(sweep="failure")  # the sweep failed, everything else ran
        self.assertEqual(code, 1)
        self.assertIn("FAILED LANES: sweep", out)
        self.assertEqual(out.count("PUSH"), 1)
        self.assertIn("Failed lanes: sweep.", out)
        code, out = run(prep="failure", sweep="")
        self.assertEqual((code, "FAILED LANES: prep" in out), (1, True))
        self.assertEqual(run(sweep="skipped"), (0, ""))  # a cloud-backlog run never sweeps
        self.assertEqual(run(), (0, ""))
        code, out = run(sweep="failure", finish="failure")  # both: two lanes, one push
        self.assertIn("FAILED LANES: sweep finish", out)
        self.assertEqual(out.count("PUSH"), 1)
        self.assertIn("always()", self.doc["jobs"]["report"]["if"])


class FinishFailuresAreSurfacedTests(unittest.TestCase):
    """a failed browser install costs only the Jobright lane, and no `continue-on-error` step in the finish job fails
    silently: each is a lane in the lanes.
    """

    SILENT = {
        None: "the tailnet join (no id): a failed join only means no Oracle fallback (LIFE-85)",
        "review": "dispatch-only report: a person started it and reads the log",
        "explain": "dispatch-only report: a person started it and reads the log",
        "boardcheck": "dispatch-only report: a person started it and reads the log",
        "funnel": "dispatch-only report: a person started it and reads the log",
        "boards_preview": "dispatch-only report: a person started it and reads the log",
        "bws_runtime_config": "the compare-only source ID load (LIFE-858): a failed load only means no compare; the step after it runs exactly as before",
    }

    @classmethod
    def setUpClass(cls):
        try:
            cls.doc = yaml.safe_load(wftext.logical("hourly"))
        except NameError:
            raise unittest.SkipTest("pyyaml unavailable") from None
        cls.steps = cls.doc["jobs"]["finish"]["steps"]
        cls.lanes = next(s for s in cls.steps if s.get("id") == "lanes")

    def lane_result(self, failed_step):
        import os
        import subprocess
        import tempfile

        script = re.sub(
            r"\$\{\{\s*([^}]+?)\s*\}\}",
            lambda m: "failure" if m.group(1) == f"steps.{failed_step}.outcome" else "success",
            self.lanes["run"],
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
            return done.returncode, next(line for line in output.read_text().splitlines() if line.startswith("failed="))

    def test_every_continue_on_error_step_is_a_lane_or_listed_as_silent_with_a_reason(self):
        every = set()
        for name in (
            "finish",
            "manual_acquire",
            "manual_fit",
            "manual_publish",
            "manual_scaleup",
            "manual_reports",
            "manual_maintenance",
        ):
            steps = self.doc["jobs"][name]["steps"]
            lanes = next(s for s in steps if s.get("id") == "lanes")
            listed = set(re.findall(r"=\$\{\{ steps\.(\w+)\.outcome \}\}", lanes["run"]))
            every |= {s.get("id") for s in steps}
            for step in steps:
                if step.get("continue-on-error") and step.get("id") != "lanes" and not is_parity(step):
                    ident = step.get("id")
                    self.assertTrue(
                        ident in listed or (ident in self.SILENT and self.SILENT[ident]),
                        f"silent and unlisted in {name}: {ident or step.get('name')}",
                    )
            self.assertTrue(listed.isdisjoint(self.SILENT))  # a step is one or the other, never both
        for ident in self.SILENT:
            if ident:
                self.assertIn(ident, every)  # a stale entry fails here

    def test_the_network_surface_and_alerts_steps_are_lanes_and_still_do_not_stop_the_steps_after_them(self):
        for ident in ("alerts",):
            step = next(s for s in self.steps if s.get("id") == ident)
            self.assertTrue(step.get("continue-on-error"), ident)  # every later stage still runs
            self.assertEqual(
                self.lane_result(ident), (1, f"failed={ident}")
            )  # the run ends red and names only the lane
            for later in self.steps[self.steps.index(step) + 1 :]:
                if "annotation" not in later.get("name", ""):  # the warning step reads the outcome on purpose
                    self.assertNotIn(f"steps.{ident}.", str(later.get("if", "")), later.get("name"))
        self.assertEqual(self.lane_result("none"), (0, "failed="))  # nothing changes when they succeed

    def test_a_failed_browser_install_is_only_the_jobright_lane_and_the_tick_skips_only_that_stage(self):
        browser = next(s for s in self.steps if s.get("id") == "browser")
        tick = next(s for s in self.steps if s.get("id") == "tick")
        self.assertTrue(browser.get("continue-on-error"))
        self.assertEqual(self.lane_result("browser"), (1, "failed=jobright"))  # the lane is named
        self.assertEqual(
            tick["env"]["TICK_SKIP_STAGES"], "${{ steps.browser.outcome == 'failure' && 'resolve-jobright' || '' }}"
        )
        self.assertNotIn("steps.browser", str(tick.get("if", "")))  # the tick still runs after a failed install
        for later in self.steps[self.steps.index(browser) + 1 :]:
            self.assertNotIn("steps.browser", str(later.get("if", "")), later.get("name"))
        manual = next(s for s in self.doc["jobs"]["jobright"]["steps"] if s.get("id") == "jobright_browser")
        self.assertNotIn("continue-on-error", manual)
        self.assertEqual(self.lane_result("tick"), (1, "failed=tick"))

    def test_credentials_the_gate_and_unit_tests_still_block_the_finish_job(self):
        browser_at = next(i for i, s in enumerate(self.steps) if s.get("id") == "browser")
        for step in self.steps[:browser_at]:
            if step.get("continue-on-error") and not is_parity(step):
                self.assertEqual(step.get("uses"), "./.github/actions/tailscale")
        loader = next(s for s in self.steps if s.get("id") == "bws_finish")
        self.assertFalse({"if", "continue-on-error"} & set(loader))
        self.assertNotIn("continue-on-error", self.doc["jobs"]["finish"])
        self.assertIn("needs.prep.result == 'success'", self.doc["jobs"]["finish"]["if"])

    def test_the_report_job_pushes_once_and_names_the_stages(self):
        import os
        import subprocess

        report = next(s for s in self.doc["jobs"]["report"]["steps"] if "finish job report" in s.get("name", ""))

        def run(stages):
            script = re.sub(
                r"\$\{\{\s*([^}]+?)\s*\}\}",
                lambda m: "failure" if m.group(1) == "needs.finish.result" else "success",
                report["run"],
            )
            script = script.replace("python3 -m lifeos.platform.alerts push", "echo PUSH")
            done = subprocess.run(
                ["bash", "-e", "-c", script],
                env={**os.environ, "STAGES": stages, "CODES": ""},
                capture_output=True,
                text=True,
                check=False,
            )
            return done.returncode, done.stdout

        code, out = run("network_surface alerts jobright")
        self.assertEqual((code, out.count("PUSH")), (1, 1))
        self.assertIn("stages: network_surface alerts jobright", out)


class DopplerParityTests(unittest.TestCase):
    """every job that loads Bitwarden secrets also compares the same names with Doppler, side by side."""

    @classmethod
    def setUpClass(cls):
        try:
            import yaml as _yaml
        except ImportError:
            raise unittest.SkipTest("pyyaml unavailable") from None
        root = pathlib.Path(__file__).resolve().parents[2] / ".github/workflows"
        cls.docs = {stem: _yaml.safe_load(text) for stem, text in wftext.workflow_texts(expand=False).items()}
        cls.texts = wftext.workflow_texts()

    def loaders_with_compare(self):
        """> [(workflow, job, loader step, the compare step that follows it or None)] for every runtime-token Bitwarden
        load that names secrets.
        """
        out = []
        for name, doc in self.docs.items():
            for job, body in (doc.get("jobs") or {}).items():
                steps = body.get("steps") or []
                for i, step in enumerate(steps):
                    with_ = step.get("with") or {}
                    if (
                        step.get("uses") == "./.github/actions/bws-load"
                        and step.get("id")
                        and "LIFEOS_BWS_RUNTIME_TOKEN" in str(with_.get("access_token"))
                    ):
                        later = steps[i + 1 :]
                        stop = next(
                            (k for k, s in enumerate(later) if s.get("uses") == "./.github/actions/bws-load"),
                            len(later),
                        )
                        old = next((s for s in later[:stop] if is_parity(s)), None)
                        out.append((name, job, step, step if with_.get("doppler_compare") else old))
        return out

    def test_every_secret_loading_job_compares_the_same_names_side_by_side(self):
        found = [
            f for f in self.loaders_with_compare() if f[0] not in (PARITY, "parity-sync")
        ]  # parity runs its own full compare (below); parity-sync only copies
        self.assertGreaterEqual(len(found), 55)
        for name, job, loader, compare in found:
            self.assertIsNotNone(compare, (name, job, loader["id"]))
            if compare is loader:
                self.assertEqual(loader["with"]["doppler_compare"], "${{ secrets.DOPPLER_TOKEN }}", (name, job))
                continue
            self.assertNotIn(name, LEAN, (name, job))  # the three lean workflows use the folded form only
            names = [line.split(">")[1].strip() for line in str(loader["with"]["secrets"]).splitlines() if ">" in line]
            self.assertEqual(str(compare["with"]["names"]).split(","), names, (name, job))
            self.assertEqual(compare["with"]["token"], "${{ secrets.DOPPLER_TOKEN }}", (name, job))
            self.assertEqual(compare["with"]["bitwarden"], "{}", (name, job))
            self.assertTrue(compare.get("continue-on-error") is True, (name, job))
            self.assertEqual(compare.get("if"), f"${{{{ steps.{loader['id']}.outcome == 'success' }}}}", (name, job))

    def test_production_keeps_bitwarden_nothing_consumes_the_compare_and_the_token_has_one_use(self):
        for name, doc in self.docs.items():
            text = self.texts[name]
            if name in LEAN:
                self.assertNotIn("actions/doppler-load", text, name)  # no separate compare step in the lean workflows
            ids = [
                s["id"]
                for body in (doc.get("jobs") or {}).values()
                for s in (body.get("steps") or [])
                if is_parity(s) and s.get("id")
            ]
            for ident in ids:
                self.assertEqual(re.findall(rf"steps\.{ident}\.(\w+)", text), [], (name, ident))
            token_uses = re.findall(r".*secrets\.DOPPLER_TOKEN.*", text)
            compares = sum(
                1
                for body in (doc.get("jobs") or {}).values()
                for s in (body.get("steps") or [])
                if is_parity(s) or (s.get("with") or {}).get("doppler_compare")
            )
            self.assertEqual(len(token_uses), compares + (1 if name == PARITY else 0), name)

    def test_the_action_only_reports_a_code_and_counts(self):
        import yaml as _yaml

        action = _yaml.safe_load(
            pathlib.Path(__file__).resolve().parents[2].joinpath(".github/actions/doppler-load/action.yml").read_text()
        )
        self.assertEqual(set(action["outputs"]), {"code", "matched", "total", "doppler_ms"})


class ParityWorkflowTests(unittest.TestCase):
    """the daily parity check loads every workflow secret as masked outputs, hands them to the compare step, compares each name with Doppler by
    hash, fails and pushes ONE phone alert on any drift, and is silent when clean.
    """

    @classmethod
    def setUpClass(cls):
        try:
            import yaml as _yaml
        except ImportError:
            raise unittest.SkipTest("pyyaml unavailable") from None
        root = pathlib.Path(__file__).resolve().parents[2]
        cls.yaml = _yaml
        cls.doc = _yaml.safe_load((root / ".github/workflows/parity.yml").read_text())
        cls.sets = _yaml.safe_load((root / ".github/actions/bws-load/sets.yml").read_text())
        cls.steps = cls.doc["jobs"]["parity"]["steps"]

    def test_it_runs_daily_and_on_demand_with_read_only_permissions(self):
        on = self.doc.get("on", self.doc.get(True))
        self.assertEqual(len(on["schedule"]), 1)
        self.assertIn("workflow_dispatch", on)
        self.assertEqual(self.doc["permissions"], {"contents": "read"})

    def test_the_parity_set_is_exactly_the_union_of_every_other_set(self):
        import re

        def lines(text):
            return {x.strip() for x in text.splitlines() if ">" in x}

        union = set().union(
            *(lines(v) for k, v in self.sets.items() if k not in ("parity", "parity_sync", "parity_extra"))
        )
        # parity_extra: credentials no job loads (the EDGE/OPENCLAW project's Buzz agent keys), compared with Doppler only
        self.assertEqual(lines(self.sets["parity"]), union | lines(self.sets["parity_extra"]))
        names = [x.split(">")[1].strip() for x in lines(self.sets["parity"])]
        self.assertEqual(len(names), len(set(names)))
        self.assertTrue(all(re.fullmatch(r"[A-Z0-9_]+", n) for n in names))
        self.assertEqual(
            lines(self.sets["parity_sync"]),
            lines(self.sets["parity"])
            | {x for x in lines(self.sets["parity_sync"]) if x.endswith("> DOPPLER_WRITE_TOKEN")},
        )

    def test_the_sync_workflow_is_manual_only_and_hands_the_write_token_to_one_step(self):
        root = pathlib.Path(__file__).resolve().parents[2]
        text = (root / ".github/workflows/parity-sync.yml").read_text()
        doc = self.yaml.safe_load(text)
        on = doc.get("on", doc.get(True))
        self.assertEqual(set(on), {"workflow_dispatch"})
        self.assertEqual(doc["permissions"], {"contents": "read"})
        steps = doc["jobs"]["sync"]["steps"]
        loader = next(s for s in steps if s.get("id") == "bws_sync")
        self.assertEqual((loader["with"]["set"], loader["with"]["set_env"]), ("parity_sync", False))
        users = [s for s in steps if "DOPPLER_WRITE_TOKEN" in str(s.get("env"))]
        self.assertEqual(len(users), 1)
        self.assertIn("python -m lifeos.platform.doppler_sync", users[0]["run"])
        self.assertEqual(sorted(set(re.findall(r"secrets\.(\w+)", text))), ["LIFEOS_BWS_RUNTIME_TOKEN"])

    def test_it_loads_into_the_environment_and_compares_with_a_failing_drift_step_then_alerts_once(self):
        loader = next(s for s in self.steps if s.get("id") == "bws_parity")
        self.assertEqual(loader["uses"], "./.github/actions/bws-load")
        self.assertEqual(loader["with"]["set"], "parity")
        self.assertIs(loader["with"]["set_env"], False)  # nothing is exported job-wide
        self.assertNotIn("doppler_compare", loader["with"])
        compare = next(s for s in self.steps if s.get("id") == "compare")
        self.assertTrue(compare.get("continue-on-error"))
        self.assertEqual(compare["env"]["FAIL_ON_DRIFT"], "1")
        self.assertEqual(compare["env"]["DOPPLER_TOKEN"], "${{ secrets.DOPPLER_TOKEN }}")
        self.assertEqual(compare["env"]["BITWARDEN"], "{}")
        self.assertIn("python -m lifeos.platform.doppler_compare", compare["run"])
        alert = next(s for s in self.steps if s.get("name") == "Phone alert")
        self.assertEqual(alert["if"], "${{ steps.compare.outcome == 'failure' }}")
        self.assertIn("--key store_parity", alert["run"])
        self.assertEqual(sum("alerts push" in str(s.get("run")) for s in self.steps), 1)
        last = self.steps[-1]
        self.assertEqual((last["if"], last["run"]), ("${{ steps.compare.outcome == 'failure' }}", "exit 1"))
        text = (pathlib.Path(__file__).resolve().parents[2] / ".github/workflows/parity.yml").read_text()
        self.assertEqual(
            sorted(set(re.findall(r"secrets\.(\w+)", text))), ["DOPPLER_TOKEN", "LIFEOS_BWS_RUNTIME_TOKEN"]
        )
