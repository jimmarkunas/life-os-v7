from tests.workflows.test_workflow import *  # noqa: F403,F405


@unittest.skipIf(yaml is None, "PyYAML not installed")
class DomainsWorkflowTests(unittest.TestCase):
    """domains.yml holds the single-provider jobs."""

    @classmethod
    def setUpClass(cls):
        path = pathlib.Path(__file__).resolve().parents[2] / ".github" / "workflows" / "domains.yml"
        cls.doc = yaml.safe_load(wftext.read(path))

    def test_no_secret_is_declared_at_the_top(self):
        self.assertEqual([k for k, v in (self.doc.get("env") or {}).items() if "secrets." in str(v)], [])

    def test_manual_runs_never_share_a_slot_with_after_tick_runs_and_the_interview_writer_takes_turns(self):
        group = self.doc["concurrency"]["group"]
        self.assertIn("workflow_run", group)
        self.assertIn("'life-os-v7-domains-manual'", group)
        self.assertNotEqual(group.count("life-os-v7-domains'"), 0)
        self.assertIs(self.doc["concurrency"]["cancel-in-progress"], False)
        writer = self.doc["jobs"]["interview"]["concurrency"]
        self.assertEqual(writer, {"group": "life-os-v7-interview-writer", "cancel-in-progress": False})
        self.assertEqual(self.doc["jobs"]["granola"]["concurrency"], writer)
        self.assertEqual(
            [name for name, job in self.doc["jobs"].items() if "concurrency" in job], ["interview", "granola"]
        )
        self.assertEqual(self.doc["jobs"]["granola"]["needs"], ["interview", "gate"])

    def test_recruiters_takes_its_turn_after_the_jira_card_and_still_runs_when_jira_is_red(self):
        """the Recruiters job reads the whole Daily Report page while the Jira card removes and rewrites its blocks"""
        job = self.doc["jobs"]["recruiters"]
        self.assertEqual(job["needs"], ["gate", "jira", "hiring"])
        self.assertEqual(self.doc["jobs"]["hiring"]["needs"], ["gate"])  # hiring goes first
        self.assertIn("always()", self.doc["jobs"]["hiring"]["if"])
        self.assertIn("always()", job["if"])
        self.assertNotIn("!cancelled()", job["if"])
        self.assertIn("needs.gate.result != 'failure'", job["if"])

    def test_only_five_steps_read_the_close_origin_from_its_own_secret(self):
        """S3 / / / E05: the links exist only when the V7_CLOSE_BASE_URL secret is set"""
        seen = [
            (job, step.get("id"))
            for job, spec in self.doc["jobs"].items()
            for step in spec.get("steps", [])
            if "V7_CLOSE_BASE_URL" in str(step)
        ]
        self.assertEqual(
            sorted(seen),
            [
                ("hiring", "hiring"),
                ("interview", "interview"),
                ("network_surface", "network_surface"),
                ("recruiters", "jpoutreach"),
                ("recruiters", "routreach"),
            ],
        )  # the Recruiter Outreach table's action links
        for job, ident in seen:
            step = next(s for s in self.doc["jobs"][job]["steps"] if s.get("id") == ident)
            self.assertEqual(step["env"]["V7_CLOSE_BASE_URL"], "")  # declared empty
        for path in (pathlib.Path(__file__).resolve().parents[2] / ".github" / "workflows").glob("*.y*ml"):
            if path.name not in ("domains.yml", "hourly.yml") and not path.name.startswith(wftext.CALLED):
                self.assertNotIn("V7_CLOSE_BASE_URL", wftext.read(path), path.name)
        hourly = yaml.safe_load(wftext.logical("hourly"))
        named = [
            (job, step.get("id"))
            for job, spec in hourly["jobs"].items()
            for step in spec.get("steps", [])
            if "V7_CLOSE_BASE_URL" in str(step)
        ]
        self.assertEqual(named, [])
        self.assertNotIn("V7_CLOSE_BASE_URL", str(hourly.get("env")))

    def test_the_calendar_mass_delete_brake_is_skipped_only_by_a_manual_input_and_that_run_touches_nothing_else(self):
        inputs = self.doc[True]["workflow_dispatch"]["inputs"]
        self.assertIs(inputs["allow_mass_delete"]["default"], False)  # off unless a person ticks it for one run
        self.assertIs(inputs["calendar_sync"]["default"], False)
        job = self.doc["jobs"]["outlook"]
        self.assertIn("inputs.calendar_sync", job["if"])
        steps = {s.get("id"): s for s in job["steps"]}
        self.assertEqual(
            steps["calsync"]["env"]["CALENDAR_ALLOW_MASS_DELETE"], "${{ inputs.allow_mass_delete && 'true' || '' }}"
        )  # a tick (no inputs) is always ''
        for name, other in self.doc["jobs"].items():
            if name != "outlook":
                self.assertNotIn("CALENDAR_ALLOW_MASS_DELETE", str(other))

    def test_each_job_sees_only_its_own_secrets(self):
        self.assertEqual(set(self.doc["jobs"]), set(DOMAIN_SECRETS))
        for name, job in self.doc["jobs"].items():
            used = {
                k
                for k, v in (job.get("env") or {}).items()
                if "secrets." in str(v) or "steps." in str(v) and ".outputs." in str(v)
            }
            for step in job["steps"]:
                used |= {
                    k
                    for k, v in (step.get("env") or {}).items()
                    if "secrets." in str(v) or "steps." in str(v) and ".outputs." in str(v)
                }
            used -= {"V7_RUNTIME_CONFIG_SOURCE_ID"}
            self.assertLessEqual(used, DOMAIN_SECRETS[name], f"{name}: {sorted(used - DOMAIN_SECRETS[name])}")

    V3_STAGES_THAT_ONLY_WARN = ()  # the mechanism stays

    @staticmethod
    def uncovered_stage_steps(job, exempt=()):
        """> what a job's final step fails to surface."""
        steps, problems = job["steps"], []
        stage = [
            s
            for s in steps
            if s.get("continue-on-error")
            and not is_settings_loader(s)
            and not is_parity(s)
            and s.get("id") != RUNTIME_CONFIG_LOADER_ID
        ]  # the settings loader may fail quietly
        for step in stage:
            if not step.get("id") and step.get("uses") != "./.github/actions/tailscale":
                problems.append(f"stage step without an id: {step.get('name')}")
        last = steps[-1]
        condition, ids = last.get("if", ""), [s["id"] for s in stage if s.get("id")]
        if (
            not str(condition).startswith("${{ always() &&")
            or not str(last.get("run", "")).rstrip().endswith("exit 1")
            or last.get("continue-on-error")
        ):
            problems.append("the last step does not fail the job after every stage")
        elif "contains(steps.*.outcome, 'failure')" not in condition:
            problems += [
                f"{i} not covered"
                for i in ids
                if i not in exempt and f"steps.{i}.outcome == 'failure'" not in condition
            ]
        return problems

    def test_a_failed_stage_step_ends_its_job_red_after_every_stage_ran_and_never_skips_another_job(self):
        """every continue-on-error stage step is covered by its job's final step, so the job result is `failure` and the
        report job pushes the phone once
        """
        jobs = {n: j for n, j in self.doc["jobs"].items() if n not in ("gate", "report", "chain")}
        self.assertEqual(set(jobs), set(due.load_table()))
        for name, job in jobs.items():
            self.assertEqual(
                self.uncovered_stage_steps(job, self.V3_STAGES_THAT_ONLY_WARN if name == "jira" else ()), [], name
            )
            self.assertNotIn("continue-on-error", job)  # the job itself never swallows the failure
            self.assertTrue(any(s.get("continue-on-error") and s.get("id") for s in job["steps"]), name)
            if name != "granola":
                self.assertIn(f"::error title={name}::", job["steps"][-1]["run"])  # names the job only, never a value
            condition = job["if"]  # independence: a red job never skips another one
            self.assertTrue("always()" in condition or "!cancelled()" in condition, name)
            self.assertIn("needs.gate.result != 'failure'", condition, name)
            self.assertLessEqual(
                set(job.get("needs") or []) - {"gate"},
                {"jira", "agenda", "bills", "amazon", "mail", "hiring", "imessage", "interview", "dcc"},
                name,
            )
            if set(job.get("needs") or []) - {"gate"}:
                self.assertIn("always()", condition, name)
        self.assertEqual(self.doc["concurrency"]["cancel-in-progress"], False)

    def test_a_stage_step_added_without_the_surfacing_step_is_caught(self):
        """the check above fails when a stage step is added to a job that does not surface it, or when the surfacing step
        goes.
        """
        import copy

        job = copy.deepcopy(self.doc["jobs"]["bills"])
        self.assertEqual(self.uncovered_stage_steps(job), [])
        gone = copy.deepcopy(job)
        gone["steps"].pop()
        self.assertTrue(self.uncovered_stage_steps(gone))  # surfacing step removed
        quiet = copy.deepcopy(job)
        quiet["steps"].insert(-1, {"name": "New stage", "continue-on-error": True, "run": "true"})
        self.assertTrue(self.uncovered_stage_steps(quiet))
        listed = copy.deepcopy(self.doc["jobs"]["granola"])
        listed["steps"].insert(-1, {"id": "extra", "name": "Another stage", "continue-on-error": True, "run": "true"})
        self.assertEqual(self.uncovered_stage_steps(listed), ["extra not covered"])

    def test_the_jira_job_ends_red_for_every_step_except_the_five_v3_stages_that_only_warn(self):
        """(temporary): the V3 accountability stages warn but do not end the jira job red"""
        job = self.doc["jobs"]["jira"]
        condition = job["steps"][-1]["if"]
        ids = [
            s["id"] for s in job["steps"] if s.get("id") and s["id"] != RUNTIME_CONFIG_LOADER_ID and not is_parity(s)
        ]
        v3 = set(self.V3_STAGES_THAT_ONLY_WARN)
        self.assertLessEqual(v3, set(ids))  # the five exempt ids are real steps of this job
        self.assertNotIn("contains(steps.*.outcome", condition)
        on_list = set(re.findall(r"steps\.(\w+)\.outcome == 'failure'", condition))
        self.assertEqual(on_list & v3, set(), "a V3 stage is on the red list")
        self.assertEqual(on_list, set(ids) - v3, "a jira step is missing from, or extra on, the red list")
        warn = next(s for s in job["steps"] if s.get("name") == "Jira warning (does not fail the run)")
        for i in v3:  # a failed V3 stage still prints its warning
            self.assertIn(f"steps.{i}.outcome == 'failure'", warn["if"], i)
        for name, other in self.doc["jobs"].items():
            if name not in ("jira", "gate", "report", "chain"):
                self.assertEqual(self.uncovered_stage_steps(other), [], name)

    def test_the_writer_check_steps_run_only_on_their_manual_choice_and_take_the_key_from_the_environment(self):
        """decision E: writers-check and writers-verify start only when a person picks them"""
        job = self.doc["jobs"]["jira"]
        steps = {s["id"]: s for s in job["steps"] if s.get("id") in ("jwcheck", "jwverify")}
        self.assertEqual(set(steps), {"jwcheck", "jwverify"})
        self.assertEqual(steps["jwcheck"]["if"], "${{ inputs.jira == 'writers-check' }}")
        self.assertEqual(steps["jwverify"]["if"], "${{ inputs.jira == 'writers-verify' }}")
        self.assertEqual(steps["jwcheck"]["run"], "python -m lifeos.jira.writers contract-check")
        run = steps["jwverify"]["run"]
        self.assertNotIn("${{", run)  # no input is interpolated into the shell
        self.assertEqual(steps["jwverify"]["env"]["JIRA_WRITERS_VERIFY"], "${{ inputs.verify }}")
        self.assertIn('[ "$VERIFY_LIVE" = "yes" ]', run)
        self.assertEqual(run.count("--live"), 2)
        self.assertEqual(run.count("--keep"), 1)  # keep only with yes and the exact fourth word keep
        self.assertIn('[ "$VERIFY_KEEP" = "keep" ]', run)
        for step in steps.values():
            self.assertEqual({k for k in step["env"] if k != "JIRA_WRITERS_VERIFY"}, {"JIRA_API_TOKEN", "JIRA_EMAIL"})
        self.assertEqual(self.doc["permissions"], {"contents": "read"})
        trigger = self.doc.get("on") or self.doc[True]
        self.assertLessEqual(
            {"writers-check", "writers-verify"}, set(trigger["workflow_dispatch"]["inputs"]["jira"]["options"])
        )

    def test_the_daily_reconcile_runs_on_the_due_tick_or_the_manual_reconcile_choice_and_goes_live_only_with_the_live_box(
        self,
    ):
        """AC10: the permanent manual entry point."""
        job = self.doc["jobs"]["jira"]
        step = [s for s in job["steps"] if s.get("id") == "jreconcile"][0]
        self.assertEqual(step["if"], "${{ needs.gate.outputs.due_jira == 'true' || inputs.jira == 'reconcile' }}")
        self.assertEqual(
            step["run"], 'python -m lifeos.run jira-reconcile-daily $([ "$LIVE" = "true" ] && echo --live)'
        )
        self.assertEqual(
            step["env"]["JIRA_RECONCILE_FORCE"],
            "${{ github.event_name == 'workflow_dispatch' && inputs.jira == 'reconcile' && inputs.reconcile_force && 'true' || '' }}",
        )
        self.assertEqual(self.doc[True]["workflow_dispatch"]["inputs"]["reconcile_force"]["default"], False)
        trigger = self.doc.get("on") or self.doc[True]
        self.assertIn("reconcile", trigger["workflow_dispatch"]["inputs"]["jira"]["options"])
        self.assertEqual(self.doc["permissions"], {"contents": "read"})

    def test_v3_pages_runs_after_successful_after_tick_domains_runs_and_keeps_its_cron_fallback_and_live_rule(self):
        """only a successful after-tick domains run starts the V3 page path"""
        path = pathlib.Path(__file__).resolve().parents[2] / ".github/workflows/v3-pages.yml"
        text = wftext.read(path)
        data = yaml.safe_load(text)
        trigger = data.get("on") or data[True]
        self.assertEqual(trigger["workflow_run"], {"workflows": ["domains"], "types": ["completed"]})
        self.assertEqual(trigger["schedule"], [{"cron": "40 * * * *"}])  # the fallback stays
        self.assertEqual(list(trigger["workflow_dispatch"]["inputs"]), ["live"])  # workflow_dispatch is unchanged
        self.assertEqual(
            data["jobs"]["v3pages"]["if"],
            "${{ github.event_name != 'workflow_run' || (github.event.workflow_run.display_title == 'domains (after tick)' && github.event.workflow_run.event == 'workflow_run' && github.event.workflow_run.conclusion == 'success') }}",
        )
        self.assertIn(
            "live_mode: ${{ github.event_name == 'workflow_dispatch' && (inputs.live && 'true' || 'false') || 'follow' }}",
            text,
        )  # a workflow_run start follows V7_LIVE
        self.assertEqual(data["permissions"], {"contents": "read"})
        self.assertEqual(data["concurrency"], {"group": "life-os-v7-v3-pages", "cancel-in-progress": False})
        domains_name = yaml.safe_load(wftext.logical("domains"))["run-name"]
        self.assertIn("'domains (after tick)'", domains_name)  # the title the condition depends on

    def test_a_new_jira_step_must_be_put_on_the_red_list_or_among_the_v3_stages(self):
        import copy

        job = copy.deepcopy(self.doc["jobs"]["jira"])
        self.assertEqual(self.uncovered_stage_steps(job, self.V3_STAGES_THAT_ONLY_WARN), [])
        job["steps"].insert(-1, {"id": "jnew", "name": "A new jira stage", "continue-on-error": True, "run": "true"})
        self.assertEqual(
            self.uncovered_stage_steps(job, self.V3_STAGES_THAT_ONLY_WARN), ["jnew not covered"]
        )  # it fails until the red list names it
        self.assertEqual(
            self.uncovered_stage_steps(copy.deepcopy(self.doc["jobs"]["jira"])),
            [f"{i} not covered" for i in self.V3_STAGES_THAT_ONLY_WARN],
        )  # without the exemption the V3 stages are uncovered

    def test_a_failing_domain_step_is_a_warning_never_a_failed_run(self):
        for name, job in self.doc["jobs"].items():
            if name in ("report", "gate", "chain"):
                continue
            work = [s for s in job["steps"] if s.get("id") and not str(s.get("uses", "")).endswith("bws-load")]
            self.assertTrue(work and all(s.get("continue-on-error") for s in work), name)

    def test_the_report_job_pushes_the_phone_only_for_a_failed_tick_triggered_run_and_writes_nothing(self):
        job = self.doc["jobs"]["report"]
        self.assertEqual(set(job["needs"]), set(self.doc["jobs"]) - {"report", "chain"})
        condition = job["if"]
        for part in ("always()", "needs.gate.outputs.tick == 'true'", "contains(needs.*.result, 'failure')"):
            self.assertIn(part, condition)
        (step,) = [
            s for s in job["steps"] if "run" in s and not str(s.get("name", "")).startswith("Checkout the exact commit")
        ]
        self.assertIn("lifeos.platform.alerts push --key domain_jobs_failed", step["run"])
        self.assertFalse(step.get("continue-on-error"))  # a push the provider refuses turns the job red
        self.assertEqual(
            sorted(re.findall(r"needs\.(\w+)\.result", step["run"])), sorted(n for n in job["needs"] if n != "gate")
        )


