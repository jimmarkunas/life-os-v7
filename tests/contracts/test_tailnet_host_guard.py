from __future__ import annotations

import unittest

from tools.tailnet_host_guard import find_tailnet_domains, pr_findings, scan_files


class TailnetHostGuardTests(unittest.TestCase):
    def test_finds_tailnet_domain_without_returning_matched_value(self):
        suffix = "ts" + "." + "net"

        findings = find_tailnet_domains(f"relay.example.{suffix}")

        self.assertEqual(findings, ["tailnet domain"])

    def test_finds_bare_tailnet_domain(self):
        domain = "ts" + "." + "net"

        self.assertEqual(find_tailnet_domains(domain), ["tailnet domain"])

    def test_ignores_ordinary_hostnames_and_similar_suffixes(self):
        text = "relay.example.invalid relay.ts.example relay.not-ts.net.example"

        self.assertEqual(find_tailnet_domains(text), [])

    def test_scan_reports_only_path_and_category(self):
        findings = scan_files({"fixtures/sample.txt": "relay.example." + "ts" + "." + "net"})

        self.assertEqual(findings, [("fixtures/sample.txt", "tailnet domain")])
        self.assertNotIn("relay.example", str(findings))

    def test_pull_request_title_body_and_commits_are_scanned(self):
        bad = "relay.example." + "ts" + "." + "net"
        event = {"pull_request": {"number": 1, "title": "clean", "body": bad}}
        found = pr_findings(
            "pull_request", event, "o/r", "t", fetch=lambda *a: [("abcdef012", "x\n" + bad), ("1234567", "ok")]
        )
        self.assertEqual(found, [("pull request body", "tailnet domain"), ("commit abcdef0", "tailnet domain")])
        self.assertEqual(pr_findings("push", event, "o/r", "t", fetch=lambda *a: 1 / 0), [])
        self.assertEqual(
            pr_findings("pull_request", {"pull_request": {"number": 1}}, "o/r", "t", fetch=lambda *a: []), []
        )


if __name__ == "__main__":
    unittest.main()
