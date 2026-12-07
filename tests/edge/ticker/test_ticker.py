"""the Oracle ticker (lifeos/edge/ticker) - the tick request, fixed codes, the fail-closed watch, the timers' minutes and
the installer's reach.
"""

import configparser
import datetime as dt
import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import urllib.error
from contextlib import redirect_stdout
from pathlib import Path

import yaml

from lifeos.edge.ticker import ticker
from lifeos.platform import codes, gate
from tests.kit import clock

ROOT = Path(__file__).resolve().parents[3]
ORACLE = ROOT / "lifeos" / "edge" / "ticker" / "oracle"
TOKEN = "github_pat_NOTAREALTOKEN_0123456789abcdef"
TOPIC = "not-a-real-topic-123"


class Reply:
    def __init__(self, status, body=b""):
        self.status, self.body = status, body

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeGitHub:
    """Records requests"""

    def __init__(self, answers):
        self.answers, self.requests = answers, []

    def __call__(self, request, timeout=None):
        self.requests.append(request)
        for suffix, answer in self.answers.items():
            if request.full_url.endswith(suffix):
                if isinstance(answer, Exception):
                    raise answer
                status, body = answer if isinstance(answer, tuple) else (answer, None)
                if status >= 400:
                    raise urllib.error.HTTPError(request.full_url, status, "x", {}, None)
                return Reply(status, json.dumps(body).encode() if body is not None else b"")
        raise AssertionError(f"unexpected request {request.full_url}")


SWITCH_VALUES = {"ALERTS_ENABLED": "on", "ALERTS_MUTED_UNTIL": "", "ALERT_SETTINGS": '{"v":1}'}
STORE = lambda: dict(SWITCH_VALUES)  # noqa: E731 - what lifeos.platform.alert_store.read returns


