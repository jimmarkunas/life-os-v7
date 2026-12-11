"""Run the governed block-native batch for ONE page from a manual workflow run, with no Notion id in the public log.

    python tools/notion_block_batch_dispatch.py     reads page_id, mode, expect_revision, expect_sha256 and max_chars
                                                    from GITHUB_EVENT_PATH (never from the workflow text), needs NOTION_API_TOKEN

mode plan (the default) reads and writes nothing; apply stages the child pages; apply-remove also moves the text out and
proves the rebuild (tools/notion_block_batch.py). unwrap opens a one-toggle page (dry run unless confirm is APPLY); reorganize splits a
reconstructed master's kept text further and rebuilds its manifest (cuts, drop, prefix; dry run unless APPLY);
mark-logical marks a split section logical in its parent (parent_id; dry run unless confirm is APPLY)
(lifeos/platform/notion/nest_split.py). Every Notion id in the result is printed as <id>; states, counts and
hashes stay."""

import contextlib
import io
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import notion_block_batch  # noqa: E402

FLAGS = {"plan": [], "apply": ["--apply"], "apply-remove": ["--apply", "--remove"]}
NOTION_ID = re.compile(
    r"(?<![0-9a-fA-F])(?:[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}|[0-9a-fA-F]{32})(?![0-9a-fA-F])"
)


def spec_of(inputs):
    """-> (spec, flags) for one page; refuses a missing page id or an unknown mode."""
    page = str(inputs.get("page_id") or "").strip()
    mode = str(inputs.get("mode") or "plan").strip()
    if not NOTION_ID.fullmatch(page) or mode not in FLAGS:
        raise ValueError("bad_input")
    item = {"page_id": page, "auto": {"max_chars": int(inputs.get("max_chars") or 10_000)}}
    for key in ("expect_revision", "expect_sha256"):
        if str(inputs.get(key) or "").strip():
            item[key] = str(inputs[key]).strip()
    return {"allow": [page], "items": [item]}, FLAGS[mode]


def redact(text):
    return NOTION_ID.sub("<id>", text)


def nested(inputs, client, out):
    """unwrap / mark-logical (lifeos/platform/notion/nest_split.py) -> exit code."""
    from lifeos.platform.notion import block_batch, nest_split  # noqa: PLC0415

    page, mode = str(inputs.get("page_id") or "").strip(), str(inputs.get("mode")).strip()
    apply = str(inputs.get("confirm") or "").strip() == "APPLY"
    try:
        if mode == "reorganize":
            numbers = lambda name: [int(x) for x in str(inputs.get(name) or "").replace(" ", "").split(",") if x]  # noqa: E731
            result = nest_split.reorganize(
                client,
                page,
                apply,
                int(inputs.get("max_chars") or 10_000),
                numbers("cuts") or None,
                numbers("drop") or None,
                str(inputs.get("prefix") or "Part").strip()[:40],
            )
        elif mode == "unwrap":
            result = nest_split.unwrap(client, page, str(inputs.get("expect_sha256") or "").strip(), apply)
        else:
            parent = str(inputs.get("parent_id") or "").strip()
            if not NOTION_ID.fullmatch(parent):
                raise block_batch.BatchError("bad_input")
            result = nest_split.mark_logical(client, parent, page, apply)
    except block_batch.BatchError as error:
        result = {"state": "refused", "reason": error.reason, **error.detail}
    out.write(redact(json.dumps(result, indent=1)) + "\n")
    return 0 if result.get("state") in ("planned", "done", "already_done") else 1


def main(event_path=None, runner_temp=None, run=notion_block_batch.main, out=sys.stdout, client=None):
    with open(event_path or os.environ["GITHUB_EVENT_PATH"], encoding="utf-8") as handle:
        inputs = json.load(handle).get("inputs") or {}
    if str(inputs.get("mode") or "") in ("unwrap", "mark-logical", "reorganize"):
        if not NOTION_ID.fullmatch(str(inputs.get("page_id") or "").strip()):
            out.write('{"error": "bad_input"}\n')
            return 2
        if client is None:
            from lifeos.platform.notion.notion_adapter import Client  # noqa: PLC0415

            client = Client(os.environ, token_name="NOTION_API_TOKEN", allow_missing_source=True)
        return nested(inputs, client, out)
    try:
        spec, flags = spec_of(inputs)
    except ValueError:
        out.write('{"error": "bad_input"}\n')
        return 2
    path = os.path.join(runner_temp or os.environ.get("RUNNER_TEMP", "/tmp"), "block-batch-spec.json")
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(spec, handle)
    captured = io.StringIO()
    with contextlib.redirect_stdout(captured):
        code = run([path, *flags])
    out.write(redact(captured.getvalue()))
    return code


if __name__ == "__main__":
    sys.exit(main())
