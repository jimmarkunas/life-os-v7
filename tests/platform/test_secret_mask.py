"""Notion tables stay whole; only a secret value is hidden. Every value here is made up."""

import unittest

from lifeos.platform import secret_mask as mask

KEY = "".join(("ab3", "Cd9", "Ef7", "Gh2")) * 3


class Mask(unittest.TestCase):
    def test_a_word_that_names_a_secret_hides_nothing(self):
        for said in (
            "Password reset is handled by Pat",
            "Rotate the API keys every 90 days",
            "Token stored in: Doppler | Owner: Pat | Status: Live",
            "Password: in Bitwarden",
            "The password is kept in Doppler",
            "Login: Google | Purpose: Messages",
            "Key: LOS8-30 | Pass: 12 of 14 | PIN: none",
            "Tokens: 48213 used on 2026-12-28",
            "Secret: rotated | Key result: 36 of 40",
            "The key is to read every table",
            "Account review on 2026-12-28, routing LOS8-300123, passport by May 25",
            "Commit 7f2a0e11fc8cd7b1f4b6a3e89b4842dbc0b33a5d is live",
        ):
            self.assertEqual(mask.text(said), said)

    def test_a_value_is_hidden_and_the_rest_of_the_line_stays(self):
        for said, gone in (
            ("Pat | The shed password is tulip-4471-x and more", "tulip-4471-x"),
            ("Pat | Password (work): tulip", "tulip"),
            ("Pat | The password is kept in Doppler. tulip", "tulip"),
            ("Pat | Password: !!??##", "!!??##"),
            ("Pat | Password: tulip. kite;stone", "kite"),
            ("Pat: the recovery phrase is tulip kite river stone", "river stone"),
            ("Shed passphrase: tulip kite river | Owner: Pat", "kite river"),
            ("Pass: tulip kite | Owner: Pat", "tulip kite"),
            ("PW: tulip | Owner: Pat", "tulip"),
            ("Password: tulip.2026 | Owner: Pat", "tulip.2026"),
            ("Password: TULIP-2026 | Owner: Pat", "TULIP-2026"),
            ("Password: 2026-12-28 | Owner: Pat", "2026-12-28"),
            ("Password: ok tulip | Owner: Pat", "tulip"),
            ("The password is kept in tulipville | Pat", "tulipville"),
            ("Pat password - tulip9", "tulip9"),
            ("Pat\nPassword:\ntulip kite", "tulip kite"),
            ("The new password is new tulip | Pat", "tulip"),
            ("Shed | Password: tulip | Color: red", "tulip"),
            ("Door PIN: 4471 | Owner: Pat", "4471"),
            (f"API key: {KEY} | Owner: Pat", KEY),
            (f"Owner: Pat | {KEY}", KEY),
            ("Card 4012 8888 8888 1881 | Owner: Pat", "4012 8888"),
            ("Account number: 12345678 | Owner: Pat", "12345678"),
            ("https://pat:tulip9@example.com/x Pat", "tulip9"),
        ):
            shown = mask.text(said)
            self.assertNotIn(gone, shown)
            self.assertIn(mask.HIDDEN, shown)
            self.assertTrue("Pat" in shown or "red" in shown, shown)
        edge = lambda word: "-" * 5 + f"{word} MADE UP " + "PRIVATE" + " KEY" + "-" * 5  # noqa: E731
        block = "\n".join(["Before", edge("BEGIN"), "abc", edge("END"), "After"])
        self.assertEqual(mask.text(block).split("\n"), ["Before", *[mask.HIDDEN] * 3, "After"])

    def test_no_row_and_no_column_of_a_table_is_lost(self):
        rows = [
            ["Decision", "Pass", "Login"],
            ["Password reset is handled by Pat", "yes", "Google"],
            ["Move", "", "none"],
            ["Test", "12 of 14", "x"],
        ]
        self.assertEqual(
            mask.table(rows),
            [
                "Decision | Pass | Login",
                "Decision: Password reset is handled by Pat | Pass: yes | Login: Google",
                "Decision: Move | Login: none",
                "Decision: Test | Pass: 12 of 14 | Login: x",
            ],
        )
        self.assertNotIn(
            "tulip", " ".join(mask.table([["Site", "Pass"], ["Shed", "tulip kite"], ["Barn", "tulip.net"]]))
        )
        rows = [["Shed", "Password", "Color"], ["North", "two words", "red"], ["South", "Doppler", "blue"]]
        self.assertEqual(
            mask.table(rows)[1:],
            [f"Shed: North | Password: {mask.HIDDEN} | Color: red", "Shed: South | Password: Doppler | Color: blue"],
        )


if __name__ == "__main__":
    unittest.main()
