"""(synthetic): a start for an agent that is already running gives the task to its live Orca session (typed once, one replay on a transport failure) instead
of refusing; an app window or a window Jim started himself is never typed into. Same fakes as test_agent_start."""

import json

from tests.edge.test_agent_start import Base


class Deliver(Base):
    def sends(self):
        path = self.home / "send.log"
        return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []

    def test_a_task_for_a_running_orca_agent_is_typed_into_its_prompt_and_nothing_new_starts(self):
        self.run_script("start mc02 LIFE-9 key-1 orca")
        pid = self.terminals()[0]["pid"]
        done = self.run_script("start mc02 LIFE-9 key-2", "second task")
        self.assertEqual((done.returncode, self.out(done)), (0, f"delivered mc02 orca {pid}"))
        sent = self.sends()
        self.assertEqual(len(sent), 1)
        self.assertIn("--enter", sent[0])
        self.assertIn("--wait-submit", sent[0])
        text = sent[0][sent[0].index("--text") + 1]
        self.assertIn("New task from Chat for LIFE-9 (dispatch key key-2)", text)
        self.assertIn("second task", text)
        self.assertIn("approves nothing new", text)
        self.assertEqual(len(self.terminals()), 1)  # no second tab

    def test_an_unclear_send_failure_replays_the_same_request_and_the_task_is_typed_once(self):
        self.run_script("start oc LIFE-9 key-1 orca")
        (self.home / "send-fails-once").write_text("")
        done = self.run_script("start oc LIFE-9 key-2", "again")
        self.assertEqual(done.returncode, 0)
        sent = self.sends()
        self.assertEqual(len(sent), 2)
        self.assertIn("--text", sent[0])
        self.assertEqual(sent[1][sent[1].index("--retry-request") + 1], "req-7")
        self.assertNotIn("--text", sent[1])  # the replay carries no text: it cannot type the task twice

    def test_a_session_that_cannot_take_the_task_is_refused_with_where_it_is(self):
        self.run_script("start oc LIFE-9 key-1 orca")
        (self.home / "send-always-fails").write_text("")
        done = self.run_script("start oc LIFE-9 key-2")
        self.assertEqual((done.returncode, self.out(done).splitlines()[0]), (3, "refused session_live"))
        self.assertIn("where: oc LIFE-9 orca key-1", self.out(done))
        self.assertEqual(len(self.sends()), 1)  # a stale handle is not replayed

    def test_an_app_window_or_a_registered_window_is_never_typed_into(self):
        self.claude_session("mc01", "LIFE-9", "k1", "claude-app")
        done = self.run_script("start mc01 LIFE-9 k2 claude-app")
        self.assertEqual((done.returncode, self.out(done).splitlines()[0]), (3, "refused session_live"))
        proc = self.window()
        self.helper("register", "mc02", "claude-app", str(proc.pid))
        done = self.run_script("start mc02 LIFE-9 k3")
        self.assertEqual(done.returncode, 3)
        self.assertEqual(self.sends(), [])
