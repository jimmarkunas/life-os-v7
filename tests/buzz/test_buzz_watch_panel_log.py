"""The watch panel's note log is bounded when the host stays offline (a failed poll every few seconds)."""

import re
import shutil
import subprocess
import unittest
from pathlib import Path

VIEW = Path(__file__).resolve().parents[2] / "lifeos/platform/buzz_watch_view.html"
HARNESS = """
const box = {childNodes: [], appendChild(d) { this.childNodes.push(d); }, removeChild(d) { this.childNodes.splice(this.childNodes.indexOf(d), 1); }, get firstChild() { return this.childNodes[0]; }};
const document = {getElementById: () => box, createElement: () => ({textContent: ""})};
%s
for (let i = 0; i < 500; i++) note("The host refused the message: offline");
for (let i = 0; i < 100; i++) note("line " + i);
console.log(JSON.stringify([box.childNodes.length, box.childNodes.slice(-1)[0].textContent]));
"""


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class PanelLog(unittest.TestCase):
    def test_repeats_share_one_line_and_the_log_keeps_only_the_newest_twenty(self):
        html = VIEW.read_text()
        start = html.index("var lastNote")
        end = html.index("function usage")
        out = subprocess.run(
            ["node", "-e", HARNESS % html[start:end]], capture_output=True, text=True, check=True, timeout=30
        ).stdout
        self.assertEqual(out.strip(), '[20,"line 99"]')

    def test_an_identical_repeat_updates_the_count_not_the_log(self):
        html = VIEW.read_text()
        start, end = html.index("var lastNote"), html.index("function usage")
        script = HARNESS.split("for (let i = 0; i < 500")[0] % html[start:end] + (
            'for (let i = 0; i < 3; i++) note("offline"); console.log(box.childNodes.length + ":" + box.childNodes[0].textContent);'
        )
        out = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True, timeout=30).stdout
        self.assertEqual(out.strip(), "1:offline (x3)")
        self.assertIsNotNone(re.search(r"MAX_NOTES = 20", html))


if __name__ == "__main__":
    unittest.main()
