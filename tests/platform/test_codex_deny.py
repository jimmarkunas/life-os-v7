import json
import pathlib
import subprocess
import sys
import unittest

HOOK = pathlib.Path(__file__).resolve().parents[2] / "tools" / "codex_deny.py"


def run(command):
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
    return subprocess.run([sys.executable, str(HOOK)], input=payload, capture_output=True, text=True).returncode


class CodexDeny(unittest.TestCase):
    def test_refuses_what_the_repository_deny_list_refuses(self):
        for command in (
            "git push --force origin main",
            "git push origin main -f",
            "cd /x && git -C /y push --force-with-lease",
            "git push origin +HEAD:main",
            "git push origin --delete topic",
            "FOO=1 /usr/bin/git branch -D topic",
            "bash -lc 'git push -f'",
            "echo ok\ngh pr update-branch 5",
        ):
            self.assertEqual(run(command), 2, command)

    def test_lets_ordinary_commands_through(self):
        for command in (
            "git push origin life/LIFE-1/fix",
            "git commit -m 'never git push --force here'",
            "git push origin x && ls -d .",
            "git branch --show-current",
            "gh pr merge 5 --auto",
        ):
            self.assertEqual(run(command), 0, command)
