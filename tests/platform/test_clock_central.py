"""Jim's "today" and "tomorrow" are Central time. A clock test pins the instant; a source scan keeps UTC and host-zone days out of lifeos."""

import re
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path

from lifeos.platform import clock

ROOT = Path(__file__).resolve().parents[2] / "lifeos"
# the stored-time forms that give a UTC or host-zone calendar day
UTC_DAY = re.compile(
    r"datetime\.now\((?:dt\.)?(?:datetime\.)?timezone\.utc\)\.date\(\)|\butcnow\(\)\.date\(\)|\bdate\.today\(\)|\bdatetime\.today\(\)|\butc\)\.date\(\)"
)
# a stored UTC moment that is a record stamp, not "today" for Jim, is listed here with its reason
STAMPS = {
    "lifeos/platform/graph/graph_people_sources.py": "the UTC day of a received message, a source fact kept as read",
    "lifeos/sources/newsletters/cardtrace.py": "the UTC day a card newsletter was received, a source fact",
    "lifeos/jobs/enrich.py": "the UTC day a posting was created at the source, a source fact",
    "lifeos/sources/web/lister.py": "the UTC day a posting was created at the source, a source fact",
}


class CentralDay(unittest.TestCase):
    def test_after_6_pm_central_the_day_is_still_the_central_day(self):
        evening = datetime(2026, 12, 16, 0, 30, tzinfo=timezone.utc)  # 6:30 PM CST, Dec 15
        self.assertEqual(clock.date_ct(evening), date(2026, 12, 15))
        self.assertEqual(evening.date(), date(2026, 12, 16))  # the bug: UTC says tomorrow

    def test_tomorrow_after_6_pm_central_is_the_next_central_weekday(self):
        evening = datetime(2026, 12, 16, 0, 30, tzinfo=timezone.utc)
        tomorrow = clock.date_ct(evening).toordinal() + 1
        self.assertEqual(date.fromordinal(tomorrow).strftime("%A"), "Wednesday")  # Dec 15 2026 is a Tuesday

    def test_the_day_turns_at_central_midnight_not_utc_midnight(self):
        before = datetime(2026, 12, 16, 5, 59, tzinfo=timezone.utc)  # 11:59 PM CST
        after = datetime(2026, 12, 16, 6, 0, tzinfo=timezone.utc)  # midnight CST
        self.assertEqual((clock.date_ct(before), clock.date_ct(after)), (date(2026, 12, 15), date(2026, 12, 16)))

    def test_summer_time_uses_the_daylight_offset(self):
        self.assertEqual(
            clock.date_ct(datetime(2027, 7, 1, 4, 30, tzinfo=timezone.utc)), date(2027, 6, 30)
        )  # 11:30 PM CDT

    def test_a_naive_moment_is_read_as_utc(self):
        self.assertEqual(clock.date_ct(datetime(2026, 12, 16, 0, 30)), date(2026, 12, 15))

    def test_the_clock_answers_in_the_configured_zone(self):
        self.assertEqual(str(clock.now_ct().tzinfo), clock.NAME)


class OneSetting(unittest.TestCase):
    def file(self, text):
        handle = tempfile.NamedTemporaryFile("w", suffix=".env", delete=False)
        handle.write(text)
        handle.close()
        self.addCleanup(lambda: Path(handle.name).unlink())
        return handle.name

    def test_the_tz_variable_wins_then_the_setting_file_then_the_default(self):
        path = self.file("TZ=America/New_York\n")
        self.assertEqual(clock.zone_name({"TZ": "Pacific/Honolulu"}, path), "Pacific/Honolulu")
        self.assertEqual(clock.zone_name({}, path), "America/New_York")
        self.assertEqual(clock.zone_name({}, "/nonexistent/timezone.env"), clock.DEFAULT_ZONE)

    def test_a_bad_name_never_breaks_the_clock(self):
        path = self.file('TZ="Mars/Olympus"\n')
        self.assertEqual(clock.zone_name({"TZ": "Nowhere/Land"}, path), clock.DEFAULT_ZONE)
        self.assertEqual(clock.zone_name({"TZ": ":America/Chicago"}, path), "America/Chicago")

    def test_changing_the_setting_changes_the_reported_day(self):
        evening = datetime(2026, 12, 16, 1, 0, tzinfo=timezone.utc)  # 7 PM CST Dec 15, 8 PM EST Dec 15, 3 PM HST Dec 15
        chicago = clock.zone_name({}, self.file("TZ=America/Chicago\n"))
        auckland = clock.zone_name({}, self.file("TZ=Pacific/Auckland\n"))
        from zoneinfo import ZoneInfo

        self.assertEqual(evening.astimezone(ZoneInfo(chicago)).date(), date(2026, 12, 15))
        self.assertEqual(evening.astimezone(ZoneInfo(auckland)).date(), date(2026, 12, 16))


# standalone files that are copied alone to one host and cannot import lifeos; each keeps its own literal until it moves onto the clock
STANDALONE = {
    "lifeos/edge/agent_start/mac/mac_report.py",
    "lifeos/edge/agent_start/mac/mac_base.py",
    "lifeos/edge/agent_start/mac/mac_cancel.py",
    "lifeos/edge/anthropic_report/reader.py",
    "lifeos/edge/secrets/lifeos_secret_use.py",
    "lifeos/edge/runner/runner.py",
    "lifeos/edge/honcho/meter_proxy.py",
    "lifeos/edge/hermes/pack/files/parse.py",
    "lifeos/edge/backup/offsite_backup.py",
    "lifeos/edge/backup/mac_push.py",
}
ZONE_LITERAL = re.compile(r"ZoneInfo\((['\"])America/Chicago\1\)")


class NoZoneCopy(unittest.TestCase):
    def test_no_module_keeps_its_own_copy_of_the_zone(self):
        found = []
        for path in sorted(ROOT.rglob("*.py")):
            rel = "lifeos/" + path.relative_to(ROOT).as_posix()
            if rel in STANDALONE or rel == "lifeos/platform/clock.py":
                continue
            if ZONE_LITERAL.search(path.read_text()):
                found.append(rel)
        self.assertEqual(found, [], "use `from lifeos.platform.clock import CT`; the zone is the one Oracle setting")

    def test_every_standalone_file_still_holds_the_literal_it_is_excused_for(self):
        for rel in STANDALONE:
            self.assertTrue(ZONE_LITERAL.search((ROOT.parent / rel).read_text()), rel)


class NoUtcDay(unittest.TestCase):
    def test_no_module_takes_the_utc_or_host_zone_day_as_todays_date(self):
        found = []
        for path in sorted(ROOT.rglob("*.py")):
            rel = "lifeos/" + path.relative_to(ROOT).as_posix()
            if rel in STAMPS or rel == "lifeos/platform/clock.py":
                continue
            for number, line in enumerate(path.read_text().splitlines(), 1):
                if UTC_DAY.search(line):
                    found.append(f"{rel}:{number}: {line.strip()[:100]}")
        self.assertEqual(
            found,
            [],
            "use clock.today_ct() or clock.date_ct(moment); list a source-fact stamp in STAMPS with its reason",
        )

    def test_every_listed_stamp_still_has_a_line_it_excuses(self):
        for rel in STAMPS:
            text = (ROOT.parent / rel).read_text()
            self.assertTrue(UTC_DAY.search(text) or "timezone.utc).date()" in text, rel)


if __name__ == "__main__":
    unittest.main()
