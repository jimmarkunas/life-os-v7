"""Bitwarden to Doppler sync: only the named secrets are written, the read-back is by hash, nothing printed is a value. Synthetic data only; no network."""

import json
import unittest

from lifeos.platform import doppler_sync as s

TOKEN = "write-token-value-1234"


class FakeDoppler:
    def __init__(self, held=None, fail_write=False, drop_after=False):
        self.held, self.fail_write, self.drop_after, self.posts = dict(held or {}), fail_write, drop_after, 0

    def __call__(self, method, url, token, body=None, opener=None):
        assert token == TOKEN
        if method == "GET":
            return dict(self.held)
        self.posts += 1
        if self.fail_write:
            raise OSError("down")
        if not self.drop_after:
            self.held.update(body["secrets"])
        return {}


def env(**extra):
    base = {
        "DOPPLER_WRITE_TOKEN": TOKEN,
        "DOPPLER_PROJECT": "p",
        "DOPPLER_CONFIG": "c",
        "COMPARE_NAMES": "ALPHA,BETA,GAMMA",
        "SYNC_NAMES": "ALPHA,BETA",
        "ALPHA": "alpha-secret-value-1",
        "BETA": "beta-secret-value-22",
        "GAMMA": "gamma-secret-value-3",
    }
    base.update(extra)
    return base


def run(doppler, **extra):
    out = []
    code = s.main(env(**extra), doppler, out.append)
    return code, out, json.loads([x for x in out if x.startswith("doppler-sync: ")][-1].split(": ", 1)[1])


class Sync(unittest.TestCase):
    def test_only_the_named_secrets_are_written_and_read_back(self):
        d = FakeDoppler({"BETA": "stale", "GAMMA": "other"})
        code, out, result = run(d)
        self.assertEqual((code, result["code"], result["written"]), (0, "synced", ["ALPHA", "BETA"]))
        self.assertEqual(
            (d.held["ALPHA"], d.held["BETA"], d.held["GAMMA"]),
            ("alpha-secret-value-1", "beta-secret-value-22", "other"),
        )
        text = "\n".join(x for x in out if not x.startswith("::add-mask::"))
        for value in ("alpha-secret-value-1", "beta-secret-value-22", TOKEN):
            self.assertNotIn(value, text)

    def test_a_second_run_writes_nothing(self):
        d = FakeDoppler({"ALPHA": "alpha-secret-value-1", "BETA": "beta-secret-value-22"})
        code, _, result = run(d)
        self.assertEqual((code, result["code"], result["already_equal"], d.posts), (0, "nothing_to_do", 2, 0))

    def test_refusals_and_failures_use_fixed_codes(self):
        self.assertEqual(run(FakeDoppler(), SYNC_NAMES="DOPPLER_WRITE_TOKEN")[2]["code"], "bad_input")
        self.assertEqual(run(FakeDoppler(), SYNC_NAMES="")[2]["code"], "bad_input")
        self.assertEqual(run(FakeDoppler(), SYNC_NAMES="ZETA", ZETA="x")[2]["failed"], {"ZETA": "not_loaded"})
        self.assertEqual(run(FakeDoppler(), BETA="")[2]["failed"], {"BETA": "empty_in_bitwarden"})
        code, _, result = run(FakeDoppler(fail_write=True))
        self.assertEqual((code, result["code"]), (1, "doppler_write_failed"))
        code, _, result = run(FakeDoppler(drop_after=True))
        self.assertEqual((code, result["code"]), (1, "readback_mismatch"))


if __name__ == "__main__":
    unittest.main()
