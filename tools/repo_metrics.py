#!/usr/bin/env python3
"""Compare repository size metrics between two Git refs.

Run from anywhere with `python3 tools/repo_metrics.py`. By default this compares
the pre-wave baseline (0085eb04) with HEAD. Refs can be overridden with
`--before` and `--after`.
"""

import argparse
import re
import subprocess
import tarfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
FAKE_CLASS = re.compile(rb"^[\t ]*class _?Fake", re.MULTILINE)


def metrics(ref):
    """Read the requested files from one Git ref and return the five metrics."""
    process = subprocess.Popen(
        [
            "git",
            "-C",
            str(ROOT),
            "archive",
            "--format=tar",
            ref,
            "lifeos",
            "tests",
            "docs",
            ".github/workflows",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    totals = {"product": 0, "tests": 0, "docs": 0, "workflows": 0, "fakes": 0}
    try:
        with tarfile.open(fileobj=process.stdout, mode="r|*") as archive:
            for member in archive:
                if not member.isfile():
                    continue
                name = member.name
                if name.startswith("lifeos/") and name.endswith(".py"):
                    category = "product"
                elif name.startswith("tests/") and name.endswith(".py"):
                    category = "tests"
                elif name.startswith("docs/") and name.count("/") == 1 and name.endswith(".md"):
                    totals["docs"] += member.size
                    continue
                elif name.startswith(".github/workflows/") and name.endswith(".yml"):
                    totals["workflows"] += 1
                    continue
                else:
                    continue

                content_file = archive.extractfile(member)
                content = content_file.read() if content_file else b""
                totals[category] += content.count(b"\n")
                if category == "tests" and Path(name).name.startswith("test_"):
                    if FAKE_CLASS.search(content):
                        totals["fakes"] += 1
    except Exception:
        process.kill()
        process.wait()
        raise

    error = process.stderr.read().decode("utf-8", errors="replace")
    if process.wait() != 0:
        raise RuntimeError("cannot read Git ref {!r}: {}".format(ref, error.strip()))
    return totals


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before", default="0085eb04", help="Git ref for the baseline")
    parser.add_argument("--after", default="HEAD", help="Git ref for the comparison")
    args = parser.parse_args()

    before = metrics(args.before)
    after = metrics(args.after)
    rows = (
        ("Product Python lines (lifeos)", "product"),
        ("Test Python lines (tests)", "tests"),
        ("Top-level docs/*.md bytes", "docs"),
        ("Workflow YAML files", "workflows"),
        ("Test files defining fakes", "fakes"),
    )
    print("Metric | Before ({}) | After ({}) | Change".format(args.before, args.after))
    for label, key in rows:
        delta = after[key] - before[key]
        print("{} | {:,} | {:,} | {:+,}".format(label, before[key], after[key], delta))


if __name__ == "__main__":
    main()
