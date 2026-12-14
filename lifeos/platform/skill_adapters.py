"""Thin OpenClaw skill adapters generated from skills.json (one SKILL.md per shared skill).

An adapter only names the skill's trigger and the one existing gateway operation to call; no logic from the skill is copied,
and skills.json is read, never changed. `python -m lifeos.platform.skill_adapters --out DIR` writes DIR/<id>/SKILL.md and
prints names and hashes only. It touches nothing else and restarts nothing.
"""

import argparse
import hashlib
import sys
from pathlib import Path

from lifeos.platform import skill_manifest

# The one gateway operation each shared skill calls (all are operations of the lifeos-buzz buzz_read tool).
CALLS = {
    "context-discovery": (
        'ask_sources',
        '{"question": "<the question>", "ticket": "LIFE-nnn, only when you hold a ticket key; otherwise leave ticket out"}',
    ),
    "current-understanding": (
        'ask_sources',
        '{"question": "current understanding of <subject>", "ticket": "LIFE-nnn, only when you hold a ticket key; otherwise leave ticket out"}',
    ),
    "context-gate": ('ask_sources', '{"question": "<what you are about to show Jim>"}'),
    "commitment-proposals": (
        'send_to_jim',
        '{"subject": "<proposal: owner, due, status>", "urgency": "Today", "key": "<stable key>", "details": "<evidence>"}',
    ),
}


class AdapterError(ValueError):
    """A fixed code only: no_call (a manifest skill has no gateway call listed here)."""


def render(skill):
    if skill["id"] not in CALLS:
        raise AdapterError("no_call")
    operation, arguments = CALLS[skill["id"]]
    return (
        f"---\nname: {skill['id']}\ndescription: {skill['trigger'][0].upper() + skill['trigger'][1:]}. Calls the LIFE OS gateway; holds no logic of its own.\n---\n\n"
        f"# {skill['id']} (skills.json v{skill['version']})\n\n"
        f"Use when: {skill['trigger']}.\n\n"
        f"Call the lifeos-buzz tool buzz_read (in exec code: MCP.lifeosBuzz.buzzRead) with operation {operation} and arguments {arguments}. "
        f"Do nothing else here; the gateway applies the rules and returns the answer. If it refuses or fails, say what it said and stop.\n"
    )


def render_all(skills=None):
    return {s["id"]: render(s) for s in (skills if skills is not None else skill_manifest.load())}


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True)
    out = Path(parser.parse_args(argv).out)
    for name, text in render_all().items():
        target = out / name / "SKILL.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        print(f"{name} {hashlib.sha256(text.encode()).hexdigest()[:12]} {len(text.encode())} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
