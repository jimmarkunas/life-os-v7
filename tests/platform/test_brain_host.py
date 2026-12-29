"""The link to the V8 brain: who may read which workspace, reads only, and a release that takes only what was reviewed."""

import hashlib
import io
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))

import buzz_release  # noqa: E402
from lifeos.platform import brain_host as B  # noqa: E402


def access(*rows, left=1, revoked=False, tool="brain_find"):
    end = datetime.now(timezone.utc) + timedelta(days=left)
    return lambda: SimpleNamespace(
        clients=({"id": "made-up", "transport": "http", "facts": {"credential": "made-up"}},),
        grants=[
            SimpleNamespace(
                principal=p, tenant=t, tool=tool, revoked=revoked, pages=None, actions=("read",), expires=end
            )
            for p, t in rows
        ],
    )


class Scope(unittest.TestCase):
    ALL = (("made-up", "personal"), ("made-up-bytalos", "bytalos"), ("made-up-tgp", "tgp"))

    def test_each_workspace_needs_its_own_live_grant(self):
        self.assertEqual(B.scope("made-up", access(*self.ALL)), {"Personal", "Bytalos", "TGP"})
        self.assertEqual(B.scope("made-up", access(self.ALL[0])), {"Personal"})
        for held in (
            access(*self.ALL, left=-1),
            access(*self.ALL, revoked=True),
            access(*self.ALL, tool="ask_sources"),
            access(("made-up", "tgp")),
        ):
            self.assertEqual(B.scope("made-up", held), frozenset())
        self.assertEqual(B.scope("someone-else", access(*self.ALL)), frozenset())

    def test_without_v8_the_tools_say_unavailable(self):
        with self.assertRaises(B.BrainError) as caught:
            B.run("brain_map", {"_client": "claude"}, {})
        self.assertEqual(caught.exception.reason, "source_unavailable")


class Reads(unittest.TestCase):
    def test_nothing_but_a_read_is_sent(self):
        readers = B.Readers("made-up", None, B.jira_login("https://jira.invalid", "a", "b"), opener=None)
        for call in (
            lambda: readers.notion("/pages", {"made": "up"}),
            lambda: readers.jira("/rest/agile/1.0/board", {}),
            lambda: readers.jira("/rest/api/3/../../x", {}),
        ):
            with self.assertRaises(B.BrainError):
                call()


class Pin(unittest.TestCase):
    def test_a_changed_file_or_a_strange_path_stops_the_release(self):
        good, commit = b"made up", "a" * 40
        pin = f"# note\n{commit}\n{hashlib.sha256(good).hexdigest()}  brain/graph.py\n"
        self.assertEqual(buzz_release.v8_read(pin, "brain/graph.py", lambda *a, **k: io.BytesIO(good)), good)
        with self.assertRaisesRegex(SystemExit, "v8_hash_mismatch"):
            buzz_release.v8_read(pin, "brain/graph.py", lambda *a, **k: io.BytesIO(good + b"!"))
        with self.assertRaisesRegex(SystemExit, "v8_pin_malformed"):
            buzz_release.v8_files(pin.replace("brain/graph.py", "../bin/x"))


if __name__ == "__main__":
    unittest.main()
