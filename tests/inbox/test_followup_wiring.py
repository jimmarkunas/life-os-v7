"""(synthetic): the production wiring of the `followup` stage."""

import unittest
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock
from tests import wftext  # noqa: E402

from lifeos.inbox import followup_stage as S, followup_wiring as W
from lifeos.inbox.followup_store import FollowupStore
from lifeos.inbox.ledger import Ledger
from lifeos.platform import followup_fetchers as F, followup_readers as R
from tests.kit.mysqlite import MySQLite
import sys as _sys

_sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[2] / "tools"))
import wfsets  # noqa: E402


UTC = timezone.utc
T0 = datetime(2026, 11, 16, 20, 0, tzinfo=UTC)
REFS = F.GRANT_REFS  # what a grant names, from the fetchers' own table
EXPIRES = {key: "2027-11-15" for key in REFS}
ON = {"FOLLOWUP_WIRING": "on", "FOLLOWUP_ACCOUNT_GMAIL_PERSONAL": "gm"}
OUTLOOK_SLOTS = range(1, F.SLOTS[("outlook", "personal")] + 1)
OUTLOOKS = {F.ACCOUNT_NAMES[("outlook", "personal", n)]: f"ol{n}" for n in OUTLOOK_SLOTS}


def shim(ensure=True):
    shared = MySQLite()

    @contextmanager
    def connect():
        yield shared

    return connect


def fake_build(environ):
    return {"jira": lambda ref, since: []}


class Switch(unittest.TestCase):
    def test_the_kill_switch_keeps_the_stage_a_no_op_whatever_the_file_says(self):
        off = {"FOLLOWUP_WIRING": "off"}
        self.assertIsNone(W.build(off))
        self.assertIsNone(S.production_wiring(off))
        with mock.patch.dict("os.environ", off):
            self.assertEqual(S.run(0, False, None)["unwired"], 1)

    def test_on_with_only_the_fixed_jira_scopes_wires_just_those_and_off_still_wins(self):
        with mock.patch.object(F, "build_fetchers", fake_build), mock.patch.object(W.db, "connect", shim()):
            wiring = W.build({"FOLLOWUP_WIRING": "on"})
            self.assertEqual(
                {(s.workspace, s.account) for s in wiring.scopes},
                {("personal", "jira-personal")},
            )
            self.assertIsNone(W.build({**ON, "FOLLOWUP_WIRING": "off"}))  # the kill switch wins

    def test_without_the_fetchers_module_nothing_is_configured_and_nothing_crashes(self):
        with mock.patch.object(W, "_fetchers", lambda: None), mock.patch.object(W.db, "connect", shim()):
            self.assertEqual(W.credential_names(), {})
            wiring = W.build(ON)
        self.assertEqual((wiring.fetchers, wiring.grants), ({}, ()))  # every source degraded, nothing read


