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
NOT_LIVE = re.compile(r"\b(?:not|never|no)\s+(?:yet\s+|in\s+|on\s+|a\s+|the\s+)*(?:live|production|first-live)\b", re.I)
DEFAULT_PROOF = "local proof as in the PR"
POLICY_FROM = 1102  # ticket numbers from here on are held to these gates even when they omit the section
NO_SECTION_OK = {"research", "verdict", "uat"}
NUMBER = r"[\d][\d,]*"
BASELINE = re.compile(rf"^[\s*_>-]*baseline\W*:\s*([A-Za-z][\w .-]{{0,40}}?)\s*=\s*({NUMBER})", re.I | re.M)
REACHED = re.compile(rf"^[\s*_>-]*reached\W*:\s*([A-Za-z][\w .-]{{0,40}}?)\s*=\s*({NUMBER})", re.I | re.M)
MEASURED = re.compile(rf"^[\s*_>-]*measured\W*:\s*([A-Za-z][\w .-]{{0,40}}?)\s*=\s*({NUMBER})", re.I | re.M)
FEASIBILITY_NA = re.compile(r"^[\s*_>-]*feasibility\W*:\s*not applicable\W+\S[^\n]{19,}", re.I | re.M)
MIN_RATIO = 0.95  # reached or measured must be at least this share of the known baseline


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


def _number(key):
    found = re.fullmatch(r"LIFE-(\d+)", key or "")
    return int(found.group(1)) if found else 0


def _pairs(rx, text):
    """-> {what: number} from `Name: what = 1,234` lines (the last one for a name wins)."""
    return {w.strip().lower(): int(n.replace(",", "")) for w, n in rx.findall(text or "")}


def _short(base, got):
    """-> None when every baseline is met to MIN_RATIO, else the first shortfall as `what_n_of_m` or `unmeasured_what`."""
    for what, known in base.items():
        if what not in got:
            return f"unmeasured_{what}"
        if got[what] < known * MIN_RATIO:
            return f"{what}_{got[what]}_of_{known}"
    return None


def _held(fields, key):
    """True when the gates apply: the ticket has the section, or it is from the policy date on and is not research, a verdict or a UAT check."""
    present = requirements(fields.get("description"))[0]
    return present or (_number(key) >= POLICY_FROM and not NO_SECTION_OK & set(fields.get("labels") or []))


def feasibility_reason(fields):
    """Gate 2 evidence: the dry run measured the REAL target against a known baseline (`Baseline: pages = 1360`, `Reached: pages = 1360`), because an API that
    answers proves nothing. Or the ticket says why none applies (`Feasibility: not applicable - <reason>`). None, or why it may not be released."""
    text = _text(fields.get("description"))
    if FEASIBILITY_NA.search(text):
        return None
    base = _pairs(BASELINE, text)
    if not base:
        return "feasibility_baseline_missing"
    short = _short(base, _pairs(REACHED, text))
    return None if short is None else "feasibility_not_reached:" + short


def scope_reason(fields, key=None):
    """Gates 1 and 2: None, or why this ticket may not be scoped or released as written."""
    present, ids, _ = requirements(fields.get("description"))
    status = ((fields.get("status") or {}).get("name") or "").lower() if isinstance(fields.get("status"), dict) else ""
    if status in RELEASED:
        return None
    if not present:
        return "requirements_section_missing" if _held(fields, key) else None
    text = _text(fields.get("description"))
    if not ids:
        return "requirements_unmapped"
    said = DELIVERS.search(text)
    if not said:
        return "delivery_scope_unstated"
    if said.group(1).lower() == "slice" and not (REMAINING.search(text) or DISPOSITION.search(text)):
        return "narrowed_without_disposition"
    return feasibility_reason(fields)


def outcome_reason(fields, proof):
    """The operational outcome against the ticket's known baseline: None when it is met or the ticket names no baseline, else why it failed
    (`operational_outcome_failed:pages_2_of_1360`) or was never measured."""
    base = _pairs(BASELINE, _text(fields.get("description")))
    if not base:
        return None
    short = _short(base, _pairs(MEASURED, proof))
    if short is None:
        return None
    return (
        "outcome_unmeasured:" + short[len("unmeasured_") :]
        if short.startswith("unmeasured_")
        else "operational_outcome_failed:" + short
    )


def closure_reason(fields, proof, key=None):
    """Gate 4 for one ticket: None, or why it may not be marked Done on this proof. A keyword is never proof: it needs a measured number, and a known
    baseline must be met."""
    if EXEMPT & set(fields.get("labels") or []):
        return None
    if not requirements(fields.get("description"))[0]:
        return "requirements_section_missing" if _held(fields, key) else None
    text = (proof or "").strip()
    if not text or text == DEFAULT_PROOF:
        return "no_live_proof"
    if not LIVE.search(
        NOT_LIVE.sub(" ", text)
    ):  # "NOT live" and "not in production yet" say the opposite of live proof
        return "synthetic_proof_only"
    if not re.search(r"\d", text):
        return "keyword_only_proof"
    return outcome_reason(fields, text)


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
            why = closure_reason(child, child.get("proof"), child.get("key"))
            if why and not disposed:
                gaps.append(f"{key}: {why}")
    gaps += [f"{rid}: requirement_unmapped" for rid in sorted(set(required) - named)]
    return gaps


def epic_children(jira, key):
    """-> the children of an Epic or parent as `epic_gaps` wants them: key, status, labels, description and the newest `[receipt]` comment."""
    from lifeos.jira.search import search  # noqa: PLC0415

    children = []
    for row in search(jira, f'parent = "{key}"', "status,labels,description"):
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
    return children


def epic_closure_reason(jira, key, fields):
    """Gate 4 for an Epic or parent: None, or `epic_open: ...` naming every gap. The requirement ids are the ones the Epic's own
    `Requirements covered` section names, so closing an Epic needs no hand-typed list; research, verdict and `uat` Epics are exempt."""
    if EXEMPT & set(fields.get("labels") or []):
        return None
    gaps = epic_gaps(requirements(fields.get("description"))[1], epic_children(jira, key))
    return "epic_open: " + "; ".join(gaps) if gaps else None


def main(argv=None, jira=None, out=sys.stdout):
    from lifeos.platform.jira.jira_adapter import Jira  # noqa: PLC0415

    ap = argparse.ArgumentParser(
        prog="python -m lifeos.jira.scope_gate", description="Report what keeps a parent or Epic from closing."
    )
    ap.add_argument("verb", choices=["epic"])
    ap.add_argument("key")
    ap.add_argument("--require", nargs="*", default=[], help="requirement ids that must be named by some child")
    args = ap.parse_args(argv)
    jira = jira or Jira.from_env()
    children = epic_children(jira, args.key)
    gaps = epic_gaps(args.require, children)
    print("\n".join(gaps) if gaps else "no gaps", file=out)
    return 1 if gaps else 0


if __name__ == "__main__":
    sys.exit(main())
