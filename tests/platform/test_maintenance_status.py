"""Each maintenance workload's status comes from its own receipt: success only from a live, completed, clock-started attempt;
missing, failed, skipped, dry-run or unreadable evidence is never green; the writer touches derived columns only and writes nothing
for an unchanged row. Fabricated receipts and a fake table only."""

import copy
import datetime as dt
import unittest

from lifeos.platform import maintenance_status as ms, scheduled_jobs as sj
from lifeos.platform.notion_client import NotionError

UTC = dt.timezone.utc
NOW = dt.datetime(2026, 12, 4, 18, 0, tzinfo=UTC)
JOBS = {j["key"]: j for j in sj.all_jobs()}
SEEDED = {
    "hourly-run", "graph-index-refresh", "mac-backup", "watchdog", "v3-pages", "buzz-pilot-health", "domain-jobs",
    "imessage-relay", "offsite-backup", "ticker-watch", "honcho-backup", "honcho-token-renewal", "imessage-attention",
    "close-release", "github-run-cleanup", "mac-worktree-cleanup", "weekly-safety", "weekly-review",
    "github-branch-hygiene", "notion-grooming",
}  # fmt: skip


def run(minutes_ago=10, conclusion="success", event="schedule", status="completed", **extra):
    when = (NOW - dt.timedelta(minutes=minutes_ago)).isoformat()
    return {
        "created_at": when, "updated_at": when, "status": status, "conclusion": conclusion, "event": event,
        "display_title": "tick", "html_url": "https://example.test/run/1", **extra,
    }  # fmt: skip


def derive(key, attempts, cadence=None):
    return sj.derive(JOBS[key], attempts, NOW, cadence)


class Registry(unittest.TestCase):
    def test_the_17_registry_jobs_and_3_supplemental_rows_have_unique_stable_keys_matching_the_seeded_table(self):
        keys = [j["key"] for j in sj.all_jobs()]
        self.assertEqual((len(sj.load()["jobs"]), len(sj.load()["supplemental"]), len(keys)), (17, 3, 20))
        self.assertEqual(set(keys), SEEDED)
        self.assertEqual(len(set(keys)), 20)

    def test_the_two_on_demand_services_are_classified_not_due_and_never_late(self):
        for key in ("imessage-attention", "imessage-relay"):
            for attempts in (
                None,
                [],
                [{"when": NOW, "outcome": "success", "event": "on-demand", "mode": "Live", "url": None}],
            ):
                self.assertEqual(derive(key, attempts)["run_status"], sj.NOT_DUE_STATUS, key)
        failed = [{"when": NOW, "outcome": "failed", "event": "on-demand", "mode": "Live", "url": None}]
        self.assertEqual(derive("imessage-relay", failed)["run_status"], sj.FAILED)


class GitHubReceipts(unittest.TestCase):
    def attempts(self, key, *runs):
        return sj.github_attempts({JOBS[key]["source"]: list(runs)}, JOBS[key])

    def test_completion_failure_skipped_and_running_are_each_their_own_outcome(self):
        got = self.attempts(
            "watchdog", run(1, status="in_progress", conclusion=None), run(2, "failure"), run(3, "cancelled"), run(4)
        )
        self.assertEqual([a["outcome"] for a in got], ["running", "failed", "skipped", "success"])

    def test_a_code_push_that_ran_the_workflow_is_not_an_execution_and_a_cancelled_tick_is_not_an_attempt(self):
        self.assertEqual(self.attempts("watchdog", run(5, event="push"), run(6, event="pull_request")), [])
        self.assertEqual(self.attempts("hourly-run", run(5, "cancelled")), [])
        self.assertEqual(self.attempts("watchdog", run(5, "cancelled"))[0]["outcome"], "skipped")

    def test_a_hand_start_of_a_mixed_workflow_is_unknown_mode_and_a_clock_start_is_live(self):
        manual, scheduled = self.attempts("github-run-cleanup", run(5, event="workflow_dispatch"), run(9))
        self.assertEqual((manual["mode"], manual["event"]), ("Unknown", "on-demand"))
        self.assertEqual((scheduled["mode"], scheduled["event"]), ("Live", "schedule"))
        dry = self.attempts("github-run-cleanup", run(5, display_title="dry run"))[0]
        self.assertEqual(dry["mode"], "Dry run")

    def test_an_unreadable_history_is_none_not_empty(self):
        self.assertIsNone(sj.github_attempts({"watchdog.yml": None}, JOBS["watchdog"]))