class Build(unittest.TestCase):
    def test_builds_from_a_fake_environment(self):
        env = {**ON, "FOLLOWUP_ACCOUNT_CALENDAR_PERSONAL": "cp"}
        with (
            mock.patch.object(F, "build_fetchers", fake_build),
            mock.patch.object(W, "EXPIRES", EXPIRES),
            mock.patch.object(W.db, "connect", shim()),
        ):
            dry = W.build(env, live=False, clock=lambda: T0)
            live = W.build(env, live=True, clock=lambda: T0)
        self.assertEqual(
            {(s.workspace, s.account) for s in dry.scopes},
            {("personal", "jira-personal"), ("personal", "gm"), ("personal", "cp")},
        )
        self.assertTrue(all("asana" not in s.sources for s in dry.scopes))
        self.assertEqual(
            {(g.source, g.tenant, g.account, g.credential_ref) for g in dry.grants},
            {
                ("jira", "personal", "jira-personal", REFS[("jira", "personal", 1)]),
                ("gmail", "personal", "gm", REFS[("gmail", "personal", 1)]),
                ("calendar", "personal", "cp", REFS[("calendar", "personal", 1)]),
            },
        )
        self.assertIsInstance(dry.store, W.DryStore)
        self.assertIsInstance(live.store, FollowupStore)
        self.assertEqual(dry.jira_base, W.JIRA_SITE)

    def test_a_credential_without_an_expiry_has_no_grant(self):
        grants = W.grants_for(ON, REFS, {("jira", "personal", 1): "2027-11-15"})
        self.assertEqual([(g.source, g.tenant) for g in grants], [("jira", "personal")])
        env = {**ON, "FOLLOWUP_ACCOUNT_ASANA_PERSONAL": "x", "FOLLOWUP_ACCOUNT_JIRA_TGP": "x"}
        self.assertEqual(
            W.grants_for(
                env,
                {("asana", "personal", 1): "X", ("jira", "tgp", 1): "X"},
                {("asana", "personal", 1): "2027-11-15", ("jira", "tgp", 1): "2027-11-15"},
            ),
            (),
        )

    def test_jira_is_one_personal_scope_and_a_bytalos_account_gets_no_scope_grant_or_read(self):
        scopes = W.configured({"FOLLOWUP_WIRING": "on"})
        self.assertEqual(
            {k for k, members in scopes.items() if ("jira", 1) in members}, {("personal", "jira-personal")}
        )
        grants = [g for g in W.grants_for(ON, REFS, EXPIRES) if g.source == "jira"]
        self.assertEqual([(g.tenant, g.account) for g in grants], [("personal", "jira-personal")])
        self.assertEqual(W.fetcher_environment({})["JIRA_BASE_URL"], W.JIRA_SITE)
        self.assertEqual(F.JIRA_PROJECTS["personal"], ("JFM", "LIFE"))
        self.assertEqual(W.accounts(ON, "jira", "bytalos"), [])
        receipts, seen = [], []
        own = R.read_delta(
            "jira",
            "personal",
            "jira-personal",
            None,
            grants,
            lambda ref, since: seen.append(ref) or [],
            receipts.append,
            T0,
            "a",
        )
        wrong = R.read_delta(
            "jira",
            "bytalos",
            "jira-bytalos",
            None,
            grants,
            lambda ref, since: seen.append(ref) or [],
            receipts.append,
            T0,
            "b",
        )
        stranger = R.read_delta(
            "jira", "personal", "stranger", None, grants, lambda ref, since: [], lambda r: None, T0, "c"
        )
        self.assertEqual((seen, own.status), ([REFS[("jira", "personal", 1)]], "ok"))
        self.assertEqual((wrong.status, wrong.reason), ("refused", "no_grant"))
        self.assertEqual((stranger.status, stranger.reason), ("refused", "no_grant"))

    def test_the_allowlist_is_four_personal_sources_and_nothing_else_has_a_scope_or_a_grant(self):
        self.assertEqual(set(W.SOURCE_WORKSPACES), {"gmail", "calendar", "jira", "todoist"})
        self.assertEqual({w for ws in W.SOURCE_WORKSPACES.values() for w in ws}, {"personal"})
        env = {**ON, **OUTLOOKS, "OUTLOOK_CLIENT_ID": "x", "ACTIONS_ID_TOKEN_REQUEST_URL": "https://token.example"}
        for name in F.ACCOUNT_NAMES.values():
            env[name] = "acct"
        for name in F.CREDENTIAL_NAMES.values():
            env[name] = "x"
        scopes = W.configured(env)
        self.assertEqual({w for w, _ in scopes}, {"personal"})
        self.assertEqual({s for members in scopes.values() for s, _ in members}, set(W.ALLOWED_SOURCES))
        grants = W.grants_for(env, W.credential_names())
        self.assertEqual({g.tenant for g in grants}, {"personal"})
        self.assertTrue({g.source for g in grants} <= set(W.ALLOWED_SOURCES))
        for source in ("notion", "interview_os", "outlook"):
            self.assertEqual(W.accounts(env, source, "personal"), [], source)
        for source in W.ALLOWED_SOURCES:
            self.assertEqual(W.accounts(env, source, "bytalos"), [], source)
        self.assertEqual(W.accounts({"OUTLOOK_CLIENT_ID": "x"}, "outlook", "personal"), [])

    def test_tgp_is_refused_as_a_workspace_and_as_an_account_label(self):
        label = "someone@tgp" + "international.com"
        env = {
            **ON,
            "FOLLOWUP_ACCOUNT_GMAIL_TGP": "x",
            "FOLLOWUP_ACCOUNT_GMAIL_BYTALOS": label,
            "FOLLOWUP_ACCOUNT_OUTLOOK_PERSONAL_2": label,
        }
        self.assertEqual(W.accounts(env, "gmail", "tgp"), [])
        self.assertEqual(W.accounts(env, "gmail", "bytalos"), [])
        self.assertEqual(W.accounts(env, "outlook", "personal"), [])
        self.assertTrue(all(label not in key for key in W.configured(env)))
        self.assertTrue(S.tgp_account(label))
        self.assertFalse(S.tgp_account("main"))
        calls = []
        wiring = S.Wiring(
            FollowupStore(shim()),
            (S.Scope("personal", label, ("jira",)),),
            W.grants_for(ON, REFS, EXPIRES),
            {"jira": lambda ref, since: calls.append(ref) or []},
            lambda r: None,
            lambda p: None,
            clock=lambda: T0,
        )
        counts = S.run(0, False, wiring)
        self.assertEqual(calls, [])
        self.assertEqual(counts.get("refused"), 1)

    def test_an_unconfigured_source_a_workspace_serves_shows_up_as_degraded_not_missing(self):
        scopes = W.configured({"FOLLOWUP_WIRING": "on"})
        members = {s for s, _ in scopes[("personal", "jira-personal")]}
        self.assertEqual(members, {"jira", "calendar", "gmail", "todoist"})
        self.assertEqual([g.source for g in W.grants_for({"FOLLOWUP_WIRING": "on"}, REFS, EXPIRES)], ["jira"])


