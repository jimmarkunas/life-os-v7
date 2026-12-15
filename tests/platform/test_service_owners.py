"""The service-owner table: the doc is generated from the JSON, every service has an owner field, and nothing private is recorded."""

import re
import unittest

from lifeos.platform import service_owners as so


class ServiceOwners(unittest.TestCase):
    """service_owners.json is the one source; service-owners.md is rendered from it and must match."""

    data = so.load()

    def test_the_doc_is_the_rendered_table(self):
        self.assertEqual(so.DOC.read_text(), so.render(self.data), "run: python3 -m lifeos.platform.service_owners")

    def test_every_service_names_a_known_host_and_an_owner(self):
        hosts = {host["key"] for host in self.data["hosts"]}
        for row in self.data["services"]:
            self.assertIn(row["host"], hosts, row["service"])
            self.assertTrue(row["owner"].strip(), row["service"])
        self.assertEqual({row["host"] for row in self.data["services"]}, hosts, "a host with no services listed")

    def test_no_address_user_name_or_tailnet_name_is_recorded(self):
        text = so.SOURCE.read_text()
        self.assertIsNone(re.search(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])", text))
        self.assertNotRegex(text, r"(?i)ts\.net|tail[0-9a-f]{6}|@|jims-mac|/Users/")

    def test_status_counts_per_host_and_names_only_the_unknown_owners(self):
        out = so.status(self.data)
        self.assertEqual(sum(row["services"] for row in out["hosts"]), len(self.data["services"]))
        self.assertEqual(
            sum(row["owners_unknown"] for row in out["hosts"]),
            sum(1 for row in self.data["services"] if row["owner"] == so.UNKNOWN),
        )
        unknown = dict(
            self.data,
            services=[*self.data["services"], {"host": "tailscale", "service": "x", "what": "", "owner": so.UNKNOWN}],
        )
        self.assertEqual(so.status(unknown)["owners_unknown"], [{"host": "tailscale", "service": "x"}])


if __name__ == "__main__":
    unittest.main()