class Tick(unittest.TestCase):
    def test_the_dispatch_is_exactly_what_cron_job_org_sent(self):
        api = FakeGitHub({"hourly.yml/dispatches": 204})
        self.assertEqual(ticker.tick(TOKEN, api), ("TICK_DISPATCHED", 204))
        (req,) = [r for r in api.requests if r.get_method() == "POST"]
        self.assertEqual(
            (req.full_url, req.get_method()),
            ("https://api.github.com/repos/jimmarkunas/life-os-v7/actions/workflows/hourly.yml/dispatches", "POST"),
        )
        self.assertEqual(json.loads(req.data), {"ref": "main", "inputs": {"tick": "true"}})
        self.assertEqual(req.get_header("Authorization"), f"Bearer {TOKEN}")
        self.assertEqual(req.get_header("Accept"), "application/vnd.github+json")

    def test_a_tick_inside_the_gap_is_not_dispatched_and_one_outside_is(self):
        import datetime as dt

        now = dt.datetime(2026, 11, 11, 6, 17, tzinfo=dt.timezone.utc)
        recent = {
            "workflow_runs": [
                {"id": 1, "display_title": "tick", "conclusion": "success", "run_started_at": "2026-11-11T06:00:10Z"}
            ]
        }
        older = {
            "workflow_runs": [
                {"id": 1, "display_title": "tick", "conclusion": "success", "run_started_at": "2026-11-11T05:00:10Z"}
            ]
        }
        for body, want in ((recent, True), (older, False)):
            api = FakeGitHub({"per_page=15": (200, body), "GATE_MIN_GAP_MINUTES": 404})
            self.assertEqual(ticker.too_soon(TOKEN, api, now), want)
        manual = {
            "workflow_runs": [
                {"id": 1, "display_title": "manual", "conclusion": "success", "run_started_at": "2026-11-11T06:00:10Z"}
            ]
        }
        self.assertFalse(
            ticker.too_soon(TOKEN, FakeGitHub({"per_page=15": (200, manual), "GATE_MIN_GAP_MINUTES": 404}), now)
        )
        cancelled = {
            "workflow_runs": [
                {"id": 1, "display_title": "tick", "conclusion": "cancelled", "run_started_at": "2026-11-11T06:00:10Z"}
            ]
        }
        self.assertFalse(
            ticker.too_soon(TOKEN, FakeGitHub({"per_page=15": (200, cancelled), "GATE_MIN_GAP_MINUTES": 404}), now)
        )

    def test_the_repository_gap_variable_is_honoured(self):
        import datetime as dt

        now = dt.datetime(2026, 11, 11, 6, 17, tzinfo=dt.timezone.utc)
        body = {
            "workflow_runs": [
                {"id": 1, "display_title": "tick", "conclusion": "success", "run_started_at": "2026-11-11T06:00:10Z"}
            ]
        }  # 17 minutes ago
        drain = FakeGitHub(
            {"per_page=15": (200, body), "GATE_MIN_GAP_MINUTES": (200, {"name": "GATE_MIN_GAP_MINUTES", "value": "10"})}
        )
        self.assertFalse(ticker.too_soon(TOKEN, drain, now))

    def test_skipping_dispatches_nothing_and_any_doubt_still_dispatches(self):
        import datetime as dt

        recent = {
            "workflow_runs": [
                {
                    "id": 1,
                    "display_title": "tick",
                    "conclusion": "success",
                    "run_started_at": (clock.now() - dt.timedelta(minutes=17)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                }
            ]
        }
        api = FakeGitHub({"per_page=15": (200, recent), "GATE_MIN_GAP_MINUTES": 404, "hourly.yml/dispatches": 204})
        with mock.patch.object(dt, "datetime", clock.FrozenDateTime):
            self.assertEqual(ticker.tick(TOKEN, api), ("TICK_SKIPPED", 200))
        self.assertFalse([r for r in api.requests if r.get_method() == "POST"])
        for unreadable in (500, urllib.error.URLError("down")):
            api = FakeGitHub({"per_page=15": unreadable, "hourly.yml/dispatches": 204})
            self.assertEqual(ticker.tick(TOKEN, api), ("TICK_DISPATCHED", 204))

    def test_every_failure_is_a_fixed_code(self):
        for answer, code in (
            (401, "TICK_REFUSED"),
            (403, "TICK_REFUSED"),
            (404, "TICK_REFUSED"),
            (422, "TICK_REFUSED"),
            (500, "TICK_GITHUB_ERROR"),
            (429, "TICK_GITHUB_ERROR"),
            (urllib.error.URLError("down"), "TICK_NETWORK"),
        ):
            self.assertEqual(ticker.tick(TOKEN, FakeGitHub({"dispatches": answer}))[0], code, answer)


class Safety(unittest.TestCase):
    """the Monday safety dispatch, started by the Oracle ticker instead of GitHub cron."""

    def request(self, github, kind):
        return [r for r in github.requests if r.full_url.endswith(kind)]

    def test_it_dispatches_safety_with_stage_all(self):
        api = FakeGitHub(
            {"safety.yml/dispatches": 204, "per_page=5": (200, {"workflow_runs": [{"status": "completed"}]})}
        )
        self.assertEqual(ticker.safety(TOKEN, api), ("SAFETY_DISPATCHED", 204))
        sent = self.request(api, "workflows/safety.yml/dispatches")
        self.assertEqual(len(sent), 1)
        self.assertEqual(json.loads(sent[0].data), {"ref": "main", "inputs": {"stage": "all"}})

    def test_it_dispatches_nothing_while_a_safety_run_is_queued_or_running(self):
        for busy in ("queued", "in_progress", "waiting"):
            api = FakeGitHub({"safety.yml/dispatches": 204, "per_page=5": (200, {"workflow_runs": [{"status": busy}]})})
            self.assertEqual(ticker.safety(TOKEN, api), ("SAFETY_SKIPPED", 200), busy)
            self.assertEqual(self.request(api, "workflows/safety.yml/dispatches"), [])

    def test_an_unreadable_run_list_does_not_stop_the_dispatch(self):
        api = FakeGitHub({"safety.yml/dispatches": 204, "per_page=5": 500})
        self.assertEqual(ticker.safety(TOKEN, api), ("SAFETY_DISPATCHED", 204))

    def test_refusals_and_a_dead_network_have_fixed_codes(self):
        for answer, want in (
            (401, "SAFETY_REFUSED"),
            (403, "SAFETY_REFUSED"),
            (404, "SAFETY_REFUSED"),
            (422, "SAFETY_REFUSED"),
            (500, "SAFETY_GITHUB_ERROR"),
            (urllib.error.URLError("down"), "SAFETY_NETWORK"),
        ):
            api = FakeGitHub({"safety.yml/dispatches": answer, "per_page=5": (200, {"workflow_runs": []})})
            self.assertEqual(ticker.safety(TOKEN, api)[0], want, answer)


class Disk(unittest.TestCase):
    """the Hermes disk alarm (80%), run inside the watch"""

    def usage(self, used, free):
        return lambda path: type("U", (), {"used": used, "free": free, "total": used + free})()

    def test_percent_is_used_over_used_plus_available_like_df(self):
        self.assertEqual(ticker.disk_percent("/x", self.usage(33, 67)), 33)
        self.assertEqual(ticker.disk_percent("/x", self.usage(80, 20)), 80)
        self.assertIsNone(ticker.disk_percent("/x", lambda path: (_ for _ in ()).throw(OSError("gone"))))
        self.assertIsNone(ticker.disk_percent("/x", self.usage(0, 0)))

    def test_signal_opens_at_80_closes_below_and_an_unreadable_mount_changes_nothing(self):
        seen = []
        sync = lambda *a: seen.append(a) or "ok"  # noqa: E731
        for used, free, signal in ((79, 21, False), (80, 20, True), (95, 5, True), (34, 66, False)):
            ticker.disk_incident(usage=self.usage(used, free), sync=sync)
            self.assertIs(seen[-1][3], signal, (used, free))
        n = len(seen)
        self.assertIsNone(ticker.disk_incident(usage=lambda path: (_ for _ in ()).throw(OSError("gone")), sync=sync))
        self.assertEqual(len(seen), n)

    def test_the_pushes_are_registered_quiet_and_name_the_percent(self):
        from lifeos.platform import alert_registry

        seen = []
        ticker.disk_incident(usage=self.usage(85, 15), sync=lambda *a: seen.append(a))
        label, title, body, signal, opened, closed = seen[0]
        self.assertEqual(
            (label, signal, opened[3], closed[3]),
            ("hermes-disk-full", True, "hermes_disk_full", "hermes_disk_full_recovered"),
        )
        self.assertIn("85%", body)
        for key in ("hermes_disk_full", "hermes_disk_full_recovered"):
            self.assertEqual(alert_registry.lookup(key).severity, "info")

    def test_watch_runs_the_disk_check_after_the_watchdog_and_a_disk_failure_never_fails_it(self):
        order = []
        code, _ = ticker.watch(
            TOKEN,
            TOPIC,
            FakeGitHub({}),
            store=STORE,
            run=lambda **k: order.append("gate"),
            environ={},
            disk=lambda: order.append("disk"),
        )
        self.assertEqual((code, order), ("WATCH_DONE", ["gate", "disk"]))

        def boom():
            raise RuntimeError("x")

        self.assertEqual(
            ticker.watch(TOKEN, TOPIC, FakeGitHub({}), store=STORE, run=lambda **k: None, environ={}, disk=boom)[0],
            "WATCH_DONE",
        )
        order.clear()
        ticker.watch(TOKEN, TOPIC, FakeGitHub({}), store=STORE, run=lambda **k: order.append("gate"), environ={})
        self.assertEqual(order, ["gate"])

    def test_a_failed_incident_check_is_named_in_the_journal_by_class_only_and_never_fails_the_watch(self):
        import contextlib
        import io

        out = io.StringIO()
        with (
            contextlib.redirect_stdout(out),
            mock.patch.object(ticker, "drift_incident", side_effect=RuntimeError("secret detail")),
            mock.patch.object(ticker, "stall_incident", side_effect=KeyError("secret")),
        ):
            code = ticker.watch(
                TOKEN, TOPIC, FakeGitHub({}), store=STORE, run=lambda **k: None, environ={}, disk=lambda: None
            )[0]
        self.assertEqual(code, "WATCH_DONE")
        self.assertIn("ticker: drift check failed (RuntimeError)", out.getvalue())
        self.assertIn("ticker: stall check failed (KeyError)", out.getvalue())
        self.assertNotIn("secret", out.getvalue())


class TodoistRefresher(unittest.TestCase):
    def test_the_watch_runs_it_after_the_other_checks_and_a_failure_never_fails_the_watch(self):
        import contextlib
        import io

        order = []
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = ticker.watch(
                TOKEN,
                TOPIC,
                FakeGitHub({}),
                store=STORE,
                run=lambda **k: order.append("gate"),
                environ={},
                disk=lambda: order.append("disk"),
                todoist=lambda: order.append("todoist") or {"read": "fresh", "write": "not_consented"},
            )[0]
        self.assertEqual((code, order), ("WATCH_DONE", ["gate", "disk", "todoist"]))
        self.assertIn("ticker: todoist read=fresh write=not_consented", out.getvalue())

        def boom():
            raise RuntimeError("secret detail")

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = ticker.watch(
                TOKEN,
                TOPIC,
                FakeGitHub({}),
                store=STORE,
                run=lambda **k: None,
                environ={},
                disk=lambda: None,
                todoist=boom,
            )[0]
        self.assertEqual(code, "WATCH_DONE")
        self.assertIn("ticker: todoist refresh failed (RuntimeError)", out.getvalue())
        self.assertNotIn("secret", out.getvalue())

    def test_the_incident_opens_on_any_word_but_ok_and_closes_when_both_are_ok(self):
        seen = []
        self.assertEqual(
            ticker.todoist_incident({"read": "reauth_required", "write": "fresh"}, lambda *a: seen.append(a)),
            ["read:reauth_required"],
        )
        self.assertEqual(
            ticker.todoist_incident({"read": "refreshed", "write": "not_consented"}, lambda *a: seen.append(a)), []
        )
        self.assertEqual([a[3] for a in seen], [True, False])
        self.assertIn("read:reauth_required", seen[0][2])
        self.assertEqual(
            ticker.todoist_incident({"read": "refreshed_recovery_file", "write": "fresh"}, lambda *a: seen.append(a)),
            ["read:refreshed_recovery_file"],
        )
        from lifeos.platform import alert_registry

        for key in ("todoist_token", "todoist_token_recovered"):
            self.assertEqual(alert_registry.lookup(key).severity, "info")


class Stall(unittest.TestCase):
    """the Close release timer writes a marker after 2 hours without a green main head"""

    def test_the_marker_opens_the_incident_and_its_absence_closes_it(self):
        seen = []
        self.assertTrue(ticker.stall_incident("/x/auto.stalled", lambda p: True, lambda *a: seen.append(a)))
        self.assertFalse(ticker.stall_incident("/x/auto.stalled", lambda p: False, lambda *a: seen.append(a)))
        self.assertEqual([a[3] for a in seen], [True, False])
        self.assertEqual((seen[0][4][3], seen[0][5][3]), ("deploy_stalled", "deploy_stalled_recovered"))
        self.assertEqual(seen[0][0], "deploy-stalled")

    def test_the_watch_runs_it_and_a_failure_never_fails_the_watchdog(self):
        with mock.patch.object(ticker, "stall_incident", side_effect=RuntimeError("x")) as stall:
            code = ticker.watch(
                TOKEN, TOPIC, FakeGitHub({}), store=STORE, run=lambda **k: None, environ={}, disk=lambda: None
            )
        self.assertEqual(code[0], "WATCH_DONE")
        stall.assert_called_once()


class ProofUnreadable(unittest.TestCase):
    """the release timer deploys nothing when it cannot read the release-paused flag and writes a marker"""

    def test_the_marker_opens_one_page_and_its_absence_closes_it_with_one_recovered_push(self):
        seen = []
        record = lambda *a, **k: seen.append((a, k))
        self.assertTrue(ticker.proof_unreadable_incident("/x/m", lambda p: True, record))
        self.assertFalse(ticker.proof_unreadable_incident("/x/m", lambda p: False, record))
        (first, kw), (second, _) = seen
        self.assertEqual((first[0], first[3], second[3]), ("release-pause-unreadable", True, False))
        self.assertEqual(
            (first[4][2:], first[5][2:]),
            (("page", "release_pause_unreadable"), ("info", "release_pause_unreadable_recovered")),
        )
        self.assertIs(kw.get("remind"), False)  # Jim: state-change pushes only, no 3-hour reminders
        self.assertIn("lifts by itself", first[2])
        from lifeos.platform import alert_registry

        for key in ("release_pause_unreadable", "release_pause_unreadable_recovered"):
            self.assertIn(key, alert_registry.REGISTRY)

    def test_ten_unreadable_runs_page_once_a_readable_run_recovers_once_and_the_next_unreadable_run_pages_once_more(
        self,
    ):
        """The real incident gateway over an in-memory GitHub: the push count is what the phone would see."""
        issues, pushes = [], []

        def api(path, method="GET", body=None):
            if method == "GET":
                return [i for i in issues if i["state"] == "open"]
            if method == "POST" and path == "issues":
                issues.append(
                    {
                        "number": len(issues) + 1,
                        "state": "open",
                        "title": body["title"],
                        "labels": [{"name": n} for n in body["labels"]],
                        "created_at": "2026-11-15T08:00:00Z",
                        "updated_at": "2026-11-15T08:00:00Z",
                    }
                )
            elif method == "PATCH":
                issues[int(path.split("/")[1]) - 1]["state"] = body["state"]
            elif method == "POST" and path.endswith("/comments"):
                pushes.append(("comment", path))
            return {}

        later = dt.datetime(
            2026, 11, 20, 8, 0, tzinfo=dt.timezone.utc
        )  # five days open: a reminder would be due long ago
        sync = lambda *a, **k: gate.sync_incident(
            *a, push=lambda title, body, severity, key: pushes.append((severity, key)) or True, now=later, **k
        )
        with mock.patch.object(gate, "_api", api):
            for _ in range(10):
                ticker.proof_unreadable_incident("/x/m", lambda p: True, sync)
            self.assertEqual(pushes, [("page", "release_pause_unreadable")])
            ticker.proof_unreadable_incident("/x/m", lambda p: False, sync)
            ticker.proof_unreadable_incident("/x/m", lambda p: False, sync)  # nothing open: nothing more is sent
            self.assertEqual(pushes[1:], [("info", "release_pause_unreadable_recovered")])
            ticker.proof_unreadable_incident("/x/m", lambda p: True, sync)
            self.assertEqual(
                [p for p in pushes if p == ("page", "release_pause_unreadable")],
                [("page", "release_pause_unreadable")] * 2,
            )
            self.assertEqual(len(pushes), 3)

    def test_the_marker_is_the_one_the_release_timer_writes(self):
        script = Path(__file__).resolve().parents[3].joinpath("lifeos/edge/oracle/install-close.sh").read_text()
        self.assertEqual(ticker.PROOF_FILE, "/etc/lifeos-close/auto.proof-unreadable")
        self.assertIn('"$ETC/auto.proof-unreadable"', script)

    def test_the_watch_runs_it_and_a_failure_never_fails_the_watchdog(self):
        with mock.patch.object(ticker, "proof_unreadable_incident", side_effect=RuntimeError("x")) as incident:
            code = ticker.watch(
                TOKEN, TOPIC, FakeGitHub({}), store=STORE, run=lambda **k: None, environ={}, disk=lambda: None
            )
        self.assertEqual(code[0], "WATCH_DONE")
        incident.assert_called_once()


class ReleaseProof(unittest.TestCase):
    """the watch proves each Close release with one dry quick run and pages once when it fails."""

    DEPLOYED, PREVIOUS = "b" * 40, "a" * 40

    def drive(self, runs=(), record="", paused=False, manifest=True, sync=None, logs=None):
        calls = []

        def api(path, method="GET", body=None):
            calls.append((method, path, body))
            if path.startswith("issues?state=open&labels=release-proof"):
                return [{"number": 5, "body": record}] if record else []
            if path.startswith("issues?state=open&labels=release-paused"):
                return [{"number": 6}] if paused else []
            if path.startswith("actions/workflows/hourly.yml/runs"):
                return {"workflow_runs": [dict(r, display_title="manual") for r in runs]}
            return {}

        def read(path):
            if not manifest:
                raise OSError("gone")
            return "commit %s\n" % (self.DEPLOYED if "current" in path else self.PREVIOUS)

        now = dt.datetime(2026, 11, 15, 12, 0, tzinfo=dt.timezone.utc)
        word = ticker.release_proof(
            TOKEN, api=api, read=read, sync=sync or (lambda *a: None), logs=logs or (lambda *a: b""), now=now
        )
        return word, calls

    def test_a_new_deploy_dispatches_one_dry_quick_proof_and_records_it(self):
        word, calls = self.drive()
        self.assertEqual(word, "dispatched")
        dispatches = [c for c in calls if c[1] == "actions/workflows/hourly.yml/dispatches"]
        self.assertEqual([c[2] for c in dispatches], [{"ref": "main", "inputs": {"quick": "true", "live": "false"}}])
        written = [c for c in calls if c[1] == "issues" and c[0] == "POST"]
        self.assertIn(self.DEPLOYED, written[0][2]["body"])

    def test_the_same_deploy_is_never_proved_twice(self):
        _, calls = self.drive()
        record = [c for c in calls if c[1] == "issues" and c[0] == "POST"][0][2]["body"]
        word, again = self.drive(record=record)
        self.assertEqual(word, "ok")
        self.assertFalse([c for c in again if c[1].endswith("dispatches")])

    def test_a_failed_proof_syncs_one_page_with_both_commits_and_opens_the_flag(self):
        from lifeos.platform import release_proof as rp

        record = rp.render_record([rp.Entry(self.DEPLOYED, rp.PENDING, "2026-11-15T11:50:00Z", previous=self.PREVIOUS)])
        seen = []
        failing = {
            "id": 9,
            "created_at": "2026-11-15T11:51:00Z",
            "updated_at": "2026-11-15T11:55:00Z",
            "status": "completed",
            "conclusion": "failure",
        }
        word, _ = self.drive(runs=[failing], record=record, sync=lambda *a: seen.append(a))
        self.assertEqual(word, "failed")
        label, title, text, signal, page, good = seen[0]
        self.assertEqual((label, signal, page[2], page[3]), ("release-paused", True, "page", "release_proof_failed"))
        self.assertIn(self.DEPLOYED[:12], title)
        self.assertIn(self.PREVIOUS[:12], title)
        self.assertIn("git revert --no-edit", text)

    def test_an_unreadable_manifest_or_github_changes_nothing_and_pages_nothing(self):
        word, calls = self.drive(manifest=False)
        self.assertEqual(word, "RELEASE_PROOF_UNREADABLE")
        self.assertFalse([c for c in calls if c[0] != "GET"])

    def test_the_watch_runs_it_and_a_failure_never_fails_the_watchdog(self):
        with mock.patch.object(ticker, "release_proof", side_effect=RuntimeError("x")) as proof:
            code = ticker.watch(
                TOKEN, TOPIC, FakeGitHub({}), store=STORE, run=lambda **k: None, environ={}, disk=lambda: None
            )
        self.assertEqual(code[0], "WATCH_DONE")
        proof.assert_called_once()


class Watch(unittest.TestCase):
    def test_the_switches_come_from_the_store_and_no_checkin_is_sent(self):
        calls, env = [], {}
        github = FakeGitHub({})
        code, _ = ticker.watch(
            TOKEN, TOPIC, github, run=lambda calls=calls, **k: calls.append(k), environ=env, store=STORE
        )
        self.assertEqual(
            (code, calls, github.requests), ("WATCH_DONE", [{"checkin": False}], [])
        )  # GitHub is never asked for a switch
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
            self.assertEqual(len(sent), 1)  # the GitHub watchdog keeps it
        finally:
            gate._api = old


class Main(unittest.TestCase):
    def run_main(self, argv, creds, answers, run=None):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder)
        for name, value in creds.items():
            Path(folder, name).write_text(value + "\n")
        out = io.StringIO()
        with redirect_stdout(out):
            rc = ticker.main(argv, FakeGitHub(answers), run or (lambda **k: None), {"CREDENTIALS_DIRECTORY": folder})
        return rc, out.getvalue()

    def test_output_is_one_line_with_a_code_and_never_a_credential(self):
        both = {"github": TOKEN, "ntfy": TOPIC}
        for argv, answers, want, rc_want in (
            (["tick"], {"dispatches": 204}, "TICK_DISPATCHED", 0),
            (["tick"], {"dispatches": 401}, "TICK_REFUSED", 1),
            (
                ["safety"],
                {"safety.yml/dispatches": 204, "per_page=5": (200, {"workflow_runs": []})},
                "SAFETY_DISPATCHED",
                0,
            ),
            (
                ["safety"],
                {"safety.yml/dispatches": 401, "per_page=5": (200, {"workflow_runs": []})},
                "SAFETY_REFUSED",
                1,
            ),
            (["watch"], {}, "WATCH_DONE", 0),
            (["dry"], {}, "TICKER_DRY_OK", 0),
        ):
            with mock.patch("lifeos.platform.alert_store.read", return_value=dict(SWITCH_VALUES)):
                rc, out = self.run_main(argv, {**both, "bwsalerts": "0.abc.def:ghi"}, answers)
            self.assertEqual((rc, json.loads(out)["code"]), (rc_want, want), argv)
            self.assertNotIn(TOKEN, out)
            self.assertNotIn(TOPIC, out)

    def test_a_missing_credential_stops(self):
        self.assertEqual(self.run_main(["tick"], {}, {})[0], 1)
        rc, out = self.run_main(["watch"], {"github": TOKEN}, {})
        self.assertEqual((rc, json.loads(out)["code"]), (1, "TICKER_NO_CREDENTIAL"))
        self.assertEqual(self.run_main(["bogus"], {}, {})[0], 2)

    def test_every_code_it_prints_is_registered(self):
        printed = set(re.findall(r'"([A-Z][A-Z0-9_]+)"', (ROOT / "lifeos/edge/ticker/ticker.py").read_text())) & set(
            codes.candidates((ROOT / "lifeos/edge/ticker/ticker.py").read_text())
        )
        self.assertTrue(printed)
        self.assertEqual(sorted(c for c in printed if c not in codes.CODES and c not in codes.NOT_CODES), [])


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
            self.assertEqual(ticker.mac_backup_receipt(inbox), {})  # empty inbox: no receipt
            for name, when in (
                ("mac-20261122-2300.tar.gz.gpg", 1795000000),
                ("mac-20261205-1209.tar.gz.gpg", 1796500000),
                ("notes.txt", 1797000000),  # not an archive name: ignored
            ):
                Path(inbox, name).write_text("x")
                os.utime(Path(inbox, name), (when, when))
            got = ticker.mac_backup_receipt(inbox)
            doc = json.loads(ticker.maintenance_receipts(self.systemctl, self.NOW, inbox))
        self.assertEqual(got, {"com.lifeos.mac-backup": {"when": "2026-12-05T19:46:40Z"}})
        self.assertEqual(doc["mac"], got)
        self.assertEqual(ticker.mac_backup_receipt("/no/such/inbox"), {})  # unreadable: left out, never raises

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
        raise OSError("Transport endpoint is not connected")  # what systemctl does inside the DynamicUser sandbox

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
        self.assertIsNone(ticker.read_snapshot(env, later))  # stale: not trusted
        github = FakeGitHub({"branches.yml/dispatches": 204})
        ticker.maintenance(TOKEN, github, self.systemctl, later, env)
        sent = json.loads(json.loads(github.requests[0].data)["inputs"]["maintenance"])
        self.assertEqual(sent["at"], "2026-12-04T18:11:00Z")
        self.assertEqual(ticker.write_snapshot(self.systemctl, {}, self.NOW), "SNAPSHOT_NO_FOLDER")

    def test_the_tick_unit_runs_the_snapshot_as_root_outside_its_sandbox(self):
        text = (ORACLE / "lifeos-ticker-tick.service").read_text()
        self.assertIn("ExecStartPre=+/usr/bin/python3 -I /opt/lifeos-ticker/ticker.py snapshot", text)
        self.assertIn("RuntimeDirectory=lifeos-ticker-tick", text)


