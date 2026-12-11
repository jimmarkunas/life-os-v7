from tests.workflows.test_workflow import *  # noqa: F403,F405


class UnitTestGateTests(unittest.TestCase):
    """the unit tests are skipped only through the fail-closed gate"""

    @classmethod
    def setUpClass(cls):
        try:
            cls.doc = yaml.safe_load(wftext.logical("hourly"))
        except NameError:
            raise unittest.SkipTest("pyyaml unavailable") from None

    def steps(self):
        return {s.get("name", ""): s for s in self.doc["jobs"]["unit-tests"]["steps"]}

    def test_the_gate_runs_first_and_only_it_can_skip_the_tests(self):
        steps = self.doc["jobs"]["unit-tests"]["steps"]
        names = [s.get("name", "") for s in steps]
        gate = next(i for i, n in enumerate(names) if n.startswith("Unit-test gate"))
        tests = next(i for i, n in enumerate(names) if n == "Unit tests")
        self.assertLess(gate, tests)
        self.assertEqual(steps[gate]["id"], "testgate")
        self.assertEqual(steps[gate]["run"], "python -m lifeos.platform.gate.testgate")
        self.assertEqual(
            steps[tests]["if"], "${{ steps.testgate.outputs.skip != 'true' }}"
        )  # anything but the gate's own "true" runs the tests
        self.assertEqual(steps[tests]["run"], "python -m unittest discover -s tests -t . -v")
        self.assertNotIn("env", steps[tests])  # no index freshness flag or step
        self.assertFalse([n for n in names if "freshness" in n])

    def test_the_gate_reads_the_token_the_job_already_has_and_pr_tests_is_untouched(self):
        gate = next(s for n, s in self.steps().items() if n.startswith("Unit-test gate"))
        self.assertEqual(gate["env"], {"GITHUB_TOKEN": "${{ github.token }}"})
        self.assertEqual(self.doc["jobs"]["prep"]["permissions"].get("actions"), "write")  # prep keeps what it had
        pr = pathlib.Path(__file__).resolve().parents[2].joinpath(".github/workflows/pr-tests.yml").read_text()
        self.assertIn("unit-tests:", pr)  # the required check name is unchanged

    def test_the_tests_run_beside_the_run_in_their_own_job_and_a_failure_is_a_named_lane_in_the_report(self):
        job = self.doc["jobs"]["unit-tests"]
        self.assertNotIn("needs", job)
        self.assertNotIn("permissions", job)  # inherits the workflow's contents: read
        text = str(job)
        self.assertNotIn("secrets.", text)
        self.assertNotIn("bws", text)  # no Bitwarden load, so no new secret name
        self.assertEqual(job["timeout-minutes"], 20)
        prep = [s.get("name", "") for s in self.doc["jobs"]["prep"]["steps"]]
        self.assertFalse(
            [
                n
                for n in prep
                if n.startswith("Unit-test gate")
                or n
                in (
                    "Unit tests",
                    "Test-only dependency (PyYAML, for the workflow contract tests; skipped if unavailable)",
                )
            ]
        )
        for name, j in self.doc["jobs"].items():
            if name not in ("report", "unit-tests"):
                self.assertNotIn(
                    "unit-tests", j.get("needs", []) if isinstance(j.get("needs"), list) else [j.get("needs")], name
                )  # nothing on the critical path waits for the tests
        report = self.doc["jobs"]["report"]
        self.assertIn("unit-tests", report["needs"])
        self.assertIn(
            "unit-tests=${{ needs.unit-tests.result }}",
            next(s for s in report["steps"] if "finish job report" in s.get("name", ""))["run"],
        )

    def test_chromium_is_cached_on_the_browser_lock_and_the_browser_step_is_its_own_timed_step(self):
        """item 13: ONE shared composite action installs the browser"""
        import yaml

        root = pathlib.Path(__file__).resolve().parents[2]
        steps = self.doc["jobs"]["finish"]["steps"]
        ids = [s.get("id") for s in steps]
        browser = next(s for s in steps if s.get("id") == "browser")
        tick = next(s for s in steps if s.get("id") == "tick")
        self.assertEqual(browser["uses"], "./.github/actions/browser")
        self.assertEqual(browser["with"], {"cache_bust": "life576a"})  # changing this one value forces a cold-cache run
        self.assertLess(ids.index("browser"), ids.index("tick"))
        self.assertEqual(browser["if"], tick["if"])
        self.assertNotIn("playwright", tick["run"])
        self.assertNotIn("pip install", tick["run"])
        jobright = self.doc["jobs"]["jobright"]["steps"]
        shared = next(s for s in jobright if s.get("id") == "jobright_browser")
        self.assertEqual(
            (shared["uses"], shared["with"]), (browser["uses"], browser["with"])
        )  # both jobs run the same step
        resolve = next(s for s in jobright if s.get("id") == "jobright")
        self.assertLess(
            [s.get("id") for s in jobright].index("jobright_browser"), [s.get("id") for s in jobright].index("jobright")
        )
        self.assertNotIn("playwright install", resolve["run"])  # no second install path left in the workflow
        self.assertNotIn("playwright install", wftext.logical("hourly"))
        action = yaml.safe_load((root / ".github/actions/browser/action.yml").read_text())
        inner = action["runs"]["steps"]
        inner_ids = [s.get("id") for s in inner]
        cache = inner[inner_ids.index("chromium_cache")]
        self.assertEqual(
            (cache["uses"], cache["with"]["path"]),
            ("actions/cache@0057852bfaa89a56745cba8c7296529d2fc39830", "~/.cache/ms-playwright"),
        )
        self.assertIn("hashFiles('requirements-browser.lock')", cache["with"]["key"])
        self.assertIn("inputs.cache_bust", cache["with"]["key"])
        libs = inner[inner_ids.index("libs_cache")]  # the system libraries are cached next to Chromium
        self.assertEqual(
            (libs["uses"], libs["with"]["path"]),
            ("actions/cache@0057852bfaa89a56745cba8c7296529d2fc39830", "~/apt-debs"),
        )
        self.assertIn("steps.runner_image.outputs.version", libs["with"]["key"])
        self.assertIn("hashFiles('requirements-browser.lock')", libs["with"]["key"])
        self.assertLess(inner_ids.index("runner_image"), inner_ids.index("libs_cache"))
        self.assertLess(inner_ids.index("libs_cache"), inner_ids.index("browser"))
        inner_browser = inner[inner_ids.index("browser")]
        self.assertEqual(
            inner_browser["env"],
            {
                "CHROMIUM_CACHE_HIT": "${{ steps.chromium_cache.outputs.cache-hit }}",
                "LIBS_CACHE_HIT": "${{ steps.libs_cache.outputs.cache-hit }}",
            },
        )
        run = inner_browser["run"]
        self.assertIn("pip install --require-hashes -r requirements-browser.lock", run)  # integrity unchanged
        self.assertNotIn("while ", run)  # bounded: three tries, never an unbounded loop
        self.assertNotIn("until ", run)
        self.assertNotIn("continue-on-error", inner_browser)  # a used-up retry fails the run
        self.assertLess(run.index("BROWSER_INSTALL_SKIPPED_APT"), run.index("--with-deps"))


