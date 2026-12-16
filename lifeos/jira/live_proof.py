"""Work is Done only when it is shown working live, and work needing new access is released only with Jim's approval named (Jim, Dec 15 2026).

`done_reason(key, texts)`: a LIFE ticket moves to Done only when its description or one comment has a `Live proof` section with three lines,
`Release:` (the running release id), `Time:` (when it ran) and `Event:` or `Read-back:` (a live event or read-back id). A section that rests
on a stand-in (fixture, dry run, mock, synthetic, test suite, unit tests) is refused; the reason and the fix are in `message(...)`.
`access_reason(text)`: the `Access needed` section lists each grant, write right or tick permission with Jim's approval comment id, or says
`none`. Stdlib only and Python 3.9: release.py, closeout.py and the Mac Jira tool (installed beside it) share this file."""

import re

LIFE_KEY = re.compile(r"^LIFE-[0-9]+$")
PROOF_HEAD = re.compile(r"^[#*_\s]*live proof\b", re.I)
ACCESS_HEAD = re.compile(r"^[#*_\s]*access needed\b", re.I)
KNOWN_HEADS = (
    "outcome",
    "done when",
    "jim must do first",
    "not in scope",
    "buzz route",
    "who verifies",
    "access needed",
    "live proof",
    "why",
    "exact targets",
    "paths",
    "human steps",
    "dry run",
    "decisions pre-made",
    "rollback",
    "executing agent",
    "verifier",
    "requirements covered",
    "story points",
)
NEXT_HEAD = re.compile(r"^[#*_\s]*(?:" + "|".join(re.escape(h) for h in KNOWN_HEADS) + r")\b", re.I)
SPAN = 12  # a section is at most this many lines after its heading
FIELD = r"^[\s*_>•-]*(?:{})\s*(?:id\s*)?[:=]\s*(\S.*)$"
RELEASE = re.compile(FIELD.format("release|running release"), re.I)
TIME = re.compile(FIELD.format("time|when"), re.I)
EVENT = re.compile(FIELD.format("live event|event|read-?back"), re.I)
RELEASE_ID = re.compile(r"\b(?:[0-9a-f]{7,40}|[A-Za-z][\w.-]*[0-9][\w./-]*)\b")
WHEN = re.compile(
    r"\b20[0-9]{2}-[01][0-9]-[0-3][0-9]|\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.? [0-3]?[0-9],? 20[0-9]{2}",
    re.I,
)
EVENT_ID = re.compile(r"\b(?:[0-9][0-9_-]{2,}|[0-9a-f]{7,64}|[A-Za-z][\w-]*-[0-9]{2,}[\w-]*)\b")
STAND_IN = re.compile(
    r"\b(fixtures?|dry[- ]?run|mock(?:ed|s)?|fakes?|stand-?ins?|synthetic|test suite|unit tests?|pytest|unittest|local tests?|simulat\w*)\b",
    re.I,
)
COMMENT_ID = re.compile(r"\bcomment\D{0,12}([0-9]{4,})|focusedCommentId=([0-9]+)", re.I)
NONE_LINE = re.compile(r"^[\s*_>•:-]*\(?none\)?[.\s]*$", re.I)

MESSAGES = {
    "live_proof_missing": 'no "Live proof" section. Add one with three lines: Release: <the running release id>, Time: <when it ran>, Event: <a live event or read-back id>.',
    "live_proof_no_release": 'the "Live proof" section names no running release id (Release: <id>).',
    "live_proof_no_time": 'the "Live proof" section has no time (Time: <date and time>).',
    "live_proof_no_event": 'the "Live proof" section names no live event or read-back id (Event: <id>).',
    "live_proof_stand_in": "the proof rests on a stand-in ({what}): a fixture, dry run, mock, synthetic run or test suite is not live proof. Prove it on the running release.",
    "access_needed_empty": 'the "Access needed" section is empty: list each grant, write right or tick permission with Jim\'s approval comment id, or write "none".',
    "access_not_approved": 'an "Access needed" item has no approval comment id from Jim ({what}).',
}


def lines_of(text):
    return [line.replace("\\", "").strip() for line in (text or "").splitlines()]


def section(text, head):
    """-> the lines of the first section whose heading matches `head` (the heading line first), or None."""
    lines = lines_of(text)
    for index, line in enumerate(lines):
        if head.match(line):
            out = [line]
            for later in lines[index + 1 : index + 1 + SPAN]:
                if NEXT_HEAD.match(later) and not head.match(later):
                    break
                out.append(later)
            return out
    return None


def _field(lines, rx, valid):
    for line in lines:
        found = rx.match(line)
        if found and valid.search(found.group(1)):
            return found.group(1)
    return None


def proof_reason(text):
    """-> None when this one text carries a complete live proof, else (code, detail)."""
    lines = section(text, PROOF_HEAD)
    if lines is None:
        return ("live_proof_missing", "")
    stand_in = STAND_IN.search("\n".join(lines))
    if stand_in:
        return ("live_proof_stand_in", stand_in.group(1).lower())
    if not _field(lines, RELEASE, RELEASE_ID):
        return ("live_proof_no_release", "")
    if not _field(lines, TIME, WHEN):
        return ("live_proof_no_time", "")
    if not _field(lines, EVENT, EVENT_ID):
        return ("live_proof_no_event", "")
    return None


def done_reason(key, texts):
    """-> None when the LIFE ticket `key` may move to Done (one of `texts`, its description and comments, has a complete live proof), else
    (code, detail). Other projects are not held here."""
    if not LIFE_KEY.match(str(key or "")):
        return None
    worst = ("live_proof_missing", "")
    for text in texts:
        why = proof_reason(text)
        if why is None:
            return None
        if why[0] != "live_proof_missing" and worst[0] == "live_proof_missing":
            worst = why  # a section that exists but falls short says more than "missing"
    return worst


def access_reason(text):
    """-> None, or the release refusal for the `Access needed` section (a missing section is the caller's `missing_section`)."""
    lines = section(text, ACCESS_HEAD)
    if lines is None:
        return None
    head_rest = ACCESS_HEAD.sub("", lines[0], count=1).strip(" :*_-")
    items = ([head_rest] if head_rest else []) + [line for line in lines[1:] if line.strip(" *_>•-")]
    if not items:
        return "access_needed_empty"
    if len(items) == 1 and NONE_LINE.match(items[0]):
        return None
    for item in items:
        if NONE_LINE.match(item):
            continue
        if not COMMENT_ID.search(item):
            return "access_not_approved:" + re.sub(r"[^\w .,/-]", "", item)[:60].strip()
    return None


def message(key, why):
    """-> one line a person reads: what stopped the move and how to fix it."""
    if isinstance(why, tuple):
        code, what = why
    else:
        code, _, what = str(why).partition(":")
    text = MESSAGES.get(code, code).format(what=what)
    return f"{key} cannot move: {text}"