class Degraded(unittest.TestCase):
    def test_a_missing_credential_is_degraded_not_a_crash(self):
        connect = shim()
        store = FollowupStore(connect)
        store.ensure_schema()
        ledger = Ledger(connect)
        ledger.ensure_schema()
        calls = []
        wiring = S.Wiring(
            store,
            (S.Scope("personal", "jira-personal", ("jira", "gmail")),),
            (),
            {"jira": lambda ref, since: calls.append(ref) or []},
            W.make_audit(ledger),
            lambda payload: None,
            clock=lambda: T0,
        )
        counts = S.run(0, False, wiring)
        self.assertEqual(calls, [])  # no grant, no read
        self.assertEqual(counts["sources_degraded"], 2)
        self.assertEqual(counts["sources_ok"], 0)
        self.assertNotIn("item_failed", counts)

    def test_an_audit_failure_refuses_the_read(self):
        @contextmanager
        def broken():
            raise RuntimeError("driver text that must never leave")
            yield

        store_connect = shim()
        store = FollowupStore(store_connect)
        store.ensure_schema()
        calls = []
        grants = W.grants_for(ON, REFS, EXPIRES)
        audit = W.make_audit(Ledger(broken))
        with self.assertRaises(W.WiringError) as caught:
            audit(
                {
                    "t": T0.isoformat(),
                    "source": "jira",
                    "tenant": "personal",
                    "account": "jira-personal",
                    "request_id": "batch-0",
                    "outcome": "allow",
                    "reason": "ok",
                }
            )
        self.assertEqual(str(caught.exception), "FOLLOWUP_AUDIT_UNAVAILABLE")
        wiring = S.Wiring(
            store,
            (S.Scope("personal", "jira-personal", ("jira",)),),
            grants,
            {"jira": lambda ref, since: calls.append(ref) or []},
            audit,
            lambda payload: None,
            clock=lambda: T0,
        )
        counts = S.run(0, False, wiring)
        self.assertEqual(calls, [])  # no receipt, no read
        self.assertEqual(counts.get("item_failed"), 1)
        self.assertIn("FOLLOWUP_AUDIT_UNAVAILABLE", str(counts.get("item_codes")))


class Receipts(unittest.TestCase):
    def test_a_receipt_opens_and_settles_and_repeated_batch_ids_stay_unique(self):
        connect = shim()
        ledger = Ledger(connect)
        ledger.ensure_schema()
        audit = W.make_audit(ledger)
        grants = W.grants_for(ON, REFS, EXPIRES)
        fetch = lambda ref, since: []  # noqa: E731
        R.read_delta("jira", "personal", "jira-personal", None, grants, fetch, audit, T0, "batch-0")
        R.read_delta(
            "jira", "personal", "jira-personal", None, grants, fetch, audit, T0 + timedelta(hours=1), "batch-0"
        )  # the same reader id one hour later: a new receipt
        R.read_delta(
            "jira", "bytalos", "jira-bytalos", None, (), fetch, audit, T0, "batch-1"
        )  # a refusal still leaves a deny receipt
        rows = ledger.access_receipts(W.PRINCIPAL)
        self.assertEqual(len(rows), 3)
        self.assertEqual(sorted(r["decision"] for r in rows), ["allow", "allow", "deny"])
        self.assertEqual(sorted(r["outcome"] for r in rows if r["decision"] == "allow"), ["ok", "ok"])
        self.assertTrue(all(r["principal_id"] == "followup-stage" for r in rows))