def unit(name):
    parser = configparser.ConfigParser(strict=False, interpolation=None)
    parser.optionxform = str
    parser.read(ORACLE / name)
    return parser


class Units(unittest.TestCase):
    def test_the_tick_runs_hourly_and_the_watch_never_on_the_github_watchdogs_minutes(self):
        self.assertEqual(unit("lifeos-ticker-tick.timer")["Timer"]["OnCalendar"], "*-*-* *:17:00")
        minutes = {int(m) for m in unit("lifeos-ticker-watch.timer")["Timer"]["OnCalendar"].split(":")[1].split(",")}
        self.assertEqual(minutes, {5, 20, 35, 50})
        watchdog = yaml.safe_load((ROOT / ".github/workflows/watchdog.yml").read_text())
        github_minutes = {int(c["cron"].split()[0]) for c in watchdog[True]["schedule"]}
        self.assertEqual(minutes & github_minutes, set())  # never both racing to open one incident

    def test_services_take_secrets_only_as_encrypted_credentials(self):
        for name, creds in (
            ("lifeos-ticker-tick.service", {"github"}),
            ("lifeos-ticker-watch.service", {"github", "ntfy"}),
        ):
            text = (ORACLE / name).read_text()
            self.assertEqual(
                {
                    m
                    for m in re.findall(
                        r"^LoadCredentialEncrypted=(\w+):/etc/credstore\.encrypted/lifeos-ticker\.\1$", text, re.M
                    )
                },
                creds,
                name,
            )
            self.assertNotRegex(text, r"(?m)^Environment")
            self.assertIn("DynamicUser=yes", text)
            self.assertIn("ExecStart=/usr/bin/python3 -I /opt/lifeos-ticker/ticker.py ", text)


