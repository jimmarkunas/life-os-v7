from __future__ import annotations

import unittest

from tools.tailnet_host_guard import find_tailnet_domains, scan_files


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


if __name__ == "__main__":
    unittest.main()
