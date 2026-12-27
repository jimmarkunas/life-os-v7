"""Oracle's fit1 verb from V7's side: the synthetic fixture stage, its negative probes and the socket timeout.

`Oracle` stands in for the fit1 endpoint (edge.exchange): it answers every frame with the contracted reply in
tests/lean/data/oracle_fit_reply.json, echoing the frame's hash and nonce, and refuses a replayed nonce.
"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from lifeos.jobs.fit import edge
from tests.lean import example, make, rows

HOST = "oracle.example"
ENV = {"IMESSAGE_ALERTS_HOST": HOST, "FIT_EDGE_MODE": "A"}
NEGATIVE = {**ENV, "FIT_EDGE_MODE": "negative"}
REQUEST = example("fit_examples", "request")


def body(frame):
    try:
        return json.loads(frame.split(b"\n", 1)[1])
    except (IndexError, ValueError):
        return {"request": {}, "nonce": ""}


def reply(frame, **over):
    sent = body(frame)
    out = {**make("oracle_fit_reply"), "request_hash": edge.digest(sent["request"]), "nonce": sent["nonce"]}
    return json.dumps({**out, **over}).encode()


def refusal(reason="NOT_ALLOWLISTED", status="REFUSED"):
    return {"status": status, "reason": reason, "judgment_raw": None, "receipt": None}


class Oracle:
    """`answer(frame)` -> raw bytes, or a dict laid over the contracted reply, or it raises; without one a replayed
    nonce is refused. `frames` is every frame sent.
    """

    def __init__(self, answer=None):
        self.answer, self.frames, self.nonces = answer, [], set()

    def __call__(self, host, data, **kw):
        self.frames.append(data)
        if self.answer is None:
            nonce = body(data).get("nonce")
            replayed, _ = nonce in self.nonces, self.nonces.add(nonce)
            return reply(data, **refusal("NONCE_REPLAYED")) if replayed else reply(data)
        got = self.answer(data)
        return got if isinstance(got, bytes) else reply(data, **got)

    @property
    def titles(self):
        return [body(f)["request"]["title"] for f in self.frames]


class Fixture(unittest.TestCase):
    def manifest(self, sha=None):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "fixtures.json"
        entry = {"id": "A", "request": REQUEST, "request_sha256": sha or edge.digest(REQUEST)}
        path.write_text(json.dumps({"fixtures": [entry]}))
        return path

    def test_a_fixture_run_is_one_invocation_then_a_replay_that_must_be_refused(self):
        oracle = Oracle()
        out = edge.run(0, False, ENV, oracle, self.manifest())
        self.assertEqual((out["status"], out["failed"], len(oracle.frames)), ("OK", 0, 2))
        self.assertEqual(oracle.frames[0], oracle.frames[1])  # the replay is the same frame, same nonce
        want = {
            "provider": "openai",
            "model": "gpt-6-luna",
            "fallback": False,
            "agent": "fit",
            "usage": make("oracle_fit_reply")["receipt"]["usage"],
            "cost": "unavailable",
            "score": 90,
            "decision": "Go",
            "confidence": "high",
            "nonce_correlated": True,
            "replay_refused": True,
            "runs_today": 6,
            "limit": 20,
            "run_ids": ["run-12345678"],
            "request_hash": edge.digest(REQUEST)[:8],
        }
        self.assertEqual({key: out[key] for key in want}, want)

    def test_a_replay_the_server_accepts_is_a_failure_that_names_it(self):
        out = edge.run(0, False, ENV, Oracle(lambda frame: {}), self.manifest())
        self.assertEqual((out["status"], out["failed"]), ("FIT_EDGE_REPLAY_ACCEPTED", 1))

    def test_nothing_leaves_v7_without_a_matching_manifest_entry(self):
        def check(label, environ, path, status):
            oracle = Oracle()
            self.assertEqual(edge.run(0, False, environ, oracle, path)["status"], status)
            self.assertEqual(oracle.frames, [])

        rows(
            self,
            [
                ("missing file", ENV, Path("/nonexistent/fixtures.json"), "FIT_EDGE_FIXTURE_MISSING"),
                ("unknown label", {**ENV, "FIT_EDGE_MODE": "Z"}, self.manifest(), "FIT_EDGE_FIXTURE_MISSING"),
                ("modified fixture", ENV, self.manifest(sha="0" * 64), "FIT_EDGE_FIXTURE_HASH"),
                ("no host", {"FIT_EDGE_MODE": "A"}, self.manifest(), "FIT_EDGE_NOT_CONFIGURED"),
                ("no mode", {"IMESSAGE_ALERTS_HOST": HOST}, self.manifest(), "FIT_EDGE_NOT_CONFIGURED"),
            ],
            check,
        )

    def test_an_ok_reply_odd_bytes_or_a_hang_to_a_probe_is_a_failure(self):
        def hang(frame):
            raise edge.EdgeError("FIT_EDGE_TIMEOUT")

        def check(label, answer, counted):
            out = edge.run(0, False, NEGATIVE, Oracle(answer), self.manifest())
            self.assertEqual((out["status"], out[counted], out["failed"]), ("FIT_EDGE_PROBE_FAILED", 5, 1))

        rows(
            self,
            [
                ("ok reply", lambda frame: {}, "unexpected_reply"),
                ("odd bytes", lambda frame: b"something", "unexpected_reply"),
                ("not an object", lambda frame: b"[]", "unexpected_reply"),
                ("hang", hang, "hung"),
            ],
            check,
        )

    def test_only_a_close_or_a_small_refusal_object_counts_as_refused(self):
        oversized = b'{"status":"REFUSED","pad":"' + b"x" * 5000 + b'"}'
        table = [(b"[]", False), (b'"REFUSED"', False), (b"null", False), (oversized, False)]
        table += [(b"", True), (b'{"status":"REFUSED"}', True)]
        rows(self, table, lambda raw, want: self.assertEqual(bool(edge.refused(raw)), want))


class Transport(unittest.TestCase):
    def test_a_hung_server_is_a_fixed_timeout_code(self):
        class Hung:
            """A server that accepts the request and never answers."""

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def settimeout(self, seconds):
                self.wait = seconds

            def sendall(self, data):
                pass

            def recv(self, size):
                raise TimeoutError

        with mock.patch.object(edge.socket, "create_connection", lambda address, timeout=None: Hung()):
            with self.assertRaises(edge.EdgeError) as caught:
                edge.exchange("127.0.0.1", b"fit1 2\n{}", port=1, wait=0.3)
        self.assertEqual(str(caught.exception), "FIT_EDGE_TIMEOUT")
