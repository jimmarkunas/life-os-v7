"""Thin OpenClaw and Hermes skill adapters generated from skills.json (one SKILL.md per shared skill).

An adapter only names the skill's trigger and the one existing gateway operation to call; no logic from the skill is copied,
and skills.json is read, never changed. `python -m lifeos.platform.skill_adapters --out DIR [--target openclaw|hermes]` writes
DIR/<id>/SKILL.md (openclaw is the default; hermes names the call the way Hermes does, mcp__lifeos_buzz__buzz_read) and prints names and hashes only. It touches nothing else and restarts nothing.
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
    "professional-voice": (
        'ask_sources',
        '{"question": "Use the current Jim Voice Engine workflow for <format>. Retrieve only current authorized Voice DNA, applicable channel rules and 3–6 relevant training examples for this brief: <brief>. Return draft-only workflow and source/fact requirements; do not send or publish."}',
    ),
    "context-gate": ('ask_sources', '{"question": "<what you are about to show Jim>"}'),
    "commitment-proposals": (
        'send_to_jim',
        '{"subject": "<proposal: owner, due, status>", "urgency": "Today", "key": "<stable key>", "details": "<evidence>"}',
    ),
}


class AdapterError(ValueError):
    """A fixed code only: no_call (a manifest skill has no gateway call listed here) or no_target."""


# How each runtime names the one gateway tool: OpenClaw in exec code, Hermes as its MCP tool name.
TOOL_PHRASE = {
    "openclaw": "the lifeos-buzz tool buzz_read (in exec code: MCP.lifeosBuzz.buzzRead)",
    "hermes": "the lifeos-buzz tool mcp__lifeos_buzz__buzz_read",
}


# Hermes shows only the first 60 characters of a skill description in its skills index (SKILL_PROMPT_DESC_LIMIT) and picks a skill from that line, so its
# description is the trigger alone, without the leading article, and nothing after it. One trigger is 61 characters even then; it gets this shorter line.
HERMES_DESC_LIMIT = 60
HERMES_SHORT = {
    "context-discovery": "Person, company, commitment or past-decision question",
    "professional-voice": "Draft or revise writing in a supported professional format",
}


def description(skill, target):
    trigger = skill["trigger"]
    if target != "hermes":
        return f"{trigger[0].upper() + trigger[1:]}. Calls the LIFE OS gateway; holds no logic of its own."
    words = trigger.split(" ", 1)
    text = words[1] if words[0] in ("a", "an", "the") else trigger
    text = text[0].upper() + text[1:]
    return text if len(text) <= HERMES_DESC_LIMIT else HERMES_SHORT[skill["id"]]


def render(skill, target="openclaw"):
    if skill["id"] not in CALLS:
        raise AdapterError("no_call")
    if target not in TOOL_PHRASE:
        raise AdapterError("no_target")
    operation, arguments = CALLS[skill["id"]]
    followup = (
        " Use the returned current workflow and authorized examples to produce one draft for the caller's brief. "
        "Keep fact flags and source receipt separate from copy; if retrieval is refused, incomplete or unavailable, stop and report that gap. Never send, post, schedule or make a commitment."
        if skill["id"] == "professional-voice"
        else " Do nothing else here; the gateway applies the rules and returns the answer."
    )
    return (
        f"---\nname: {skill['id']}\ndescription: {description(skill, target)}\n---\n\n"
        f"# {skill['id']} (skills.json v{skill['version']})\n\n"
        f"Use when: {skill['trigger']}.\n\n"
        f"Call {TOOL_PHRASE[target]} with operation {operation} and arguments {arguments}."
        f"{followup} If it refuses or fails, say what it said and stop.\n"
    )


def render_all(skills=None, target="openclaw"):
    return {s["id"]: render(s, target) for s in (skills if skills is not None else skill_manifest.load())}


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True)
    parser.add_argument("--target", choices=sorted(TOOL_PHRASE), default="openclaw")
    args = parser.parse_args(argv)
    out = Path(args.out)
    for name, text in render_all(target=args.target).items():
        target = out / name / "SKILL.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        print(f"{name} {hashlib.sha256(text.encode()).hexdigest()[:12]} {len(text.encode())} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