@unittest.skipIf(yaml is None, "PyYAML not installed")
class BitwardenConsumerTests(unittest.TestCase):
    """step 2: rules, not pins."""

    ACTION = "./.github/actions/bws-load"  # the one local loader
    PINNED = "./.github/actions/sm-action"
    OUTPUT = re.compile(r"\$\{\{ steps\.(\w+)\.outputs\.(\w+) \}\}")  # a loaded value, read from the loader's output
    PAUSE = "sleep $((30 + RANDOM % 45))"

    @classmethod
    def setUpClass(cls):
        root = pathlib.Path(__file__).resolve().parents[2] / ".github" / "workflows"
        cls.text = {stem: text for stem, text in wftext.workflow_texts().items() if stem not in SECRET_FREE}
        cls.doc = {n: yaml.safe_load(t) for n, t in cls.text.items()}

    def loaders(self, name, job):
        """The job's credential loader."""
        return [
            (i, s)
            for i, s in enumerate(self.doc[name]["jobs"][job]["steps"])
            if s.get("uses") == self.ACTION and s.get("id") not in (SETTINGS_LOADER_ID, RUNTIME_CONFIG_LOADER_ID)
        ]

    def settings_loaders(self, name, job):
        return [
            (i, s)
            for i, s in enumerate(self.doc[name]["jobs"][job]["steps"])
            if s.get("uses") == self.ACTION and s.get("id") == SETTINGS_LOADER_ID
        ]

    def jobs_with_loaders(self, name):
        return [job for job in self.doc[name]["jobs"] if self.loaders(name, job)]

    def settings_jobs(self, name):
        return {job for job in self.doc[name]["jobs"] if self.settings_loaders(name, job)}

    def loaded(self, name, job):
        return {
            m.group(2)
            for m in re.finditer(r"^([0-9a-f-]{36}) > (\w+)$", self.loaders(name, job)[0][1]["with"]["secrets"], re.M)
        }

    def test_the_runtime_config_loader_is_the_bootstrap_id_alone_in_exactly_its_jobs(self):
        """the compare-only read loads the one existing bootstrap ID (an address) through its own step, never exported
        job-wide, and a failed load only means no.
        """
        for name, doc in self.doc.items():
            carriers = {
                job
                for job, body in doc["jobs"].items()
                if any(st.get("id") == RUNTIME_CONFIG_LOADER_ID for st in body["steps"])
            }
            self.assertEqual(carriers, RUNTIME_CONFIG_JOBS.get(name, set()), name)
            for job in carriers:
                (step,) = [st for st in doc["jobs"][job]["steps"] if st.get("id") == RUNTIME_CONFIG_LOADER_ID]
                self.assertEqual(step["uses"], self.ACTION, (name, job))
                self.assertIs(step.get("continue-on-error"), True, (name, job))
                self.assertEqual(step["with"]["access_token"], "${{ secrets.LIFEOS_BWS_RUNTIME_TOKEN }}", (name, job))
                self.assertEqual(str(step["with"]["set_env"]).lower(), "false", (name, job))
                self.assertEqual(
                    step["with"]["secrets"].strip(),
                    f"{UUIDS['V7_RUNTIME_CONFIG_SOURCE_ID']} > V7_RUNTIME_CONFIG_SOURCE_ID",
                    (name, job),
                )
                self.assertNotIn("V7_RUNTIME_CONFIG_SOURCE_ID", doc["jobs"][job].get("env") or {}, (name, job))

    def test_every_loader_is_the_local_action_with_the_exact_ids_and_nothing_that_could_bypass_it(self):
        for name, doc in self.doc.items():
            text, jobs = self.text[name], self.jobs_with_loaders(name)
            self.assertTrue(jobs, name)
            self.assertIn("LIFEOS_BWS_RUNTIME_TOKEN", re.findall(r"secrets\.(\w+)", text), name)
            self.assertFalse(
                [n for n in UUIDS if re.search(rf"secrets\.{n}\b", text)], name
            )  # no migrated value is read from GitHub any more
            self.assertEqual(
                re.findall(r"uses:\s*(\S*bws-load)", text),
                [self.ACTION] * (len(jobs) + len(SETTINGS_JOBS.get(name, ())) + len(RUNTIME_CONFIG_JOBS.get(name, ()))),
                name,
            )
            self.assertNotIn("bitwarden/", text, name)
            if name != "domains":
                self.assertEqual(set(jobs), set(LOADED[name]), name)
            for job in jobs:
                ((at, loader),) = self.loaders(name, job)
                steps, names = doc["jobs"][job]["steps"], self.loaded(name, job)
                self.assertTrue(names and names <= set(UUIDS), (name, job))
                self.assertTrue(
                    names <= DOMAIN_SECRETS[job] | TS if name == "domains" else names == LOADED[name][job],
                    (name, job, sorted(names)),
                )
                self.assertEqual(
                    steps[0].get("name"), "Checkout the exact commit (own fetch, token never stored)", (name, job)
                )
                self.assertEqual(loader["with"]["access_token"], "${{ secrets.LIFEOS_BWS_RUNTIME_TOKEN }}", (name, job))
                self.assertEqual(
                    sorted(re.findall(r"^([0-9a-f-]{36}) > (\w+)$", loader["with"]["secrets"], re.M)),
                    sorted((UUIDS[n], n) for n in names),
                    (name, job),
                )
                self.assertEqual(len(re.findall(r" > ", loader["with"]["secrets"])), len(names), (name, job))
                self.assertFalse({"if", "env", "continue-on-error"} & set(loader), (name, job))
                self.assertTrue(
                    {"access_token", "secrets"}
                    <= set(loader["with"])
                    <= {"access_token", "secrets", "set_env", "doppler_compare"},
                    (name, job),
                )
                if name not in PILOTS:
                    self.assertEqual(
                        loader["id"], "bws_finish" if job.startswith("manual_") else f"bws_{job}", (name, job)
                    )  # deterministic, unique id; the manual-stage jobs cut from finish keep its id
                    self.assertIs(loader["with"]["set_env"], False, (name, job))  # nothing is exported job-wide
                    self.assertEqual(set(loader), {"id", "name", "uses", "with"}, (name, job))

    def test_the_local_loader_is_the_pinned_action_once_plus_its_one_retry_and_no_fallback(self):
        """(Bitwarden's 429 / 5xx gets one retry after a jittered pause, and a failed retry fails the job) is written
        once, here, instead of in 45 jobs.
        """
        root = pathlib.Path(__file__).resolve().parents[2] / ".github"
        action = yaml.safe_load((root / "actions" / "bws-load" / "action.yml").read_text())
        sets, first, pause, retry, names, doppler = action["runs"]["steps"]
        failed = "${{ steps.first.outcome == 'failure' }}"
        passed = {
            "access_token": "${{ inputs.access_token }}",
            "secrets": "${{ inputs.set != '' && steps.sets.outputs.list || inputs.secrets }}",
            "set_env": "${{ inputs.set_env }}",
        }  # the list is the named set, else the inline one
        self.assertEqual(action["runs"]["using"], "composite")
        self.assertEqual(first, {"id": "first", "continue-on-error": True, "uses": self.PINNED, "with": passed})
        self.assertEqual(
            pause, {"if": failed, "shell": "bash", "run": self.PAUSE}
        )  # a jittered pause, only when the first load failed
        self.assertEqual(
            retry, {"id": "retry", "if": failed, "uses": self.PINNED, "with": passed}
        )  # the same pinned action and ids
        self.assertEqual(names["id"], "names")
        self.assertIn("inputs.doppler_compare != ''", names["if"])
        self.assertEqual(
            {k: doppler.get(k) for k in ("id", "continue-on-error", "uses")},
            {"id": "doppler", "continue-on-error": True, "uses": "./.github/actions/doppler-load"},
        )
        self.assertEqual(doppler["with"]["token"], "${{ inputs.doppler_compare }}")
        self.assertEqual(set(doppler["with"]), {"token", "names", "bitwarden"})
        needed = {n for text in self.text.values() for n in re.findall(r"^\s+[0-9a-f-]{36} > (\w+)$", text, re.M)}
        self.assertTrue(
            needed <= set(action["outputs"]), sorted(needed - set(action["outputs"]))
        )  # every loaded name has an output
        for key, spec in action["outputs"].items():
            self.assertEqual(
                spec["value"], "${{ steps.first.outputs.%s || steps.retry.outputs.%s }}" % (key, key), key
            )  # the first load's value, else its one retry's
        for path in sorted(root.rglob("*.y*ml")):
            if path != root / "actions" / "bws-load" / "action.yml":
                self.assertNotRegex(
                    wftext.read(path), r"uses:\s*bitwarden/", path.name
                )  # the third-party action is used nowhere else

    def test_only_steps_that_run_a_command_receive_a_loaded_value_and_the_loader_carries_exactly_what_they_use(self):
        for name, doc in self.doc.items():
            if name in PILOTS:
                continue
            self.assertFalse(
                [k for k, v in (doc.get("env") or {}).items() if k in UUIDS], name
            )  # nothing at workflow level
            for job, body in doc["jobs"].items():
                self.assertFalse([k for k, v in (body.get("env") or {}).items() if k in UUIDS and v != ""], (name, job))
                found = self.loaders(name, job)
                settings_at = min([i for i, _ in self.settings_loaders(name, job)], default=None)
                if not found:
                    for i, step in enumerate(body["steps"]):
                        for k, v in (step.get("env") or {}).items():
                            if k in UUIDS:
                                self.assertIn(
                                    (k, str(v).strip()),
                                    (
                                        ("NOTION_JIRA_TOKEN", SETTINGS_CONSUMER),
                                        (
                                            "V7_RUNTIME_CONFIG_SOURCE_ID",
                                            SETTINGS_CONSUMER.replace(
                                                "NOTION_JIRA_TOKEN", "V7_RUNTIME_CONFIG_SOURCE_ID"
                                            ),
                                        ),
                                    ),
                                    (name, job, step.get("name")),
                                )
                                self.assertTrue(
                                    settings_at is not None and i > settings_at, (name, job, step.get("name"))
                                )
                    self.assertFalse(
                        [
                            v
                            for step in body["steps"]
                            for v in (step.get("with") or {}).values()
                            if "steps.bws_" in str(v) and not is_parity(step)
                        ],
                        (name, job),
                    )
                    continue
                ((at, loader),) = found
                seen = set()
                for i, step in enumerate(body["steps"]):
                    label = step.get("name") or step.get("uses")
                    got = set()
                    for key, value in (step.get("env") or {}).items():
                        if key in UUIDS and str(value).strip() == SETTINGS_CONSUMER:
                            self.assertEqual(
                                (key, settings_at is not None and i > settings_at),
                                ("NOTION_JIRA_TOKEN", True),
                                (name, job, label),
                            )
                            continue
                        if key == "V7_RUNTIME_CONFIG_SOURCE_ID" and str(value).strip() == RUNTIME_CONFIG_CONSUMER:
                            rc_at = min(
                                [j for j, st in enumerate(body["steps"]) if st.get("id") == RUNTIME_CONFIG_LOADER_ID],
                                default=None,
                            )
                            self.assertTrue(
                                rc_at is not None and i > rc_at and job in RUNTIME_CONFIG_JOBS.get(name, ()),
                                (name, job, label),
                            )
                            continue
                        if key == "V7_RUNTIME_CONFIG_SOURCE_ID" and str(value).strip() == SETTINGS_CONSUMER.replace(
                            "NOTION_JIRA_TOKEN", key
                        ):
                            self.assertTrue(settings_at is not None and i > settings_at, (name, job, label))
                            continue
                        if (job, key) == ("jira", "LIFEOS_MCP_URL"):  # decision capture stays off: no gateway address
                            self.assertEqual(value, "", (name, job, label))
                            continue
                        if key in UUIDS:
                            m = self.OUTPUT.fullmatch(str(value).strip())
                            alias = {
                                ("interview", "INTERVIEW_ACCEPTANCE_JSON"): "INTERVIEW_ACCEPTANCE_NEGATIVE_JSON"
                            }.get((job, key))
                            self.assertTrue(
                                m and m.group(2) in {key, alias} and m.group(1) == loader["id"], (name, job, label, key)
                            )
                            got.add(m.group(2))
                            self.assertGreater(i, at, (name, job, label))
                    if step is loader:
                        continue
                    passed = {k: self.OUTPUT.fullmatch(str(v).strip()) for k, v in (step.get("with") or {}).items()}
                    passed = {k: m for k, m in passed.items() if m}
                    if step.get("uses") == TAILSCALE_ACTION:
                        self.assertEqual(
                            {k: (m.group(1), m.group(2)) for k, m in passed.items()},
                            {k: (loader["id"], n) for k, n in TAILSCALE_WITH.items()},
                            (name, job),
                        )
                        self.assertGreater(i, at, (name, job, label))
                        seen |= set(TAILSCALE_WITH.values())
                    else:
                        self.assertEqual(passed, {}, (name, job, label))  # no other action receives a loader output
                    if "run" not in step or "uses" in step:
                        self.assertEqual(got, set(), (name, job, label))
                    seen |= got
                self.assertEqual(
                    seen, self.loaded(name, job), (name, job)
                )  # the loader carries exactly what its consumers use

    def test_the_settings_loader_is_exactly_the_notion_token_in_exactly_the_jobs_that_read_the_settings_page(self):
        """one extra loader step, in these jobs only, loading nothing but NOTION_JIRA_TOKEN, never failing the job, after
        the credential loader and the checkout.
        """
        for name in self.doc:
            self.assertEqual(self.settings_jobs(name), SETTINGS_JOBS.get(name, set()), name)
            for job in self.settings_jobs(name):
                ((at, loader),) = self.settings_loaders(name, job)
                steps = self.doc[name]["jobs"][job]["steps"]
                self.assertTrue(is_settings_loader(loader), (name, job))
                self.assertTrue(all(i < at for i, _ in self.loaders(name, job)), (name, job))
                self.assertEqual(
                    steps[0].get("name"), "Checkout the exact commit (own fetch, token never stored)", (name, job)
                )
                consumers = [s for s in steps if SETTINGS_CONSUMER in str((s.get("env") or {}).values())]
                self.assertTrue(consumers, (name, job))  # a loader nobody uses is not there
                for step in consumers:
                    self.assertGreater(steps.index(step), at, (name, job))
                    self.assertTrue(
                        "lifeos.platform.settings" in str(step.get("run")) or "lifeos.run" in str(step.get("run")),
                        (name, job, step.get("name")),
                    )  # only a command that reads the page gets the token

    def test_every_workflow_is_read_only_queues_its_runs_and_bounds_every_job(self):
        for name, doc in self.doc.items():
            self.assertTrue({"pull_request_target", "issue_comment"}.isdisjoint(doc[True]), name)
            extra = {
                "watchdog": {"issues": "write"},
            }  # id-token is the keyless Google sign-in; cards.yml grants it per command, never to bills
            if name == "cards":
                held = {j for j, body in doc["jobs"].items() if (body.get("permissions") or {}).get("id-token")}
                self.assertEqual(held, {"agenda", "calendar"})
            self.assertEqual({k: v for k, v in doc["permissions"].items() if v != "read"}, extra.get(name, {}), name)
            self.assertTrue(doc.get("concurrency") or name == "watchdog", name)  # runs queue
            self.assertIs(
                (doc.get("concurrency") or {}).get("cancel-in-progress", False), False, name
            )  # and a waiting run is never cancelled by the next
            for job, body in doc["jobs"].items():
                self.assertIsInstance(body.get("timeout-minutes"), int, (name, job))  # every job is bounded
            self.assertFalse(
                re.findall(r"run:[^\n]*\$\{\{ *secrets\.", self.text[name]), name
            )  # a secret is never pasted into a command line

    def test_a_stopped_granola_bridge_fails_the_job_so_the_report_job_pushes_the_phone(self):
        """the bridge step keeps continue-on-error so the warning prints, then a final step fails the job"""
        job = self.doc["domains"]["jobs"]["granola"]
        steps = job["steps"]
        bridge = next(s for s in steps if s.get("id") == "gran")
        self.assertIs(bridge.get("continue-on-error"), True)
        self.assertNotIn("continue-on-error", job)
        last = steps[-1]
        self.assertEqual((last["run"], last["if"]), ("exit 1", "${{ always() && steps.gran.outcome == 'failure' }}"))
        self.assertIn("Granola auto warning", steps[-2]["name"])  # the warning still prints first
        self.assertIn("granola", self.doc["domains"]["jobs"]["report"]["needs"])  # and the report job watches this job
