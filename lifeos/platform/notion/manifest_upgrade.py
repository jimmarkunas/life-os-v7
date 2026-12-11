"""The one-time anchor upgrade of legacy `reconstruction/v1` manifests, row by row from an approved dry-run ledger.

Each row names one master page, the revision it was read at, its one manifest code block and the exact upgraded manifest; nothing
is derived again here. Before a write the page must still be at that revision, the block must still hash to the old manifest,
the live read must equal the recorded original and the dry run's content hash, every child must still be at its recorded revision,
and the new manifest must differ from the old only by the added anchors. The block's current text is saved to a private pre-image
file, then one PATCH replaces only that block's text. The read-back must show the new manifest, recorded anchors, the same content
and identical blocks, order and children; otherwise the block is written back from its pre-image and the run stops. A row already
upgraded is verified and left alone. Output holds ids, revisions, counts and hashes only, never page text.
"""

import csv
import hashlib
import io
import json
import os
from datetime import datetime, timezone

from lifeos.platform import source_lookup
from lifeos.platform.notion import block_batch, reconstruction

MAX_ROWS = 100
COLUMNS = (
    "page_id",
    "pinned_revision",
    "manifest_block_id",
    "old_manifest_sha256",
    "new_manifest_sha256",
    "content_sha256",
    "content_length",
)
OK = ("dry_run_ok", "upgraded", "already_done")


class UpgradeError(block_batch.BatchError):
    """A row (or the whole run) refused for a fixed reason; detail is ids and counts only."""


def _digest(data):
    return hashlib.sha256(data if isinstance(data, bytes) else data.encode("utf-8")).hexdigest()


def fence(manifest):
    """The code block's text as the reader sees it: the language fence around the manifest JSON, as the dry run hashed it."""
    return "```json\n" + json.dumps(manifest) + "\n```"


def load(ledger_bytes, ledger_sha256, csv_bytes, csv_sha256, expect, exclude=()):
    """-> the approved rows, or UpgradeError for the whole run. Both files must match their approved digests, the ledger's
    eligible rows must equal the write list row for row, every page and block must be unique, none may be excluded, and each
    proposed manifest must hash to its listed new digest."""
    if _digest(ledger_bytes) != ledger_sha256:
        raise UpgradeError("ledger_digest_mismatch")
    if _digest(csv_bytes) != csv_sha256:
        raise UpgradeError("write_list_digest_mismatch")
    pages = json.loads(ledger_bytes)["pages"]
    eligible = {block_batch._key(p["page_id"]): p for p in pages if p.get("class") == "eligible"}
    listed = list(csv.DictReader(io.StringIO(csv_bytes.decode("utf-8"))))
    keys = [block_batch._key(r["page_id"]) for r in listed]
    blocks = [block_batch._key(r["manifest_block_id"]) for r in listed]
    if len(set(keys)) != len(keys) or len(set(blocks)) != len(blocks):
        raise UpgradeError("duplicate_target")
    if len(keys) != expect or len(eligible) != expect or set(keys) != set(eligible) or len(keys) > MAX_ROWS:
        raise UpgradeError("membership_mismatch", listed=len(keys), eligible=len(eligible), expected=expect)
    if set(keys) & {block_batch._key(e) for e in exclude}:
        raise UpgradeError("excluded_target")
    rows = []
    for key, line in zip(keys, listed):
        entry = eligible[key]
        same = (
            line["pinned_revision"] == entry["revision"]
            and all(str(line[c]) == str(entry[c]) for c in COLUMNS[2:])
            and entry.get("matches_original") is True
        )
        if not same or _digest(fence(entry["proposed_manifest"])) != entry["new_manifest_sha256"]:
            raise UpgradeError("ledger_row_mismatch", page=key)
        rows.append(
            {
                **{c: entry[c] for c in COLUMNS[2:]},
                "page_id": key,
                "pinned_revision": entry["revision"],
                "manifest": entry["proposed_manifest"],
            }
        )
    return rows


def only_anchors_added(old, new):
    """True when `new` is `old` with only anchors added: every old key and the original unchanged, the same segments in the
    same order, each child segment identical and each master segment gaining only its `block_ids`."""
    if not isinstance(old, dict) or not isinstance(new, dict):
        return False
    if set(new) - set(old) - {"excluded_blocks", "arrangement"}:
        return False
    if any(new.get(k) != v for k, v in old.items() if k not in ("segments", "excluded_blocks", "arrangement")):
        return False
    if len(old["segments"]) != len(new["segments"]):
        return False
    for was, now in zip(old["segments"], new["segments"]):
        if was["type"] != now["type"]:
            return False
        if was["type"] == "master":
            if {k: v for k, v in now.items() if k != "block_ids"} != was or not isinstance(now.get("block_ids"), list):
                return False
        elif now != was:
            return False
    return True


def _state(fetch, page_id, block_id):
    """-> (master, block text, live text, live details) for the page as it stands now."""
    master = fetch(page_id)
    found = [b for b in master["top"] if b["id"] == block_id]
    if len(found) != 1 or found[0]["type"] != "code":
        raise UpgradeError("manifest_block_missing", page=page_id)
    text, info = reconstruction.live_text(
        master, fetch, source_lookup.SERIALIZER, datetime.now(timezone.utc), (page_id,)
    )
    return master, "\n".join(found[0]["lines"]), text, info


