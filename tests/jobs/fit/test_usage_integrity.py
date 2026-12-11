"""usage integrity: missing, invalid or inconsistent token counts are DEGRADED(USAGE_UNAVAILABLE) in every mode and stop
further calls
"""

import contextlib
import io
import json
import os
import pathlib
import re
import stat
import subprocess
import tempfile
import unittest
from unittest import mock
from tests import wftext  # noqa: E402

from lifeos import run as lifeos_run
from lifeos.jobs.fit import cloud
from tests.jobs.fit.test_backlog import Batch
from tests.jobs.fit.test_cloud import Base
from tests.jobs.fit import test_cloud_fit_tables as cloud_fit_tables
from tests.jobs.fit.test_edge import RECEIPT, Endpoint, refusal, reply

try:
    import yaml
except ImportError:
    yaml = None

GOOD = RECEIPT["usage"]


class UsageRule(unittest.TestCase):
    def test_optional_counts_may_be_omitted_or_unavailable_but_never_malformed(self):
        """Career TL review of #353 (2efd914): a present cached / reasoning value that is not an integer was treated as
        clean.
        """
        for key in ("cached_input_tokens", "reasoning_tokens"):
            omitted = {k: v for k, v in GOOD.items() if k != key}
            self.assertTrue(cloud.usage_ok(omitted), key)
            self.assertTrue(cloud.usage_ok({**GOOD, key: "unavailable"}), key)
            self.assertTrue(cloud.usage_ok({**GOOD, key: 0}), key)
            for bad in ("corrupt", "", "UNAVAILABLE", True, False, None, 1.0, {}, [], {"n": 1}, -1):
                self.assertFalse(cloud.usage_ok({**GOOD, key: bad}), (key, bad))

    def test_only_whole_consistent_counts_are_usable(self):
        self.assertTrue(cloud.usage_ok(GOOD))
        for bad in (
            "unavailable",
            None,
            {},
            {**GOOD, "total_tokens": "unavailable"},
            {**GOOD, "input_tokens": -1},
            {**GOOD, "output_tokens": 1.5},
            {**GOOD, "total_tokens": 9},
            {**GOOD, "cached_input_tokens": 5000},
            {**GOOD, "reasoning_tokens": 70},
            {**GOOD, "input_tokens": True},
        ):
            self.assertFalse(cloud.usage_ok(bad), bad)


class CachedTokensConvention(unittest.TestCase):
    """Oracle latched and the batch stopped USAGE_UNAVAILABLE."""

    def test_the_cache_outside_input_convention_is_consistent(self):
        real = {
            "cache_write_tokens": 0,
            "cached_input_tokens": 1408,
            "input_tokens": 186,
            "output_tokens": 60,
            "reasoning_tokens": "unavailable",
            "total_tokens": 1654,
        }
        self.assertTrue(cloud.usage_ok(real))
        self.assertTrue(cloud.usage_ok({**real, "cache_write_tokens": "unavailable"}))
        self.assertTrue(
            cloud.usage_ok(
                {
                    "input_tokens": 100,
                    "cached_input_tokens": 50,
                    "cache_write_tokens": 20,
                    "output_tokens": 10,
                    "total_tokens": 180,
                }
            )
        )
        self.assertTrue(
            cloud.usage_ok(
                {"input_tokens": 1594, "cached_input_tokens": 1408, "output_tokens": 60, "total_tokens": 1654}
            )
        )  # inside, unchanged

    def test_anything_that_fits_neither_convention_is_still_inconsistent(self):
        real = {
            "cache_write_tokens": 0,
            "cached_input_tokens": 1408,
            "input_tokens": 186,
            "output_tokens": 60,
            "total_tokens": 1654,
        }
        for bad in (
            {**real, "total_tokens": 1655},
            {**real, "cached_input_tokens": "unavailable"},
            {k: v for k, v in real.items() if k != "cached_input_tokens"},
            {**real, "cache_write_tokens": "corrupt"},
            {**real, "cache_write_tokens": -1},
            {**real, "reasoning_tokens": 61},
            {**real, "cached_input_tokens": True},
        ):
            self.assertFalse(cloud.usage_ok(bad), bad)


