"""the Doppler trial compares by hash, prints no value, and a Doppler problem is a fixed code with exit 0 (the job keeps
running on Bitwarden).
"""

import json
import re
import unittest
from pathlib import Path

from lifeos.platform import doppler_compare as dc

ROOT = Path(__file__).resolve().parents[2]
NAMES = "TAILSCALE_OAUTH_CLIENT_ID,TAILSCALE_OAUTH_CLIENT_SECRET,IMESSAGE_ALERTS_HOST,NOTION_JIRA_TOKEN"
BW = {
    "TAILSCALE_OAUTH_CLIENT_ID": "tsid-VALUE-1",
    "TAILSCALE_OAUTH_CLIENT_SECRET": "tssecret-VALUE-2",
    "IMESSAGE_ALERTS_HOST": "host-VALUE-3",
    "NOTION_JIRA_TOKEN": "ntn-VALUE-4",
}


def run(doppler, bitwarden=BW, names=NAMES, status="ok", token="dp.st.x", extra=None):
    lines, files = [], {}
    env = {
        "DOPPLER_TOKEN": token,
        "DOPPLER_PROJECT": "life-os",
        "DOPPLER_CONFIG": "prd",
        "COMPARE_NAMES": names,
        "BITWARDEN": json.dumps(bitwarden) if not isinstance(bitwarden, str) else bitwarden,
        **(extra or {}),
    }
    ticks = iter([10.0, 10.25])
    code = dc.main(
        env,
        fetcher=lambda *a: (status, doppler if status == "ok" else None),
        clock=lambda: next(ticks),
        out=lines.append,
    )
    result = json.loads(next(x for x in lines if x.startswith("doppler-compare: "))[len("doppler-compare: ") :])
    return code, result, lines


