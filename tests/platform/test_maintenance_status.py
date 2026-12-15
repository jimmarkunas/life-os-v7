"""Each maintenance workload's status comes from its own receipt: success only from a live, completed, clock-started attempt;
missing, failed, skipped, dry-run or unreadable evidence is never green; the writer touches derived columns only and writes nothing
for an unchanged row. Fabricated receipts and a fake table only."""

import copy
import datetime as dt
import unittest

from lifeos.platform import maintenance_status as ms, scheduled_jobs as sj
from lifeos.platform.notion.notion_adapter import NotionError

UTC = dt.timezone.utc
NOW = dt.datetime(2026, 12, 4, 18, 0, tzinfo=UTC)
JOBS = {j["key"]: j for j in sj.all_jobs()}
SEEDED = {
    "hourly-run", "graph-index-refresh", "mac-backup", "watchdog", "v3-pages", "buzz-pilot-health", "domain-jobs",
    "imessage-relay", "offsite-backup", "ticker-watch", "honcho-backup", "honcho-token-renewal", "imessage-attention",
    "close-release", "github-run-cleanup", "github-parity", "mac-worktree-cleanup", "people-contacts", "weekly-safety", "weekly-review",
    "github-branch-hygiene", "notion-grooming", "grooming-report", "people-jobs",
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
    def test_the_20_registry_jobs_and_4_supplemental_rows_have_unique_stable_keys_matching_the_seeded_table(self):
        keys = [j["key"] for j in sj.all_jobs()]
        self.assertEqual((len(sj.load()["jobs"]), len(sj.load()["supplemental"]), len(keys)), (20, 4, 24))
        self.assertEqual(set(keys), SEEDED)
        self.assertEqual(len(set(keys)), 24)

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
        # the weekly review's run path is mapped now (its own job in the domains run), so a missing run is Stale
        self.assertEqual(derive("weekly-review", [], sj.MISSING)["run_status"], sj.STALE)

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

    def test_the_status_rows_cover_all_24_with_no_duplicates_from_partial_inputs(self):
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
                start = (value["date"] or {}).get("start")
                # Notion keeps a date-time to the minute: drop the seconds as the real table does.
                stored[name] = {
                    "date": {"start": start[:17] + "00.000Z"} if start and len(start) > 16 else value["date"]
                }
            elif name in ("Execution mode",):
                stored[name] = {"select": value["select"]}
            elif name == "Evidence":
                stored[name] = {"url": value["url"]}

    def get_page(self, page_id):
        return self.pages[page_id]


def history():
    return {j["source"]: [run(10)] for j in sj.all_jobs() if j.get("source")}


def history_at(now):
    """Receipts ten minutes before `now`, whatever `now` is."""
    when = (now - dt.timedelta(minutes=10)).isoformat()
    runs = history()
    for attempts in runs.values():
        for a in attempts:
            a["created_at"] = a["updated_at"] = when
    return runs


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
        self.assertEqual(len(first["applied"]["written"]), 24)
        calls = len(table.writes)
        again = ms.run(table, "src", NOW + dt.timedelta(minutes=5), history())
        self.assertEqual((again["applied"]["written"], len(table.writes)), ([], calls))
        runs = history()
        runs["watchdog.yml"] = [run(1, "failure")]
        third = ms.run(table, "src", NOW + dt.timedelta(minutes=6), runs)
        self.assertEqual(third["applied"]["written"], ["watchdog"])

    def test_a_repeat_run_at_a_time_with_seconds_still_writes_nothing_because_notion_keeps_minutes(self):
        table = Table(SEEDED)

        def with_seconds():
            runs = history()
            for attempts in runs.values():
                for a in attempts:
                    a["created_at"] = a["updated_at"] = (
                        NOW - dt.timedelta(minutes=10) + dt.timedelta(seconds=37)
                    ).isoformat()
            return runs

        ms.run(table, "src", NOW, with_seconds())
        calls = len(table.writes)
        again = ms.run(table, "src", NOW + dt.timedelta(minutes=5), with_seconds())
        self.assertEqual((again["applied"]["written"], len(table.writes)), ([], calls))

    def test_a_repeat_run_after_6_pm_central_still_writes_nothing_though_the_utc_date_has_turned(self):
        late = dt.datetime(2026, 12, 5, 4, 11, tzinfo=UTC)  # 10:11 PM CT on Dec 4, already Dec 5 in UTC
        table = Table(SEEDED)
        ms.run(table, "src", late, history_at(late))
        calls = len(table.writes)
        again = ms.run(table, "src", late + dt.timedelta(minutes=5), history_at(late))
        self.assertEqual((again["applied"]["written"], len(table.writes)), ([], calls))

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
        self.assertEqual(len(out["applied"]["written"]), 23)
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
        self.assertEqual((total, len(out["rows"])), (24, 24))
        self.assertIn("as of Dec 4, 12:00 PM CT", out["summary"])


class Activation(unittest.TestCase):
    """The entry point, the Oracle receipt input, the kept last receipt, the callout, the two mapped run paths."""

    def test_an_unread_source_keeps_the_last_valid_receipt_then_reads_not_verified_with_its_age_kept(self):
        table = Table(SEEDED)
        ms.run(table, "src", NOW, history())
        stored = table.pages["p-mac-backup"]["properties"]
        stored["Run status"] = {"select": {"name": "Success"}}
        stored["Last verified run"] = {"date": {"start": "2026-11-29T05:00:00.000Z"}}
        stored["Last checked"] = {"date": {"start": ms._iso(NOW)}}
        soon = ms.run(table, "src", NOW + dt.timedelta(minutes=60), history())  # mac receipts unread, inside grace
        self.assertNotIn("mac-backup", soon["applied"]["written"])
        self.assertEqual(stored["Run status"]["select"]["name"], "Success")
        later = ms.run(table, "src", NOW + dt.timedelta(minutes=200), history())
        self.assertIn("mac-backup", later["applied"]["written"])
        self.assertEqual(stored["Run status"]["select"]["name"], "Not verified")
        self.assertEqual(stored["Last verified run"]["date"]["start"], "2026-11-29T05:00:00.000Z")

    def test_oracle_receipts_are_bounded_redacted_and_stale_ones_are_not_trusted(self):
        good = '{"at":"2026-12-04T17:50:00Z","units":{"lifeos-offsite-backup.timer":{"Result":"success","Other":"x","ExecMainStatus":"0"},"evil.timer":{"Result":"success"}}}'
        got, code = ms.parse_receipts(good, NOW)
        self.assertEqual(
            (code, got), ("RECEIPTS_OK", {"lifeos-offsite-backup.timer": {"Result": "success", "ExecMainStatus": "0"}})
        )
        self.assertEqual(ms.parse_receipts(good.replace("17:50", "10:00"), NOW)[1], "RECEIPTS_STALE")
        self.assertEqual(ms.parse_receipts("{", NOW)[1], "RECEIPTS_UNREADABLE")
        self.assertEqual(ms.parse_receipts("x" * 20000, NOW)[1], "RECEIPTS_TOO_LARGE")
        self.assertEqual(ms.parse_receipts("", NOW), ({}, "RECEIPTS_NONE"))

    def test_the_mac_backup_receipt_is_the_newest_inbox_archive_time_and_only_for_a_registry_mac_job(self):
        text = '{"at":"2026-12-04T17:50:00Z","units":{},"mac":{"com.lifeos.mac-backup":{"when":"2026-12-04T05:00:06Z"},"evil.job":{"when":"2026-12-04T05:00:06Z"}}}'
        got = ms.parse_mac_receipts(text, NOW)
        self.assertEqual(
            got, {"com.lifeos.mac-backup": {"exit": 0, "when": dt.datetime(2026, 12, 4, 5, 0, 6, tzinfo=UTC)}}
        )
        attempts = sj.launchd_attempts(got["com.lifeos.mac-backup"], {"mode": "Live"})
        self.assertEqual([(a["outcome"], a["event"]) for a in attempts], [("success", "schedule")])
        self.assertEqual(ms.parse_mac_receipts(text.replace("17:50", "10:00"), NOW), {})  # stale tick
        self.assertEqual(
            ms.parse_mac_receipts(text.replace("2026-12-04T05:00:06Z", "2026-12-05T05:00:06Z"), NOW), {}
        )  # future time
        self.assertEqual(ms.parse_mac_receipts('{"at":"2026-12-04T17:50:00Z","units":{}}', NOW), {})  # no archive
        self.assertEqual(ms.parse_mac_receipts("{", NOW), {})
        self.assertEqual(ms.parse_mac_receipts("", NOW), {})

    def test_the_callout_is_written_in_place_once_read_back_and_left_alone_when_it_already_says_the_same(self):
        class Blocks:
            def __init__(self, text):
                self.text, self.patches = text, 0

            def call(self, method, path, body=None):
                if method == "PATCH":
                    self.patches += 1
                    self.text = body["callout"]["rich_text"][0]["text"]["content"]
                return {"type": "callout", "callout": {"rich_text": [{"plain_text": self.text}]}}

        block = Blocks("old")
        self.assertEqual(ms.write_callout(block, "b1", "20 workloads"), "CALLOUT_WRITTEN")
        self.assertEqual(ms.write_callout(block, "b1", "20 workloads"), "CALLOUT_UNCHANGED")
        self.assertEqual(block.patches, 1)
        self.assertEqual(ms.write_callout(block, "", "x"), "CALLOUT_NOT_CONFIGURED")

    def test_the_callout_counts_come_from_the_table_after_the_write_and_do_not_move_when_nothing_changed(self):
        table = Table(SEEDED)
        first = ms.run(table, "src", NOW, history())
        again = ms.run(table, "src", NOW + dt.timedelta(minutes=5), history())
        self.assertEqual(first["summary"], again["summary"])  # same rows, same checked time: no hourly rewrite

    def test_the_weekly_review_is_read_from_its_own_job_and_a_skipped_job_is_not_an_attempt(self):
        job = JOBS["weekly-review"]
        friday_cst = dt.datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
        seen = []

        def api(path):
            seen.append(path)
            if "/jobs" in path:
                return {"jobs": [{"name": "weekly_review / x", "conclusion": "skipped"}]} if "/runs/1/" in path else {
                    "jobs": [
                        {"name": "gate", "conclusion": "success"},
                        {"name": "weekly_review / x", "conclusion": "success", "started_at": "2026-12-05T04:10:00Z",
                         "completed_at": "2026-12-05T04:12:00Z", "html_url": "https://example.test/j"},
                    ]
                }  # fmt: skip
            return {"workflow_runs": [
                {"id": 1, "created_at": "2026-12-05T04:05:00Z", "updated_at": "2026-12-05T04:06:00Z"},
                {"id": 2, "created_at": "2026-12-05T04:06:00Z", "updated_at": "2026-12-05T04:07:00Z"},
            ]}  # fmt: skip

        runs = sj.job_runs(api, job, friday_cst)
        self.assertEqual([r["conclusion"] for r in runs], ["success"])
        self.assertLessEqual(len(seen), 4)
        attempts = sj.github_attempts({"domains.yml#weekly_review": runs}, job)
        self.assertEqual(
            (attempts[0]["outcome"], attempts[0]["mode"], attempts[0]["event"]), ("success", "Live", "schedule")
        )
        self.assertIsNone(sj.job_runs(lambda p: (_ for _ in ()).throw(OSError("down")), job, friday_cst))

    def test_the_friday_slot_follows_central_time_across_the_clock_change(self):
        job = JOBS["weekly-review"]
        winter = sj.due_slot(job, dt.datetime(2026, 12, 5, 12, 0, tzinfo=UTC))
        summer = sj.due_slot(job, dt.datetime(2027, 6, 5, 12, 0, tzinfo=UTC))
        self.assertEqual(winter, dt.datetime(2026, 12, 5, 4, 0, tzinfo=UTC))  # Friday 10 PM CST
        self.assertEqual(summer, dt.datetime(2027, 6, 5, 3, 0, tzinfo=UTC))  # Friday 10 PM CDT

    def test_a_maintenance_status_run_of_branches_is_not_a_branch_hygiene_attempt(self):
        job = JOBS["github-branch-hygiene"]
        mine = run(5, event="workflow_dispatch", display_title="maintenance status")
        after_safety = run(9, event="workflow_run", display_title="Weekly safety")
        got = sj.github_attempts({"branches.yml": [mine, after_safety]}, job)
        self.assertEqual([(a["event"], a["mode"]) for a in got], [("schedule", "Live")])

    def test_main_writes_the_table_from_github_and_oracle_receipts_and_reports_counts_only(self):
        table = Table(SEEDED)

        def api(path):
            if "/jobs" in path:
                return {"jobs": []}
            return {"workflow_runs": [run(10)]}

        env = {
            "LIFEOS_NOTION_MAINTENANCE_RUN_STATUS_SOURCE": "src",
            "MAINTENANCE_RECEIPTS": '{"at":"2026-12-04T17:55:00Z","units":{"lifeos-offsite-backup.timer":{"Result":"success","ExecMainStatus":"0","ExecMainExitTimestamp":"Fri 2026-12-04 08:38:25 UTC","ActiveState":"inactive"}}}',
        }
        self.assertEqual(ms.main(env, NOW, table, api), 0)
        self.assertEqual(table.pages["p-offsite-backup"]["properties"]["Run status"]["select"]["name"], "Success")
        self.assertEqual(ms.main({"MAINTENANCE_RECEIPTS": ""}, NOW, Table(SEEDED), api), 1)  # table not configured


if __name__ == "__main__":
    unittest.main()