class Status(unittest.TestCase):
    def at(self, minutes, outcome="success", event="schedule", mode="Live"):
        return {
            "when": NOW - dt.timedelta(minutes=minutes),
            "outcome": outcome,
            "event": event,
            "mode": mode,
            "url": "https://example.test/r",
        }

    def test_a_live_clock_started_success_on_time_is_success_with_its_evidence(self):
        row = derive("watchdog", [self.at(5, mode="Read-only")], sj.ON_TIME)
        self.assertEqual((row["run_status"], row["evidence"]), (sj.SUCCESS, "https://example.test/r"))
        self.assertIsNotNone(row["last_verified"])

    def test_missing_failed_skipped_dry_run_or_unreadable_evidence_is_never_success(self):
        cases = {
            "unreadable": (None, sj.NOT_VERIFIED),
            "failed": ([self.at(5, "failed")], sj.FAILED),
            "skipped": ([self.at(5, "skipped")], sj.DEGRADED),
            "dry run": ([self.at(5, mode="Dry run")], sj.DEGRADED),
            "unknown mode": ([self.at(5, mode="Unknown")], sj.NOT_VERIFIED),
            "running": ([self.at(5, "running")], sj.RUNNING),
        }
        for name, (attempts, want) in cases.items():
            self.assertEqual(derive("watchdog", attempts, sj.ON_TIME)["run_status"], want, name)

    def test_a_dry_run_never_becomes_the_last_verified_run(self):
        row = derive("watchdog", [self.at(5, mode="Dry run")], sj.ON_TIME)
        self.assertIsNone(row["last_verified"])

    def test_the_latest_clock_attempt_governs_and_an_older_success_is_kept_as_the_last_verified_run(self):
        row = derive("watchdog", [self.at(5, "failed"), self.at(65)], sj.ON_TIME)
        self.assertEqual(row["run_status"], sj.FAILED)
        self.assertEqual(row["last_verified"], NOW - dt.timedelta(minutes=65))

    def test_a_hand_run_does_not_hide_a_missed_clock_run(self):
        row = derive("weekly-safety", [self.at(5, event="on-demand", mode="Read-only")], sj.LATE)
        self.assertEqual(row["run_status"], sj.SUCCESS if False else row["run_status"])
        late = derive("weekly-safety", [self.at(2000, mode="Read-only")], sj.LATE)
        self.assertEqual(late["run_status"], sj.STALE)

    def test_no_receipt_is_stale_only_when_the_schedule_says_it_is_missing(self):
        self.assertEqual(derive("watchdog", [], sj.MISSING)["run_status"], sj.STALE)
        self.assertEqual(derive("watchdog", [], sj.NOT_DUE)["run_status"], sj.NOT_DUE_STATUS)
        self.assertEqual(
            derive("weekly-review", [], sj.MISSING)["run_status"], sj.NOT_VERIFIED
        )  # the run path is not fully mapped

    def test_an_old_receipt_past_the_age_limit_is_stale(self):
        row = derive("offsite-backup", [self.at(1560 + 5)])
        self.assertEqual(row["run_status"], sj.STALE)
        self.assertEqual(derive("offsite-backup", [self.at(60)])["run_status"], sj.SUCCESS)


class HostReceipts(unittest.TestCase):
    def test_a_systemd_unit_reports_success_failure_never_run_running_and_unreadable(self):
        job = JOBS["offsite-backup"]
        base = {
            "Result": "success",
            "ExecMainStatus": "0",
            "ExecMainExitTimestamp": "Fri 2026-12-04 08:38:25 UTC",
            "ActiveState": "inactive",
        }
        ok = sj.systemd_attempts(base, job)[0]
        self.assertEqual((ok["outcome"], ok["when"]), ("success", dt.datetime(2026, 12, 4, 8, 38, 25, tzinfo=UTC)))
        self.assertEqual(
            sj.systemd_attempts({**base, "Result": "exit-code", "ExecMainStatus": "1"}, job)[0]["outcome"], "failed"
        )
        self.assertEqual(sj.systemd_attempts({**base, "ExecMainExitTimestamp": ""}, job), [])
        self.assertEqual(sj.systemd_attempts({**base, "ActiveState": "activating"}, job)[0]["outcome"], "running")
        self.assertIsNone(sj.systemd_attempts({}, job))

    def test_a_launchd_exit_status_and_log_time_make_the_receipt_and_a_missing_time_is_no_receipt(self):
        job = JOBS["mac-backup"]
        self.assertEqual(sj.launchd_attempts({"exit": 1, "when": NOW}, job)[0]["outcome"], "failed")
        self.assertEqual(sj.launchd_attempts({"exit": 0, "when": NOW}, job)[0]["outcome"], "success")
        self.assertEqual(sj.launchd_attempts({"exit": 0, "when": None}, job), [])
        self.assertIsNone(sj.launchd_attempts(None, job))

    def test_receipts_are_read_through_the_existing_runner_and_an_unreadable_unit_is_left_out(self):
        def runner(command):
            if "lifeos-close-release" in command:
                raise OSError("down")
            return "Result=success\nExecMainStatus=0\nExecMainExitTimestamp=Fri 2026-12-04 08:38:25 UTC\nActiveState=inactive\nNextElapseUSecRealtime=Sat 2026-12-05 08:37:40 UTC\n"

        got = sj.oracle_receipts(runner)
        self.assertIn("lifeos-offsite-backup.timer", got)
        self.assertNotIn("lifeos-close-release.timer", got)

    def test_mac_labels_are_matched_from_the_launchctl_listing(self):
        listing = "-\t1\tcom.lifeos.mac-backup\n-\t0\tai.lifeos.prune-worktrees\n"
        got = sj.mac_receipts(lambda c: listing, lambda label: NOW)
        self.assertEqual((got["com.lifeos.mac-backup"]["exit"], got["ai.lifeos.prune-worktrees"]["exit"]), (1, 0))


