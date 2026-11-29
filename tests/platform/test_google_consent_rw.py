"""the combined read-and-write Google sign-in helper (one consent, four scopes), with fakes."""

import io
import json
import pathlib
import unittest
import urllib.parse

from lifeos.platform import google_consent_readonly as readonly
from lifeos.platform import google_consent_rw as R
from tests.kit import shared
from tests.platform.test_google_consent_readonly import reply_with, server, token_endpoint

SECRET = "fake-client-secret-not-real"
ALLOW = [
    {"account": "acct-a", "tenant": "TENANT-A-TEST", "label": "Acct A"},
    {"account": "acct-b", "tenant": "TENANT-B-TEST", "label": "Acct B"},
]
THREE = (
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/drive",
    "https://www.googleapis.com/auth/calendar.events",
    "https://www.googleapis.com/auth/calendar.calendarlist.readonly",
)
ROOT = pathlib.Path(__file__).resolve().parents[2]


def go(account="acct-a", scope=" ".join(THREE), **kw):
    out, tty = io.StringIO(), io.StringIO()
    srv = server()
    try:
        receipt = R.run(
            ALLOW,
            account,
            "fake-client-id",
            SECRET,
            out,
            tty,
            opener=kw.pop("opener", token_endpoint(scope)),
            server=srv,
            catcher=kw.pop("catcher", reply_with()),
            **kw,
        )
    finally:
        srv.server_close()
    return receipt, out.getvalue(), tty.getvalue()


class Rw(unittest.TestCase):
    def test_one_link_with_exactly_the_three_scopes_and_the_credential_only_on_the_pipe(self):
        receipt, out, tty = go()
        links = [line for line in tty.splitlines() if line.startswith("https://accounts.google.com/")]
        self.assertEqual(len(links), 1)
        q = urllib.parse.parse_qs(urllib.parse.urlparse(links[0]).query)
        self.assertEqual(q["scope"], [" ".join(THREE)])
        self.assertEqual((q["code_challenge_method"], q["access_type"]), (["S256"], ["offline"]))
        self.assertEqual(
            (receipt["outcome"], sorted(receipt["scopes_granted"]), receipt["stored"]),
            ("stored", sorted(THREE), "pipe"),
        )
        self.assertEqual(set(json.loads(out)), {"client_id", "client_secret", "refresh_token"})
        self.assertNotIn(SECRET, tty)
        self.assertNotIn("fake-refresh-token", tty)  # the terminal shows no secret
        self.assertFalse([s for s in R.RW_SCOPES if "send" in s or s == "https://mail.google.com/"])

    def test_a_token_whose_granted_scopes_differ_stores_nothing(self):
        for granted in (
            " ".join(THREE[:2]),
            " ".join(THREE) + " https://www.googleapis.com/auth/gmail.send",
            " ".join(THREE[:2]) + " https://mail.google.com/",
            "https://www.googleapis.com/auth/gmail.modify https://www.googleapis.com/auth/drive.readonly "
            "https://www.googleapis.com/auth/calendar.events",
            "",
        ):
            receipt, out, tty = go(scope=granted)
            self.assertEqual(
                (receipt["outcome"], receipt["code"], receipt["stored"], out),
                ("refused", "DENY_UNSUPPORTED_ACTION", "nothing", ""),
                granted,
            )

    def test_it_refuses_a_terminal_a_foreign_account_a_bad_allowlist_and_any_other_scope_set(self):
        tty = io.StringIO()

        def never(srv, state):
            raise AssertionError("no sign-in may start")

        srv = server()
        self.addCleanup(srv.server_close)
        receipt = R.run(ALLOW, "acct-a", "cid", SECRET, shared.Terminal(), tty, server=srv, catcher=never)
        self.assertEqual((receipt["code"], "https://" in tty.getvalue()), ("DENY_SECRET_EXPOSURE", False))
        for account, code in (("other", "DENY_ACCOUNT_AMBIGUOUS"), ("", "DENY_INPUT")):
            self.assertEqual(R.plan(ALLOW, account)["code"], code)
        self.assertEqual(R.plan(ALLOW + [dict(ALLOW[0])], "acct-a")["code"], "DENY_ACCOUNT_AMBIGUOUS")
        self.assertEqual(R.plan([{**ALLOW[0], "email": "x"}], "acct-a")["code"], "DENY_ACCOUNT_AMBIGUOUS")
        for scopes in (list(THREE) + ["https://www.googleapis.com/auth/gmail.send"], list(THREE[:2]), [], "x"):
            self.assertEqual(R.plan(ALLOW, "acct-a", scopes)["code"], "DENY_UNSUPPORTED_ACTION")
        self.assertEqual(R.plan(ALLOW, "acct-a", list(reversed(THREE)))["outcome"], "ok")

    def test_the_read_only_tool_still_refuses_these_scopes(self):
        entry = {"account": "a", "tenant": "t", "service": "gmail", "label": "l", "size_cap": 1}
        for scope in THREE:
            self.assertEqual(readonly.plan([entry], "a", "gmail", [scope])["code"], "DENY_UNSUPPORTED_ACTION")

    def test_the_shipped_allowlist_names_the_two_accounts_and_holds_no_address_or_secret(self):
        text = (ROOT / "tools/google_rw_allowlist.json").read_text()
        rows = json.loads(text)
        self.assertEqual(sorted(r["account"] for r in rows), ["bytalos", "personal"])
        self.assertEqual(R.plan(rows, "personal")["outcome"], "ok")
        self.assertNotIn("@", text)


if __name__ == "__main__":
    unittest.main()