def _shape_of(master, block_id):
    """Every block's id, type, lines and edit time except the manifest block: what an upgrade must leave exactly as it was."""
    return [(b["id"], b["type"], b["lines"], b.get("last_edited_time")) for b in master["top"] if b["id"] != block_id]


def _children(info):
    return sorted((c["page_id"], c["revision"]) for c in info["children"])


def _save_preimage(directory, row, raw, revision):
    os.makedirs(directory, mode=0o700, exist_ok=True)
    os.chmod(directory, 0o700)
    path = os.path.join(directory, f"{row['page_id']}.json")
    record = {
        "page_id": row["page_id"],
        "manifest_block_id": row["manifest_block_id"],
        "revision": revision,
        "old_manifest_sha256": row["old_manifest_sha256"],
        "new_manifest_sha256": row["new_manifest_sha256"],
        "language": (raw.get("code") or {}).get("language"),
        "rich_text": (raw.get("code") or {}).get("rich_text"),
        "saved_at": datetime.now(timezone.utc).isoformat(),
    }
    if os.path.exists(path):  # the first pre-image is the true one; a retry never overwrites it
        with open(path, encoding="utf-8") as handle:
            if json.load(handle)["old_manifest_sha256"] != row["old_manifest_sha256"]:
                raise UpgradeError("preimage_conflict", page=row["page_id"])
        return path
    temp = path + ".tmp"
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(record, handle)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temp, path)
    return path


def _raw_block(client, page_id, block_id, old_sha):
    """The manifest block exactly as Notion holds it: a live code block of this page whose text hashes to the old manifest."""
    raw = client.call("GET", f"/blocks/{block_id}")
    body = raw.get("code") or {}
    parent = block_batch._key((raw.get("parent") or {}).get("page_id", ""))
    text = f"```{body.get('language') or ''}\n{source_lookup._plain(body.get('rich_text'))}\n```"
    if (
        raw.get("type") != "code"
        or raw.get("in_trash")
        or raw.get("archived")
        or parent != page_id
        or _digest(text) != old_sha
    ):
        raise UpgradeError("manifest_block_changed", page=page_id)
    return raw


def _write_manifest(client, block_id, rich_text, language="json"):
    block_batch._write(client, "PATCH", f"/blocks/{block_id}", {"code": {"rich_text": rich_text, "language": language}})


def upgrade_row(client, row, preimages, apply=False, fetch=None):
    """One row. -> {"page_id", "state", ...}. States: dry_run_ok, upgraded, already_done, skipped (changed or unprovable, nothing
    written), rolled_back (a read-back failed and the pre-image was written back), stop (the outcome could not be proven)."""
    fetch = fetch or source_lookup.notion_fetch(client)
    page_id, block_id = row["page_id"], block_batch._key(row["manifest_block_id"])
    out = {"page_id": page_id, "manifest_block_id": block_id}
    try:
        master, current, text, info = _state(fetch, page_id, block_id)
    except (reconstruction.ReconstructionError, source_lookup.LookupError_, UpgradeError) as error:
        return {**out, "state": "skipped", "reason": getattr(error, "reason", "read_failed")}
    if _digest(current) == row["new_manifest_sha256"]:  # an earlier run wrote it: prove it, change nothing
        good = (
            info["anchors"] == "recorded"
            and info["sha256"] == row["content_sha256"]
            and info["matches_original"] is True
        )
        return {
            **out,
            "state": "already_done" if good else "stop",
            **({} if good else {"reason": "done_but_unverified"}),
        }
    reason = None
    if master["modified"].isoformat() != row["pinned_revision"]:
        reason = "master_revision_changed"
    elif _digest(current) != row["old_manifest_sha256"]:
        reason = "manifest_changed"
    elif (
        info["matches_original"] is not True
        or info["sha256"] != row["content_sha256"]
        or info["length"] != int(row["content_length"])
    ):
        reason = "content_unproven"
    elif any(c.get("changed_since_migration") is True for c in info["children"]):
        reason = "child_revision_changed"
    elif info["anchors"] != "derived":
        reason = "not_legacy"
    else:
        old, _ = reconstruction._manifest_block(master["text"])
        if not only_anchors_added(old, row["manifest"]):
            reason = "not_anchor_only"
    if reason:
        return {**out, "state": "skipped", "reason": reason}
    new_fence = fence(row["manifest"])
    simulated = {
        **master,
        "top": [dict(b, lines=[new_fence]) if b["id"] == block_id else b for b in master["top"]],
        "text": master["text"].replace(current, new_fence),
    }
    try:
        _, after = reconstruction.live_text(
            simulated, fetch, source_lookup.SERIALIZER, datetime.now(timezone.utc), (page_id,)
        )
    except reconstruction.ReconstructionError as error:
        return {**out, "state": "skipped", "reason": "simulation_" + error.reason}
    if (
        after["anchors"] != "recorded"
        or after["sha256"] != row["content_sha256"]
        or after["matches_original"] is not True
    ):
        return {**out, "state": "skipped", "reason": "simulation_differs"}
    if not apply:
        return {**out, "state": "dry_run_ok"}
    raw = _raw_block(client, page_id, block_id, row["old_manifest_sha256"])
    path = _save_preimage(preimages, row, raw, row["pinned_revision"])
    shape, children = _shape_of(master, block_id), _children(info)
    try:
        _write_manifest(client, block_id, block_batch._text_parts(json.dumps(row["manifest"])))
    except Exception:  # noqa: BLE001 - an uncertain write is read back below, never repeated blindly
        pass
    try:  # a fresh reader: Notion's edit time is to the minute, so a cached read could predate the write
        master2, written, text2, info2 = _state(source_lookup.notion_fetch(client), page_id, block_id)
    except (reconstruction.ReconstructionError, source_lookup.LookupError_, UpgradeError) as error:
        return _after_failed_read_back(client, row, path, out, getattr(error, "reason", "read_back_failed"))
    if _digest(written) == row["old_manifest_sha256"]:
        return {**out, "state": "stop", "reason": "write_not_applied"}  # nothing changed; the run stops to look
    proven = (
        _digest(written) == row["new_manifest_sha256"]
        and info2["anchors"] == "recorded"
        and info2["sha256"] == row["content_sha256"]
        and info2["matches_original"] is True
        and _shape_of(master2, block_id) == shape
        and _children(info2) == children
    )
    if not proven:
        return _after_failed_read_back(client, row, path, out, "read_back_differs")
    return {
        **out,
        "state": "upgraded",
        "revision": master2["modified"].isoformat(),
        "content_sha256": info2["sha256"],
        "children": len(children),
    }


