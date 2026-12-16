"""A grant may carry `pages`: sha256 of each Notion page id its source_read may name. Rows without it are unchanged."""

import copy
import hashlib
import json
import unittest
from datetime import datetime, timezone

from lifeos.platform.gate import mcp_access as M

NOW = datetime(2026, 12, 15, 1, 0, tzinfo=timezone.utc)
ROLES = ("hermes-main", "hermes-writer", "hermes-claude-hermes")
MINE = "aaaaaaaa-1111-4111-8111-aaaaaaaaaaaa"  # synthetic ids: the repo holds no real page id
OTHER = "bbbbbbbb-2222-4222-8222-bbbbbbbbbbbb"
DOC = json.loads(M.FILE.read_text())


def digest(page):
    return hashlib.sha256(page.replace("-", "").lower().encode()).hexdigest()


def scoped_access():
    doc = copy.deepcopy(DOC)
    for g in doc["grants"]:
        if g["principal"] in ROLES and g["tool"] == "source_read":
            g["pages"] = [digest(MINE)]
    return M.load(json.dumps(doc))


class PageScope(unittest.TestCase):
    ACCESS = scoped_access()

    def run_read(self, who, args, access=None):
        access = access or self.ACCESS
        client = M.identify(access, "http", {"credential": who})
        receipts, ran = [], []
        out = M.call(
            access, client, "personal", "source_read", "read", "buzz", "buzz",
            lambda: ran.append(1) or "page", receipts.append, NOW, args,
        )  # fmt: skip
        return out, receipts, ran

    def test_a_role_reads_its_own_page_and_only_that_page(self):
        for who in ROLES:
            for page in (MINE, MINE.replace("-", "").upper()):
                out, _, ran = self.run_read(who, {"source": "notion", "page_id": page, "max_chars": 40000})
                self.assertEqual((out.executed, ran), (True, [1]), who)
            out, receipts, ran = self.run_read(who, {"source": "notion", "page_id": OTHER})
            self.assertEqual((out.executed, out.reason, ran), (False, "page_not_granted", []), who)
            self.assertEqual((receipts[-1]["outcome"], receipts[-1]["reason"]), ("deny", "page_not_granted"))

    def test_a_scoped_grant_refuses_github_logical_view_and_a_missing_page(self):
        for args in (
            {"source": "github", "path": "README.md"},
            {"source": "notion", "page_id": MINE, "view": "logical"},
            {"source": "notion"},
            {},
        ):
            out, _, ran = self.run_read("hermes-main", args)
            self.assertEqual((out.executed, out.reason, ran), (False, "page_not_granted", []), args)

    def test_principals_without_a_page_scope_read_any_page_as_before(self):
        plain = M.load()
        for who in ("hermes-librarian", "mac-claude-code", "oracle-claude-code", "openclaw"):
            out, _, ran = self.run_read(who, {"source": "notion", "page_id": OTHER}, plain)
            self.assertEqual((out.executed, ran), (True, [1]), who)

    def test_the_three_hermes_roles_hold_exactly_the_librarians_grants_with_no_page_limit(self):
        access = M.load()
        self.assertEqual([g for g in access.grants if g.pages is not None], [])  # the field stays in the code, unused
        main_only = (
            "agent_native_report",
            "auradb_related",
        )  # held by hermes-main alone; Followup reads are every role's
        lib = [g for g in access.grants if g.principal == "hermes-librarian" and g.tool not in main_only]
        shape = lambda g: (g.tool, g.tenant, g.account, g.purpose, g.actions, g.expires, g.revoked)  # noqa: E731
        for who in ROLES:
            mine = [g for g in access.grants if g.principal == who and g.tool not in main_only]
            self.assertEqual(sorted(map(shape, mine)), sorted(map(shape, lib)), who)
            self.assertEqual(
                sorted(g.tool for g in access.grants if g.principal == who and g.tool in main_only),
                list(main_only) if who == "hermes-main" else [],
            )
            self.assertEqual(
                {g.credential_ref for g in mine} - {g.credential_ref for g in lib}, {f"mcp-credential-{who}"}
            )
        keys = {c["id"]: c["policy_key"] for c in access.credentials and access.clients}
        for who in ROLES:
            self.assertEqual(access.policy["agents"][keys[who]], access.policy["agents"][keys["hermes-librarian"]])

    def test_removing_the_three_principals_leaves_every_other_row_exactly_as_it_was(self):
        doc = json.loads(M.FILE.read_text())
        keep = lambda row: not str(row.get("principal", row.get("id"))).startswith(tuple(ROLES))  # noqa: E731
        for part in ("credentials", "clients", "grants"):
            doc[part] = [r for r in doc[part] if keep(r)]
        self.assertFalse(any("pages" in g for g in doc["grants"]))
        self.assertTrue(M.load(json.dumps(doc)).grants)

    def test_a_bad_scope_is_refused_at_load(self):
        for bad in ([], ["not-a-digest"], "x", [digest(MINE)[:-1]]):
            doc = copy.deepcopy(DOC)
            doc["grants"][0]["pages"] = bad
            with self.assertRaises(M.AccessError):
                M.load(json.dumps(doc))


if __name__ == "__main__":
    unittest.main()
