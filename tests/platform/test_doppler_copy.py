"""The one-time Doppler copy with fake `doppler` and `ssh` programs and made-up values."""

import io
import json
import os
import shutil
import stat
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from lifeos.platform import doppler_copy as D

VALUES = {"PLAID_CLIENT_ID": "1a2b3c4d" * 3, "PLAID_PRODUCTION_SECRET": "9f8e7d6c5b" * 3}
FAKE_DOPPLER = """#!/usr/bin/env python3
import json, os, sys
open(os.environ["FAKE_ARGV"], "a").write(json.dumps(["doppler"] + sys.argv[1:]) + "\\n")
values = json.load(open(os.environ["FAKE_VALUES"]))
name = sys.argv[3]
if os.environ.get("FAKE_HANG"):
    import time; time.sleep(30)
if name in values and not values[name]:
    sys.exit(0)  # the real case: Doppler succeeds with an empty value
if name not in values:
    sys.stderr.write("could not find " + name + " " + "LEAK"); sys.exit(1)
print(values[name])
"""
FAKE_SSH = """#!/usr/bin/env python3
import json, os, sys, uuid
open(os.environ["FAKE_ARGV"], "a").write(json.dumps(["ssh"] + sys.argv[1:]) + "\\n")
name = sys.argv[-1].split()[-1]
value = sys.stdin.read()
store = os.environ["FAKE_STORE"]
data = json.load(open(store))
if name in data:
    print(name + " exists")
elif not value.strip():
    print(name + " failed")
else:
    data[name] = value.strip(); json.dump(data, open(store, "w")); print(name + " " + str(uuid.uuid4()) + " ok")
"""


class Copy(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        (self.tmp / "bin").mkdir()
        for name, body in (("doppler", FAKE_DOPPLER), ("ssh", FAKE_SSH)):
            (self.tmp / "bin" / name).write_text(body)
            (self.tmp / "bin" / name).chmod(stat.S_IRWXU)
        (self.tmp / "store.json").write_text("{}")
        self.values(VALUES)
        env = {
            "PATH": f"{self.tmp / 'bin'}:{os.environ['PATH']}",
            "FAKE_ARGV": str(self.tmp / "argv.log"),
            "FAKE_VALUES": str(self.tmp / "values.json"),
            "FAKE_STORE": str(self.tmp / "store.json"),
        }
        saved = {k: os.environ.get(k) for k in env}
        os.environ.update(env)
        self.addCleanup(
            lambda: [os.environ.pop(k) if v is None else os.environ.__setitem__(k, v) for k, v in saved.items()]
        )

    def values(self, data):
        (self.tmp / "values.json").write_text(json.dumps(data))

    def run_copy(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = D.main(["--project", "proj-x", "--config", "cfg-x"])
        return code, out.getvalue(), err.getvalue()

    def stored(self):
        return json.loads((self.tmp / "store.json").read_text())

    def seen(self):
        return (self.tmp / "argv.log").read_text() if (self.tmp / "argv.log").exists() else ""

    def test_only_the_two_names_are_copied_and_no_value_shows_anywhere(self):
        code, out, err = self.run_copy()
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines(), ["PLAID_CLIENT_ID stored", "PLAID_PRODUCTION_SECRET stored"])
        self.assertEqual(
            self.stored(),
            {
                "plaid_client_id": VALUES["PLAID_CLIENT_ID"],
                "plaid_production_secret": VALUES["PLAID_PRODUCTION_SECRET"],
            },
        )
        for value in VALUES.values():
            self.assertNotIn(value, out + err + self.seen())  # not on screen, not in any argument
        self.assertEqual(sum(1 for line in self.seen().splitlines() if line.startswith('["doppler"')), 2)
        for line in self.seen().splitlines():
            args = json.loads(line)
            if args[0] == "doppler":
                self.assertEqual(args[1:3], ["secrets", "get"])
                self.assertIn(args[3], VALUES)
            else:
                self.assertIn(
                    args[-1],
                    (
                        "sudo /opt/lifeos-buzz-mcp/current/bin/store-credential import plaid_client_id",
                        "sudo /opt/lifeos-buzz-mcp/current/bin/store-credential import plaid_production_secret",
                    ),
                )
        for path in self.tmp.rglob("*"):
            if path.is_file() and path.name not in ("store.json", "values.json") and path.parent.name != "bin":
                for value in VALUES.values():
                    self.assertNotIn(value, path.read_text())  # no value in any file this program left

    def test_a_second_run_changes_nothing(self):
        self.run_copy()
        before = self.stored()
        code, out, _ = self.run_copy()
        self.assertEqual(out.splitlines(), ["PLAID_CLIENT_ID already_stored", "PLAID_PRODUCTION_SECRET already_stored"])
        self.assertNotEqual(code, 0)
        self.assertEqual(self.stored(), before)

    def test_a_missing_name_stops_with_a_plain_word_and_stores_nothing_and_leaks_nothing(self):
        self.values({"PLAID_PRODUCTION_SECRET": VALUES["PLAID_PRODUCTION_SECRET"]})
        code, out, err = self.run_copy()
        self.assertEqual((code, out.strip()), (1, "PLAID_CLIENT_ID missing"))  # stops before the second name
        self.assertEqual(self.stored(), {})
        self.assertNotIn("LEAK", out + err)  # the Doppler CLI's own error text is never shown
        self.assertNotIn(VALUES["PLAID_PRODUCTION_SECRET"], out + err + self.seen())

    def test_an_empty_value_in_doppler_is_missing_and_ssh_is_never_started(self):
        self.values({"PLAID_CLIENT_ID": "", "PLAID_PRODUCTION_SECRET": VALUES["PLAID_PRODUCTION_SECRET"]})
        code, out, _ = self.run_copy()
        self.assertEqual((code, out.strip()), (1, "PLAID_CLIENT_ID missing"))
        self.assertEqual(self.stored(), {})
        self.assertNotIn('["ssh"', self.seen())

    def test_ssh_gets_the_host_after_a_double_dash_and_a_hang_ends_as_failed(self):
        self.run_copy()
        ssh = [json.loads(x) for x in self.seen().splitlines() if x.startswith('["ssh"')]
        self.assertTrue(all(a[1] == "--" and a[2] == "opc@lifeos-edge-01" for a in ssh))
        old, D.TIMEOUT = D.TIMEOUT, 0.5
        os.environ["FAKE_HANG"] = "1"
        self.addCleanup(os.environ.pop, "FAKE_HANG", None)
        try:
            code, out, _ = self.run_copy()
        finally:
            D.TIMEOUT = old
        self.assertEqual((code, out.strip()), (1, "PLAID_CLIENT_ID failed"))


if __name__ == "__main__":
    unittest.main()
