"""deploy/buzz-mcp/store-credential with a fake bws."""

import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from lifeos.buzz import nip98

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "deploy/buzz-mcp/store-credential"
FAKE_BWS = r'''#!/usr/bin/env python3
import json, os, sys, uuid
state_file, log = os.environ["FAKE_STATE"], os.environ["FAKE_LOG"]
state = json.load(open(state_file))
args = sys.argv[1:]
open(log, "a").write(json.dumps(args) + "\n")
if os.environ.get("BWS_ACCESS_TOKEN") != "synthetic-token": sys.exit(9)
if args[:2] == ["project", "list"]:
    print(json.dumps(state["projects"]))
elif args[:2] == ["secret", "list"]:
    print(json.dumps([{"key": k, "value": "x"} for k in state["secrets"].values()]))
elif args[:2] == ["secret", "create"]:
    if state.get("no_write"): sys.exit(1)
    ident = str(uuid.uuid4()); state["secrets"][ident] = args[2]; json.dump(state, open(state_file, "w")); print(json.dumps({"id": ident, "key": args[2]}))
elif args[:2] == ["secret", "delete"]:
    state["secrets"].pop(args[2], None); json.dump(state, open(state_file, "w"))
'''


class StoreCredential(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        (self.tmp / "bin").mkdir()
        (self.tmp / "bin/bws").write_text(FAKE_BWS)
        (self.tmp / "bin/bws").chmod(0o755)
        (self.tmp / "env").write_text("export BWS_ACCESS_TOKEN='synthetic-token'\n")
        self.state(
            projects=[{"id": "proj-1", "name": "LIFE OS EDGE/OPENCLAW"}, {"id": "proj-2", "name": "other"}], secrets={}
        )

    def state(self, **over):
        path = self.tmp / "state.json"
        data = json.loads(path.read_text()) if path.exists() else {}
        data.update(over)
        path.write_text(json.dumps(data))

    def run_script(self, *args, env_file=True, stdin_text=None):
        env = {
            **os.environ,
            "PATH": f"{self.tmp / 'bin'}:{os.environ['PATH']}",
            "FAKE_STATE": str(self.tmp / "state.json"),
            "FAKE_LOG": str(self.tmp / "argv.log"),
            "STORE_CREDENTIALS_ENV": str(self.tmp / "env") if env_file else str(self.tmp / "missing"),
            "STORE_CREDENTIALS_USER": "root-is-not-used-here",
        }
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            capture_output=True,
            text=True,
            env=env,
            cwd=self.tmp,
            input=stdin_text,
        )

    def created_values(self):
        lines = (
            [json.loads(x) for x in (self.tmp / "argv.log").read_text().splitlines()]
            if (self.tmp / "argv.log").exists()
            else []
        )
        return {a[2]: a[3] for a in lines if a[:2] == ["secret", "create"]}

    def test_an_imported_google_refresh_token_comes_from_stdin_is_stored_alone_once_and_never_printed(self):
        """the consent tool's JSON goes in on stdin; only the refresh token is stored; a second import is `exists`."""
        doc = json.dumps({"client_id": "cid-xxxx", "client_secret": "csecret-yyyy", "refresh_token": "rtoken-zzzz"})
        done = self.run_script("import", "google_rw_personal_refresh", stdin_text=doc + "\n")
        self.assertRegex(done.stdout.strip(), r"^google_rw_personal_refresh [0-9a-f-]{36} ok$")
        self.assertEqual(self.created_values(), {"lifeos/edge/GOOGLE_RW_PERSONAL_REFRESH": "rtoken-zzzz"})
        for secret in ("cid-xxxx", "csecret-yyyy", "rtoken-zzzz"):
            self.assertNotIn(secret, done.stdout + done.stderr)
        again = self.run_script("import", "google_rw_personal_refresh", stdin_text=doc)
        self.assertEqual(again.stdout.strip(), "google_rw_personal_refresh exists")
        self.assertEqual(len(self.created_values()), 1)  # never overwritten

    def test_the_council_auditor_bearer_is_imported_from_stdin_once_and_never_printed_and_a_wrong_shape_stores_nothing(
        self,
    ):
        token = "lm1.council-auditor." + "a" * 43
        for bad in ("lm1.codex." + "a" * 43, "lm1.council-auditor.short", "not a token", token + "x"):
            done = self.run_script("import", "council-auditor", stdin_text=bad)
            self.assertEqual(done.stdout.strip(), "council-auditor failed", bad)
        self.assertEqual(self.created_values(), {})
        done = self.run_script("import", "council-auditor", stdin_text=token + "\n")
        self.assertRegex(done.stdout.strip(), r"^council-auditor [0-9a-f-]{36} ok$")
        self.assertEqual(self.created_values(), {"lifeos/edge/LIFEOS_MCP_COUNCIL_AUDITOR": token})
        self.assertNotIn(token, done.stdout + done.stderr)
        again = self.run_script("import", "council-auditor", stdin_text=token)
        self.assertEqual(again.stdout.strip(), "council-auditor exists")
        self.assertEqual(len(self.created_values()), 1)

    def test_the_web_claude_code_bearer_is_imported_from_stdin_once_and_never_printed(self):
        token = "lm1.claude-code-web." + "b" * 43
        for bad in ("lm1.council-auditor." + "b" * 43, "lm1.claude-code-web.short", token + "x"):
            done = self.run_script("import", "claude-code-web", stdin_text=bad)
            self.assertEqual(done.stdout.strip(), "claude-code-web failed", bad)
        self.assertEqual(self.created_values(), {})
        done = self.run_script("import", "claude-code-web", stdin_text=token + "\n")
        self.assertRegex(done.stdout.strip(), r"^claude-code-web [0-9a-f-]{36} ok$")
        self.assertEqual(self.created_values(), {"lifeos/edge/LIFEOS_MCP_CLAUDE_CODE_WEB": token})
        self.assertNotIn(token, done.stdout + done.stderr)
        self.assertEqual(
            self.run_script("import", "claude-code-web", stdin_text=token).stdout.strip(), "claude-code-web exists"
        )

    def test_the_fidelity_access_token_comes_from_stdin_is_stored_alone_once_and_never_printed(self):
        token = "access-production-" + "1a2b3c4d-" * 4 + "0000"
        for bad in ("access-sandbox-" + "a" * 36, "access-production-", "x", token + "\nsecond"):
            done = self.run_script("import", "plaid_fidelity_access_token", stdin_text=bad)
            self.assertEqual(done.stdout.strip(), "plaid_fidelity_access_token failed", bad)
        self.assertEqual(self.created_values(), {})
        done = self.run_script("import", "plaid_fidelity_access_token", stdin_text=token + "\n")
        self.assertRegex(done.stdout.strip(), r"^plaid_fidelity_access_token [0-9a-f-]{36} ok$")
        self.assertEqual(self.created_values(), {"lifeos/edge/PLAID_FIDELITY_ACCESS_TOKEN": token})
        self.assertNotIn(token, done.stdout + done.stderr)
        self.assertEqual(
            self.run_script("import", "plaid_fidelity_access_token", stdin_text=token).stdout.strip(),
            "plaid_fidelity_access_token exists",
        )
        self.assertEqual(len(self.created_values()), 1)  # never overwritten
        for other in ("PLAID_CLIENT_ID", "PLAID_FIDELITY_ACCESS_TOKEN", "plaid_other"):
            self.assertEqual(self.run_script("import", other, stdin_text=token).stdout.strip(), f"{other} failed")
        self.assertEqual(
            self.run_script("PLAID_FIDELITY_ACCESS_TOKEN").stdout.strip(), "PLAID_FIDELITY_ACCESS_TOKEN failed"
        )

    def test_the_two_plaid_keys_come_from_stdin_are_shape_checked_stored_once_and_never_printed(self):
        good = {"plaid_client_id": "1a2b3c4d" * 3, "plaid_production_secret": "9f8e7d6c5b" * 3}
        for name, value in good.items():
            for bad in (
                "",
                "x",
                value[:-1],
                value + "0",
                value.upper(),
                value + "\nsecond",
                "access-production-" + "a" * 30,
            ):
                done = self.run_script("import", name, stdin_text=bad)
                self.assertEqual(done.stdout.strip(), f"{name} failed", bad)
        self.assertEqual(self.created_values(), {})
        for name, value in good.items():
            done = self.run_script("import", name, stdin_text=value + "\n")
            self.assertRegex(done.stdout.strip(), rf"^{name} [0-9a-f-]{{36}} ok$")
            self.assertNotIn(value, done.stdout + done.stderr)
            again = self.run_script("import", name, stdin_text=value)
            self.assertEqual(again.stdout.strip(), f"{name} exists")
        self.assertEqual(
            self.created_values(),
            {
                "lifeos/edge/PLAID_CLIENT_ID": good["plaid_client_id"],
                "lifeos/edge/PLAID_PRODUCTION_SECRET": good["plaid_production_secret"],
            },
        )  # once each, never overwritten
        # a key of one shape is not accepted under the other name
        self.assertEqual(
            self.run_script("import", "plaid_client_id", stdin_text=good["plaid_production_secret"]).stdout.strip(),
            "plaid_client_id exists",
        )

    def test_an_import_refuses_an_unlisted_name_and_a_wrong_shape_and_stores_nothing(self):
        good = json.dumps({"client_id": "a", "client_secret": "b", "refresh_token": "c"})
        for args, text in (
            (("import", "google_read_client_id"), good),
            (("import", "GOOGLE_RW_PERSONAL_REFRESH"), good),
            (("import", "google_rw_bytalos_refresh"), "not json"),
            (("import", "google_rw_bytalos_refresh"), json.dumps({"refresh_token": "c"})),
            (
                ("import", "google_rw_bytalos_refresh"),
                json.dumps({"client_id": "a", "client_secret": "b", "refresh_token": ""}),
            ),
            (
                ("import", "google_rw_bytalos_refresh"),
                json.dumps({"client_id": "a", "client_secret": "b", "refresh_token": "c", "x": "y"}),
            ),
        ):
            done = self.run_script(*args, stdin_text=text)
            self.assertEqual(done.stdout.strip(), f"{args[1]} failed", (args, text))
        self.assertEqual(self.created_values(), {})
        self.assertEqual(self.run_script("import", stdin_text=good).returncode, 64)  # no name

    def test_check_proves_write_with_a_synthetic_probe_that_is_deleted_again(self):
        done = self.run_script("check")
        self.assertEqual((done.stdout.strip(), done.returncode), ("check write_ok", 0))
        self.assertEqual(json.loads((self.tmp / "state.json").read_text())["secrets"], {})  # the probe is gone
        self.assertTrue(all(k.startswith("LIFEOS_STORE_PROBE_") for k in self.created_values()))

    def test_a_key_is_generated_valid_stored_once_and_only_its_public_key_is_printed(self):
        names = ["BUZZ_SELFHOST_OWNER_KEY", "BUZZ_SELFHOST_AGENT_CLAUDE"]
        done = self.run_script(*names)
        lines = done.stdout.splitlines()
        values = self.created_values()
        self.assertEqual(sorted(values), sorted("lifeos/edge/" + n for n in names))
        for name, line in zip(names, lines):
            value = values["lifeos/edge/" + name]
            self.assertTrue(
                re.fullmatch(r"[0-9a-f]{64}", value) and 0 < int(value, 16) < nip98.N
            )  # a valid secp256k1 secret
            self.assertRegex(line, rf"^{name} [0-9a-f-]{{36}} ok pubkey={nip98.pubkey(bytes.fromhex(value))}$")
            self.assertNotIn(value, done.stdout + done.stderr)
            self.assertNotIn(
                value,
                "".join(
                    p.read_text(errors="replace")
                    for p in self.tmp.rglob("*")
                    if p.is_file() and p.name not in ("argv.log", "state.json")
                ),
            )  # nowhere else
        self.assertNotEqual(
            values["lifeos/edge/BUZZ_SELFHOST_OWNER_KEY"], values["lifeos/edge/BUZZ_SELFHOST_AGENT_CLAUDE"]
        )

    def test_the_events_sealing_key_is_generated_stored_once_and_nothing_is_printed_but_ok(self):
        """BUZZ_EVENTS_KEY is a sealing key (64 hex, at least the 32 characters buzz_events requires), not an identity."""
        done = self.run_script("BUZZ_EVENTS_KEY")
        value = self.created_values()["lifeos/edge/BUZZ_EVENTS_KEY"]
        self.assertRegex(value, r"[0-9a-f]{64}")
        self.assertRegex(done.stdout.strip(), r"^BUZZ_EVENTS_KEY [0-9a-f-]{36} ok$")
        self.assertNotIn(value, done.stdout + done.stderr)

    def test_the_muse_bearer_credential_is_stored_whole_once_and_only_the_hash_of_its_secret_is_printed(self):
        """lifeos/edge/LIFEOS_MCP_MUSE holds lm1.muse.<secret>"""
        import hashlib

        done = self.run_script("LIFEOS_MCP_MUSE")
        value = self.created_values()["lifeos/edge/LIFEOS_MCP_MUSE"]
        self.assertRegex(value, r"^lm1\.muse\.[A-Za-z0-9_-]{43}$")
        secret = value.split(".")[2]
        self.assertRegex(
            done.stdout.strip(),
            rf"^LIFEOS_MCP_MUSE [0-9a-f-]{{36}} ok sha256={hashlib.sha256(secret.encode()).hexdigest()}$",
        )
        self.assertNotIn(secret, done.stdout + done.stderr)
        before = dict(self.created_values())
        self.assertEqual(
            self.run_script("LIFEOS_MCP_MUSE").stdout.strip(), "LIFEOS_MCP_MUSE exists"
        )  # never regenerated
        self.assertEqual(self.created_values(), before)

    def test_an_existing_name_is_never_overwritten_and_an_unknown_name_is_refused(self):
        self.run_script("BUZZ_SELFHOST_OWNER_KEY")
        before = dict(self.created_values())
        done = self.run_script("BUZZ_SELFHOST_OWNER_KEY", "NOTION_API_TOKEN", "BUZZ_SELFHOST_RELAY_KEY")
        self.assertEqual(done.stdout.splitlines()[:2], ["BUZZ_SELFHOST_OWNER_KEY exists", "NOTION_API_TOKEN failed"])
        self.assertRegex(done.stdout.splitlines()[2], r"^BUZZ_SELFHOST_RELAY_KEY .* ok pubkey=")
        self.assertEqual(
            self.created_values()["lifeos/edge/BUZZ_SELFHOST_OWNER_KEY"], before["lifeos/edge/BUZZ_SELFHOST_OWNER_KEY"]
        )  # the owner key was not regenerated

    def test_missing_write_project_or_vault_say_so_and_create_nothing(self):
        self.state(no_write=True)
        self.assertEqual(self.run_script("check").stdout.strip(), "check no_write")
        self.assertEqual(self.run_script("BUZZ_SELFHOST_OWNER_KEY").stdout.strip(), "BUZZ_SELFHOST_OWNER_KEY failed")
        self.state(no_write=False, projects=[{"id": "proj-2", "name": "other"}])
        self.assertEqual(self.run_script("check").stdout.strip(), "check no_project")
        self.assertEqual(self.run_script("check", env_file=False).stdout.strip(), "check no_vault")
        self.assertEqual(self.run_script().returncode, 64)

    def test_the_closed_list_holds_relay_keys_only_and_the_script_is_executable(self):
        text = SCRIPT.read_text()
        names = re.search(r"NAMES = \((.*?)\)", text, re.S).group(1)
        self.assertEqual(
            re.findall(r'"(\w+)"', names),
            [
                "BUZZ_SELFHOST_OWNER_KEY",
                "BUZZ_SELFHOST_RELAY_KEY",
                "BUZZ_SELFHOST_AGENT_HERMES_DEVELOPER",
                "BUZZ_SELFHOST_AGENT_CLAUDE",
                "BUZZ_SELFHOST_AGENT_CHATGPT",
                "BUZZ_KEY_MUSE_LIFE_OS",
                "LIFEOS_MCP_MUSE",
                "LIFEOS_MCP_JIRA_CAPTURE",
                "BUZZ_KEY_DUET_LIFE_OS",
                "BUZZ_KEY_DUET_BYTALOS",
                "BUZZ_SELFHOST_AGENT_DUET",
                "BUZZ_SELFHOST_AGENT_OPENCLAW",
                "BUZZ_SELFHOST_AGENT_CLAUDE_CODE",
                "BUZZ_SELFHOST_AGENT_CODEX",
                "BUZZ_EVENTS_KEY",
                "BUZZ_SELFHOST_AGENT_MUSE",
            ],
        )
        self.assertEqual(stat.S_IMODE(SCRIPT.stat().st_mode) & 0o111, 0o111)


if __name__ == "__main__":
    unittest.main()