class BrowserStepBehaviourTests(unittest.TestCase):
    """the real browser step script, run in bash with fake python/timeout/sleep, shows what a hit, a miss, a retry and a
    used-up retry do.
    """

    @classmethod
    def setUpClass(cls):
        try:
            import yaml
        except ImportError:
            raise unittest.SkipTest("pyyaml unavailable") from None
        path = (
            pathlib.Path(__file__).resolve().parents[2] / ".github/actions/browser/action.yml"
        )  # item 13: the one shared step
        steps = yaml.safe_load(wftext.read(path))["runs"]["steps"]
        cls.script = next(s for s in steps if s.get("id") == "browser")["run"]

    def run_step(self, hit, fail_first, libs_hit="false", saved=None, dpkg_fails=False, download_fails=False):
        """saved: None = no saved libraries, else the list of file names in the restored folder (a manifest is written
        with them).
        """
        import subprocess
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            log = pathlib.Path(tmp, "calls.log")
            if saved is not None:
                debs = pathlib.Path(tmp, "apt-debs")
                debs.mkdir()
                debs.joinpath("manifest.txt").write_text("libx=1\n")
                for name in saved:
                    debs.joinpath(name).write_text("deb")
            harness = (
                "set -eo pipefail\n"
                f'LOG="{log}"; FAILS={fail_first}; COUNT=0\n'
                'pip(){ echo "pip $*" >> "$LOG"; }\n'
                'timeout(){ shift; "$@"; }\n'
                'sleep(){ echo "sleep $1" >> "$LOG"; }\n'
                f'sudo(){{ "$@"; }}\ndpkg(){{ echo "dpkg $*" >> "$LOG"; {"return 1" if dpkg_fails else "return 0"}; }}\n'
                'dpkg-query(){ if [ -e "$HOME/after" ]; then printf "libx=1\\nliby=2\\n"; else printf "liby=2\\n"; touch "$HOME/after"; fi; }\n'
                f'apt-get(){{ echo "apt-get $*" >> "$LOG"; {"return 100" if download_fails else "touch libx.deb"}; }}\n'
                'python(){ echo "python $*" >> "$LOG"; case "$*" in *--with-deps*) COUNT=$((COUNT+1)); '
                '[ "$COUNT" -le "$FAILS" ] && { echo "apt could not resolve the mirror" >&2; return 100; };; esac; return 0; }\n'
                + self.script
            )
            done = subprocess.run(
                ["bash", "-c", harness],
                capture_output=True,
                text=True,
                env={"CHROMIUM_CACHE_HIT": hit, "LIBS_CACHE_HIT": libs_hit, "HOME": tmp, "PATH": "/usr/bin:/bin"},
            )
            self.debs_left = (
                sorted(p.name for p in pathlib.Path(tmp, "apt-debs").glob("*"))
                if pathlib.Path(tmp, "apt-debs").exists()
                else None
            )
            return done.returncode, done.stdout, log.read_text().splitlines()

    def test_a_cache_hit_runs_no_apt_command(self):
        code, out, calls = self.run_step("true", 99)
        self.assertEqual(code, 0)
        self.assertIn("BROWSER_INSTALL_SKIPPED_APT", out)
        self.assertIn("BROWSER_INSTALL_PATH=cache-hit", out)
        self.assertFalse([c for c in calls if "--with-deps" in c or c.startswith(("apt-get", "dpkg"))])

    def test_a_cold_run_installs_with_apt_once_and_saves_the_libraries(self):
        code, out, calls = self.run_step("false", 0)
        self.assertEqual((code, len([c for c in calls if "--with-deps" in c])), (0, 1))
        self.assertIn("BROWSER_INSTALL_PATH=apt-cold", out)
        self.assertIn("BROWSER_LIBS_SAVED: 1 packages", out)
        self.assertEqual(self.debs_left, ["libx.deb", "manifest.txt"])
        self.assertIn("apt-get download libx=1", calls)  # only the packages the install added

    def test_a_failed_apt_download_is_retried_with_backoff_and_then_succeeds(self):
        code, out, calls = self.run_step("false", 2)
        self.assertEqual(code, 0)
        self.assertEqual(len([c for c in calls if "--with-deps" in c]), 3)
        self.assertEqual([c for c in calls if c.startswith("sleep")], ["sleep 20", "sleep 40"])
        self.assertIn("BROWSER_INSTALL_ATTEMPT_1_FAILED", out)
        self.assertIn("BROWSER_INSTALL_ATTEMPT_2_FAILED", out)

    def test_three_failed_tries_fail_the_step_after_exactly_three_attempts(self):
        code, out, calls = self.run_step("false", 99)
        self.assertNotEqual(code, 0)
        self.assertEqual(len([c for c in calls if "--with-deps" in c]), 3)
        self.assertIn("BROWSER_INSTALL_FAILED", out)

    def test_saved_libraries_install_without_any_apt_command(self):
        code, out, calls = self.run_step("false", 99, libs_hit="true", saved=["libx.deb"])
        self.assertEqual(code, 0)
        self.assertIn("BROWSER_INSTALL_PATH=libs-cache", out)
        self.assertFalse([c for c in calls if "--with-deps" in c or c.startswith("apt-get")])
        self.assertTrue([c for c in calls if c.startswith("dpkg -i")])
        self.assertIn("python -m playwright install chromium", calls)

    def test_an_invalid_saved_copy_falls_back_to_apt_and_passes(self):
        code, out, calls = self.run_step("false", 0, libs_hit="true", saved=["libx.deb"], dpkg_fails=True)
        self.assertEqual(code, 0)
        self.assertIn("BROWSER_LIBS_CACHE_FAILED", out)
        self.assertIn("BROWSER_INSTALL_PATH=apt-fallback", out)
        self.assertEqual(len([c for c in calls if "--with-deps" in c]), 1)

    def test_a_hit_with_no_manifest_is_treated_as_missing(self):
        code, out, calls = self.run_step("false", 0, libs_hit="true", saved=None)
        self.assertEqual(code, 0)
        self.assertIn("BROWSER_INSTALL_PATH=apt-fallback", out)

    def test_a_fallback_that_also_fails_three_times_still_fails_no_harder_than_before(self):
        code, out, _ = self.run_step("false", 99, libs_hit="true", saved=["libx.deb"], dpkg_fails=True)
        self.assertNotEqual(code, 0)
        self.assertIn("BROWSER_INSTALL_FAILED", out)

    def test_a_failed_save_never_fails_the_step(self):
        code, out, _ = self.run_step("false", 0, download_fails=True)
        self.assertEqual(code, 0)
        self.assertIn("BROWSER_LIBS_SAVE_FAILED", out)
        self.assertIsNone(self.debs_left)  # nothing half-saved is left to be cached


