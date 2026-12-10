""".github/workflows/hourly.yml and tick-<job>.yml are the parts in .github/workflows-src/hourly joined in file-name order and cut into a caller and reusable workflows, like domains.yml"""

import io
import pathlib
import re
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import regen  # noqa: E402

PARTS = ROOT / ".github/workflows-src/hourly"
GENERATED = ROOT / ".github/workflows/hourly.yml"
SEMANTIC_ACTION = ROOT / ".github/actions/semantic-layer/action.yml"


def check():
    out = io.StringIO()
    with redirect_stdout(out):
        code = regen.main(["--check"])
    return code, out.getvalue()


class HourlyParts(unittest.TestCase):
    def test_semantic_dependency_composite_expands_to_the_same_cache_and_install_steps(self):
        import yaml

        action = yaml.safe_load(SEMANTIC_ACTION.read_text())
        steps = action["runs"]["steps"]
        self.assertEqual(
            [step["name"] for step in steps],
            [
                "Semantic layer (optional shadow; local embedding model)",
                "Pip cache for the semantic layer (requirements-fit.lock)",
                "Install semantic layer",
            ],
        )
        self.assertEqual(
            [step["uses"] for step in steps[:2]], ["actions/cache@0057852bfaa89a56745cba8c7296529d2fc39830"] * 2
        )
        self.assertEqual(steps[0]["with"], {"path": ".cache/fastembed", "key": "fastembed-bge-small-v1"})
        self.assertEqual(
            steps[1]["with"],
            {"path": "~/.cache/pip", "key": "pip-fit-${{ runner.os }}-${{ hashFiles('requirements-fit.lock') }}"},
        )
        self.assertEqual(steps[2]["shell"], "bash")
        self.assertEqual(
            steps[2]["run"],
            'pip install --require-hashes -r requirements-fit.lock || echo "semantic layer unavailable (scoring unchanged)"',
        )

        calls = []
        for path, text in regen.hourly_files().items():
            if not path.name.startswith("tick-"):
                continue
            for job in (yaml.safe_load(text).get("jobs") or {}).values():
                calls.extend(
                    step for step in job.get("steps") or [] if step.get("uses") == "./.github/actions/semantic-layer"
                )
        self.assertEqual(len(calls), 7)
        self.assertEqual(
            {step["if"] for step in calls},
            {
                "${{ inputs.prep_pipeline == 'true' || (github.event_name == 'workflow_dispatch' && (inputs.fit || inputs.publish || inputs.quick)) }}"
            },
        )

    def test_the_generated_files_are_the_parts_joined_and_cut_without_comments(self):
        made = regen.hourly_files()
        self.assertIn(GENERATED, made)
        for path, text in made.items():
            self.assertEqual(text, path.read_text(), f"run python tools/regen.py ({path.name})")
            self.assertNotRegex(path.read_text(), r"(?m)^ {0,8}#", path.name)

    def test_each_part_holds_the_job_its_file_name_says_and_long_jobs_continue_in_lettered_files(self):
        files = sorted(PARTS.glob("*.yml"))
        self.assertEqual(files[0].name, "000-header.yml")
        self.assertTrue(files[0].read_text().endswith("\njobs:\n"))
        job = None
        for path in files[1:]:
            found = re.match(r"^(\d{3})([b-z]?)-(.+)\.yml$", path.name)
            self.assertTrue(found, path.name)
            keys = re.findall(r"^  ([A-Za-z0-9_-]+):\s*(?:#.*)?$", path.read_text(), re.M)
            if found.group(2):
                self.assertEqual((keys, found.group(3)), ([], job), path.name)
            else:
                job = found.group(3)
                self.assertEqual(keys[:1], [job], path.name)

    def test_the_parts_define_the_jobs_the_workflow_runs(self):
        import yaml

        jobs = list(yaml.safe_load(regen.hourly_text())["jobs"])
        self.assertEqual(
            jobs,
            [
                p.stem.split("-", 1)[1]
                for p in sorted(PARTS.glob("*.yml"))
                if re.match(r"^\d{3}-", p.name) and p.name != "000-header.yml"
            ],
        )

    def test_the_parts_sit_outside_the_workflows_folder_so_github_never_runs_them(self):
        self.assertEqual(sorted(p.name for p in (ROOT / ".github/workflows").glob("*hourly*")), ["hourly.yml"])

    def test_a_part_edited_alone_fails_the_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            copy = pathlib.Path(tmp) / "hourly"
            shutil.copytree(PARTS, copy)
            (copy / "080-report.yml").write_text((copy / "080-report.yml").read_text() + "      - run: echo edited\n")
            with mock.patch.object(regen, "HOURLY_PARTS", copy):
                code, out = check()
        self.assertEqual(code, 1)
        self.assertIn("hourly.yml", out)

    def test_the_generated_file_edited_alone_fails_the_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            edited = pathlib.Path(tmp) / "hourly.yml"
            edited.write_text(GENERATED.read_text() + "# edited by hand\n")
            with mock.patch.object(regen, "HOURLY", edited):
                code, out = check()
        self.assertEqual(code, 1)
        self.assertIn("hourly.yml", out)


if __name__ == "__main__":
    unittest.main()