class SafetyUnits(unittest.TestCase):
    def test_the_monday_timer_is_8_17_central_and_the_unit_takes_only_the_github_credential(self):
        timer = unit("lifeos-ticker-safety.timer")["Timer"]
        self.assertEqual(timer["OnCalendar"], "Mon *-*-* 08:17:00 America/Chicago")
        self.assertEqual(timer["Persistent"], "true")
        text = (ORACLE / "lifeos-ticker-safety.service").read_text()
        self.assertEqual(
            re.findall(r"^LoadCredentialEncrypted=(\w+):/etc/credstore\.encrypted/lifeos-ticker\.\1$", text, re.M),
            ["github"],
        )
        self.assertIn("DynamicUser=yes", text)
        self.assertIn("ExecStart=/usr/bin/python3 -I /opt/lifeos-ticker/ticker.py safety", text)

    def test_safety_yml_has_no_github_cron_and_stays_dispatchable(self):
        text = (ROOT / ".github/workflows/safety.yml").read_text()
        self.assertNotRegex(text, r"(?m)^\s*schedule:")
        self.assertNotRegex(text, r"(?m)^\s*-\s*cron:")
        workflow = yaml.safe_load(text)
        self.assertIn("workflow_dispatch", workflow[True])
        self.assertIn("stage", workflow[True]["workflow_dispatch"]["inputs"])


