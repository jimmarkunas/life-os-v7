"""Load the V8 brain's own graph area with V8's code (life-os-v8, `brain/`), as part of the four-hour refresh.

  python tools/brain_refresh.py                  read the sources and print counts; nothing is sent to AuraDB
  python tools/brain_refresh.py --apply --live   on Oracle: load the area v8-brain-v1; no other area is written

Output is counts and fixed codes, never a value. Exit codes: 0 done, 1 failed."""

import argparse
import hashlib
import json
import os
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from lifeos.platform import brain_host, google_read  # noqa: E402
from lifeos.sources.pipeline.graph_workspace_readers import SECRETS  # noqa: E402
from tools.graph_index_sync import NAMES, load_secrets  # noqa: E402


# The read-only Google login for Personal Drive the gateway already uses, under its vault names (Jim, Dec 29 2026, LOS8-41).
DRIVE_LOGIN = {
    "GOOGLE_READ_CLIENT_ID": "openclaw/gmail/clientId",
    "GOOGLE_READ_CLIENT_SECRET": "openclaw/gmail/clientSecret",
    "GOOGLE_READ_PERSONAL_DRIVE_REFRESH": "openclaw/drive/refreshToken",
}


# Everything else the job reads, with no other Google value: only the Personal Drive read login can be built (no write login).
OTHERS = {name: held for name, held in SECRETS.items() if not name.startswith("GOOGLE_")}


def quiet(value):
    """The counts with every source as its kind and a mark: an id of a page or a file never reaches the server's log."""
    if isinstance(value, dict):
        return {quiet(k): quiet(v) for k, v in value.items()}
    if isinstance(value, list):
        return [quiet(v) for v in value]
    if isinstance(value, str) and value.startswith(("notion:", "notiondb:", "drive:")):
        return value.split(":")[0] + ":" + hashlib.sha256(value.encode()).hexdigest()[:8]
    return value


def main(argv=None, out=print):
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args(argv)
    try:
        brain_host.v8()
        from brain import career, load

        held = load_secrets({}, optional={**OTHERS, **DRIVE_LOGIN})
        readers = brain_host.Readers(
            held.get("notion", ""),
            google_read.creds_from_env(held),
            brain_host.jira_login(os.environ.get("JIRA_BASE_URL"), held.get("jira_email"), held.get("jira_token")),
        )
        login = load_secrets(NAMES) if args.apply and args.live else None
        result = load.refresh(readers, career, login and (login["uri"], login["user"], login["pw"]))
        out(json.dumps({"mode": "live" if login else "dry-run", **quiet(result)}))
        return 0
    except (Exception, SystemExit) as error:  # noqa: BLE001  its text may hold a name
        out(json.dumps({"failed": type(error).__name__}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
