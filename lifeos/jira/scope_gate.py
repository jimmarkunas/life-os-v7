"""Approved requirements are never silently narrowed, and research, design or synthetic proof never counts as delivery.

Pure checks on ticket text and Jira fields; no network, no store, no workflow. A ticket with a `Requirements covered` section
(older tickets are not migrated) is held to four gates: scoping and release (`scope_reason`, called by `release.gate`: it
names requirement ids, says `Delivers: complete` or `slice`, and a slice names what remains or cites an owner disposition),
implementation (the regression tests), and closure (`closure_reason` in closeout needs live proof; `epic_gaps` and the
`epic` command list what keeps a parent open). Done by the Jira screen or plain API is not stopped here: that needs a Jira
workflow validator, an owner-only step. Details: docs/policy/integrated-delivery.md."""

import argparse
import re
import sys

from lifeos.jira.release import text_of

SECTION = re.compile(r"^[#*\s]*requirements covered\b[^\n]*$", re.I | re.M)
STOP = re.compile(r"^(?:#{1,6}\s|\*\*[^\n]+\*\*\s*$)", re.M)
REQ_ID = re.compile(r"\b(?:REQ-\d+|BM-\d+|UM-[GD]\d+|SI-\d+|SG-\d+|GI-\d+|[QOD]\d{1,3}|W\d)\b")
DELIVERS = re.compile(r"^[\s*_>-]*delivers\W*:\W*(complete|slice)\b", re.I | re.M)
REMAINING = re.compile(r"^[\s*_>-]*remaining\W*:[^\n]*\bLIFE-\d+", re.I | re.M)
DISPOSITION = re.compile(r"^[\s*_>-]*owner disposition\W*:\W*\S[^\n]{9,}", re.I | re.M)
EXEMPT = {"research", "verdict"}
RELEASED = {
    "agent go",
    "in progress",
    "agent uat",
    "human uat",
    "done",
}  # already released by the owner: scope is held at release, not at start of work
LIVE = re.compile(r"\b(live|production|first-live)\b", re.I)
DEFAULT_PROOF = "local proof as in the PR"


def _text(description):
    return description if isinstance(description, str) else text_of(description or "")


def requirements(description):
    """-> (section present, ids named in it, the section text)."""
    text = _text(description)
    found = SECTION.search(text)
    if not found:
        return False, [], ""
    rest = text[found.end() :]
    stop = STOP.search(rest)
    body = rest[: stop.start()] if stop else rest
    return True, sorted(set(REQ_ID.findall(body))), body


def scope_reason(fields):
    """Gates 1 and 2: None, or why this ticket may not be scoped or released as written."""
    present, ids, _ = requirements(fields.get("description"))
    status = ((fields.get("status") or {}).get("name") or "").lower() if isinstance(fields.get("status"), dict) else ""
    if not present or status in RELEASED:
        return None
    text = _text(fields.get("description"))
    if not ids:
        return "requirements_unmapped"
    said = DELIVERS.search(text)
    if not said:
        return "delivery_scope_unstated"
    if said.group(1).lower() == "slice" and not (REMAINING.search(text) or DISPOSITION.search(text)):
        return "narrowed_without_disposition"
    return None


def closure_reason(fields, proof):
    """Gate 4 for one ticket: None, or why it may not be marked Done on this proof."""
    present, _, _ = requirements(fields.get("description"))
    if not present or EXEMPT & set(fields.get("labels") or []):
        return None
    text = (proof or "").strip()
    if not text or text == DEFAULT_PROOF:
        return "no_live_proof"
    return None if LIVE.search(text) else "synthetic_proof_only"


def epic_gaps(required, children):
    """-> the gaps that keep an Epic or parent open. `children`: dicts with key, status, labels, description, proof (the receipt
    text or ''). A required id is covered when a child's section names it; a child's own `Owner disposition:` clears its gap."""
    gaps, named = [], set()
    for child in children:
        present, ids, _ = requirements(child.get("description"))
        named.update(ids)
        if not present or EXEMPT & set(child.get("labels") or []):
            continue
        key, disposed = child.get("key"), bool(DISPOSITION.search(_text(child.get("description"))))
        if (child.get("status") or "").lower() != "done":
            if not disposed:
                gaps.append(f"{key}: not_done")
        else:
            why = closure_reason(child, child.get("proof"))
            if why and not disposed:
                gaps.append(f"{key}: {why}")
    gaps += [f"{rid}: requirement_unmapped" for rid in sorted(set(required) - named)]
    return gaps


def main(argv=None, jira=None, out=sys.stdout):
    from lifeos.jira.search import search  # noqa: PLC0415
    from lifeos.platform.jira import Jira  # noqa: PLC0415

    ap = argparse.ArgumentParser(
        prog="python -m lifeos.jira.scope_gate", description="Report what keeps a parent or Epic from closing."
    )
    ap.add_argument("verb", choices=["epic"])
    ap.add_argument("key")
    ap.add_argument("--require", nargs="*", default=[], help="requirement ids that must be named by some child")
    args = ap.parse_args(argv)
    jira = jira or Jira.from_env()
    rows = search(jira, f'parent = "{args.key}"', "status,labels,description")
    children = []
    for row in rows:
        fields = row.get("fields") or {}
        comments = jira.get(f"/rest/api/3/issue/{row['key']}/comment", {"orderBy": "-created", "maxResults": 20}) or {}
        proof = next(
            (t for t in (text_of(c.get("body")) for c in comments.get("comments") or []) if t.startswith("[receipt]")),
            "",
        )
        children.append(
            {
                "key": row["key"],
                "status": (fields.get("status") or {}).get("name"),
                "labels": fields.get("labels"),
                "description": fields.get("description"),
                "proof": proof,
            }
        )
    gaps = epic_gaps(args.require, children)
    print("\n".join(gaps) if gaps else "no gaps", file=out)
    return 1 if gaps else 0


if __name__ == "__main__":
    sys.exit(main())
