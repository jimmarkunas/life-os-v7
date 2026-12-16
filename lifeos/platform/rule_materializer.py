"""Materialize the REQ-83 changing lock into its checked-in consumer copies.

The Notion page is the authority. This module reads it through the existing V7
Notion client and token, writes only the managed rule block (and the Saturn
machine copy), and embeds a base digest in each generated copy for drift checks.
The hourly drift check runs inside the Buzz gateway (`lifeos.platform.canon_drift`), which reads the page and the
copies through source_read; `--check` here is the same comparison for a caller that holds the Notion read token.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import html
import json
import os
from pathlib import Path
import re
import sys

from lifeos.platform.notion.notion_adapter import Client, NotionError
from lifeos.platform.source_lookup import LookupError_, notion_fetch

ROOT = Path(__file__).resolve().parents[2]
BEGIN = "<!-- BEGIN GENERATED CANON RULE: REQ-83 -->"
END = "<!-- END GENERATED CANON RULE: REQ-83 -->"
DRIFT_KEY = "canon-rule-copy-drift"
DRIFT_SUBJECT = "Canon rule copies need refresh"
DRIFT_URL = "https://github.com/jimmarkunas/life-os-v7/tree/main"
CANON_TITLE = "Unified AI — governed tools, memory, mail and files for every client (LIFE-848)"
TEXT_TARGETS = (
    Path("AGENTS.md"),
    Path("lifeos/platform/assistant_rules.md"),
    Path("docs/agent/assistant-rules.md"),
)
MANIFEST = Path("docs/platform/rule-copy-manifest.json")
MASTER_TARGET = "lifeos/platform/assistant_rules.md"


class RuleMaterializationError(ValueError):
    """A fixed, safe-to-report materialization failure."""


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _plain_canon_rule(text: str) -> str:
    # The changing lock is the one line that starts "Changing:", numbered "3." or not (the page dropped the numbers
    # on Dec 16 2026); a second such line is ambiguous, never guessed.
    found = re.findall(r"^[\s*_-]*(?:3\.\s*)?(?:<b>)?Changing:(?:</b>)?(.*)$", text, flags=re.IGNORECASE | re.MULTILINE)
    if not found:
        raise RuleMaterializationError("canon_rule_missing")
    if len(found) > 1:
        raise RuleMaterializationError("canon_rule_ambiguous")
    rule = html.unescape(re.sub(r"<[^>]+>", "", found[0])).strip()
    if not rule or "revision" not in rule.lower() or "agent inbox" not in rule.lower():
        raise RuleMaterializationError("canon_rule_incomplete")
    return rule


def _targets(root: Path) -> list[Path]:
    roles = sorted((root / "hermes/roles").glob("*/SOUL.md"))
    if not roles:
        raise RuleMaterializationError("role_targets_missing")
    return [*TEXT_TARGETS, *[p.relative_to(root) for p in roles]]


def _short_revision(revision: str) -> str:
    return _sha(revision.encode("utf-8"))[:8]


def _text_output(original: str, revision: str, rule: str, rel: str) -> str:
    if rel == MASTER_TARGET:
        content = rule
    elif rel == "AGENTS.md":
        content = f"For Lock 3, follow the generated gateway rule in `{MASTER_TARGET}`."
    elif rel == "docs/agent/assistant-rules.md":
        content = (
            f"REQ-83's changing rule is maintained in `{MASTER_TARGET}`; this file points to that generated master."
        )
    else:
        content = f"Follow the generated REQ-83 rule in `{MASTER_TARGET}`."
    block = f"{BEGIN}\nCanon revision: {revision}\n{content}\n{END}"
    pattern = re.compile(re.escape(BEGIN) + r".*?" + re.escape(END), flags=re.DOTALL)
    if pattern.search(original):
        return pattern.sub(lambda _: block, original)
    return original + "\n\n" + block + "\n"


def _text_base(original: str) -> str:
    """Return text outside the generated block, preserving edits on either side."""
    pattern = re.compile(r"(?:\n\n)?" + re.escape(BEGIN) + r".*?" + re.escape(END) + r"(?:\n)?", flags=re.DOTALL)
    return pattern.sub("", original, count=1)


def _saturn_output(raw: str, revision: str, rule: str) -> str:
    try:
        doc = json.loads(raw)
        doctrine = doc["doctrine"]
    except (ValueError, KeyError, TypeError):
        raise RuleMaterializationError("saturn_copy_invalid") from None
    for key in ("canon_revision", "changing_lock", "generated_from", "copy_base_sha256"):
        doctrine.pop(key, None)
    doctrine["canon_revision"] = revision
    doctrine["changing_lock"] = {"source": "REQ-83", "master": MASTER_TARGET, "revision": revision}
    doctrine["generated_from"] = "REQ-83"
    return json.dumps(doc, indent=2, ensure_ascii=False) + "\n"


def _rule_revision(root: Path, revision: str, rule: str) -> str:
    """The revision the copies carry: the one already in the manifest while canon's rule text is unchanged, so an edit
    elsewhere on the canon page neither stales nor rewrites a copy (Jim, Dec 15 2026 10:34 PM CT); else `revision`."""
    try:
        prior = json.loads((root / MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return revision
    held = prior.get("canon_revision") if isinstance(prior, dict) else None
    if isinstance(held, str) and held and prior.get("rule_sha256") == _sha(rule.encode("utf-8")):
        return held
    return revision


def render(root: Path, revision: str, canon_text: str) -> dict[str, bytes]:
    """Build the full deterministic set of generated bytes without writing files."""
    if not revision or "\n" in revision or "\r" in revision:
        raise RuleMaterializationError("canon_revision_missing")
    rule = _plain_canon_rule(canon_text)
    revision = _rule_revision(root, revision, rule)
    rendered: dict[str, bytes] = {}
    try:
        prior = json.loads((root / MANIFEST).read_text(encoding="utf-8"))
        prior_copies = prior.get("copies", {})
    except (OSError, ValueError, AttributeError):
        prior_copies = {}
    copy_hashes = {}
    for rel in _targets(root):
        try:
            original = (root / rel).read_text(encoding="utf-8")
        except OSError:
            raise RuleMaterializationError("target_unavailable") from None
        name = rel.as_posix()
        base_hash = prior_copies.get(name, {}).get("base_sha256") or _sha(_text_base(original).encode("utf-8"))
        output = _text_output(original, _short_revision(revision), rule, name).encode("utf-8")
        rendered[name] = output
        copy_hashes[name] = {"base_sha256": base_hash, "output_sha256": _sha(output)}
    saturn = Path("docs/platform/saturn-foundation.json")
    try:
        raw = (root / saturn).read_text(encoding="utf-8")
    except OSError:
        raise RuleMaterializationError("saturn_copy_unavailable") from None
    saturn_output = _saturn_output(raw, _short_revision(revision), rule).encode("utf-8")
    rendered[saturn.as_posix()] = saturn_output
    copy_hashes[saturn.as_posix()] = {"output_sha256": _sha(saturn_output)}
    metadata = {
        "schema": "req83-rule-copies/1",
        "source": "REQ-83",
        "canon_revision": revision,
        "rule_sha256": _sha(rule.encode("utf-8")),
        "short_revision": _short_revision(revision),
        "copies": copy_hashes,
    }
    rendered[MANIFEST.as_posix()] = (json.dumps(metadata, indent=2, sort_keys=True) + "\n").encode("utf-8")
    return rendered


def canon_client(environ):
    """-> the read-only Notion client for the canon page, or raises `canon_source_unconfigured`."""
    token = (environ.get("NOTION_READONLY_TOKEN") or "").strip()
    if not token:
        raise RuleMaterializationError("canon_source_unconfigured")
    return Client(
        {"NOTION_READONLY_TOKEN": token, "RULE_SOURCE": "unused"},
        token_name="NOTION_READONLY_TOKEN",
        source_name="RULE_SOURCE",
    )


def canon_page_id(client) -> str:
    """Resolve the canon page by its stable title and require exactly one exact match. The real Notion id stays in
    the API response, never in this repo."""
    reply = client.call(
        "POST",
        "/search",
        {"query": CANON_TITLE, "page_size": 100, "filter": {"property": "object", "value": "page"}},
    )
    matches = [page for page in reply.get("results", []) if _notion_title(page) == CANON_TITLE]
    if len(matches) != 1:
        raise RuleMaterializationError("canon_source_missing" if not matches else "canon_source_ambiguous")
    return matches[0].get("id")


def canon_revision(modified: datetime) -> str:
    """The one spelling of a canon revision, shared by the writer and every drift check."""
    return modified.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _live_canon(environ=None, client=None, now=None):
    environ = os.environ if environ is None else environ
    token_client = canon_client(environ)
    client = client or token_client
    try:
        page = notion_fetch(client)(canon_page_id(client))
    except RuleMaterializationError:
        raise
    except LookupError_ as error:
        raise RuleMaterializationError(error.reason) from None
    except NotionError:
        raise RuleMaterializationError("canon_source_unavailable") from None
    except Exception:  # noqa: BLE001 - live-source failures stay fixed and secret-free
        raise RuleMaterializationError("canon_source_unavailable") from None
    return canon_revision(page["modified"]), page["text"]


def _notion_title(page: dict) -> str:
    """Extract a Notion page's title without retaining its page identifier."""
    properties = page.get("properties")
    if isinstance(properties, dict):
        for value in properties.values():
            if isinstance(value, dict) and value.get("type") == "title":
                return "".join(piece.get("plain_text", "") for piece in value.get("title", []))
    title = page.get("title")
    if isinstance(title, list):
        return "".join(piece.get("plain_text", "") for piece in title if isinstance(piece, dict))
    return ""


