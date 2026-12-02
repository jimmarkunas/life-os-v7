"""Run the governed block-native batch from a JSON spec: dry run by default; --apply stages, --remove also moves.

Spec: {"allow": [exact page ids], "items": [{"page_id", "expect_revision", "expect_sha256", "auto": {"max_chars"} | "parts": [...],
"protect": [block ids], "title_prefix"}]}. Uses the one existing Notion integration token already named for the governed writers;
prints ids, counts and hashes only, never page text.
"""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from lifeos.platform import block_batch, full_width  # noqa: E402
from lifeos.platform.notion_client import Client  # noqa: E402


def main(argv=None, environ=os.environ, client=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("spec")
    ap.add_argument("--apply", action="store_true", help="stage the child pages and the manifest")
    ap.add_argument("--remove", action="store_true", help="with --apply: move the originals out and prove the rebuild")
    ap.add_argument("--plain-pages", action="store_true", help="make children without the Full Width template")
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--token-name", default="NOTION_API_TOKEN")
    args = ap.parse_args(argv)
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
            make_page=block_batch.plain_page if args.plain_pages else full_width.create,
            workers=args.workers,
        )
    except block_batch.BatchError as error:
        print(json.dumps({"error": error.reason, **error.detail}))
        return 2
    print(json.dumps(results, indent=1))
    return 0 if all(r["state"] in ("planned", "staged", "done", "already_done") for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
