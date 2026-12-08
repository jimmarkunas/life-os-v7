"""Rule markers: a rule that tests guard carries `<!-- rule:<id> -->` on its own line in AGENTS.md or a docs/agent file, so a test finds the rule by id
and checks only stable tokens (commands, ids, names) instead of prose. Rewording a rule never needs a test edit; deleting it or its tokens does."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FILES = [ROOT / "AGENTS.md", ROOT / "CLAUDE.md", *sorted((ROOT / "docs" / "agent").glob("*.md"))]


def rule(rule_id):
    """-> the one line that carries the marker for `rule_id`; raises AssertionError if there is not exactly one."""
    found = [
        line
        for path in FILES
        for line in path.read_text().splitlines()
        if re.search(rf"<!-- rule:{re.escape(rule_id)} -->", line)
    ]
    assert len(found) == 1, f"rule marker {rule_id!r} appears {len(found)} times (need exactly one)"
    return found[0]
