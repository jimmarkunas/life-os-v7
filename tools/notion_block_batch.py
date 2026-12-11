"""Run the governed block-native batch from a JSON spec: dry run by default; --apply stages, --remove also moves.

Spec: {"allow": [exact page ids], "items": [{"page_id", "expect_revision", "expect_sha256", "auto": {"max_chars"} | "parts": [...],
"protect": [block ids], "title_prefix"}]}. Uses the one existing Notion integration token already named for the governed writers;
prints ids, counts and hashes only, never page text.

--upgrade-ledger LEDGER --ledger-sha256 X --write-list CSV --write-list-sha256 Y --expect N --preimages DIR replaces each listed
legacy manifest with its approved anchored one (lifeos/platform/notion/manifest_upgrade.py): a check-only run by default, --apply writes,
--rollback writes the saved pre-images back. --exclude names pages that must never be in the list.
"""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from lifeos.platform.notion import block_batch, full_width, manifest_upgrade  # noqa: E402
from lifeos.platform.notion.notion_adapter import Client  # noqa: E402


def main(argv=None, environ=os.environ, client=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("spec", nargs="?")
    ap.add_argument("--apply", action="store_true", help="stage the child pages and the manifest")
    ap.add_argument("--remove", action="store_true", help="with --apply: move the originals out and prove the rebuild")
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--token-name", default="NOTION_API_TOKEN")
    ap.add_argument("--upgrade-ledger", help="the approved dry-run ledger (JSON)")
    ap.add_argument("--ledger-sha256")
    ap.add_argument("--write-list", help="the approved write list (CSV)")
    ap.add_argument("--write-list-sha256")
    ap.add_argument("--expect", type=int, help="the approved number of rows")
    ap.add_argument("--preimages", help="private folder for each block's saved text, kept for rollback")
    ap.add_argument("--exclude", action="append", default=[], help="a page id that must not be in the list")
    ap.add_argument("--rollback", action="store_true", help="with --upgrade-ledger: write the saved pre-images back")
    args = ap.parse_args(argv)
    if args.upgrade_ledger:
        return _upgrade(ap, args, environ, client)
    if not args.spec:
        ap.error("a spec or --upgrade-ledger is needed")
    if args.remove and not args.apply:
        ap.error("--remove needs --apply")
    with open(args.spec) as handle:
        spec = json.load(handle)
    client = client or Client(environ, token_name=args.token_name, allow_missing_source=True)
    try:
        results = block_batch.run_batch(
            client,
            spec,
            apply=args.apply,
            remove=args.remove,
            make_page=full_width.create,
            workers=args.workers,
        )
    except block_batch.BatchError as error:
        print(json.dumps({"error": error.reason, **error.detail}))
        return 2
    print(json.dumps(results, indent=1))
    return 0 if all(r["state"] in ("planned", "staged", "done", "already_done") for r in results) else 1


def _upgrade(ap, args, environ, client):
    needed = (args.ledger_sha256, args.write_list, args.write_list_sha256, args.expect, args.preimages)
    if not all(n is not None for n in needed) or (args.apply and args.rollback) or args.remove:
        ap.error("--upgrade-ledger needs --ledger-sha256, --write-list, --write-list-sha256, --expect and --preimages")
    with open(args.upgrade_ledger, "rb") as ledger, open(args.write_list, "rb") as listed:
        ledger_bytes, list_bytes = ledger.read(), listed.read()
    try:
        rows = manifest_upgrade.load(
            ledger_bytes, args.ledger_sha256, list_bytes, args.write_list_sha256, args.expect, args.exclude
        )
    except manifest_upgrade.UpgradeError as error:
        print(json.dumps({"error": error.reason, **error.detail}))
        return 2
    client = client or Client(environ, token_name=args.token_name, allow_missing_source=True)
    results = manifest_upgrade.run(client, rows, args.preimages, apply=args.apply, rollback=args.rollback)
    counts = {}
    for result in results:
        counts[result["state"]] = counts.get(result["state"], 0) + 1
    print(json.dumps({"rows": len(rows), "done": len(results), "counts": counts, "results": results}, indent=1))
    good = manifest_upgrade.OK + (("rolled_back", "skipped") if args.rollback else ())
    return 0 if len(results) == len(rows) and all(r["state"] in good for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
