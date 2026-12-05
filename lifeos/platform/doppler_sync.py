"""Bitwarden to Doppler sync: write the named secrets from Bitwarden into Doppler, then read them back by hash, never printing a value.

    python -m lifeos.platform.doppler_sync
        env: DOPPLER_WRITE_TOKEN, DOPPLER_PROJECT, DOPPLER_CONFIG, SYNC_NAMES (comma list of names to copy), COMPARE_NAMES (every name
        the job loaded from Bitwarden; a name outside it is refused), and one variable per name holding Bitwarden's value

Bitwarden is never written. A name is copied only when Doppler's value differs by SHA-256; every written name is read back and compared again.
Output: one `doppler-sync: {...}` line (counts, NAMES and fixed codes only) and the step output `code`. Codes: synced, nothing_to_do, bad_input,
not_loaded, empty_in_bitwarden, doppler_unauthorized, doppler_unreachable, doppler_write_failed, readback_mismatch.
"""

import hashlib
import hmac
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

SECRETS_URL = "https://api.doppler.com/v3/configs/config/secrets"
TIMEOUT_SECONDS = 30
BATCH = 15
NEVER = {"DOPPLER_WRITE_TOKEN", "DOPPLER_TOKEN"}


def digest(value):
    return hashlib.sha256(value.encode()).digest()


def call(method, url, token, body=None, opener=urllib.request.urlopen):
    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode() if body is not None else None,
        method=method,
        headers={"Authorization": f"Bearer {token}", "Accept": "application/json", "Content-Type": "application/json"},
    )
    with opener(request, timeout=TIMEOUT_SECONDS) as reply:  # noqa: S310 - a fixed https URL
        return json.loads(reply.read().decode() or "{}")


def read_all(token, project, config, caller=call):
    """-> (code, {name: value} or None) from the config download."""
    query = urllib.parse.urlencode({"format": "json", "project": project, "config": config})
    try:
        data = caller("GET", f"{SECRETS_URL}/download?{query}", token)
    except urllib.error.HTTPError as error:
        return ("doppler_unauthorized" if error.code in (401, 403) else "doppler_unreachable"), None
    except (urllib.error.URLError, OSError, TimeoutError):
        return "doppler_unreachable", None
    except ValueError:
        return "doppler_unreachable", None
    if not isinstance(data, dict) or not all(isinstance(v, str) for v in data.values()):
        return "doppler_unreachable", None
    return "ok", data


def write(token, project, config, batch, caller=call):
    try:
        caller("POST", SECRETS_URL, token, {"project": project, "config": config, "secrets": batch})
        return True
    except (urllib.error.URLError, OSError, ValueError, TimeoutError):
        return False


def names_of(text):
    return [n.strip() for n in str(text or "").split(",") if n.strip()]


def main(environ=os.environ, caller=call, out=print):
    wanted, loaded = names_of(environ.get("SYNC_NAMES")), set(names_of(environ.get("COMPARE_NAMES")))
    token, project, config = (environ.get(k, "") for k in ("DOPPLER_WRITE_TOKEN", "DOPPLER_PROJECT", "DOPPLER_CONFIG"))
    result = {"code": "bad_input", "requested": len(wanted), "written": [], "already_equal": 0, "failed": {}}
    code = "bad_input"
    if wanted and token and project and config and not (set(wanted) & NEVER):
        for name in wanted:
            value = environ.get(name, "")
            for line in value.splitlines():
                if line.strip():
                    out(f"::add-mask::{line}")
            if name not in loaded:
                result["failed"][name] = "not_loaded"
            elif not value:
                result["failed"][name] = "empty_in_bitwarden"
        status, have = read_all(token, project, config, caller)
        if status != "ok":
            code = status
        else:
            ready = [n for n in wanted if n not in result["failed"]]
            todo = [n for n in ready if not (n in have and hmac.compare_digest(digest(have[n]), digest(environ[n])))]
            result["already_equal"] = len(ready) - len(todo)
            for start in range(0, len(todo), BATCH):
                chunk = todo[start : start + BATCH]
                if write(token, project, config, {n: environ[n] for n in chunk}, caller):
                    result["written"].extend(chunk)
                else:
                    result["failed"].update({n: "doppler_write_failed" for n in chunk})
            status, after = read_all(token, project, config, caller)
            for name in result["written"]:
                if (
                    status != "ok"
                    or name not in after
                    or not hmac.compare_digest(digest(after[name]), digest(environ[name]))
                ):
                    result["failed"][name] = "readback_mismatch"
            code = (
                "synced"
                if not result["failed"] and result["written"]
                else "nothing_to_do"
                if not result["failed"]
                else sorted(set(result["failed"].values()))[0]
            )
    result["code"] = code
    result["written"] = sorted(n for n in result["written"] if n not in result["failed"])
    out("doppler-sync: " + json.dumps(result, sort_keys=True))
    if environ.get("GITHUB_OUTPUT"):
        with open(environ["GITHUB_OUTPUT"], "a") as handle:
            handle.write(f"code={code}\n")
    return 0 if code in ("synced", "nothing_to_do") else 1


if __name__ == "__main__":
    sys.exit(main())
