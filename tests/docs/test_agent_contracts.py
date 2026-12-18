"""agent contract files stay within their budgets and pass repository safety checks."""

import hashlib
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
RULE_ID = re.compile(r"<!--\s*rule:([a-z0-9][a-z0-9-]*)\s*-->")
DUPLICATE_WORDS = 12
TAILNET_HOST = re.compile(r"(?i)\b(?:[a-z0-9-]+\.)+[a-z0-9-]+\.ts\.net\b")
KEY_STRING = re.compile(
    r"(?i)\b(?:sk-(?:proj-)?[a-z0-9_-]{20,}|(?:gh[pousr]|github_pat)_[a-z0-9_]{20,}|xox[baprs]-[a-z0-9-]{20,}|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{30,})\b"
    r"|\bssh-ed25519\s+[A-Za-z0-9+/]{32,}|-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"
)
PROTECTED_LINES = {
    20: "6cab9186bca177bf",
    22: "3ebfc1f693405f77",
    25: "f272e3394494011e",
    26: "fe5a0d31ff12ead4",
}


def task_files():
    return sorted((ROOT / "docs" / "agent").glob("*.md"))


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


def asks_about_cross_package(template):
    section = template.split("## Cross-package change", 1)[1] if "## Cross-package change" in template else ""
    return all(part in section for part in ("two or more packages", "why the second package had to change", '"sweep"'))


class AgentContracts(unittest.TestCase):
    def test_the_pull_request_template_asks_why_a_second_package_changed_and_how_a_sweep_is_labelled(
        self,
    ):  # makes Jim's 1-in-5 cross-package target measurable
        template = (ROOT / ".github/pull_request_template.md").read_text()
        self.assertTrue(asks_about_cross_package(template))
        self.assertNotIn("## Net size", template)

    def test_a_template_without_the_cross_package_section_or_its_prompts_is_caught(self):  # negative control
        self.assertFalse(asks_about_cross_package("## What changes\n\n## Not proven yet\n"))
        self.assertFalse(asks_about_cross_package("## Cross-package change\n\nAny comment?\n"))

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
