"""(synthetic): tools/session_tokens.py counts a session's tokens the way the token report did and the 150 million token hook fires above the limit."""

import importlib.util
import io
import json
import os
import pathlib
import tempfile
import unittest

PATH = pathlib.Path(__file__).resolve().parents[2] / "tools" / "session_tokens.py"
spec = importlib.util.spec_from_file_location("session_tokens", PATH)
S = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S)


def row(i=0, o=0, w=0, r=0, text="never read"):
    return json.dumps(
        {
            "type": "assistant",
            "message": {
                "id": "m",
                "content": [{"type": "text", "text": text}],
                "usage": {
                    "input_tokens": i,
                    "output_tokens": o,
                    "cache_creation_input_tokens": w,
                    "cache_read_input_tokens": r,
                },
            },
        }
    )


class Count(unittest.TestCase):
    def test_the_four_counters_are_summed_over_every_line_that_carries_them(self):
        lines = [row(1, 2, 3, 4), row(10, 20, 30, 40), "not json", json.dumps({"type": "user"}), row(r=100)]
        got = S.count(lines)
        self.assertEqual(
            got, {"input": 11, "output": 22, "cache_write": 33, "cache_read": 144, "total": 210, "messages": 3}
        )

    def test_the_receipt_line_and_the_sub_agent_transcripts(self):
        with tempfile.TemporaryDirectory() as tmp:
            main = pathlib.Path(tmp) / "abc.jsonl"
            main.write_text(row(r=1000) + "\n")
            (pathlib.Path(tmp) / "abc" / "subagents").mkdir(parents=True)
            (pathlib.Path(tmp) / "abc" / "subagents" / "agent-1.jsonl").write_text(row(o=5, r=500) + "\n")
            totals = S.count_file(str(main))
            self.assertEqual(S.line(totals), "Tokens: 1,505 (cache read 1,500)")
            out = io.StringIO()
            self.assertEqual(S.main([str(main), "--line"], out=out), 0)
            self.assertEqual(out.getvalue().strip(), "Tokens: 1,505 (cache read 1,500)")

    def test_no_text_is_printed(self):
        with tempfile.TemporaryDirectory() as tmp:
            main = pathlib.Path(tmp) / "abc.jsonl"
            main.write_text(row(r=7, text="SECRET-WORDS") + "\n")
            out = io.StringIO()
            S.main([str(main)], out=out)
            self.assertNotIn("SECRET-WORDS", out.getvalue())

    def test_a_missing_session_says_so(self):
        out = io.StringIO()
        self.assertEqual(S.main(["no-such-session-id"], environ={"CLAUDE_CONFIG_DIR": "/nonexistent"}, out=out), 1)
        self.assertEqual(out.getvalue().strip(), "no_transcript")

    def test_own_finds_the_session_through_its_parent_process(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = pathlib.Path(tmp)
            (config / "sessions").mkdir()
            (config / "projects" / "p").mkdir(parents=True)
            (config / "sessions" / "4242.json").write_text(json.dumps({"sessionId": "sid-1"}))
            (config / "projects" / "p" / "sid-1.jsonl").write_text(row(r=9) + "\n")
            found = S.own_transcript(str(config), pid=9999, parent=lambda pid: 4242 if pid == 9999 else 0)
            self.assertTrue(found.endswith("sid-1.jsonl"))


class Hook(unittest.TestCase):
    def run_hook(self, total, event="PostToolUse"):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / ("fake-%d-%s.jsonl" % (os.getpid(), event))
            path.write_text(row(r=total) + "\n")
            payload = json.dumps({"transcript_path": str(path), "hook_event_name": event})
            out = io.StringIO()
            self.assertEqual(S.main(["--hook"], stdin=io.StringIO(payload), out=out), 0)
            stamp = pathlib.Path(S.tempfile.gettempdir()) / ("lifeos-token-guard-" + path.name)
            if stamp.exists():
                stamp.unlink()
            return out.getvalue()

    def test_a_fake_transcript_above_150_million_fires_the_handoff_notice(self):
        got = json.loads(self.run_hook(150_000_001, "PostToolUse"))["hookSpecificOutput"]
        self.assertEqual(got["hookEventName"], "PostToolUse")
        self.assertIn("150,000,000", got["additionalContext"])
        self.assertIn("sh tools/end_session.sh", got["additionalContext"])
        self.assertIn("post a handoff", got["additionalContext"])
        again = json.loads(self.run_hook(200_000_000, "UserPromptSubmit"))["hookSpecificOutput"]
        self.assertEqual(again["hookEventName"], "UserPromptSubmit")

    def test_below_the_limit_the_hook_is_silent_and_never_fails(self):
        self.assertEqual(self.run_hook(149_999_999), "")
        out = io.StringIO()
        self.assertEqual(
            S.main(["--hook"], stdin=io.StringIO("not json"), environ={"CLAUDE_CONFIG_DIR": "/nonexistent"}, out=out), 0
        )

    def test_a_new_session_without_its_transcript_never_counts_another_sessions(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = pathlib.Path(tmp)
            folder = config / "projects" / os.getcwd().replace("/", "-").replace(".", "-")
            folder.mkdir(parents=True)
            (folder / "other-live-session.jsonl").write_text(row(r=167_839_056) + "\n")
            payload = json.dumps(
                {
                    "transcript_path": str(folder / "new-session.jsonl"),
                    "session_id": "new-session",
                    "hook_event_name": "UserPromptSubmit",
                }
            )
            out = io.StringIO()
            self.assertEqual(
                S.main(["--hook"], environ={"CLAUDE_CONFIG_DIR": str(config)}, stdin=io.StringIO(payload), out=out), 0
            )
            self.assertEqual(out.getvalue(), "")
            self.assertIsNone(S.own_transcript(str(config), pid=1, newest=False))
            # its own session file exists but its transcript does not yet: stop there, never climb to an older session above it
            (config / "sessions").mkdir()
            (config / "sessions" / "500.json").write_text(json.dumps({"sessionId": "new-session"}))
            (config / "sessions" / "400.json").write_text(json.dumps({"sessionId": "other-live-session"}))
            climb = {600: 500, 500: 400}.get
            self.assertIsNone(S.own_transcript(str(config), pid=600, parent=lambda p: climb(p, 0), newest=False))

    def test_the_hook_finds_its_own_transcript_by_session_id(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = pathlib.Path(tmp)
            (config / "projects" / "p").mkdir(parents=True)
            own = config / "projects" / "p" / ("sid-%d.jsonl" % os.getpid())
            own.write_text(row(r=150_000_001) + "\n")
            stamp = pathlib.Path(S.tempfile.gettempdir()) / ("lifeos-token-guard-" + own.name)
            self.addCleanup(lambda: stamp.exists() and stamp.unlink())
            payload = json.dumps({"session_id": own.stem, "hook_event_name": "PostToolUse"})
            out = io.StringIO()
            self.assertEqual(
                S.main(["--hook"], environ={"CLAUDE_CONFIG_DIR": str(config)}, stdin=io.StringIO(payload), out=out), 0
            )
            self.assertIn("150,000,001", out.getvalue())

    def test_a_second_call_within_30_seconds_does_not_count_again(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / ("throttle-%d.jsonl" % os.getpid())
            path.write_text(row(r=1) + "\n")
            stamp = pathlib.Path(S.tempfile.gettempdir()) / ("lifeos-token-guard-" + path.name)
            self.addCleanup(lambda: stamp.exists() and stamp.unlink())
            self.assertFalse(S._recent(str(path)))
            self.assertTrue(S._recent(str(path)))


if __name__ == "__main__":
    unittest.main()