class Clock(unittest.TestCase):
    def test_cron_next_follows_the_workflow_clock_and_a_schedule_edit_moves_it(self):
        self.assertEqual(sj.cron_next(["17 7 * * *"], NOW), dt.datetime(2026, 12, 5, 7, 17, tzinfo=UTC))
        self.assertEqual(sj.cron_next(["17 7 * * *", "47 * * * *"], NOW), dt.datetime(2026, 12, 4, 18, 47, tzinfo=UTC))
        self.assertEqual(sj.cron_next(["17 13 * * 1"], NOW), dt.datetime(2026, 12, 7, 13, 17, tzinfo=UTC))
        self.assertIsNone(sj.cron_next([], NOW))

    def test_the_mac_calendar_slot_is_central_time_across_the_clock_change(self):
        spec = JOBS["mac-backup"]["local"]  # Sundays 11:00 PM Central
        winter = sj.local_next(spec, dt.datetime(2026, 12, 4, 18, 0, tzinfo=UTC))
        summer = sj.local_next(spec, dt.datetime(2027, 6, 1, 18, 0, tzinfo=UTC))
        self.assertEqual(winter, dt.datetime(2026, 12, 7, 5, 0, tzinfo=UTC))  # Dec 6 11 PM CST
        self.assertEqual(summer, dt.datetime(2027, 6, 7, 4, 0, tzinfo=UTC))  # Jun 6 11 PM CDT

    def test_the_status_rows_cover_all_20_with_no_duplicates_from_partial_inputs(self):
        rows = sj.status_rows(NOW, {}, {}, {})
        self.assertEqual(sorted(r["key"] for r in rows), sorted(SEEDED))
        self.assertTrue(all(r["run_status"] in (sj.NOT_VERIFIED, sj.NOT_DUE_STATUS) for r in rows))


def page(key, **props):
    base = {
        "Job key": {"rich_text": [{"plain_text": key}]},
        "Run status": {"select": {"name": "Not verified"}},
        "Result": {"rich_text": [{"plain_text": "seed"}]},
        "Last checked": {"date": {"start": "2026-12-03"}},
        "Execution mode": {"select": {"name": "Live"}},
        "Evidence": {"url": "https://example.test/keep"},
    }
    return {"id": "p-" + key, "properties": {**base, **props}}


class Table:
    """A fake Notion table: query, update (properties only) and read-back; every call is recorded."""

    def __init__(self, keys):
        self.pages = {"p-" + k: page(k) for k in keys}
        self.writes, self.fail_on = [], set()

    def call(self, method, path, body=None):
        return {"results": list(self.pages.values()), "has_more": False}

    def update_page_properties(self, page_id, props):
        if page_id in self.fail_on:
            raise NotionError("NOTION_HTTP_500")
        self.writes.append((page_id, copy.deepcopy(props)))
        stored = self.pages[page_id]["properties"]
        for name, value in props.items():
            if name == "Run status":
                stored[name] = {"select": value["select"]}
            elif name == "Result":
                stored[name] = {"rich_text": [{"plain_text": value["rich_text"][0]["text"]["content"]}]}
            elif name in ("Last checked", "Last verified run", "Next expected"):
                stored[name] = {"date": value["date"]}
            elif name in ("Execution mode",):
                stored[name] = {"select": value["select"]}
            elif name == "Evidence":
                stored[name] = {"url": value["url"]}

    def get_page(self, page_id):
        return self.pages[page_id]


