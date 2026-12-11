#!/usr/bin/env python3
"""Codex PreToolUse hook: refuse the shell commands Claude's repo deny list refuses (force push, branch delete, update-branch).

The list has one home, .claude/settings.json. Exit 2 blocks the command and shows stderr to the agent. A guard, not a sandbox."""

import json
import pathlib
import re
import shlex
import sys
from fnmatch import fnmatchcase

SETTINGS = pathlib.Path(__file__).resolve().parents[1] / ".claude" / "settings.json"
BREAKS = ";&|()\n"


def patterns():
    rules = json.loads(SETTINGS.read_text())["permissions"]["deny"]
    return [re.sub(r":\*$", "*", r[5:-1]) for r in rules if r.startswith("Bash(")]


def segments(command):
    """-> each simple command as words: split at shell operators, env assignments and git's own options dropped, sh -c opened."""
    lex = shlex.shlex(command, posix=True, punctuation_chars=BREAKS)
    lex.whitespace, lex.whitespace_split = " \t\r", True
    try:
        tokens = list(lex)
    except ValueError:  # unbalanced quotes: check the raw words rather than nothing
        tokens = re.findall(r"[;&|()\n]|[^\s;&|()]+", command)
    words = []
    for token in tokens + [";"]:
        if token.strip(BREAKS) or not token:
            words.append(token)
            continue
        while words and re.match(r"\w+=", words[0]):
            words = words[1:]
        if words and words[0].rsplit("/", 1)[-1] in ("sh", "bash", "zsh"):
            for flag, script in zip(words, words[1:]):
                if re.fullmatch(r"-\w*c", flag):
                    yield from segments(script)
        if words and words[0].rsplit("/", 1)[-1] == "git":
            rest = words[1:]
            while rest and rest[0].startswith("-"):
                rest = rest[2:] if rest[0] in ("-C", "-c") else rest[1:]
            words = ["git", *rest]
        if words:
            yield words
        words = []


def refused(command):
    """-> the first deny pattern a part of the command matches, else None."""
    rules = patterns()
    return next((p for w in segments(command) for p in rules if fnmatchcase(" ".join(w), p)), None)


def main():
    given = json.load(sys.stdin).get("tool_input", {})
    command = given.get("command", "") if isinstance(given, dict) else ""
    hit = refused(shlex.join(command) if isinstance(command, list) else command)
    if hit:
        print(f"Refused by the repository block list ({hit}). Do not work around it; tell Jim.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
