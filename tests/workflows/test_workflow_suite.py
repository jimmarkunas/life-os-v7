from tests.workflows.test_workflow import *  # noqa: F403,F405


@unittest.skipIf(yaml is None, "PyYAML not installed")
class WorkflowTests(unittest.TestCase):
    def test_every_workflow_file_parses_and_every_manual_one_declares_its_dispatch(self):
        """A workflow that is not valid YAML is silently not runnable (safety.yml shipped that way once)."""
        root = pathlib.Path(__file__).resolve().parents[2] / ".github" / "workflows"
        for path in sorted(root.glob("*.y*ml")):
            data = yaml.safe_load(wftext.read(path))
            self.assertIn("jobs", data, path.name)
            self.assertTrue("on" in data or True in data, path.name)

    def test_safety_workflow_is_dispatch_only_with_its_stages(self):
        root = pathlib.Path(__file__).resolve().parents[2] / ".github" / "workflows"
        data = yaml.safe_load((root / "safety.yml").read_text())
        self.assertEqual(
            sorted(data[True]), ["workflow_dispatch"]
        )  # Jim's weekly check: the Oracle ticker dispatches it Mondays
        self.assertIn("|| 'all'", yaml.safe_load((root / "safety.yml").read_text())["jobs"]["safety"]["env"]["STAGE"])
        self.assertEqual(
            data[True]["workflow_dispatch"]["inputs"]["stage"]["options"],
            ["all", "sql-smoke", "fit-golden", "security-audit", "fit-capture"],
        )

    def test_hourly_workflow_is_valid_yaml_with_dispatch_inputs(self):
        path = pathlib.Path(__file__).resolve().parents[2] / ".github" / "workflows" / "hourly.yml"
        data = yaml.safe_load(wftext.read(path))
        self.assertIn("workflow_dispatch", data[True])
        self.assertIn("live", data[True]["workflow_dispatch"]["inputs"])

    def test_a_failed_publish_step_is_named_by_the_lane_list_and_does_not_stop_the_later_stages(self):
        """`lifeos.run publish` exits 1 when a page was not created"""
        import os
        import subprocess
        import tempfile

        path = pathlib.Path(__file__).resolve().parents[2] / ".github" / "workflows" / "hourly.yml"
        data = yaml.safe_load(wftext.read(path))
        steps = data["jobs"]["manual_publish"]["steps"]
        index = next(i for i, step in enumerate(steps) if step.get("id") == "publish")
        publish = steps[index]
        self.assertTrue(publish.get("continue-on-error"))
        self.assertIn("python -m lifeos.run publish", publish["run"])
        self.assertNotIn("|| true", publish["run"])  # nothing swallows the exit code
        for later in steps[index + 1 :]:
            self.assertNotIn(
                "steps.publish", str(later.get("if", "")), later.get("name")
            )  # a failed publish never skips a later stage
        lanes = next(step for step in steps if step.get("id") == "lanes")
        self.assertEqual(lanes.get("if"), "${{ always() }}")
        self.assertEqual(data["jobs"]["manual_publish"]["outputs"]["failed"], "${{ steps.lanes.outputs.failed }}")

        def lane_result(failed_step):
            script = re.sub(
                r"\$\{\{\s*([^}]+?)\s*\}\}",
                lambda m: "failure" if m.group(1) == f"steps.{failed_step}.outcome" else "success",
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
                )  # codes= is its own line

        self.assertEqual(lane_result("publish"), (1, "FAILED STAGES: publish", "failed=publish"))
        self.assertEqual(lane_result("none"), (0, "", "failed="))

        report = next(step for step in data["jobs"]["report"]["steps"] if "finish job report" in step.get("name", ""))
        self.assertIn("finish", data["jobs"]["report"]["needs"])
        self.assertIn("manual_publish", data["jobs"]["report"]["needs"])
        self.assertIn("${{ needs.finish.outputs.failed }}", report["env"]["STAGES"])
        self.assertIn("${{ needs.manual_publish.outputs.failed }}", report["env"]["STAGES"])
        self.assertIn("alerts push --key run_failed", report["run"])
        self.assertIn("stages: $STAGES", report["run"])
        self.assertFalse(report.get("continue-on-error"))  # a push the provider refuses turns the job red
        job = data["jobs"]["report"]
        self.assertEqual(
            job["if"],
            "${{ always() && (needs.prep.result == 'success' || (needs.prep.result == 'failure' && (github.event_name == 'schedule' || (inputs.tick && (inputs.cloud_backlog == '' || inputs.cloud_backlog == '0'))))) }}",
        )  # an automatic run's failed prep pushes
        self.assertIn("prep", job["needs"])
        self.assertIn("prep=${{ needs.prep.result }}", report["run"])  # a failed prep is named in the push

    def test_a_tick_runs_the_whole_chain_in_one_job_and_the_lanes_are_manual_only(self):
        """a pipeline tick runs lifeos.jobs.tick in the finish job (one credential load, one store tunnel)"""
        from pathlib import Path
        from lifeos.jobs import tick

        path = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "hourly.yml"
        data = yaml.safe_load(wftext.read(path))
        self.assertNotIn("resolve_dice", data[True]["workflow_dispatch"]["inputs"])
        self.assertNotIn("dice", data["jobs"])
        self.assertIn("resolve-dice", [s.name for s in tick.PLAN])
        for lane in ("jobright", "linkedin", "lensa"):
            self.assertIn(
                "github.event_name == 'workflow_dispatch' && !inputs.tick && !inputs.quick",
                data["jobs"][lane]["if"],
                lane,
            )  # a quick proof runs the tick path instead
        finish = data["jobs"]["finish"]
        self.assertIn("needs.prep.outputs.pipeline == 'true'", finish["if"])
        steps = finish["steps"]
        step = next(s for s in steps if s.get("id") == "tick")
        self.assertEqual(
            step["if"],
            "${{ needs.prep.outputs.pipeline == 'true' || (github.event_name == 'workflow_dispatch' && inputs.quick) }}",
        )  # a manual quick run proves exactly what a tick runs
        self.assertIn("${{ inputs.quick && '--quick' || '' }}", step["run"])
        self.assertTrue(step.get("continue-on-error"))
        self.assertIn("python -m lifeos.jobs.tick", step["run"])
        self.assertIn("tick=${{ steps.tick.outcome }}", next(s for s in steps if s.get("id") == "lanes")["run"])
        for s in steps:
            if s.get("id") in (
                "web",
                "enrich",
                "fit",
                "audit",
                "publish",
                "holds",
                "finalize",
                "web_scale_up",
                "titlewatch",
                "sponsors",
            ):
                self.assertNotIn("PIPELINE", s["if"], s["id"])

    def test_only_a_tick_or_a_domains_dispatch_starts_the_jira_job(self):
        """after a manual (or cancelled) hourly run the workflow_run event has no inputs, and `inputs.jira != 'none'` was
        true for an empty input, so every.
        """
        from pathlib import Path

        condition = yaml.safe_load(wftext.logical("domains"))["jobs"]["jira"]["if"]
        self.assertIn("(github.event_name == 'workflow_dispatch' && inputs.jira != 'none')", condition)
        self.assertIn("needs.gate.outputs.due_jira == 'true'", condition)
        self.assertNotIn("|| inputs.jira != 'none'", condition)

    def test_domain_jobs_left_hourly_and_run_after_a_tick_from_domains(self):
        from pathlib import Path

        root = Path(__file__).resolve().parents[2] / ".github/workflows"
        hourly = yaml.safe_load(wftext.logical("hourly"))
        domains = yaml.safe_load(wftext.logical("domains"))
        for name in ("jira", "outlook", "bills", "agenda", "amazon"):
            self.assertNotIn(name, hourly["jobs"], name)
            self.assertIn(f"needs.gate.outputs.due_{name} == 'true'", domains["jobs"][name]["if"], name)
        self.assertNotIn("jira", hourly[True]["workflow_dispatch"]["inputs"])
        self.assertEqual(domains[True]["workflow_run"]["workflows"], ["hourly"])
        self.assertIn("completed", domains[True]["workflow_run"]["types"])
        self.assertIn("!= 'cancelled'", domains["jobs"]["gate"]["if"])
        self.assertIn("display_title == 'tick'", domains["jobs"]["gate"]["if"])  # nor does a manual hourly run
        for name in ("agenda", "bills", "imessage", "hiring"):
            self.assertEqual(domains["jobs"][name]["needs"], ["gate"], name)
            self.assertIn("always()", domains["jobs"][name]["if"], name)

    def test_bills_paid_runs_on_a_tick_before_the_snapshot_and_follows_the_live_flag(self):
        from pathlib import Path

        domains = yaml.safe_load(wftext.logical("domains"))
        steps = domains["jobs"]["bills"]["steps"]
        ids = [s.get("id") for s in steps]
        self.assertLess(ids.index("bpaid"), ids.index("bsnap"))  # the snapshot sees the advanced dates
        step = steps[ids.index("bpaid")]
        self.assertIn("workflow_run", step["if"])
        self.assertIn("inputs.bills_paid", step["if"])
        self.assertIn('--live', step["run"])
        self.assertIs(domains[True]["workflow_dispatch"]["inputs"]["bills_paid"]["default"], False)

    def test_the_manual_amazon_orders_pass_queues_with_the_domain_jobs_and_maintenance_does_not(self):
        from pathlib import Path

        root = Path(__file__).resolve().parents[2]
        amazon = yaml.safe_load((root / ".github/workflows/amazon.yml").read_text())
        domains = yaml.safe_load(wftext.logical("domains"))
        group = amazon["concurrency"]["group"]
        self.assertIn("inputs.stage == 'orders'", group)
        self.assertIn("inputs.phase == 'tick')) && 'life-os-v7-domains' ||", domains["concurrency"]["group"])
        self.assertIn("|| 'life-os-v7-domains-late') }}", domains["concurrency"]["group"])  # ...
        self.assertIn("'life-os-v7-domains-idle'", domains["concurrency"]["group"])  # ...
        self.assertIn("'life-os-v7-domains-manual'", domains["concurrency"]["group"])  # ...
        self.assertIn("'life-os-v7-domains' ||", group)  # orders: the very group the real domain runs hold
        self.assertIn("'life-os-v7-amazon-orders'", group)  # backfill, retention, review-reset: their own
        self.assertIs(amazon["concurrency"]["cancel-in-progress"], False)
        self.assertEqual(
            group, "${{ inputs.stage == 'orders' && 'life-os-v7-domains' || 'life-os-v7-amazon-orders' }}"
        )  # left the queueing exactly as it was
        self.assertEqual(amazon["jobs"]["amazon"]["timeout-minutes"], 330)
        self.assertNotIn("schedule", amazon[True])

    def test_amazon_manual_workflow_is_dry_by_default_and_adds_no_hourly_input(self):
        from pathlib import Path

        root = Path(__file__).resolve().parents[2]
        hourly = yaml.safe_load(wftext.logical("hourly"))
        manual = yaml.safe_load((root / ".github/workflows/amazon.yml").read_text())
        self.assertNotIn("amazon", hourly[True]["workflow_dispatch"]["inputs"])
        self.assertIs(manual[True]["workflow_dispatch"]["inputs"]["live"]["default"], False)

    def test_amazon_reads_its_three_migrated_credentials_from_bitwarden_through_the_pinned_action(self):
        """Phase B: exactly the Gmail client secret, Gmail refresh token and Notion Amazon token come from Bitwarden"""
        import re
        from pathlib import Path

        text = (Path(__file__).resolve().parents[2] / ".github/workflows/amazon.yml").read_text()
        manual = yaml.safe_load(text)
        inputs = manual[True]["workflow_dispatch"]["inputs"]
        self.assertEqual(list(manual[True]), ["workflow_dispatch"])  # manual only: no schedule, push or other trigger
        self.assertEqual(inputs["stage"]["options"], ["orders", "backfill", "retention", "review-reset", "census"])
        self.assertEqual(
            (inputs["since"]["default"], inputs["live"]["default"]), ("2015-01-01", False)
        )  # dry run stays the default
        self.assertEqual(
            sorted(set(re.findall(r"secrets\.(\w+)", text))), ["DOPPLER_TOKEN", "LIFEOS_BWS_RUNTIME_TOKEN"]
        )
        for moved in ("GMAIL_OAUTH_CLIENT_SECRET", "GMAIL_OAUTH_REFRESH_TOKEN", "NOTION_AMAZON_TOKEN"):
            self.assertNotIn(f"secrets.{moved}", text)  # no direct copy, so no fallback
        self.assertEqual(re.findall(r"uses:\s*(\S*bws-load)", text), ["./.github/actions/bws-load"] * 2)
        mappings = re.findall(
            r"^\s*([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\s*>\s*\w+)\s*$", text, re.M
        )
        self.assertEqual(
            sorted(mappings),
            sorted(
                [
                    f"{UUIDS['GMAIL_OAUTH_CLIENT_SECRET']} > GMAIL_OAUTH_CLIENT_SECRET",
                    f"{UUIDS['GMAIL_OAUTH_REFRESH_TOKEN']} > GMAIL_OAUTH_REFRESH_TOKEN",
                    f"{UUIDS['NOTION_AMAZON_TOKEN']} > NOTION_AMAZON_TOKEN",
                    f"{UUIDS['GMAIL_OAUTH_CLIENT_ID']} > GMAIL_OAUTH_CLIENT_ID",
                    UUIDS["NOTION_JIRA_TOKEN"] + " > NOTION_JIRA_TOKEN",
                    UUIDS["V7_RUNTIME_CONFIG_SOURCE_ID"] + " > V7_RUNTIME_CONFIG_SOURCE_ID",
                ]
            ),
        )
        self.assertEqual(len(re.findall(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", text)), 6)
        self.assertLess(text.index("bws-load"), text.index("python -m lifeos.run"))  # loaded before the Amazon command
        self.assertIn("--live", text)

    def test_amazon_since_reaches_only_the_backfill_stage_so_orders_keeps_its_normal_watermark_window(self):
        """Live run 37541352965: the 2015-01-01 default of the backfill-only `since` input reached stage=orders
        (AMAZON_SINCE overrides the watermark in.
        """
        import re
        from pathlib import Path

        text = (Path(__file__).resolve().parents[2] / ".github/workflows/amazon.yml").read_text()
        step_env = yaml.safe_load(text)["jobs"]["amazon"]["steps"][-1]["env"]
        expression = step_env["AMAZON_SINCE"]
        self.assertEqual(expression, "${{ inputs.stage == 'backfill' && inputs.since || '' }}")
        self.assertEqual(len(re.findall(r"inputs\.since", text)), 1)  # the only use of the input
        stage_choices = yaml.safe_load(text)[True]["workflow_dispatch"]["inputs"]["stage"]["options"]
        gate = re.fullmatch(r"\$\{\{ inputs\.stage == '([a-z-]+)' && inputs\.since \|\| '' \}\}", expression).group(1)
        default_since = yaml.safe_load(text)[True]["workflow_dispatch"]["inputs"]["since"]["default"]
        passed = {stage: (default_since if stage == gate else "") for stage in stage_choices}
        self.assertEqual({stage for stage, value in passed.items() if value}, {"backfill"})
        self.assertEqual(passed["orders"], "")
        self.assertEqual(
            yaml.safe_load(text)[True]["workflow_dispatch"]["inputs"]["since"]["default"], "2015-01-01"
        )  # the backfill default is unchanged

    def test_diag_reads_its_seven_database_and_ssh_values_from_bitwarden_through_the_pinned_action(self):
        """Phase B: the read-only diagnostic keeps its manual contract"""
        import re
        from pathlib import Path

        flows = Path(__file__).resolve().parents[2] / ".github/workflows"
        diag = yaml.safe_load(wftext.read(flows / "diag.yml"))
        text = "\n".join(  # the caller and the reusable workflows in the order their jobs have, the comments between them kept
            (flows / n).read_text()
            for n in (
                "diag.yml",
                "diag-main.yml",
                "diag-trace.yml",
                "diag-sandbox.yml",
                "diag-interview-ui.yml",
                "diag-report.yml",
                "diag-inbox-view-qa.yml",
            )
        )
        moved = {
            "LIFEOS_ACQ_DB_NAME": UUIDS["LIFEOS_ACQ_DB_NAME"],
            "LIFEOS_ACQ_DB_PASSWORD": UUIDS["LIFEOS_ACQ_DB_PASSWORD"],
            "LIFEOS_ACQ_DB_USER": UUIDS["LIFEOS_ACQ_DB_USER"],
            "LIFEOS_ACQ_SSH_HOST": UUIDS["LIFEOS_ACQ_SSH_HOST"],
            "LIFEOS_ACQ_SSH_KNOWN_HOSTS": UUIDS["LIFEOS_ACQ_SSH_KNOWN_HOSTS"],
            "LIFEOS_ACQ_SSH_PRIVATE_KEY": UUIDS["LIFEOS_ACQ_SSH_PRIVATE_KEY"],
            "LIFEOS_ACQ_SSH_USER": UUIDS["LIFEOS_ACQ_SSH_USER"],
        }
        stage = diag[True]["workflow_dispatch"]["inputs"]["stage"]
        job = diag["jobs"]["diag"]
        self.assertEqual(list(diag[True]), ["workflow_dispatch"])
        self.assertNotRegex(text, r"(?m)^\s*(schedule|workflow_run|repository_dispatch|push|pull_request\w*):")
        self.assertEqual(
            (stage["options"], stage["default"]),
            (
                [
                    "scale-up-holds",
                    "scale-up-links",
                    "scale-up-boards",
                    "scale-up-exclusions",
                    "scale-up-exclusion-review",
                    "scale-up-register",
                    "jobs-backlog",
                    "alerts-open",
                    "newsletter-trace",
                    "notion-sandbox-access",
                    "notion-sandbox-outreach-proof",
                    "interview-ui-probe",
                    "inbox-proof",
                    "inbox-recount",
                    "inbox-schema-check",
                    "inbox-schema-apply",
                    "followup-schema-check",
                    "followup-schema-apply",
                    "followup-payload-prune",
                ],
                "scale-up-holds",
            ),
        )
        self.assertEqual(diag["permissions"], {"contents": "read"})
        self.assertEqual(diag["concurrency"], {"group": "life-os-v7-diag", "cancel-in-progress": False})
        self.assertEqual(job["timeout-minutes"], 10)
        self.assertEqual(job["steps"][-1]["run"], 'python -m lifeos.run "$STAGE"')
        self.assertEqual(
            job["steps"][-1]["env"],
            {
                "STAGE": "${{ inputs.stage }}",
                "SCHEMA_CONFIRM": "${{ inputs.confirm }}",
                "ALERTS_MESSAGE_REF": "${{ inputs.message_ref }}",
            },
        )
        message = diag[True]["workflow_dispatch"]["inputs"]["message_ref"]
        self.assertEqual((message["type"], message["default"]), ("string", ""))
        flows = Path(__file__).resolve().parents[2] / ".github/workflows"
        reads = "".join((flows / name).read_text() for name in ("diag-main.yml", "diag-trace.yml"))
        self.assertNotIn("--live", reads.split("\n  # LIFE-10:")[0])  # the database and Gmail diagnostics never write
        confirm = diag[True]["workflow_dispatch"]["inputs"]["confirm"]
        self.assertEqual((confirm["type"], confirm["default"]), ("string", ""))
        self.assertEqual(
            sorted(set(re.findall(r"secrets\.(\w+)", text))), ["DOPPLER_TOKEN", "LIFEOS_BWS_RUNTIME_TOKEN"]
        )
        for name in moved:
            self.assertNotIn(f"secrets.{name}", text)  # no direct copy, so no fallback
        self.assertEqual(re.findall(r"uses:\s*(\S*bws-load)", text), ["./.github/actions/bws-load"] * 9)
        head, rest = text.split("\n  # LIFE-64:")
        trace_text, sandbox_text = rest.split("\n  # LIFE-10:")  # then the one job that reads Notion
        sandbox_text, ui_text = sandbox_text.split("\n  # LIFE-88:")
        ui_text, report_text = ui_text.split("\n  # LIFE-121:")
        report_text, qa_text = report_text.split("\n  # LIFE-791:")
        uuid = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
        gmail = {
            "GMAIL_OAUTH_CLIENT_SECRET": UUIDS["GMAIL_OAUTH_CLIENT_SECRET"],
            "GMAIL_OAUTH_REFRESH_TOKEN": UUIDS["GMAIL_OAUTH_REFRESH_TOKEN"],
            "GMAIL_OAUTH_CLIENT_ID": UUIDS["GMAIL_OAUTH_CLIENT_ID"],
        }
        self.assertEqual(
            sorted(re.findall(rf"^\s*({uuid}\s*>\s*\w+)\s*$", head, re.M)),
            sorted([f"{uuid_} > {name}" for name, uuid_ in moved.items()]),
        )
        self.assertEqual(
            sorted(re.findall(rf"^\s*({uuid}\s*>\s*\w+)\s*$", trace_text, re.M)),
            sorted([f"{uuid_} > {name}" for name, uuid_ in {**moved, **gmail}.items()]),
        )
        self.assertEqual(
            (len(re.findall(uuid, head)), len(re.findall(uuid, trace_text))), (len(moved), len(moved) + len(gmail))
        )
        self.assertNotIn("GMAIL", head)  # no Gmail value or secret in the database-only job
        self.assertEqual(
            re.findall(rf"^\s*({uuid}\s*>\s*\w+)\s*$", sandbox_text, re.M),
            [
                f"{UUIDS['NOTION_API_TOKEN']} > NOTION_API_TOKEN",
                f"{UUIDS['V7_RUNTIME_CONFIG_SOURCE_ID']} > V7_RUNTIME_CONFIG_SOURCE_ID",
            ],
        )
        self.assertEqual(len(re.findall(uuid, sandbox_text)), 2)
        self.assertNotIn("NOTION", head + trace_text)
        for word in ("LIFEOS_ACQ", "GMAIL", "inputs.message_ref", "secrets.NOTION"):
            self.assertNotIn(word, sandbox_text)
        self.assertLess(
            text.index("bws-load"), text.index("python -m lifeos.run")
        )  # loaded before the diagnostic command
        trace = diag["jobs"]["trace"]
        sandbox = diag["jobs"]["sandbox"]
        self.assertEqual(
            (job["if"], trace["if"], sandbox["if"]),
            (
                "${{ inputs.stage != 'scale-up-exclusion-review' && inputs.stage != 'scale-up-register' && inputs.stage != 'jobs-backlog' && inputs.stage != 'newsletter-trace' && inputs.stage != 'notion-sandbox-access' && inputs.stage != 'notion-sandbox-outreach-proof' && inputs.stage != 'interview-ui-probe' && inputs.stage != 'inbox-proof' && inputs.stage != 'inbox-recount' }}",
                "${{ inputs.stage == 'newsletter-trace' }}",
                "${{ inputs.stage == 'notion-sandbox-access' || inputs.stage == 'notion-sandbox-outreach-proof' }}",
            ),
        )  # exactly one of the three jobs runs
        self.assertEqual(sandbox["timeout-minutes"], 5)
        token = "${{ steps.bws_sandbox.outputs.NOTION_API_TOKEN }}"
        read, proof = sandbox["steps"][-2:]
        self.assertEqual(
            (read["if"], read["run"], without_address(read["env"])),
            (
                "${{ inputs.stage == 'notion-sandbox-access' }}",
                "python -m lifeos.run notion-sandbox-access --limit 0",
                {"NOTION_API_TOKEN": token, "LIFEOS_NOTION_IDS": ""},
            ),
        )  # the ids map is declared empty
        self.assertEqual(
            (proof["if"], proof["run"], without_address(proof["env"])),
            (
                "${{ inputs.stage == 'notion-sandbox-outreach-proof' }}",
                "python -m lifeos.run notion-sandbox-outreach-proof --limit 0 --live",
                {"NOTION_API_TOKEN": token, "PROOF_CONFIRM": "${{ inputs.confirm }}", "LIFEOS_NOTION_IDS": ""},
            ),
        )  # the only write step
        self.assertEqual(
            [s.get("env") for s in sandbox["steps"][:-2]], [None] * (len(sandbox["steps"]) - 2)
        )  # only the two stage steps receive the token
        self.assertIs(
            next(s for s in sandbox["steps"] if s.get("id") == "bws_sandbox")["with"]["set_env"], False
        )  # a masked step output, never exported job-wide
        report = diag["jobs"]["report"]  # private reports to one Notion page
        self.assertEqual(
            (report["if"], report["timeout-minutes"]),
            (
                "${{ inputs.stage == 'scale-up-exclusion-review' || inputs.stage == 'scale-up-register' || inputs.stage == 'jobs-backlog' }}",
                10,
            ),
        )
        self.assertEqual(
            sorted(re.findall(rf"^\s*({uuid}\s*>\s*\w+)\s*$", report_text, re.M)),
            sorted(
                [
                    f"{uuid_} > {name}"
                    for name, uuid_ in {**moved, "NOTION_API_TOKEN": UUIDS["NOTION_API_TOKEN"]}.items()
                ]
            ),
        )
        self.assertEqual(
            report["steps"][-1]["env"],
            {
                "NOTION_JOB_LEDGER_DATA_SOURCE_ID": "",  # declared empty, the V7 settings page fills it
                "STAGE": "${{ inputs.stage }}",
                "REPORT_CONFIRM": "${{ inputs.confirm }}",
            },
        )
        self.assertEqual(report["steps"][-1]["run"].count("--live"), 1)
        self.assertIn('[ "$REPORT_CONFIRM" = "REPORT" ]', report["steps"][-1]["run"])
        self.assertNotIn("GMAIL", report_text)
        ui = diag["jobs"]["interview_ui"]  # the one job that holds the Interview token
        self.assertEqual((ui["if"], ui["timeout-minutes"]), ("${{ inputs.stage == 'interview-ui-probe' }}", 5))
        self.assertEqual(
            re.findall(rf"^\s*({uuid}\s*>\s*\w+)\s*$", ui_text, re.M),
            [
                f"{UUIDS['NOTION_INTERVIEW_TOKEN']} > NOTION_INTERVIEW_TOKEN",
                f"{UUIDS['V7_RUNTIME_CONFIG_SOURCE_ID']} > V7_RUNTIME_CONFIG_SOURCE_ID",
            ],
        )  # plus the address, in its own loader
        for word in ("LIFEOS_ACQ", "GMAIL", "inputs.message_ref", "secrets.NOTION", "NOTION_API_TOKEN"):
            self.assertNotIn(word, ui_text)
        qa = diag["jobs"]["inbox_view_qa"]
        self.assertEqual(qa["if"], "${{ inputs.stage == 'inbox-proof' || inputs.stage == 'inbox-recount' }}")
        self.assertEqual(
            re.findall(rf"^\s*({uuid}\s*>\s*\w+)\s*$", qa_text, re.M),
            [
                f"{UUIDS['NOTION_API_TOKEN']} > NOTION_API_TOKEN",
                f"{UUIDS['V7_RUNTIME_CONFIG_SOURCE_ID']} > V7_RUNTIME_CONFIG_SOURCE_ID",
            ],
        )  # plus the address, in its own loader
        self.assertEqual(qa_text.count("--live"), 1)
        self.assertIn("INBOX_VIEW_CONFIRM: ${{ inputs.confirm }}", qa_text)
        for word in ("LIFEOS_ACQ", "GMAIL", "NOTION_INTERVIEW_TOKEN", "inputs.message_ref"):
            self.assertNotIn(word, qa_text)
        self.assertNotIn("NOTION_INTERVIEW_TOKEN", head + trace_text + sandbox_text)
        probe = ui["steps"][-1]
        self.assertEqual(
            (probe["run"], without_address(probe["env"])),
            (
                "python -m lifeos.run interview-ui-probe --limit 0 --live",
                {
                    "NOTION_INTERVIEW_TOKEN": "${{ steps.bws_interview.outputs.NOTION_INTERVIEW_TOKEN }}",
                    "PROBE_CONFIRM": "${{ inputs.confirm }}",
                    "LIFEOS_NOTION_IDS": "",
                },
            ),
        )  # the stage itself refuses without QA
        self.assertEqual([s.get("env") for s in ui["steps"][:-1]], [None] * (len(ui["steps"]) - 1))
        self.assertEqual(trace["timeout-minutes"], 10)
        self.assertEqual(trace["steps"][-1]["run"], 'python -m lifeos.run "$STAGE"')
        self.assertEqual(
            trace["steps"][-1]["env"],
            {
                "GMAIL_OAUTH_CLIENT_ID": "${{ steps.bws_trace.outputs.GMAIL_OAUTH_CLIENT_ID }}",
                "STAGE": "${{ inputs.stage }}",
                "ALERTS_MESSAGE_REF": "${{ inputs.message_ref }}",
            },
        )


@unittest.skipIf(yaml is None, "PyYAML not installed")
class SuiteTimingWorkflow(unittest.TestCase):
    """suite-timing.yml measures the full unit-test suite on fresh runners."""

    path = pathlib.Path(__file__).resolve().parents[2] / ".github" / "workflows" / "suite-timing.yml"

    def test_it_is_dispatch_only_read_only_and_holds_no_secret(self):
        text, doc = wftext.read(self.path), yaml.safe_load(wftext.read(self.path))
        self.assertEqual(list(doc[True]), ["workflow_dispatch"])  # no schedule, no push, no pull request
        self.assertEqual(doc["permissions"], {"contents": "read", "actions": "read"})
        for word in ("secrets.", "bitwarden", "LIFEOS_", "NOTION_", "GMAIL_", "--live", "bws-load"):
            self.assertNotIn(word, text)
        self.assertEqual(list(doc["jobs"]), ["plan", "timing", "report"])
        self.assertEqual(
            doc["jobs"]["timing"]["strategy"]["fail-fast"], False
        )  # one slow or failed run never hides the others

    def test_the_timing_job_runs_the_same_shard_command_as_pr_tests(self):
        timing = next(
            s
            for s in yaml.safe_load(wftext.read(self.path))["jobs"]["timing"]["steps"]
            if s.get("name", "").startswith("Full suite")
        )["run"]
        pr = (self.path.parent / "pr-tests.yml").read_text()
        self.assertIn('python -m tests.shard "$k" "$n"', timing)
        self.assertIn("python -m tests.shard", pr)  # the same module, the same split rule
        self.assertIn("-ge 60", pr)  # the CI limit is 60 s (this dispatch-only diagnostic keeps its own LIMIT below)
        self.assertIn(
            "LIMIT = 120", (pathlib.Path(__file__).resolve().parents[2] / "tests" / "suite_timing.py").read_text()
        )


@unittest.skipIf(yaml is None, "PyYAML not installed")
class PullRequestTestsWorkflow(unittest.TestCase):
    path = pathlib.Path(__file__).resolve().parents[2] / ".github" / "workflows" / "pr-tests.yml"

    def test_it_runs_on_pull_requests_and_main_only_read_only_and_holds_no_secret(self):
        text, doc = wftext.read(self.path), yaml.safe_load(wftext.read(self.path))
        self.assertEqual(list(doc[True]), ["pull_request", "merge_group", "push"])
        self.assertEqual(doc[True]["merge_group"], {"types": ["checks_requested"]})  # the merge queue
        self.assertEqual(doc[True]["push"], {"branches": ["main"]})
        self.assertEqual(doc["permissions"], {"contents": "read"})
        for word in ("secrets.", "bitwarden", "NOTION_", "GMAIL_", "--live"):
            self.assertNotIn(word, text)
        self.assertEqual(sorted(set(re.findall(r"LIFEOS_[A-Z_]+", text))), ["LIFEOS_TEST_NOW"])
        self.assertEqual(
            [j for j in doc["jobs"]], ["secret-scan", "pick", "tests", "lint", "unit-tests", "unit-tests-second-date"]
        )

    def test_the_second_date_job_runs_date_sensitive_tests_on_pull_requests_and_everything_on_main(self):
        """today's date changing changes no test result (a pull request runs the listed modules only)."""
        doc = yaml.safe_load(wftext.read(self.path))
        job = doc["jobs"]["unit-tests-second-date"]
        self.assertEqual(
            (job["if"], job["timeout-minutes"], job.get("needs")),
            ("${{ github.event_name == 'pull_request' || github.event_name == 'push' }}", 5, None),
        )
        # one job on a pull request, 4 jobs of 4 of 16 shards on a merge to main (each under 60 s)
        self.assertEqual(
            job["strategy"]["matrix"], {"job": "${{ fromJSON(github.event_name == 'push' && '[1,2,3,4]' || '[1]') }}"}
        )
        # a red second date on main must never turn the run red: the Close release and the test gate read its verdict
        self.assertEqual(job["continue-on-error"], "${{ github.event_name == 'push' }}")
        run = [s for s in job["steps"] if "env" in s and "LIFEOS_TEST_NOW" in s["env"]]
        self.assertEqual(len(run), 1)
        self.assertEqual(run[0]["env"], {"LIFEOS_TEST_NOW": "2027-03-09", "JOB": "${{ matrix.job }}"})
        self.assertIn('python -m tests.shard "$k" 16', run[0]["run"])  # everything, on a merge to main
        self.assertIn("tests/second-date-tests.txt", run[0]["run"])  # a pull request runs the listed modules only
        self.assertIn(
            "run-list selected.txt --jobs 4", run[0]["run"]
        )  # in four processes, like the test jobs, so it ends with the verdict
        self.assertNotIn("permissions", job)  # the workflow's read-only default is all it gets
        self.assertIn("unit-tests:", wftext.read(self.path))  # the required check keeps its name

    def test_the_test_index_is_only_restored_in_pull_requests_and_is_no_longer_built_on_main(self):
        """docs/test-index.json is not committed; its build lives in the dispatch-only test-index.yml."""
        doc = yaml.safe_load(wftext.read(self.path))
        unit = doc["jobs"]["pick"]["steps"]
        key = "test-index-v1-${{ hashFiles('tests/testindex.py', 'requirements-test.lock') }}-"
        restore = next(s for s in unit if str(s.get("uses", "")).startswith("actions/cache/restore@"))
        names = [s.get("name", "") for s in unit]
        self.assertLess(
            unit.index(restore), names.index(next(n for n in names if n.startswith("Pick the tests")))
        )  # restored before `select` reads it
        self.assertEqual(
            restore["if"], "${{ github.event_name == 'pull_request' || github.event_name == 'merge_group' }}"
        )
        self.assertEqual(
            (restore["with"]["path"], restore["with"]["key"], restore["with"]["restore-keys"]),
            ("docs/test-index.json", key + "${{ github.sha }}", key),
        )
        self.assertFalse(
            [s for s in unit if "cache/save" in str(s.get("uses", ""))]
        )  # a pull request never writes the cache
        self.assertNotIn("test-index", doc["jobs"])  # a main push ends at the `unit-tests` verdict (Jim, Nov 28 2026)
        self.assertNotIn("testindex build", wftext.read(self.path))

    def evaluate(self, expression, context):
        """Just enough of the Actions expression language for this file: ${{ a || b }}, == and string quotes."""
        import re

        def value(token):
            token = token.strip()
            if token.startswith("'"):
                return token.strip("'")
            node = context
            for part in token.split("."):
                node = node.get(part) if isinstance(node, dict) else None
            return node or ""

        def one(match):
            body = match.group(1)
            if "==" in body:
                left, right = body.split("==")
                return str(value(left) == value(right)).lower()
            for token in body.split("||"):
                if value(token):
                    return str(value(token))
            return ""

        return re.sub(r"\$\{\{(.*?)\}\}", one, str(expression))

    def test_a_merge_to_main_never_cancels_the_previous_merges_check_but_a_pull_request_push_still_replaces_its_older_one(
        self,
    ):
        concurrency = yaml.safe_load(wftext.read(self.path))["concurrency"]

        def settings(name, **context):
            ctx = {"github": {"event_name": name, **context}}
            return self.evaluate(concurrency["group"], ctx), self.evaluate(concurrency["cancel-in-progress"], ctx)

        first = settings("push", ref="refs/heads/main", sha="aaa", event={})
        second = settings("push", ref="refs/heads/main", sha="bbb", event={})
        self.assertNotEqual(first[0], second[0])
        self.assertEqual((first[1], second[1]), ("false", "false"))
        pr_one = settings("pull_request", sha="ccc", event={"action": "synchronize", "pull_request": {"number": 7}})
        pr_two = settings("pull_request", sha="ddd", event={"action": "labeled", "pull_request": {"number": 7}})
        self.assertEqual((pr_one[0], pr_one[1], pr_two[1]), (pr_two[0], "true", "false"))
        other_pr = settings("pull_request", ref="refs/pull/8/merge", sha="eee", event={"pull_request": {"number": 8}})
        self.assertNotEqual(pr_one[0], other_pr[0])

    def test_it_reuses_the_shared_python_action_and_runs_the_accepted_command_with_the_runtime_limits(self):
        doc = yaml.safe_load(wftext.read(self.path))
        for job in ("pick", "tests", "lint"):
            names = [s.get("name") or s.get("uses") for s in doc["jobs"][job]["steps"]]
            self.assertEqual(names[0], "Checkout the exact commit (own fetch, token never stored)", job)
            if job != "pick":  # pick is standard library only (the selector and the planner)
                self.assertIn("./.github/actions/python", names, job)
        steps = doc["jobs"]["pick"]["steps"]
        base = next(s for s in steps if s.get("name", "").startswith("Fetch the merge group's base"))
        self.assertEqual(
            base["if"], "${{ github.event_name == 'merge_group' }}"
        )  # the queue's group holds up to five PRs
        trailer = next(s for s in doc["jobs"]["lint"]["steps"] if s.get("name", "").startswith("Agent trailer"))
        self.assertEqual(trailer["if"], "${{ github.event_name == 'pull_request' }}")
        self.assertEqual(trailer["run"], "python tools/agent_trailer_check.py")
        # the matrix: 8 jobs of 4 inner shards of a 32-way split, a 60 s gate per job and a warning at 45 s
        matrix = doc["jobs"]["tests"]
        # pick plans once and only the planned jobs start: a FULL pick is 8 jobs of shards, a selected run 1 to 4
        # jobs planned by tests/splitsel.py
        self.assertEqual(matrix["needs"], "pick")
        self.assertEqual(
            matrix["strategy"]["matrix"], {"include": "${{ fromJSON(needs.pick.outputs.matrix).include }}"}
        )
        self.assertNotIn("if", matrix)  # the verdict job needs every test job to succeed, always
        plan = next(s for s in doc["jobs"]["pick"]["steps"] if s.get("id") == "plan")
        self.assertIn("python3 -m tests.splitsel selected.txt", plan["run"])
        self.assertNotIn("--job", plan["run"])
        run = next(s["run"] for s in matrix["steps"] if "Unit tests" in s.get("name", ""))
        self.assertIn('python -m tests.shard "$k" 32', run)
        self.assertIn("for j in 1 2 3 4", run)
        self.assertNotIn("unittest discover", run)
        self.assertRegex(run, r'-ge 60 \]; then .*exit 1')
        self.assertIn("TIME GATE ONLY: every test passed", run)
        self.assertRegex(run, r'-ge 45 \]; then echo "::warning::')
        self.assertIn("python -m tests.quickselect run-list selected.txt --jobs 4", run)  # a selection's group

    def test_the_required_check_is_the_last_job_waits_for_all_the_others_and_gates_the_whole_run(self):
        doc = yaml.safe_load(wftext.read(self.path))
        verdict = doc["jobs"]["unit-tests"]  # the name branch protection requires
        self.assertEqual(verdict["needs"], ["secret-scan", "pick", "tests", "lint"])
        self.assertEqual(verdict["if"], "${{ always() }}")  # it reports even when a needed job failed or was skipped
        self.assertNotIn("permissions", verdict)
        run = verdict["steps"][0]["run"]
        self.assertIn('[ "$PICK" = "success" ] || bad=1', run)
        self.assertIn("pick_s=$(( T1_PICK - T0_PICK ))", run)  # the whole run counts pick's own seconds
        self.assertIn("elapsed=$(( pick_s + $(date +%s) - T0_TESTS ))", run)  # then the test jobs to the verdict
        self.assertEqual(doc["jobs"]["pick"]["outputs"]["t1"], "${{ steps.plan.outputs.t1 }}")
        self.assertIn('[ "$LINT" = "success" ] || bad=1', run)
        self.assertIn('[ "$TESTS" = "success" ] || bad=1', run)  # every test job green, FULL or selected
        self.assertNotIn("skipped", run)
        self.assertRegex(run, r'-ge 60 \]; then .*exit 1')
        self.assertIn("TIME GATE ONLY: every test passed", run)
        self.assertRegex(run, r'-ge 45 \]; then echo "::warning::')
        for job in ("pick", "tests", "lint"):
            self.assertNotIn("unit-tests", str(doc["jobs"][job].get("needs", "")))

    def test_it_also_runs_the_concord_room_plugin_tests_in_the_lint_job_with_no_secret_or_install(self):
        doc = yaml.safe_load(wftext.read(self.path))
        steps = doc["jobs"]["lint"]["steps"]
        names = [s.get("name", "") for s in steps]
        room = next(i for i, n in enumerate(names) if "Concord Room plugin tests" in n)
        self.assertEqual(steps[room]["run"], "node --test tools/orca-concord-room/test/worker.test.mjs")
        self.assertEqual(steps[room - 1]["uses"], "./.github/actions/node")
        self.assertTrue(
            pathlib.Path(__file__)
            .resolve()
            .parents[2]
            .joinpath("tools/orca-concord-room/test/worker.test.mjs")
            .is_file()
        )


class AmazonRetentionOffTheChainTests(unittest.TestCase):
    """Nothing else about it changed."""

    @classmethod
    def setUpClass(cls):
        try:
            cls.jobs = yaml.safe_load(wftext.logical("domains"))["jobs"]
        except NameError:
            raise unittest.SkipTest("pyyaml unavailable") from None

    def test_retention_is_its_own_job_that_starts_after_the_amazon_job_and_nothing_waits_for_it_but_the_report(self):
        retention = self.jobs["amazon_retention"]
        self.assertEqual(retention["needs"], ["amazon", "gate"])
        self.assertEqual(retention["timeout-minutes"], 15)
        self.assertEqual(retention["if"].replace("due_amazon_retention", "due_amazon"), self.jobs["amazon"]["if"])
        waiting = sorted(name for name, job in self.jobs.items() if "amazon_retention" in (job.get("needs") or []))
        self.assertEqual(waiting, ["chain", "report"])  # no page writer waits for it

    def test_the_amazon_job_no_longer_runs_retention_and_the_command_is_unchanged_in_the_new_job(self):
        self.assertNotIn("aretain", [s.get("id") for s in self.jobs["amazon"]["steps"]])
        step = next(s for s in self.jobs["amazon_retention"]["steps"] if s.get("id") == "aretain")
        self.assertEqual(
            step["run"],
            'python -m lifeos.run amazon-retention --limit 200 $([ "$RETENTION_LIVE" = "true" ] && echo --live)',
        )
        self.assertEqual(step["env"]["RETENTION_LIVE"], "true")
        self.assertIs(step["continue-on-error"], True)  # a failure is a warning only, as before
        self.assertNotIn("always()", step.get("if", ""))  # the job's own steps run in order

    def test_a_retention_failure_is_named_in_the_report_and_warns_only(self):
        report = self.jobs["report"]["steps"][-1]["run"]
        self.assertIn("amazon_retention=${{ needs.amazon_retention.result }}", report)
        warn = next(s for s in self.jobs["amazon_retention"]["steps"] if "warning" in s.get("name", ""))
        self.assertEqual(warn["if"], "${{ always() && steps.aretain.outcome == 'failure' }}")