class Installer(unittest.TestCase):
    SCRIPT = ORACLE / "install-ticker.sh"

    def test_it_parses(self):
        subprocess.run(["bash", "-n", str(self.SCRIPT)], check=True)

    def test_it_only_removes_or_writes_its_own_paths(self):
        text = self.SCRIPT.read_text()
        self.assertIn("OPT=/opt/lifeos-ticker", text)
        self.assertIn(
            'GH="$CREDS/lifeos-ticker.github"; NT="$CREDS/lifeos-ticker.ntfy"; BW="$CREDS/lifeos-ticker.bwsalerts"',
            text,
        )
        for line in re.findall(r"rm -[rf]+ ([^;\n]+)", text):
            for target in line.split():
                self.assertIn(target.strip('"'), ('$UNITS/$u', '$OPT', '$GH', '$NT', '$BW', '$DROPIN'), line)

    def test_every_file_it_installs_exists_in_the_repo(self):
        text = self.SCRIPT.read_text()
        units = re.search(r'UNIT_FILES="([^"]+)"', text).group(1).split()
        modules = re.search(r'MODULES="([^"]+)"', text).group(1).split()
        for u in units:
            self.assertTrue((ORACLE / u).is_file(), u)
        for m in modules:
            self.assertTrue((ROOT / "lifeos/platform" / m).is_file(), m)
        self.assertEqual(sorted(p.name for p in ORACLE.glob("lifeos-ticker-*")), sorted(units))

    def test_verify_requires_a_real_timer_run_not_just_a_success_result(self):
        """A never-run service reports Result=success and status 0, so `verify` must also require ExecMainStartTimestamp."""
        text = self.SCRIPT.read_text()
        self.assertIn("ExecMainStartTimestamp", text)
        self.assertIn("ran_ok lifeos-ticker-tick.service", text)
        self.assertIn("ran_ok lifeos-ticker-watch.service", text)
        self.assertNotIn('check "last tick succeeded"', text)

    def test_the_copied_modules_are_all_the_watchdog_needs(self):
        """The installed tree is ticker.py plus these modules: every lifeos import they make must be in the list."""
        modules = set(re.search(r'MODULES="([^"]+)"', self.SCRIPT.read_text()).group(1).split())
        for m in modules:
            for dep in re.findall(
                r"from lifeos\.platform import ([\w, ]+)", (ROOT / "lifeos/platform" / m).read_text()
            ):
                for name in re.sub(r" as \w+", "", dep).split(","):
                    self.assertIn(name.strip() + ".py", modules, m)
            self.assertNotRegex((ROOT / "lifeos/platform" / m).read_text(), r"from lifeos\.(?!platform)", m)

    def test_the_tick_timer_and_its_installer_run_the_installed_tree_in_isolation(self):
        """Copy exactly what `install` copies into a temporary /opt layout and run `dry` there with python -I: the
        imports resolve from the copy.
        """
        text = self.SCRIPT.read_text()
        modules = re.search(r'MODULES="([^"]+)"', text).group(1).split()
        opt = Path(tempfile.mkdtemp()).resolve()  # macOS temp is a symlink (/var -> /private/var)
        self.addCleanup(shutil.rmtree, opt)
        (opt / "lifeos/platform").mkdir(parents=True)
        shutil.copy(ROOT / "lifeos/edge/ticker/ticker.py", opt / "ticker.py")
        (opt / "lifeos/__init__.py").write_text("")
        (opt / "lifeos/platform/__init__.py").write_text("")
        for m in modules:
            shutil.copy(ROOT / "lifeos/platform" / m, opt / "lifeos/platform" / m)
        probe = (
            "import runpy, sys; sys.argv = ['ticker.py']; g = runpy.run_path(sys.argv[0] if False else %r, run_name='probe'); "
            "import lifeos.platform.gate as gate, lifeos.platform.alerts as alerts; print(gate.__file__)"
            % str(opt / "ticker.py")
        )
        done = subprocess.run([sys.executable, "-I", "-c", probe], capture_output=True, text=True, cwd=str(opt))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue(done.stdout.strip().startswith(str(opt)), done.stdout)


if __name__ == "__main__":
    unittest.main()