class FastPathFirstTests(unittest.TestCase):
    """the Ledger never waits on bulk discovery, and a quick proof run reads few boards."""

    @classmethod
    def setUpClass(cls):
        try:
            import yaml
        except ImportError:
            raise unittest.SkipTest("PyYAML not installed") from None
        root = pathlib.Path(__file__).resolve().parents[2] / ".github/workflows"
        cls.hourly = yaml.safe_load(wftext.logical("hourly"))

    def test_bulk_discovery_runs_after_publish_and_finalize(self):
        ids = [
            s.get("id")
            for job in ("finish", "manual_acquire", "manual_fit", "manual_publish", "manual_scaleup")
            for s in self.hourly["jobs"][job]["steps"]
        ]  # the manual stages run in their own jobs, chained in this order
        fast = [ids.index(i) for i in ("enrich", "fit", "audit", "publish", "holds", "finalize")]
        bulk = [ids.index(i) for i in ("web_scale_up", "titlewatch", "sponsors")]
        self.assertEqual(fast, sorted(fast))
        self.assertLess(max(fast), min(bulk))

    def test_quick_is_a_manual_boolean_and_the_hourly_workflow_no_longer_crawls_employer_boards(self):
        inputs = self.hourly[True]["workflow_dispatch"]["inputs"]
        self.assertEqual((inputs["quick"]["type"], inputs["quick"]["default"]), ("boolean", False))
        self.assertNotIn("boards", [s.get("id") for s in self.hourly["jobs"]["finish"]["steps"]])
        text = wftext.logical("hourly")
        self.assertNotIn("lifeos.run boards --limit", text)


