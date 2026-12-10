"""the net-size rule is in the three places agents read (pull request template, receipt template, AGENTS.md), and
AGENTS.md stays under its byte cap.
"""

import hashlib
import json
import pathlib
import re
import subprocess
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
COMMAND = "python -m lifeos.platform.net_size"
AGENTS_CAP_BYTES = 5632
TASK_FILE_CAP_BYTES = 8192
START_TOTAL_CAP_BYTES = 12288
RATCHET = ROOT / "docs" / "agent" / "contract-size-ratchet.json"
RULE_ID = re.compile(r"<!--\s*rule:([a-z0-9][a-z0-9-]*)\s*-->")
DUPLICATE_WORDS = 12
TAILNET_HOST = re.compile(r"(?i)\b(?:[a-z0-9-]+\.)+[a-z0-9-]+\.ts\.net\b")
KEY_STRING = re.compile(
    r"(?i)\b(?:sk-(?:proj-)?[a-z0-9_-]{20,}|(?:gh[pousr]|github_pat)_[a-z0-9_]{20,}|xox[baprs]-[a-z0-9-]{20,}|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{30,})\b"
    r"|\bssh-ed25519\s+[A-Za-z0-9+/]{32,}|-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"
)
PROTECTED_LINES = {
    20: "e0130814d48e7e29",
    22: "3ebfc1f693405f77",
    25: "f272e3394494011e",
    26: "fe5a0d31ff12ead4",
}


def task_files():
    return sorted((ROOT / "docs" / "agent").glob("*.md"))


def start_bytes():
    """The bootstrap file plus the largest task file an agent could select."""
    paths = [ROOT / "AGENTS.md", *task_files()]
    return (ROOT / "AGENTS.md").stat().st_size + max(path.stat().st_size for path in task_files())