def _after_failed_read_back(client, row, path, out, why):
    """The read-back did not prove the upgrade: roll back through the guarded path. Anything but a verified rollback stops the run."""
    back = rollback_row(client, row, path)
    if back["state"] == "rolled_back":
        return {**out, **back, "reason": why}
    return {**out, **back, "state": "stop", "read_back": why}


def _live_digest(client, block_id):
    """The manifest block's digest from one uncached GET of the block itself; a trashed or retyped block counts as changed."""
    raw = client.call("GET", f"/blocks/{block_id}")
    body = raw.get("code") or {}
    if raw.get("type") != "code" or raw.get("in_trash") or raw.get("archived"):
        return "changed"
    return _digest(f"```{body.get('language') or ''}\n{source_lookup._plain(body.get('rich_text'))}\n```")


def rollback_row(client, row, path):
    """The one rollback path, used after a failed read-back and by --rollback. A fresh uncached read of the block decides:
    this row's exact new manifest -> write the pre-image back and prove the old digest; already the old manifest -> nothing to
    do; anything else -> another writer's edit, so stop without writing; unreadable -> stop without writing. The pre-image file
    is always kept. Notion has no conditional write, so a window remains between this check and the PATCH: the run must stay
    the only writer of these blocks."""
    with open(path, encoding="utf-8") as handle:
        saved = json.load(handle)
    block_id = block_batch._key(saved["manifest_block_id"])
    if (
        block_id != block_batch._key(row["manifest_block_id"])
        or saved["old_manifest_sha256"] != row["old_manifest_sha256"]
    ):
        return {"state": "stop", "reason": "preimage_mismatch", "rollback": "not_written"}
    try:
        current = _live_digest(client, block_id)
    except Exception:  # noqa: BLE001
        return {"state": "stop", "reason": "state_unreadable", "rollback": "not_written"}
    if current == row["old_manifest_sha256"]:
        return {"state": "skipped", "reason": "not_upgraded", "rollback": "not_needed"}
    if current != row["new_manifest_sha256"]:
        return {"state": "stop", "reason": "manifest_changed_since_upgrade", "rollback": "not_written"}
    try:
        _write_manifest(client, block_id, block_batch._rich(saved["rich_text"]), saved["language"] or "json")
    except Exception:  # noqa: BLE001 - an uncertain write is read back below, never repeated
        pass
    try:
        back = _live_digest(client, block_id) == saved["old_manifest_sha256"]
    except Exception:  # noqa: BLE001
        back = False
    return {"state": "rolled_back" if back else "stop", "rollback": "verified" if back else "unverified"}


def run(client, rows, preimages, apply=False, rollback=False):
    """Rows in order, one at a time. A skipped row is reported and the run goes on; any `stop` or `rolled_back` ends the run, so
    one surprise never spreads. With rollback, each row's saved pre-image is written back instead (rows without one are skipped)."""
    fetch = source_lookup.notion_fetch(client)
    results = []
    for row in rows:
        if rollback:
            path = os.path.join(preimages, f"{row['page_id']}.json")
            result = (
                {"page_id": row["page_id"], "state": "skipped", "reason": "no_preimage"}
                if not os.path.exists(path)
                else {"page_id": row["page_id"], **rollback_row(client, row, path)}
            )
        else:
            result = upgrade_row(client, row, preimages, apply, fetch)
        results.append(result)
        if result["state"] in ("stop", "rolled_back") and not rollback:
            break
    return results