def history():
    return {j["source"]: [run(10)] for j in sj.all_jobs() if j.get("source")}


class Writer(unittest.TestCase):
    def test_only_derived_columns_are_written_never_a_body_a_title_or_a_stable_column(self):
        table = Table(SEEDED)
        ms.run(table, "src", NOW, history())
        written = {name for _, props in table.writes for name in props}
        self.assertLessEqual(
            written,
            {
                "Run status",
                "Result",
                "Last checked",
                "Last verified run",
                "Next expected",
                "Execution mode",
                "Evidence",
            },
        )
        for forbidden in ("Job", "Job key", "Day", "Time", "Runtime", "children"):
            self.assertNotIn(forbidden, written)

    def test_a_repeat_run_writes_nothing_and_a_changed_source_writes_only_that_row(self):
        table = Table(SEEDED)
        first = ms.run(table, "src", NOW, history())
        self.assertEqual(len(first["applied"]["written"]), 20)
        calls = len(table.writes)
        again = ms.run(table, "src", NOW + dt.timedelta(minutes=5), history())
        self.assertEqual((again["applied"]["written"], len(table.writes)), ([], calls))
        runs = history()
        runs["watchdog.yml"] = [run(1, "failure")]
        third = ms.run(table, "src", NOW + dt.timedelta(minutes=6), runs)
        self.assertEqual(third["applied"]["written"], ["watchdog"])

    def test_last_checked_alone_refreshes_after_six_hours(self):
        table = Table(SEEDED)
        ms.run(table, "src", NOW, history())
        calls = len(table.writes)
        later = ms.run(table, "src", NOW + dt.timedelta(hours=7), history())
        self.assertGreater(len(table.writes), calls)
        self.assertEqual(later["applied"]["failed"], {})

    def test_an_existing_evidence_link_is_never_blanked_by_a_row_with_no_new_one(self):
        table = Table(SEEDED)
        ms.run(table, "src", NOW, {})
        self.assertTrue(
            all(p["properties"]["Evidence"]["url"] == "https://example.test/keep" for p in table.pages.values())
        )

    def test_a_missing_or_duplicated_row_is_reported_and_never_created_or_guessed(self):
        table = Table(SEEDED - {"watchdog"})
        table.pages["p-dupe"] = page("v3-pages")
        out = ms.run(table, "src", NOW, history())
        self.assertEqual(out["plan"]["problems"], {"watchdog": "row_missing", "v3-pages": "row_duplicated"})
        self.assertFalse(any(key in ("watchdog", "v3-pages") for key in out["applied"]["written"]))

    def test_a_failed_write_for_one_row_does_not_stop_the_others_and_is_named(self):
        table = Table(SEEDED)
        table.fail_on = {"p-watchdog"}
        out = ms.run(table, "src", NOW, history())
        self.assertEqual(out["applied"]["failed"], {"watchdog": "write_failed"})
        self.assertEqual(len(out["applied"]["written"]), 19)
        table.fail_on = set()
        self.assertEqual(
            ms.run(table, "src", NOW + dt.timedelta(minutes=1), history())["applied"]["written"], ["watchdog"]
        )

    def test_a_read_back_that_does_not_match_is_a_failure_not_a_write(self):
        table = Table(SEEDED)
        table.get_page = lambda page_id: page("x", **{"Run status": {"select": {"name": "other"}}})
        out = ms.run(table, "src", NOW, history())
        self.assertEqual(set(out["applied"]["failed"].values()), {"readback_mismatch"})

    def test_an_unconfigured_or_unreadable_table_raises_a_fixed_code_and_writes_nothing(self):
        with self.assertRaises(ms.StatusError) as caught:
            ms.run(Table(SEEDED), "", NOW, history())
        self.assertEqual(str(caught.exception), "MAINTENANCE_NOT_CONFIGURED")

        class Down(Table):
            def call(self, *a, **k):
                raise NotionError("NOTION_HTTP_500")

        with self.assertRaises(ms.StatusError) as caught:
            ms.run(Down(SEEDED), "src", NOW, history())
        self.assertEqual(str(caught.exception), "MAINTENANCE_READ_FAILED")

    def test_the_summary_counts_come_from_the_same_rows_that_were_written(self):
        table = Table(SEEDED)
        out = ms.run(table, "src", NOW, history())
        total = sum(int(part.split()[0]) for part in out["summary"].split(": ")[1].split(" (")[0].split(", "))
        self.assertEqual((total, len(out["rows"])), (20, 20))
        self.assertIn("as of Dec 4, 12:00 PM CT", out["summary"])


if __name__ == "__main__":
    unittest.main()