class Compare(unittest.TestCase):
    def test_a_rotating_name_is_skipped_not_compared(self):
        bw = {**BW, "FOLLOWUP_TODOIST_PERSONAL_TOKEN": "fresh-VALUE"}
        doppler = {**BW, "FOLLOWUP_TODOIST_PERSONAL_TOKEN": "stale-VALUE"}
        code, result, _ = run(doppler, bitwarden=bw, names=NAMES + ",FOLLOWUP_TODOIST_PERSONAL_TOKEN")
        self.assertEqual((code, result["code"], result["matched"], result["total"]), (0, "match", 4, 4))
        self.assertEqual(result["rotating_skipped"], ["FOLLOWUP_TODOIST_PERSONAL_TOKEN"])
        self.assertEqual(result["mismatched"], [])

    def test_a_full_match_by_hash(self):
        code, result, lines = run(dict(BW))
        self.assertEqual(
            (code, result["code"], result["matched"], result["total"], result["doppler_ms"]), (0, "match", 4, 4, 250)
        )
        self.assertTrue(
            all(x.startswith(("::add-mask::", "doppler-compare: ")) for x in lines)
        )  # masks and one counts line, nothing else

    def test_a_multi_line_doppler_value_is_masked_one_line_per_command_and_never_printed_as_text(self):
        value = "{\n  \"type\": \"service_account\",\n  \"private_key\": \"LINE-TWO-SECRET\"\n}"
        lines = []
        dc.main(
            {
                "COMPARE_NAMES": "K",
                "DOPPLER_TOKEN": "t",
                "DOPPLER_PROJECT": "p",
                "DOPPLER_CONFIG": "c",
                "BITWARDEN": "{}",
            },
            fetcher=lambda *a: ("ok", {"K": value}),
            clock=lambda: 0.0,
            out=lines.append,
        )
        self.assertTrue(all(x.startswith(("::add-mask::", "doppler-compare: ")) for x in lines))
        self.assertTrue(all("\n" not in x for x in lines))
        self.assertEqual(
            [x for x in lines if x.startswith("::add-mask::")],
            ["::add-mask::" + l for l in value.splitlines() if l.strip()],
        )

    def test_a_mismatch_names_the_secret_never_the_value(self):
        code, result, lines = run({**BW, "NOTION_JIRA_TOKEN": "different-VALUE"})
        self.assertEqual(
            (code, result["code"], result["matched"], result["mismatched"]), (0, "mismatch", 3, ["NOTION_JIRA_TOKEN"])
        )
        text = "\n".join(x for x in lines if not x.startswith("::add-mask::"))
        for value in list(BW.values()) + ["different-VALUE"]:
            self.assertNotIn(value, text)  # no value, from either side, is printed

    def test_a_name_missing_on_either_side_is_its_own_code(self):
        _, result, _ = run({k: v for k, v in BW.items() if k != "IMESSAGE_ALERTS_HOST"})
        self.assertEqual(
            (result["code"], result["missing_in_doppler"]), ("missing_in_doppler", ["IMESSAGE_ALERTS_HOST"])
        )
        _, result, _ = run(dict(BW), bitwarden={**BW, "NOTION_JIRA_TOKEN": ""})
        self.assertEqual(
            (result["code"], result["missing_in_bitwarden"]), ("missing_in_bitwarden", ["NOTION_JIRA_TOKEN"])
        )
        _, result, _ = run({**BW, "NOTION_JIRA_TOKEN": ""})
        self.assertEqual(result["code"], "missing_in_doppler")  # an empty value is not a match

    def test_a_name_bitwarden_did_not_load_is_not_loaded_never_a_false_missing(self):
        """the loaders passed an empty object, so every live line read missing_in_bitwarden; a name that is in
        neither the input nor the job environment is now `not_loaded`.
        """
        _, result, _ = run(dict(BW), bitwarden={})
        self.assertEqual(
            (result["code"], result["matched"], result["missing_in_bitwarden"], len(result["not_loaded"])),
            ("not_loaded", 0, [], 4),
        )

    def test_values_a_set_env_loader_exported_are_compared_from_the_environment(self):
        env = {k: v for k, v in BW.items()}
        _, result, lines = run(dict(BW), bitwarden={}, extra=env)
        self.assertEqual((result["code"], result["matched"], result["not_loaded"]), ("match", 4, []))
        self.assertFalse([x for x in lines if "VALUE" in x and not x.startswith("::add-mask::")])
        _, result, _ = run(dict(BW), bitwarden={}, extra={**env, "NOTION_JIRA_TOKEN": "changed-in-bitwarden"})
        self.assertEqual((result["code"], result["mismatched"]), ("mismatch", ["NOTION_JIRA_TOKEN"]))

    def test_names_only_in_doppler_are_listed_as_information_and_do_not_fail(self):
        code, result, _ = run({**BW, "SPARE_ONLY_IN_DOPPLER": "x"}, extra={"FAIL_ON_DRIFT": "1"})
        self.assertEqual((code, result["code"], result["extra_in_doppler"]), (0, "match", ["SPARE_ONLY_IN_DOPPLER"]))

    def test_fail_on_drift_exits_one_for_every_code_but_match_and_a_clean_run_exits_zero(self):
        flag = {"FAIL_ON_DRIFT": "1"}
        self.assertEqual(run(dict(BW), extra=flag)[0], 0)
        self.assertEqual(run({**BW, "NOTION_JIRA_TOKEN": "different"}, extra=flag)[0], 1)  # synthetic mismatch
        self.assertEqual(run({k: v for k, v in BW.items() if k != "IMESSAGE_ALERTS_HOST"}, extra=flag)[0], 1)
        self.assertEqual(run(dict(BW), bitwarden={**BW, "NOTION_JIRA_TOKEN": ""}, extra=flag)[0], 1)
        self.assertEqual(run(dict(BW), bitwarden={}, extra=flag)[0], 1)  # nothing loaded proves nothing
        for status in ("doppler_unreachable", "doppler_unauthorized", "doppler_bad_reply"):
            self.assertEqual(run(None, status=status, extra=flag)[0], 1, status)
        self.assertEqual(run({**BW, "NOTION_JIRA_TOKEN": "different"})[0], 0)  # without the flag a problem stays a code

    def test_a_doppler_problem_is_a_fixed_code_and_exit_zero(self):
        for status in ("doppler_unreachable", "doppler_unauthorized", "doppler_bad_reply"):
            code, result, lines = run(None, status=status)
            self.assertEqual((code, result["code"], result["matched"]), (0, status, 0), status)
            self.assertFalse([x for x in lines if x.startswith("::add-mask::")])

    def test_bad_input_never_calls_doppler_and_still_exits_zero(self):
        for kwargs in ({"names": ""}, {"token": ""}, {"bitwarden": "not json"}, {"bitwarden": "[1]"}):
            code, result, _ = run(dict(BW), **kwargs)
            self.assertEqual((code, result["code"], result["doppler_ms"]), (0, "bad_input", None), kwargs)

    def test_step_outputs_and_summary_carry_counts_only(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            out, summary = Path(tmp, "out"), Path(tmp, "sum")
            run(dict(BW), extra={"GITHUB_OUTPUT": str(out), "GITHUB_STEP_SUMMARY": str(summary)})
            self.assertEqual(out.read_text(), "code=match\nmatched=4\ntotal=4\ndoppler_ms=250\n")
            self.assertNotRegex(summary.read_text(), r"VALUE")


class Workflow(unittest.TestCase):
    """the compare runs after every Bitwarden load"""

    def test_doppler_token_is_used_only_as_the_token_of_a_compare_step(self):
        for path in (ROOT / ".github").rglob("*.yml"):
            if path == ROOT / ".github/actions/bws-load/action.yml":
                continue
            from tests import wftext

            text = wftext.text(path)
            self.assertEqual(
                len(re.findall(r"secrets\.DOPPLER_TOKEN", text)),
                text.count("uses: ./.github/actions/doppler-load")
                + len(re.findall(r"^\s+doppler_compare: \$\{\{ secrets\.DOPPLER_TOKEN \}\}$", text, re.M))
                + len(
                    re.findall(r"^\s+DOPPLER_TOKEN: \$\{\{ secrets\.DOPPLER_TOKEN \}\}$", text, re.M)
                ),  # a caller hands it on
                str(path),
            )  # a loader's doppler_compare input is a compare too

    def test_the_trial_step_cannot_fail_the_job_and_nothing_uses_doppler_values(self):
        import yaml

        doc = yaml.safe_load((ROOT / ".github/workflows/profile-sync.yml").read_text())
        steps = doc["jobs"]["sync"]["steps"]
        trial = next(s for s in steps if s.get("id") == "doppler_bws_sync")
        self.assertTrue(trial["continue-on-error"])
        self.assertEqual(trial["uses"], "./.github/actions/doppler-load")
        self.assertEqual(trial["with"]["token"], "${{ secrets.DOPPLER_TOKEN }}")
        self.assertNotIn("doppler_bws_sync", json.dumps([s for s in steps if s is not trial]))
        self.assertEqual(doc["permissions"], {"contents": "read"})
        action = (ROOT / ".github/actions/doppler-load/action.yml").read_text()
        self.assertNotRegex(action, r"uses:")


if __name__ == "__main__":
    unittest.main()