class Dry(unittest.TestCase):
    def test_a_dry_run_store_reads_empty_when_the_tables_are_missing_and_never_writes(self):
        dry = W.DryStore(FollowupStore(shim()))  # no ensure_schema: the Followup tables do not exist
        self.assertIsNone(dry.cursor_for("personal", "jira-personal", "jira"))
        self.assertEqual(dry.threads("personal", "jira-personal"), [])
        with self.assertRaises(W.WiringError) as caught:
            dry.accept("personal", "jira-personal", "jira", [], "", T0)
        self.assertEqual(str(caught.exception), "FOLLOWUP_DRY_RUN_NO_WRITE")


class Payload(unittest.TestCase):
    def test_the_sink_refuses_a_store_without_the_payload_table(self):
        sink = W.make_sink(object(), lambda: T0)
        with self.assertRaises(W.WiringError) as caught:
            sink({"workspace": "personal", "account": "jira-personal"})
        self.assertEqual(str(caught.exception), "FOLLOWUP_PAYLOAD_STORE_MISSING")

    def test_the_sink_and_loader_round_trip_through_a_store_with_the_payload_table(self):
        class Fake:
            saved = {}

            def save_payload(self, workspace, account, payload):
                self.saved[(workspace, account)] = payload

            def load_payload(self, workspace, account):
                return self.saved.get((workspace, account))

        store = Fake()
        payload = {"component": "followup", "workspace": "personal", "account": "jira-personal"}
        W.make_sink(store, lambda: T0)(payload)
        self.assertEqual(W.payload_loader(store, "personal", "jira-personal")("ignored"), payload)
        self.assertIsNone(W.payload_loader(store, "bytalos", "jira-bytalos")("ignored"))
        self.assertIsNone(W.payload_loader(object(), "personal", "jira-personal")("ignored"))

    def test_the_sink_calls_the_real_store_with_arguments_that_bind_to_save_payload(self):
        """the first live run failed every scope because the sink passed one argument more than
        FollowupStore.save_payload takes
        """
        import inspect

        seen = []

        class Spy:
            def save_payload(self, *args, **kwargs):
                seen.append((args, kwargs))

        W.make_sink(Spy(), lambda: T0)(
            {
                "workspace": "personal",
                "account": "jira-personal",
                "state": "PASS",
                "generated_at": "2026-11-17T01:00:00+00:00",
            }
        )
        args, kwargs = seen[0]
        inspect.signature(FollowupStore.save_payload).bind(object(), *args, **kwargs)


class Job(unittest.TestCase):
    ROOT = Path(__file__).resolve().parents[2]

    def test_the_followup_job_goes_live_only_through_the_live_guard_and_loads_only_committed_names(self):
        import json

        try:
            import yaml
        except ImportError:
            self.skipTest("PyYAML not installed")
        text = wfsets.expand_text(wftext.logical("domains"))
        doc = yaml.safe_load(text)
        job = doc["jobs"]["followup"]
        self.assertEqual(doc["permissions"], {"contents": "read"})  # unchanged
        self.assertEqual(job["needs"], ["gate"])
        self.assertNotIn("vars.", job["if"])
        self.assertIn("needs.gate.outputs.due_followup == 'true'", job["if"])
        runs = [step.get("run", "") for step in job["steps"]]
        stage = [r for r in runs if "python -m lifeos.run followup" in r]
        self.assertEqual(len(stage), 1)
        self.assertIn('$([ "$LIVE" = "true" ] && echo --live)', stage[0])
        self.assertNotIn("--live", stage[0].replace('echo --live)', ""))
        loaded = next(
            step
            for step in job["steps"]
            if str(step.get("uses", "")).endswith("bws-load") and step.get("id") == "bws_followup"
        )
        self.assertTrue(
            {"JIRA_API_TOKEN", "JIRA_EMAIL"}
            <= {line.split()[-1] for line in str(loaded["with"].get("secrets", "")).splitlines() if line.strip()}
        )
        self.assertNotIn("FOLLOWUP_JIRA_", str(loaded["with"]))
        names = {line.split()[-1] for line in str(loaded["with"].get("secrets", "")).splitlines() if line.strip()}
        for name in names:
            self.assertRegex(name, r"^[A-Z0-9_]+$")
        self.assertFalse(any(marker in text for marker in W.stage.TGP_DOMAINS))
        self.assertEqual(
            json.loads((self.ROOT / "lifeos/platform/due_table.json").read_text())["jobs"]["followup"],
            {"every_hours": 1},
        )
        switch = json.loads((self.ROOT / "lifeos/platform/switches.json").read_text())["FOLLOWUP_WIRING"]
        self.assertIn(switch["state"], ("off", "on"))
        if switch["state"] == "on":
            self.assertTrue(switch["turned_on"].strip())
            self.assertIn("Go Live", switch["bounds"])

    def test_every_new_followup_credential_is_loaded_passed_and_has_an_inventory_row(self):
        """Derived from the code: each FOLLOWUP_ secret name the fetchers use needs a bws-load line, a step env entry and
        a credential inventory row, so a.
        """
        try:
            import yaml
        except ImportError:
            self.skipTest("PyYAML not installed")
        from lifeos.platform.credential_list import CREDENTIALS

        job = yaml.safe_load(wfsets.expand_text(wftext.logical("domains")))["jobs"]["followup"]
        loaded = next(step for step in job["steps"] if step.get("id") == "bws_followup")
        lines = [line.split() for line in str(loaded["with"].get("secrets", "")).splitlines() if line.strip()]
        loaded_names = {parts[-1] for parts in lines}
        ids = [parts[0] for parts in lines]
        self.assertEqual(len(ids), len(set(ids)))  # one Bitwarden item per line
        env = next(step for step in job["steps"] if step.get("id") == "followup")["env"]
        rows = {row["key"] for row in CREDENTIALS}
        self.assertTrue(F.NEW_NAMES)
        for name in F.NEW_NAMES:
            if name.startswith("FOLLOWUP_GCAL_") or name.startswith("FOLLOWUP_ACCOUNT_"):
                continue
            if name == "FOLLOWUP_GMAIL_BYTALOS_READONLY_REFRESH":
                continue  # retired from the wiring by the Personal-only allowlist; its loader line goes with a credentials change
            self.assertIn(name, loaded_names)
            self.assertIn(name, env)
            self.assertIn(W.INVENTORY.get(name), rows)


