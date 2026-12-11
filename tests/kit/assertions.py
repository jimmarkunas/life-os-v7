from datetime import timedelta
from pathlib import Path


def assert_no_restart_command(test_case, script):
    lines = Path(script).read_text().splitlines()
    code = "\n".join(line for line in lines if not line.lstrip().startswith("#") and "echo" not in line)
    test_case.assertNotIn("systemctl", code)


def assert_resolves_once(test_case, decide, now):
    open_state = {"last_ok": now, "alert_open": True, "last_notified": now + timedelta(hours=3)}
    state, plan = decide(open_state, True, now + timedelta(hours=5))
    test_case.assertEqual([kind for kind, _ in plan.notify], ["resolved"])
    test_case.assertFalse(state["alert_open"])
    test_case.assertEqual(state["last_ok"], now + timedelta(hours=5))
    test_case.assertEqual(decide(state, True, now + timedelta(hours=6))[1].notify, [])