class CanaryStopsWithoutUsage(Base):
    CANARY, stage_run, visible = (
        cloud_fit_tables.CloudFitCanary.CANARY,
        cloud_fit_tables.CloudFitCanary.stage_run,
        cloud_fit_tables.CloudFitCanary.visible,
    )  # its helpers, not its tests

    def test_a_canary_answer_without_usable_counts_is_kept_but_the_tick_reports_usage_unavailable(self):
        for usage in ("unavailable", {**GOOD, "total_tokens": 9}):
            self.setUp()
            self.job(1)
            counts = self.stage_run(self.CANARY, Endpoint(lambda d, u=usage: reply(d, receipt={**RECEIPT, "usage": u})))
            self.assertEqual(
                (counts["cloud_fit"], counts["cloud_promoted"], counts["failed"], counts["cloud_usage_unavailable"]),
                ("DEGRADED(USAGE_UNAVAILABLE)", 1, 1, 1),
                usage,
            )
            self.assertEqual(self.visible(1)[4], "CANARY")  # the answer and its promotion stand

    def test_a_malformed_optional_count_stops_the_canary_like_a_missing_total(self):
        for bad in ("corrupt", True, {"n": 1}):
            self.setUp()
            self.job(1)
            counts = self.stage_run(
                self.CANARY,
                Endpoint(lambda d, b=bad: reply(d, receipt={**RECEIPT, "usage": {**GOOD, "cached_input_tokens": b}})),
            )
            self.assertEqual(
                (counts["cloud_fit"], counts["failed"], counts["cloud_usage_unavailable"]),
                ("DEGRADED(USAGE_UNAVAILABLE)", 1, 1),
                bad,
            )

    def test_oracles_usage_refusal_is_the_same_code_with_no_model_call_and_the_job_stays_askable(self):
        self.job(1)
        counts = self.stage_run(self.CANARY, Endpoint(lambda d: refusal(d, "USAGE_UNAVAILABLE")))
        self.assertEqual(
            (counts["cloud_fit"], counts["cloud_ok"], counts["failed"]), ("DEGRADED(USAGE_UNAVAILABLE)", 0, 1)
        )
        self.assertIsNone(self.visible(1)[4])  # claim released: no model ran


class BatchStopsWithoutUsage(Batch):
    def test_inconsistent_counts_stop_a_batch_after_keeping_that_answer(self):
        self.titled(1, "Program Manager A")
        self.titled(2, "Program Manager B", score=70)
        endpoint = Endpoint(lambda d: reply(d, receipt={**RECEIPT, "usage": {**GOOD, "total_tokens": 9}}))
        counts = self.batch(5, endpoint)
        self.assertEqual(
            (counts["cloud_fit"], len(endpoint.sent), counts["cloud_promoted"], counts["cloud_tokens_total"]),
            ("DEGRADED(USAGE_UNAVAILABLE)", 1, 1, 0),
        )

    def test_a_malformed_reasoning_count_halts_the_batch_after_its_one_answer(self):
        self.titled(1, "Program Manager A")
        self.titled(2, "Program Manager B", score=70)
        endpoint = Endpoint(lambda d: reply(d, receipt={**RECEIPT, "usage": {**GOOD, "reasoning_tokens": "corrupt"}}))
        counts = self.batch(5, endpoint)
        self.assertEqual(
            (counts["cloud_fit"], len(endpoint.sent), counts["cloud_tokens_total"]),
            ("DEGRADED(USAGE_UNAVAILABLE)", 1, 0),
        )
        self.assertEqual(self.status(2), None)  # the halt: job 2 never asked

    def test_oracles_usage_refusal_stops_a_batch_before_any_model_call(self):
        self.titled(1, "Program Manager A")
        endpoint = Endpoint(lambda d: refusal(d, "USAGE_UNAVAILABLE"))
        counts = self.batch(5, endpoint)
        self.assertEqual(
            (counts["cloud_fit"], counts["cloud_ok"], self.status(1)), ("DEGRADED(USAGE_UNAVAILABLE)", 0, None)
        )