class DefaultLabels(unittest.TestCase):
    """Jim creates no label item: each account has a committed label, used only where its credential is there to read."""

    def test_every_default_names_a_real_scope_and_is_never_an_address_or_tgp(self):
        self.assertEqual(set(W.DEFAULT_LABELS) - set(F.CREDENTIAL_NAMES), set())
        for key, label in W.DEFAULT_LABELS.items():
            self.assertTrue(label and len(label) <= 80 and "@" not in label and not S.tgp_account(label), key)

    def test_a_credential_in_the_environment_brings_its_committed_label(self):
        gmail, name = ("gmail", "personal", 1), F.CREDENTIAL_NAMES[("gmail", "personal", 1)]
        self.assertEqual(W.accounts({}, "gmail", "personal"), [])  # no credential, no scope
        self.assertEqual(W.accounts({name: "x"}, "gmail", "personal"), [(1, W.DEFAULT_LABELS[gmail])])
        self.assertEqual(
            W.accounts({name: "x", F.ACCOUNT_NAMES[gmail]: "mine"}, "gmail", "personal"), [(1, "mine")]
        )  # an environment label still wins
        self.assertEqual(
            W.accounts({name: "x", F.ACCOUNT_NAMES[gmail]: "a@" + "tgp" + "international.com"}, "gmail", "personal"), []
        )

    def test_a_keyless_calendar_gets_its_label_and_a_grant(self):
        ids = {"FOLLOWUP_GCAL_PERSONAL_CALENDAR_ID": "p", "FOLLOWUP_GCAL_BYTALOS_CALENDAR_ID": "b"}
        keyless = {**ids, "ACTIONS_ID_TOKEN_REQUEST_URL": "https://token.example"}
        label = W.DEFAULT_LABELS[("calendar", "personal", 1)]
        self.assertEqual(W.accounts(ids, "calendar", "personal"), [])  # no key and no job token: no scope
        self.assertEqual(W.accounts(keyless, "calendar", "personal"), [(1, label)])
        self.assertEqual(
            W.accounts({**keyless, F.ACCOUNT_NAMES[("calendar", "personal", 1)]: "mine"}, "calendar", "personal"),
            [(1, "mine")],
        )  # an environment label still wins
        self.assertEqual(W.accounts(keyless, "calendar", "bytalos"), [])  # the Bytalos calendar is no longer read
        grants = {(g.tenant, g.account) for g in W.grants_for(keyless, W.credential_names()) if g.source == "calendar"}
        self.assertEqual(grants, {("personal", label)})


if __name__ == "__main__":
    unittest.main()
