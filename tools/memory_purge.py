"""Physically delete ONE suppressed memory's text from the quarantine peer: the separately authorized deletion of owner
decision 4 (Unified Intelligence council, Nov 30 2026). Revoke and correct only suppress; nothing deletes text on its own.

Run on the Oracle host that holds HONCHO_URL and HONCHO_MEMORY_TOKEN, only after Jim says yes for this exact id:
    MEMORY_PURGE_APPROVED=<id> python3 tools/memory_purge.py --id <id> --approval 'Jim, <date CT>: "purge <id>"'
The id must already be revoked or superseded. Prints one JSON receipt with no memory text. Exit 0 purged, 2 refused."""

import argparse
import json
import os
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from lifeos.platform import memory_honcho as mh  # noqa: E402


def main(argv=None, env=None, honcho=None, now=None):
    env = os.environ if env is None else env
    args = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    args.add_argument("--id", required=True)
    args.add_argument("--approval", required=True, help="Jim's words, quoting the id")
    args.add_argument("--workspace", default="Personal", choices=sorted(mh.WORKSPACES))
    opts = args.parse_args(argv)
    if env.get("MEMORY_PURGE_APPROVED") != opts.id:
        print(json.dumps({"ok": False, "reason": "approval_required", "id": opts.id}))
        return 2
    honcho = honcho or mh.client_from_env(env)
    if honcho is None:
        print(json.dumps({"ok": False, "reason": "memory_not_configured"}))
        return 2
    ct = (now or datetime.now(ZoneInfo("America/Chicago"))).isoformat(timespec="seconds")
    try:
        out = mh.purge(honcho, mh.WORKSPACES[opts.workspace], opts.id, opts.approval, "memory-purge-tool", ct)
    except mh.MemoryError_ as error:
        print(json.dumps({"ok": False, "reason": error.reason, "id": opts.id}))
        return 2
    print(json.dumps({"ok": True, **out}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
