"""Check a saved transcript for its exact LIFE OS startup revisions.

python3 tools/check_sources_line.py --transcript FILE --bootstrap-revision REV --memory-revision REV
"""

import argparse
import re
import sys
from pathlib import Path

try:
    from lifeos.buzz.startup_rule import sources_line
except ImportError:  # run as a script from tools/
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from lifeos.buzz.startup_rule import sources_line


REVISION = re.compile(r"^[A-Za-z0-9_.:+-]{1,80}$")


def check(text, bootstrap_revision, memory_revision):
    if not isinstance(bootstrap_revision, str) or not REVISION.fullmatch(bootstrap_revision):
        raise ValueError("invalid Agent Bootstrap revision")
    if not isinstance(memory_revision, str) or not REVISION.fullmatch(memory_revision):
        raise ValueError("invalid MEMORY.md revision")
    expected = sources_line(bootstrap_revision, memory_revision)
    return any(line.strip() == expected for line in text.splitlines())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--transcript", required=True, type=Path)
    parser.add_argument("--bootstrap-revision", required=True)
    parser.add_argument("--memory-revision", required=True)
    args = parser.parse_args(argv)
    try:
        text = args.transcript.read_text(encoding="utf-8")
        found = check(text, args.bootstrap_revision, args.memory_revision)
    except (OSError, ValueError) as error:
        print(f"sources-line check failed: {error}", file=sys.stderr)
        return 2
    if not found:
        print("sources-line check failed: exact revision line not found", file=sys.stderr)
        return 1
    print("sources-line check passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