def inspect(root: Path, revision: str, canon_text: str) -> list[str]:
    """-> the drifted copies; a copy is stale only when its rule text differs from canon's (see `_rule_revision`)."""
    revision = _rule_revision(root, revision, _plain_canon_rule(canon_text))
    expected = render(root, revision, canon_text)
    drift, stale = [], False
    for rel, data in expected.items():
        try:
            actual = (root / rel).read_bytes()
        except OSError:
            drift.append(rel)
            continue
        if rel == MANIFEST.as_posix():
            try:
                manifest = json.loads(actual)
                for name, spec in manifest.get("copies", {}).items():
                    if "base_sha256" not in spec:
                        continue
                    target = root / name
                    current_base = _text_base(target.read_text(encoding="utf-8")).encode("utf-8")
                    if _sha(current_base) != spec["base_sha256"]:
                        drift.append(name)
            except (ValueError, OSError, AttributeError, TypeError):
                drift.append(rel)
        elif rel == "docs/platform/saturn-foundation.json":
            try:
                stale |= json.loads(actual).get("doctrine", {}).get("canon_revision") != _short_revision(revision)
            except (ValueError, AttributeError):
                stale = True
        else:
            found = re.search(rb"Canon revision: ([^\r\n]+)", actual)
            stale |= bool(found and found.group(1).decode("ascii", errors="replace") != _short_revision(revision))
        if actual != data:
            drift.append(rel)
    if stale:
        drift.insert(0, "stale-revision")
    return list(dict.fromkeys(drift))


