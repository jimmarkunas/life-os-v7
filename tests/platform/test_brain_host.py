"""The link to the V8 brain: who may read which workspace, reads only, and a release that takes only what was reviewed."""

import hashlib
import io
import sys
import unittest
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))

import buzz_release  # noqa: E402
from lifeos.platform import brain_host as B  # noqa: E402
from lifeos.platform.gate import mcp_access  # noqa: E402
from tests.kit import clock  # noqa: E402

NOW = clock.now()


def access(*rows, left=1, revoked=False, tool="brain_find"):
    end = NOW + timedelta(days=left)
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
        self.assertEqual(B.scope("made-up", access(*self.ALL), NOW), {"Personal", "Bytalos", "TGP"})
        self.assertEqual(B.scope("made-up", access(self.ALL[0]), NOW), {"Personal"})
        for held in (
            access(*self.ALL, left=-1),
            access(*self.ALL, revoked=True),
            access(*self.ALL, tool="ask_sources"),
            access(("made-up", "tgp")),
        ):
            self.assertEqual(B.scope("made-up", held, NOW), frozenset())
        self.assertEqual(B.scope("someone-else", access(*self.ALL), NOW), frozenset())

    def test_without_v8_the_tools_say_unavailable(self):
        with self.assertRaises(B.BrainError) as caught:
            B.run("brain_map", {"_client": "claude"}, {})
        self.assertEqual(caught.exception.reason, "source_unavailable")

    def test_the_brain_is_for_jims_three_chats_only_and_each_workspace_is_its_own_grant(self):
        """Jim, Dec 29 2026: Personal, Bytalos and TGP. The right to a workspace is `brain_find` there."""
        held = {
            (g.principal, g.tenant, g.tool) for g in mcp_access.load().grants if g.tool in B.OPS or g.tenant == "tgp"
        }
        chats = ("claude-chat", "chatgpt-chat", "muse-chat")
        self.assertEqual(
            held,
            {(c, "personal", t) for c in chats for t in B.OPS}
            | {(f"{c}-{t}", t, "brain_find") for c in chats for t in ("bytalos", "tgp")},
        )


class Query(unittest.TestCase):
    def test_a_query_may_come_as_json_text_or_as_an_object(self):
        from lifeos.buzz import mcp

        got, (about, params, _) = [], mcp.READ["brain_find"]
        op = {"brain_find": (about, params, lambda relay, comm, a: (got.append(a["query"]), None))}
        who = {"communities": (), "scopes": ("buzz:read",), "client": "made-up"}
        with mock.patch.dict(mcp.READ, op):
            for query in ({"kind": "Task"}, '{"kind": "Task"}'):
                call = {"operation": "brain_find", "arguments": {"query": query}}
                mcp.dispatch(SimpleNamespace(keys={}), "buzz_read", call, who)
        self.assertEqual(got, ['{"kind": "Task"}'] * 2)


class Reads(unittest.TestCase):
    def test_nothing_but_a_read_is_sent(self):
        readers = B.Readers("made-up", None, B.jira_login("https://jira.invalid", "a", "b"), opener=None)
        for call in (
            lambda: readers.notion("/pages", {"made": "up"}),
            lambda: readers.notion("/pages?x=/query", {"made": "up"}),
            lambda: B.plain_reads({"MATCH (n) SET n.x = 1 RETURN n"}),
            lambda: B.plain_reads({"MERGE (n) RETURN n"}),
            lambda: readers.jira("/rest/agile/1.0/board", {}),
            lambda: readers.jira("/rest/api/3/../../x", {}),
        ):
            with self.assertRaises(B.BrainError):
                call()

    def test_a_plain_read_is_let_through(self):
        read = "MATCH (m:WsLoad) WHERE m.ns IN $ns RETURN m.ns AS ns, m.load AS load"
        self.assertEqual(B.plain_reads({read}), {read})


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
