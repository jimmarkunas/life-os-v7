"""One-time copy of the two Plaid keys from Doppler into Bitwarden through store-credential (gate 47C, LOS8-31 comment 19958).

Runs on the Mac only. Each value goes from the Doppler CLI into the standard input of the existing ssh route to
`store-credential import <name>`: this program holds it in memory only for that hand-over, and it is in no argument, file, log or screen text.
Arguments hold names, the Doppler project and the Doppler config only. The server stores each name once and never overwrites.

  python3 -m lifeos.platform.doppler_copy --project <project> --config <config>

Prints one fixed line per name: `<name> stored`, `<name> already_stored`, `<name> missing` or `<name> failed`. Exit 0 only when both end stored.
"""

import argparse
import re
import subprocess
import sys

NAMES = ("PLAID_CLIENT_ID", "PLAID_PRODUCTION_SECRET")  # the only two; the server's closed list refuses any other
TIMEOUT = 60  # seconds for each of doppler and ssh; a hang ends as `failed`
STORE = "sudo /opt/lifeos-buzz-mcp/current/bin/store-credential import {}"
ANSWER = re.compile(r"^(plaid_client_id|plaid_production_secret) ([0-9a-f-]{36} ok|exists|failed)$")


def copy_one(name, project, config, host):
    """-> a fixed word: stored, already_stored, missing or failed.
    The value is held in memory only between the Doppler answer and the ssh input, and is never printed, logged or kept.
    A Doppler error or an empty value is `missing` and ssh is never started; a hang in either program is `failed`."""
    try:
        got = subprocess.run(
            ["doppler", "secrets", "get", name, "--plain", "-p", project, "-c", config],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=TIMEOUT,
        )
        if got.returncode != 0 or not got.stdout.strip():
            return "missing"
        done = subprocess.run(
            ["ssh", "--", host, STORE.format(name.lower())],
            input=got.stdout,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=TIMEOUT,
        )
    except (subprocess.TimeoutExpired, OSError):
        return "failed"
    finally:
        got = None
    match = ANSWER.match(done.stdout.decode("utf-8", "replace").strip())
    if not match or done.returncode != 0:
        return "failed"
    return {"ok": "stored", "exists": "already_stored"}.get(match.group(2).split()[-1], "failed")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--project", required=True)
    ap.add_argument("--config", required=True)
    ap.add_argument("--host", default="opc@lifeos-edge-01", help="the existing ssh route to Oracle")
    args = ap.parse_args(argv)
    failed = False
    for name in NAMES:
        word = copy_one(name, args.project, args.config, args.host)
        print(f"{name} {word}")
        failed |= word != "stored"
        if word in ("missing", "failed"):
            break  # stop at the first name that cannot be copied
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