def materialize(root: Path, revision: str, canon_text: str) -> list[str]:
    rendered = render(root, revision, canon_text)
    changed = []
    for rel, data in rendered.items():
        target = root / rel
        if not target.exists() or target.read_bytes() != data:
            target.write_bytes(data)
            changed.append(rel)
    return changed


def _notify(drift: list[str], error: str | None = None) -> None:
    from lifeos.platform.inbox import inbox_send

    env = os.environ
    token = (env.get("NOTION_READONLY_TOKEN") or "").strip()
    if not token:
        raise RuleMaterializationError("inbox_unconfigured")
    client = Client(
        {"NOTION_READONLY_TOKEN": token, "NOTION_INBOX_VIEW_SOURCE": "unused"},
        token_name="NOTION_READONLY_TOKEN",
        source_name="NOTION_INBOX_VIEW_SOURCE",
    )
    names = ", ".join(drift[:12]) if drift else "canon source unreadable"
    details = f"Finding: {names}."
    if error:
        details += f" Read status: {error}."
    result = inbox_send.deliver(
        {
            "from": "v7-tick",
            "subject": DRIFT_SUBJECT,
            "urgency": "Today",
            "workspace": "Personal",
            "link": DRIFT_URL,
            "details": details,
            "key": DRIFT_KEY,
        },
        client,
    )
    if not result.get("ok"):
        raise RuleMaterializationError("inbox_delivery_failed")


def check_live(root: Path = ROOT, environ=None, client=None, now=None) -> list[str]:
    try:
        revision, text = _live_canon(environ=environ, client=client, now=now)
        drift = inspect(root, revision, text)
        if drift:
            _notify(drift)
        return drift
    except RuleMaterializationError as error:
        _notify([], error=str(error))
        return [str(error)]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true", help="materialize from the current REQ-83 page")
    mode.add_argument("--check", action="store_true", help="check copy hashes and report drift to Agent Inbox")
    parser.add_argument("--root", type=Path, default=ROOT, help=argparse.SUPPRESS)
    parser.add_argument("--live", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--limit", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    try:
        revision, text = _live_canon()
        if args.write:
            changed = materialize(args.root, revision, text)
            print(f"rule-copies: written={len(changed)} revision={revision}")
            return 0
        drift = inspect(args.root, revision, text)
        if drift:
            _notify(drift)
            print(f"rule-copies: drift={len(drift)} inbox=deduplicated")
            return 1
        print(f"rule-copies: clean revision={revision}")
        return 0
    except RuleMaterializationError as error:
        try:
            _notify([], str(error))
            print(f"rule-copies: failed={error} inbox=deduplicated", file=sys.stderr)
        except RuleMaterializationError:
            print(f"rule-copies: failed={error}; inbox_delivery_failed", file=sys.stderr)
        return 1
    except OSError:
        try:
            _notify([], "target_write_failed")
            print("rule-copies: failed=target_write_failed inbox=deduplicated", file=sys.stderr)
        except RuleMaterializationError:
            print("rule-copies: failed=target_write_failed; inbox_delivery_failed", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