def read_base_ratchet():
    """Read the ratchet on the PR base, when it exists; first introduction is bounded by hard caps."""
    for ref in ("origin/main", "HEAD^"):
        result = subprocess.run(
            ["git", "show", f"{ref}:docs/agent/contract-size-ratchet.json"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode == 0:
            return json.loads(result.stdout)
    return None


def contract_texts():
    paths = [ROOT / "AGENTS.md", *task_files()]
    return {path.relative_to(ROOT).as_posix(): path.read_text(errors="replace") for path in paths}


def duplicate_runs(texts):
    """Return 12-word runs repeated across different contract files."""
    words_by_path = {}
    for path, text in texts.items():
        words_by_path[path] = re.findall(r"[a-z0-9]+", text.lower())
    seen = {}
    duplicates = set()
    for path, words in words_by_path.items():
        for start in range(len(words) - DUPLICATE_WORDS + 1):
            run = tuple(words[start : start + DUPLICATE_WORDS])
            prior = seen.setdefault(run, path)
            if prior != path:
                duplicates.add((prior, path, " ".join(run)))
    return duplicates


def asks_for_net_size(template):
    return "## Net size" in template and COMMAND in template


def asks_about_cross_package(template):
    section = template.split("## Cross-package change", 1)[1] if "## Cross-package change" in template else ""
    return all(part in section for part in ("two or more packages", "why the second package had to change", '"sweep"'))


class NetSizeRule(unittest.TestCase):
    def test_the_pull_request_template_asks_for_net_size_with_the_command(self):
        self.assertTrue(asks_for_net_size((ROOT / ".github/pull_request_template.md").read_text()))

    def test_a_template_without_the_section_is_caught(self):  # negative control: the check can fail
        self.assertFalse(asks_for_net_size("Jira: LIFE-\n\n## What changes\n\n## Evidence\n\n## Not proven yet\n"))
        self.assertFalse(asks_for_net_size("## Net size\n\nlines, counted by hand\n"))

    def test_the_pull_request_template_asks_why_a_second_package_changed_and_how_a_sweep_is_labelled(
        self,
    ):  # makes Jim's 1-in-5 cross-package target measurable
        template = (ROOT / ".github/pull_request_template.md").read_text()
        self.assertTrue(asks_about_cross_package(template))
        self.assertLess(template.index("## Net size"), template.index("## Cross-package change"))

    def test_a_template_without_the_cross_package_section_or_its_prompts_is_caught(self):  # negative control
        self.assertFalse(asks_about_cross_package("## Net size\n\n## Not proven yet\n"))
        self.assertFalse(asks_about_cross_package("## Cross-package change\n\nAny comment?\n"))

    def test_the_receipt_template_names_the_command_under_what_changed(self):
        text = (ROOT / "docs/platform/receipt-template.md").read_text()
        line = next(line for line in text.splitlines() if line.startswith("**2. What changed:**"))
        self.assertIn(COMMAND, line)

    def test_agents_md_states_the_rule_once_in_the_rules_section(self):
        text = (ROOT / "docs" / "agent" / "rules.md").read_text()
        self.assertEqual(text.count("**Net size.**"), 1)
        rules = text.index("## Rules (each enforced by a test)")
        following = text.find("\n## ", rules + 5)
        section = text[rules : following if following != -1 else len(text)]
        self.assertIn("**Net size.**", section)
        self.assertIn(COMMAND, section)

    def test_agents_md_stays_under_the_byte_cap(self):
        self.assertLessEqual(len((ROOT / "AGENTS.md").read_bytes()), AGENTS_CAP_BYTES)
        for path in [ROOT / "docs" / "agent-reference.md", *task_files()]:
            self.assertLessEqual(len(path.read_bytes()), TASK_FILE_CAP_BYTES, path.name)

    def test_contract_file_budgets_and_ratchet_only_shrink(self):
        ratchet = json.loads(RATCHET.read_text())
        texts = contract_texts()
        budgets = ratchet["file_budgets"]
        self.assertEqual(set(budgets), set(texts))
        for name, text in texts.items():
            cap = AGENTS_CAP_BYTES if name == "AGENTS.md" else TASK_FILE_CAP_BYTES
            self.assertLessEqual(budgets[name], cap, name)
            self.assertLessEqual(len(text.encode()), budgets[name], name)

        measured = start_bytes()
        self.assertLessEqual(measured, START_TOTAL_CAP_BYTES)
        self.assertEqual(ratchet["total_start_bytes"], measured)
        self.assertLessEqual(ratchet["total_start_bytes"], START_TOTAL_CAP_BYTES)

        base = read_base_ratchet()
        if base is not None:
            self.assertLessEqual(ratchet["total_start_bytes"], base["total_start_bytes"])
            for name, budget in budgets.items():
                if name in base["file_budgets"]:
                    self.assertLessEqual(budget, base["file_budgets"][name], name)

    def test_protected_agents_lines_keep_the_approved_hashes(self):
        lines = (ROOT / "AGENTS.md").read_bytes().splitlines()
        for number, expected in PROTECTED_LINES.items():
            self.assertEqual(hashlib.sha256(lines[number - 1]).hexdigest()[:16], expected, f"AGENTS.md:{number}")

    def test_retired_start_document_routes_without_dated_or_ticket_notes(self):
        text = (ROOT / "docs" / "platform" / "agent-start.md").read_text()
        self.assertNotRegex(text, r"\bLIFE-\d+\b|\b(?:Nov|Dec) \d{1,2},? 2026\b|\bSI-04\b")
        self.assertIn("../changelog.md", text)

    def test_rule_ids_have_one_home(self):
        homes = {}
        for path, text in contract_texts().items():
            for rule_id in RULE_ID.findall(text):
                self.assertNotIn(rule_id, homes, f"{rule_id} appears in {homes.get(rule_id)} and {path}")
                homes[rule_id] = path

    def test_no_twelve_word_run_is_repeated_between_contract_files(self):
        duplicates = sorted(duplicate_runs(contract_texts()))
        self.assertEqual(duplicates, [], "12-word runs repeated between contract files: " + repr(duplicates[:5]))

    def test_contract_and_doc_files_pass_the_public_repo_opsec_scans(self):
        from lifeos.platform import public_repo_guard

        allowed = public_repo_guard.load_allowlist()
        paths = [
            ROOT / "AGENTS.md",
            ROOT / "docs" / "agent-reference.md",
            ROOT / "docs" / "platform" / "agent-start.md",
            *task_files(),
        ]
        findings = []
        for path in paths:
            name = path.relative_to(ROOT).as_posix()
            text = path.read_text(errors="replace")
            findings.extend(public_repo_guard.scan_text(name, text, allowed))
            for line_number, line in enumerate(text.splitlines(), 1):
                if TAILNET_HOST.search(line):
                    findings.append((name, line_number, "tailnet hostname", "redacted"))
                if KEY_STRING.search(line):
                    findings.append((name, line_number, "key-shaped string", "redacted"))
        self.assertEqual(findings, [], "opsec scan findings: " + repr(findings[:10]))


if __name__ == "__main__":
    unittest.main()
