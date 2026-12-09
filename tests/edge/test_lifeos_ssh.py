"""(synthetic) the lifeos-ssh wrapper and the Codex rules file. Jim, Nov 30 2026: a started Codex window reaches the Oracle server
(lifeos-edge-01, opc@lifeos-edge-01) and no other host. Codex prefix rules cannot limit scp to one host, so the wrapper does."""

import json
import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest

MAC = pathlib.Path(__file__).resolve().parents[2] / "lifeos" / "edge" / "agent_start" / "mac"
WRAPPER = MAC / "lifeos-ssh"
RULES = MAC / "lifeos-ssh.rules.tmpl"
CODEX = shutil.which("codex") or str(pathlib.Path.home() / ".local/bin/codex")


class Wrapper(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        # a copy whose ssh and scp are fakes that print their argv, so an allowed call proves what would have run
        for name in ("ssh", "scp"):
            fake = self.tmp / name
            fake.write_text('#!/bin/sh\necho "%s $*"\n' % name)
            fake.chmod(0o755)
        text = (
            WRAPPER.read_text()
            .replace("/usr/bin/ssh", str(self.tmp / "ssh"))
            .replace("/usr/bin/scp", str(self.tmp / "scp"))
        )
        self.script = self.tmp / "lifeos-ssh"
        self.script.write_text(text)

    def run_it(self, *args):
        return subprocess.run(["sh", str(self.script), *args], capture_output=True, text=True, timeout=30)

    def test_both_aliases_are_allowed_for_ssh_and_scp(self):
        for host in ("lifeos-edge-01", "opc@lifeos-edge-01"):
            done = self.run_it("ssh", host, "hostname")
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertIn(f"{host} hostname", done.stdout)
            up = self.run_it("scp", "local.txt", f"{host}:/tmp/x")
            self.assertEqual(up.returncode, 0, up.stderr)
            down = self.run_it("scp", "-r", f"{host}:/tmp/x", ".")
            self.assertEqual(down.returncode, 0, down.stderr)
        self.assertEqual(
            self.run_it("ssh", "lifeos-edge-01", "ls", "-la").returncode, 0
        )  # a dash word in the remote command is fine
        self.assertIn("BatchMode=yes", self.run_it("ssh", "lifeos-edge-01", "id").stdout)

    def test_the_two_harmless_leading_options_agents_write_are_accepted_and_nothing_else(self):
        # Dec 4 2026 `ssh -o BatchMode=yes -o ConnectTimeout=10 opc@lifeos-edge-01 hostname` was refused in a dispatched window
        for lead in (
            ("-o", "BatchMode=yes"),
            ("-o", "ConnectTimeout=5"),
            ("-o", "BatchMode=yes", "-o", "ConnectTimeout=10"),
            ("-oBatchMode=yes",),
        ):
            for host in ("lifeos-edge-01", "opc@lifeos-edge-01"):
                done = self.run_it("ssh", *lead, host, "hostname")
                self.assertEqual(done.returncode, 0, f"{lead}: {done.stderr}")
                self.assertIn(f"{host} hostname", done.stdout)
        up = self.run_it("scp", "-o", "BatchMode=yes", "a.tgz", "opc@lifeos-edge-01:/tmp")
        self.assertEqual(up.returncode, 0, up.stderr)
        for args in (
            ("ssh", "-o", "ProxyCommand=x", "lifeos-edge-01", "id"),
            ("ssh", "-o", "BatchMode=yes", "-o", "ProxyCommand=x", "lifeos-edge-01"),
            ("ssh", "-o", "LocalCommand=x", "lifeos-edge-01"),
            ("ssh", "-o", "ConnectTimeout=10; id", "lifeos-edge-01"),
            ("ssh", "-o", "ConnectTimeout=", "lifeos-edge-01"),
            ("ssh", "-o", "BatchMode=yes", "example.com", "id"),
            ("ssh", "-o", "BatchMode=yes", "lifeos-edge-01", "-o", "ProxyCommand=x"),
            ("ssh", "-o", "BatchMode=yes"),
            ("ssh", "-o"),
            ("ssh", "-oProxyCommand=x", "lifeos-edge-01"),
            ("scp", "-o", "ProxyCommand=x", "a", "lifeos-edge-01:/b"),
            ("scp", "-o", "BatchMode=yes", "a", "example.com:/b"),
        ):
            done = self.run_it(*args)
            self.assertEqual(done.returncode, 2, f"{args}: {done.stdout}{done.stderr}")
            self.assertEqual(done.stdout, "", args)

    def test_the_keepalive_options_the_concord_entry_writes_are_accepted_and_the_wrapper_sets_the_keepalive_itself(
        self,
    ):
        lead = (
            "-o",
            "BatchMode=yes",
            "-o",
            "ConnectTimeout=10",
            "-o",
            "ServerAliveInterval=15",
            "-o",
            "ServerAliveCountMax=2",
        )
        done = self.run_it("ssh", *lead, "opc@lifeos-edge-01", "sudo", "-u", "concord", "env", "HOME=/h", "concord-mcp")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("ServerAliveInterval=15 -o ServerAliveCountMax=2 opc@lifeos-edge-01 sudo -u concord", done.stdout)
        for bad in (
            "ServerAliveInterval=",
            "ServerAliveInterval=1;id",
            "ServerAliveCountMax=1000",
            "ServerAliveInterval=-1",
        ):
            done = self.run_it("ssh", "-o", bad, "opc@lifeos-edge-01", "hostname")
            self.assertEqual((done.returncode, done.stdout), (2, ""), bad)

    def test_the_codex_config_starts_the_concord_server_through_the_concord_wrapper_with_the_five_tools_and_no_bare_ssh(
        self,
    ):
        text = (MAC / "codex-home-config.toml").read_text()
        block = text.split("[mcp_servers.concord-oracle]", 1)[1].split("\n[", 1)[0]
        self.assertIn('command = "/usr/bin/python3"', block)
        self.assertNotIn('command = "ssh"', text)
        self.assertIn('args = ["-I", "__HOME__/.lifeos/bin/lifeos_concord_stdio.py"]', block)
        self.assertIn('enabled_tools = ["start_work", "update_work", "inspect_work", "finish_work"]', block)
        wrapper = (MAC.parents[3] / "tools" / "lifeos_concord_stdio.py").read_text()
        self.assertIn(
            '"opc@lifeos-edge-01", "sudo", "-u", "concord"', wrapper
        )  # the same ssh command, run by absolute path

    def test_the_concord_wrapper_reads_a_codex_chat_id_from_a_calls_meta_in_either_shape_and_never_from_text_that_is_not_an_id(
        self,
    ):
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "concord_stdio", MAC.parents[3] / "tools" / "lifeos_concord_stdio.py"
        )
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        chat = "11111111-2222-4333-8444-555555555555"
        self.assertEqual(mod.thread_in({"x-codex-turn-metadata": {"thread_id": chat, "turn_id": "t"}}), chat)
        self.assertEqual(mod.thread_in({"x-codex-turn-metadata": json.dumps({"threadId": chat})}), chat)
        self.assertEqual(mod.thread_in({"a": {"b": {"session_id": chat}}}), chat)
        for none in (None, {}, {"thread_id": "not-an-id"}, {"turn_id": chat}, "text", {"x": "{broken"}):
            self.assertEqual(mod.thread_in(none), "", none)

    def test_every_other_host_is_refused_and_nothing_runs(self):
        for args in (
            ("ssh", "example.com"),
            ("ssh", "root@lifeos-edge-01"),
            ("ssh", "lifeos-edge-01.evil.com"),
            ("ssh", "-o", "ProxyCommand=x", "lifeos-edge-01"),
            ("ssh", "-J", "evil", "lifeos-edge-01"),
            ("ssh", "lifeos-edge-01", "-o", "ProxyCommand=x"),
            ("ssh", "lifeos-edge-01", "-oProxyCommand=x", "id"),
            ("ssh", "opc@lifeos-edge-01", "-J", "evil"),
            ("ssh", "-o", "BatchMode=yes", "opc@lifeos-edge-01", "-o", "ProxyCommand=x"),
            ("ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "lifeos-edge-01", "-J", "evil"),
            ("ssh", "-o", "ProxyCommand=x", "opc@lifeos-edge-01", "hostname"),
            ("ssh", "-o", "BatchMode=yes", "example.com", "hostname"),
            ("scp", "a", "example.com:/b"),
            ("scp", "example.com:/b", "a"),
            ("scp", "a", "lifeos-edge-01:/b", "example.com:/c"),
            ("scp", "-o", "ProxyCommand=x", "a", "lifeos-edge-01:/b"),
            ("scp", "-3", "a", "lifeos-edge-01:/b"),
            ("scp", "a", "b"),
            ("scp", "./a:b", "lifeos-edge-01:/c"),
            ("sftp", "lifeos-edge-01"),
            ("bash", "-c", "id"),
            ("ssh",),
            (),
        ):
            done = self.run_it(*args)
            self.assertEqual(done.returncode, 2, f"{args}: {done.stdout}{done.stderr}")
            self.assertEqual(done.stdout, "", args)

    def test_start_agent_gives_codex_the_zdotdir_and_the_shim_first_on_path(self):
        text = (MAC / "start-agent").read_text()
        self.assertIn("ZDOTDIR='$STATE/codex-home/zdot'", text)
        self.assertIn("PATH='$STATE/codex-home/shim'", text)

    def test_the_wrapper_adds_no_key_identity_or_config(self):
        text = WRAPPER.read_text()
        for bad in (" -i ", "IdentityFile", " -F ", "ProxyCommand=", "StrictHostKeyChecking", "LIFEOS_SSH"):
            self.assertNotIn(bad, text.replace("ProxyCommand=x", ""))


@unittest.skipUnless(os.path.exists(CODEX), "codex CLI not installed here")
class Rules(unittest.TestCase):
    def check(self, *command):
        rules = pathlib.Path(tempfile.mkdtemp()) / "lifeos-ssh.rules"
        rules.write_text(RULES.read_text().replace("__HOME__", "/Users/x"))
        done = subprocess.run(
            [CODEX, "execpolicy", "check", "--rules", str(rules), "--", *command],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout).get("decision") == "allow"

    def test_only_the_two_aliases_and_the_wrapper_are_allowed_outside_the_sandbox(self):
        self.assertTrue(self.check("ssh", "lifeos-edge-01", "hostname"))
        self.assertTrue(self.check("ssh", "opc@lifeos-edge-01", "hostname"))
        self.assertTrue(
            self.check("ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "opc@lifeos-edge-01", "hostname")
        )
        self.assertTrue(self.check("ssh", "-o", "ConnectTimeout=5", "lifeos-edge-01", "hostname"))
        self.assertTrue(self.check("/Users/x/.lifeos/bin/lifeos-ssh", "scp", "a", "lifeos-edge-01:/b"))
        for command in (
            ("ssh", "example.com"),
            ("ssh", "-o", "ProxyCommand=x", "lifeos-edge-01"),
            ("ssh", "lifeos-edge-01", "-o", "ProxyCommand=x"),
            ("ssh", "opc@lifeos-edge-01", "-J", "evil"),
            ("scp", "a", "example.com:/b"),
            ("scp", "a", "lifeos-edge-01:/b"),
            ("curl", "https://example.com"),
            ("sudo", "id"),
            ("rm", "-rf", "/"),
            ("chmod", "777", "x"),
            ("chown", "x", "y"),
        ):
            self.assertFalse(self.check(*command), command)

    def test_the_rules_file_names_no_other_host_and_no_wide_prefix(self):
        text = RULES.read_text()
        rules = [line for line in text.splitlines() if line.startswith("prefix_rule")]
        self.assertEqual(len(rules), 9)
        for line in rules[:3] + rules[5:7]:
            self.assertIn('decision = "allow"', line)
        for line in rules[3:5] + rules[7:]:
            self.assertIn('decision = "forbidden"', line)
        for bad in ("danger-full-access", "sudo", "curl", '["ssh"]', '["scp"'):
            self.assertNotIn(bad, text)


if __name__ == "__main__":
    unittest.main()
