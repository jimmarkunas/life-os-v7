"""Oracle's fit1 verb from V7's side: `Oracle` stands in for edge.exchange and refuses a replayed frame."""

import copy
import functools
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from lifeos.jobs.fit import edge
from tests.lean import example, make, rows

REQUEST, RECEIPT = example("fit_examples", "request"), make("oracle_fit_reply")["receipt"]


def body(frame):
    try:
        return json.loads(frame.split(b"\n", 1)[1])
    except (IndexError, ValueError):
        return {"request": {}, "nonce": ""}


def refusal(reason="NOT_ALLOWLISTED", status="REFUSED"):
    return {"status": status, "reason": reason, "judgment_raw": None, "receipt": None}


class Oracle:
    """`answer(frame)` gives raw bytes, or a dict laid over the reply, or raises. `frames` is every frame sent."""

    def __init__(self, answer=None):
        self.answer, self.frames = answer, []

    def __call__(self, host, data, **kw):
        self.frames.append(data)
        got = self.answer(data) if self.answer else refusal("NONCE_REPLAYED") if self.frames.count(data) > 1 else {}
        if isinstance(got, bytes):
            return got
        echo = {"request_hash": edge.digest(body(data)["request"]), "nonce": body(data)["nonce"]}
        return json.dumps({**make("oracle_fit_reply"), **echo, **got}).encode()


def laid(reply, changes):
    """`reply` with each change at its dotted path: REMOVED takes the value out, "x*65" is 65 letters,
    {"of": value, "times": 5} is five of it."""
    for path, value in changes.items():
        *way, last = [int(part) if part.isdigit() else part for part in path.split(".")]
        inner = functools.reduce(lambda at, part: at[part], way, reply)
        if isinstance(value, str) and "x*" in value:
            value = "x" * int(value.split("*")[1])
        elif isinstance(value, dict) and "times" in value:
            value = [copy.deepcopy(value["of"])] * value["times"]
        if value == "REMOVED":
            inner.pop(last)
        else:
            inner[last] = value
    return reply


class Stage(unittest.TestCase):
    def fit(self, changes, size=0, title=None):
        """One Fit call answered with `changes` (padded to `size` bytes). -> OK or its code, then the field at fault or
        whether the meter's reading was taken."""
        request = {**REQUEST, **({"description": "x" * title} if title else {})}

        def answer(host, data, wait):
            reply = {**make("oracle_fit_reply"), "quota": example("fit_examples", "meter"), "nonce": "n"}
            return json.dumps(laid({**reply, "request_hash": edge.digest(request)}, changes)).encode().ljust(size)

        try:
            got = edge.invoke("host", request, SimpleNamespace(capped=False, exclusion=None), "T", "n", answer)
        except edge.EdgeError as error:
            return [str(error), error.detail or bool(error.quota)]
        return ["OK", bool(got["quota"])]

    def limits(self, changes, asked=None):
        """Oracle's limits answered with `changes`. -> OK or its code; unchanged: what is left,
        as Oracle was told, and what is passed on."""
        sent = []

        def answer(host, data, wait):
            sent.append(json.loads(data.split(b"\n", 1)[1]))
            return json.dumps(laid({**example("fit_examples", "limits"), "nonce": sent[0]["nonce"]}, changes)).encode()

        try:
            got = edge.limits("host", answer, backlog=asked)
        except edge.EdgeError as error:
            return str(error)
        return "OK" if changes else [sent[0].get("backlog"), got]

    def test_an_answer_is_used_only_when_every_field_is_as_agreed_at_every_limit(self):
        def case(name, call, given, want):
            self.assertEqual(getattr(self, call)(*given), want)

        rows(self, example("fit_examples", "answers"), case)

    def test_a_fixture_run_its_replay_its_manifest_and_the_negative_probes(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())

        def manifest(sha=None):
            path = Path(folder) / f"{sha}.json"
            fixture = {"id": "A", "request": REQUEST, "request_sha256": sha or edge.digest(REQUEST)}
            path.write_text(json.dumps({"fixtures": [fixture]}))
            return path

        hang = mock.Mock(side_effect=edge.EdgeError("FIT_EDGE_TIMEOUT"))

        def check(label, environ, answer, path, frames, want):
            oracle = Oracle(answer)
            env = {"IMESSAGE_ALERTS_HOST": "oracle.example", "FIT_EDGE_MODE": "A", **environ}
            out = edge.run(0, False, env, oracle, path or manifest())
            self.assertEqual(({k: out.get(k) for k in want}, len(oracle.frames)), (want, frames))

        ok = {"status": "OK", "failed": 0, "provider": "openai", "model": "gpt-6-luna", "fallback": False}
        ok |= {"agent": "fit", "usage": RECEIPT["usage"], "cost": "unavailable", "runs_today": 6, "limit": 20}
        ok |= {"score": 90, "decision": "Go", "confidence": "high", "nonce_correlated": True, "replay_refused": True}
        ok |= {"run_ids": ["run-12345678"], "request_hash": edge.digest(REQUEST)[:8]}
        probe, negative = {"status": "FIT_EDGE_PROBE_FAILED", "failed": 1}, {"FIT_EDGE_MODE": "negative"}
        missing, unconfigured = {"status": "FIT_EDGE_FIXTURE_MISSING"}, {"status": "FIT_EDGE_NOT_CONFIGURED"}
        table = [
            ("one call, then a refused replay", {}, None, None, 2, ok),
            ("a replay accepted", {}, lambda f: {}, None, 2, {"status": "FIT_EDGE_REPLAY_ACCEPTED", "failed": 1}),
            ("missing file", {}, None, Path("/nonexistent/fixtures.json"), 0, missing),
            ("unknown label", {"FIT_EDGE_MODE": "Z"}, None, None, 0, missing),
            ("modified fixture", {}, None, manifest("0" * 64), 0, {"status": "FIT_EDGE_FIXTURE_HASH"}),
            ("no host", {"IMESSAGE_ALERTS_HOST": ""}, None, None, 0, unconfigured),
            ("no mode", {"FIT_EDGE_MODE": ""}, None, None, 0, unconfigured),
            ("probe answered ok", negative, lambda f: {}, None, 5, {**probe, "unexpected_reply": 5}),
            ("probe answered bytes", negative, lambda f: b"something", None, 5, {**probe, "unexpected_reply": 5}),
            ("probe answered a list", negative, lambda f: b"[]", None, 5, {**probe, "unexpected_reply": 5}),
            ("probe hung", negative, hang, None, 5, {**probe, "hung": 5}),
        ]
        rows(self, table, check)

    def test_only_a_close_or_a_small_refusal_object_counts_as_refused(self):
        big = b'{"status":"REFUSED","pad":"' + b"x" * 5000 + b'"}'
        table = [(b"[]", False), (b'"REFUSED"', False), (b"null", False), (big, False), (b"", True)]
        table.append((b'{"status":"REFUSED"}', True))
        rows(self, table, lambda raw, want: self.assertEqual(edge.refused(raw), want))

    def test_a_hung_server_is_a_fixed_timeout_code(self):
        conn = mock.MagicMock()  # accepts the request and never answers
        conn.__enter__.return_value, conn.recv.side_effect = conn, TimeoutError
        with mock.patch("socket.create_connection", return_value=conn), self.assertRaises(edge.EdgeError) as caught:
            edge.exchange("127.0.0.1", b"fit1 2\n{}", port=1, wait=0.3)
        self.assertEqual(str(caught.exception), "FIT_EDGE_TIMEOUT")
