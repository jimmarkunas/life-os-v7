"""CI's fast pull request checks, run on this machine before a push, so a trailer, secret or hostname failure shows in seconds.

    python3 tools/ci_fast_checks.py [--root DIR] [--base origin/main]

It runs the same functions as the CI `lint` and `secret-scan` jobs (.github/workflows/pr-tests.yml), on the commits ahead of the base:
the `Agent:` trailer on every commit (tools/agent_trailer_check.py; a merge commit whose other parents are already on the base needs
none), the secret-shape scan of the branch's added lines (tools/secret_diff.py) and the tailnet hostname guard over the tracked files and
those commit messages (tools/tailnet_host_guard.py). It prints CI's own lines and one `ci fast checks:` line, and exits 1 on any failure.
tools/preflight.sh runs it first; lifeos-git push runs main's copy of it. The pull request description is checked by CI and
tools/open_pr.py, since it does not exist before the push.
"""

import argparse
import io
import os
import subprocess
import sys
import time
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

TOOLS = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [TOOLS, os.path.dirname(TOOLS)]

import agent_trailer_check as trailer  # noqa: E402
import tailnet_host_guard as hostname  # noqa: E402

from tools import secret_diff  # noqa: E402


def git(root, *args, check=True):
    done = subprocess.run(["git", "-C", root, *args], capture_output=True, text=True)
    if check and done.returncode:
        raise RuntimeError(f"git {args[0]} failed")
    return done


def commits(root, base):
    """-> [(sha, message, [parent shas])] of the commits ahead of `base`, oldest first."""
    out = []
    for sha in git(root, "rev-list", "--reverse", f"{base}..HEAD").stdout.split():
        parents = git(root, "log", "-1", "--format=%P", sha).stdout.split()
        out.append((sha, git(root, "log", "-1", "--format=%B", sha).stdout, parents))
    return out


def failures(root, base):
    """-> [CI's failure lines]; empty when every fast check passes."""
    found = commits(root, base)

    def on_main(sha):
        return git(root, "merge-base", "--is-ancestor", sha, base, check=False).returncode == 0

    bad = trailer.missing("", found, trailer.merged_from_main(found, on_main))[1]
    lines = [trailer.commits_error(bad).strip()] if bad else []
    fork = git(root, "merge-base", base, "HEAD").stdout.strip()
    diff = git(root, "diff", "--no-color", "--unified=0", fork, "HEAD", "--", ".").stdout
    said = io.StringIO()
    with redirect_stdout(said), redirect_stderr(said):
        status = secret_diff.main(diff)
    if status:
        lines += said.getvalue().strip().splitlines()
    texts = {f"commit {sha[:7]}": message for sha, message, _ in found}
    hits = hostname.scan_files(hostname.tracked_files(Path(root))) + hostname.scan_files(texts)
    lines += [f"{path}: {category} detected" for path, category in hits]
    if hits:
        lines.append(f"tailnet guard: {len(hits)} finding(s)")
    return lines


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=os.getcwd())
    ap.add_argument("--base", default="origin/main")
    args = ap.parse_args(argv)
    start = time.time()
    try:
        lines = failures(os.path.abspath(args.root), args.base)
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"ci fast checks: FAIL could not read the branch ({exc})")
        return 1
    for line in lines:
        print(line)
    seconds = round(time.time() - start, 1)
    if lines:
        print(f"ci fast checks: FAIL in {seconds} s (the trailer, secret and hostname checks CI runs)")
        return 1
    print(f"ci fast checks: ok in {seconds} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