@unittest.skipIf(yaml is None, "PyYAML not installed")
class IsolatedJobTests(unittest.TestCase):
    """Isolated OS jobs blank every workflow-level secret unless a step redeclares only what it needs."""

    def test_no_workflow_level_secret_reaches_an_isolated_job(self):
        import yaml
        from pathlib import Path

        doc = yaml.safe_load(wftext.logical("hourly"))
        shared = {k: v for k, v in (doc.get("env") or {}).items() if "secrets." in str(v)}
        self.assertEqual(sorted(shared), [])
        needs = {"interview": {"HIRING_PIPELINE_PAGE_ID"}}
        for name in ("interview",):
            env = doc["jobs"][name].get("env") or {}
            leaked = sorted(k for k in shared if k not in needs.get(name, ()) and env.get(k) not in ("",))
            self.assertEqual(leaked, [], f"{name} inherits {leaked}")

    def test_python_setup_is_declared_once(self):
        from pathlib import Path

        for path in (Path(__file__).resolve().parents[2] / ".github/workflows").glob("*.yml"):
            self.assertNotIn("setup-python", wftext.read(path), path.name)


class ConcurrencyHasNoSwitch(unittest.TestCase):
    """approval 5: TICK_CONCURRENCY are gone from the workflow and the code"""

    def test_no_workflow_or_code_file_reads_the_switch(self):
        root = pathlib.Path(__file__).resolve().parents[2]
        for path in list((root / ".github/workflows").glob("*.yml")) + [
            root / "lifeos/jobs/tick.py",
            root / "lifeos/platform/credential_list.py",
        ]:
            self.assertNotIn("TICK_CONCURRENCY", wftext.read(path), path.name)
            self.assertNotIn("BENCH_TICK_CONCURRENCY", wftext.read(path), path.name)