class TheCodeReachesThePush(unittest.TestCase):
    """The negative control: a degraded run names USAGE_UNAVAILABLE in the one existing push, once"""

    def run_main(self, counts, output):
        with (
            mock.patch.dict(os.environ, {"GITHUB_OUTPUT": output}),
            mock.patch.object(
                lifeos_run, "STAGES", {**lifeos_run.STAGES, "fit-cloud-backlog": lambda limit, live: counts}
            ),
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            return lifeos_run.main(["fit-cloud-backlog", "--limit", "1", "--live"])

    def test_the_stage_writes_only_a_fixed_code_as_its_step_output(self):
        with tempfile.TemporaryDirectory() as d:
            out = f"{d}/out"
            self.assertEqual(self.run_main({"cloud_fit": "DEGRADED(USAGE_UNAVAILABLE)", "failed": 1}, out), 1)
            self.assertEqual(open(out).read(), "cloud_fit_code=USAGE_UNAVAILABLE\n")
            open(out, "w").close()
            self.assertEqual(self.run_main({"cloud_fit": "OK", "failed": 0}, out), 0)
            self.assertEqual(open(out).read(), "")
            self.assertEqual(self.run_main({"cloud_fit": "DEGRADED(bad; rm -rf /)", "failed": 1}, out), 1)
            self.assertEqual(open(out).read(), "")

    @unittest.skipIf(yaml is None, "PyYAML unavailable")
    def test_a_usage_failure_is_named_in_exactly_one_push_and_a_clean_run_pushes_nothing(self):
        doc = yaml.safe_load(wftext.logical("hourly"))
        finish = doc["jobs"][
            "manual_fit"
        ]  # fit and the backlog batch are the manual_fit job's stages, the tick is finish's
        lanes = next(s for s in finish["steps"] if s.get("id") == "lanes")
        tick_lanes = next(s for s in doc["jobs"]["finish"]["steps"] if s.get("id") == "lanes")
        report = next(s for s in doc["jobs"]["report"]["steps"] if "finish job report" in s.get("name", ""))
        self.assertEqual(finish["outputs"]["codes"], "${{ steps.lanes.outputs.codes }}")
        self.assertEqual(
            report["env"]["CODES"], "${{ needs.finish.outputs.codes }} ${{ needs.manual_fit.outputs.codes }}"
        )
        self.assertIn("${{ steps.tick.outputs.cloud_fit_code }}", tick_lanes["env"]["CODES"])
        for step in ("fit", "fit_cloud_backlog"):
            self.assertIn(f"${{{{ steps.{step}.outputs.cloud_fit_code }}}}", lanes["env"]["CODES"])

        def lanes_run(backlog_outcome, code):
            env_codes = re.sub(
                r"\$\{\{\s*steps\.fit_cloud_backlog\.outputs\.cloud_fit_code\s*\}\}", code, lanes["env"]["CODES"]
            )
            env_codes = re.sub(r"\$\{\{[^}]+\}\}", "", env_codes)
            script = re.sub(
                r"\$\{\{\s*([^}]+?)\s*\}\}",
                lambda m: backlog_outcome if m.group(1) == "steps.fit_cloud_backlog.outcome" else "success",
                lanes["run"],
            )
            with tempfile.TemporaryDirectory() as d:
                done = subprocess.run(
                    ["bash", "-e", "-o", "pipefail", "-c", script],
                    env={**os.environ, "GITHUB_OUTPUT": f"{d}/o", "CODES": env_codes},
                    capture_output=True,
                    text=True,
                )
                return done.returncode, dict(line.split("=", 1) for line in open(f"{d}/o").read().splitlines())

        def report_run(finish_result, stages, codes):
            script = re.sub(
                r"\$\{\{\s*([^}]+?)\s*\}\}",
                lambda m: finish_result if m.group(1) == "needs.finish.result" else "success",
                report["run"],
            )
            with tempfile.TemporaryDirectory() as d:
                shim = pathlib.Path(d, "python3")
                shim.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > "{d}/push"\n')
                shim.chmod(stat.S_IRWXU)
                done = subprocess.run(
                    ["bash", "-e", "-o", "pipefail", "-c", script],
                    env={
                        **os.environ,
                        "PATH": f"{d}:{os.environ['PATH']}",
                        "STAGES": stages,
                        "CODES": codes,
                        "NTFY_TOPIC": "",
                    },
                    capture_output=True,
                    text=True,
                )
                pushed = pathlib.Path(d, "push").read_text().splitlines() if pathlib.Path(d, "push").exists() else None
                return done.returncode, pushed

        code, out = lanes_run("failure", "USAGE_UNAVAILABLE")
        self.assertEqual((code, out["failed"], out["codes"]), (1, "fit_cloud_backlog", "USAGE_UNAVAILABLE"))
        rc, pushed = report_run("failure", out["failed"], out["codes"])
        self.assertEqual(rc, 1)
        self.assertEqual(
            pushed[:5], ["-m", "lifeos.platform.alerts", "push", "--key", "run_failed"]
        )  # the existing path, one call
        body = pushed[pushed.index("--body") + 1]
        self.assertIn("stages: fit_cloud_backlog; codes: USAGE_UNAVAILABLE", body)
        code, out = lanes_run("success", "")
        self.assertEqual((code, out["failed"], out["codes"]), (0, "", ""))
        self.assertEqual(report_run("success", "", ""), (0, None))  # a clean run pushes nothing


if __name__ == "__main__":
    unittest.main()
