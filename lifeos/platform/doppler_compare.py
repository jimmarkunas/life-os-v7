"""Bitwarden and Doppler parity: compare each secret name by hash with the value Bitwarden loaded, never printing one.

    python -m lifeos.platform.doppler_compare
        env: DOPPLER_TOKEN, DOPPLER_PROJECT, DOPPLER_CONFIG, COMPARE_NAMES (comma list), BITWARDEN (JSON name -> value;
        a name not in it is read from the job environment), DOPPLER_NAMES_FILE (optional: the Doppler
        names are written there, never a value), FAIL_ON_DRIFT (non-empty: exit 1 unless every name matched)

A name Bitwarden did not load is `not_loaded`, never a false `missing_in_bitwarden`; Doppler names outside COMPARE_NAMES
are `extra_in_doppler` (information only). Output: one `doppler-compare: {...}` line (counts, NAMES, a code, read time)
and step outputs `code`, `matched`, `total`, `doppler_ms`. Codes: match, mismatch, missing_in_doppler,
missing_in_bitwarden, not_loaded, doppler_unauthorized, doppler_unreachable, doppler_bad_reply, bad_input.
"""

import hashlib
import hmac
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

URL = "https://api.doppler.com/v3/configs/config/secrets/download"
TIMEOUT_SECONDS = 20
# Names whose Bitwarden value is rewritten about every half hour (the one-hour Todoist access token), so a Doppler copy can never hold the live value:
# they are left out of the compare and listed as `rotating_skipped` instead.
ROTATING = frozenset({"FOLLOWUP_TODOIST_PERSONAL_TOKEN"})


def fetch(token, project, config, timeout=TIMEOUT_SECONDS):
    """-> (code, {name: value} or None) from Doppler's download endpoint with the service token; no value is ever
    returned in a code.
    """
    query = urllib.parse.urlencode({"format": "json", "project": project, "config": config})
    request = urllib.request.Request(
        f"{URL}?{query}", headers={"Authorization": f"Bearer {token}", "Accept": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as reply:  # noqa: S310 - a fixed https URL
            data = json.loads(reply.read().decode())
    except urllib.error.HTTPError as error:
        return ("doppler_unauthorized" if error.code in (401, 403) else "doppler_unreachable"), None
    except (urllib.error.URLError, OSError, TimeoutError):
        return "doppler_unreachable", None
    except ValueError:
        return "doppler_bad_reply", None
    if not isinstance(data, dict) or not all(isinstance(v, str) for v in data.values()):
        return "doppler_bad_reply", None
    return "ok", data


def digest(value):
    return hashlib.sha256(value.encode()).digest()


def compare(names, bitwarden, doppler):
    """-> {"matched": [...], "mismatched": [...], "missing_in_doppler": [...], "missing_in_bitwarden": [...]} by name;
    equality by hash.
    """
    out = {"matched": [], "mismatched": [], "missing_in_doppler": [], "missing_in_bitwarden": [], "not_loaded": []}
    for name in names:
        if name not in bitwarden:
            out["not_loaded"].append(name)
            continue
        have_b = isinstance(bitwarden.get(name), str) and bitwarden[name] != ""
        have_d = isinstance(doppler.get(name), str) and doppler[name] != ""
        if not have_b:
            out["missing_in_bitwarden"].append(name)
        elif not have_d:
            out["missing_in_doppler"].append(name)
        elif hmac.compare_digest(digest(bitwarden[name]), digest(doppler[name])):
            out["matched"].append(name)
        else:
            out["mismatched"].append(name)
    return out


def main(environ=os.environ, fetcher=fetch, clock=time.monotonic, out=print):
    asked = [n.strip() for n in str(environ.get("COMPARE_NAMES", "")).split(",") if n.strip()]
    names = [n for n in asked if n not in ROTATING]
    token, project, config = (
        environ.get("DOPPLER_TOKEN", ""),
        environ.get("DOPPLER_PROJECT", ""),
        environ.get("DOPPLER_CONFIG", ""),
    )
    try:
        bitwarden = json.loads(environ.get("BITWARDEN") or "{}")
        if not isinstance(bitwarden, dict):
            raise ValueError("not an object")
    except ValueError:
        bitwarden = None
    result = {
        "code": "bad_input",
        "total": len(names),
        "matched": 0,
        "mismatched": [],
        "missing_in_doppler": [],
        "missing_in_bitwarden": [],
        "not_loaded": [],
        "extra_in_doppler": [],
        "rotating_skipped": sorted(n for n in asked if n in ROTATING),
        "doppler_ms": None,
    }
    if names and token and project and config and bitwarden is not None:
        started = clock()
        status, doppler = fetcher(token, project, config)
        result["doppler_ms"] = round((clock() - started) * 1000)
        if status != "ok":
            result["code"] = status
        else:
            if environ.get("DOPPLER_NAMES_FILE"):  # names only, for lifeos.platform.credential_rows
                with open(environ["DOPPLER_NAMES_FILE"], "w") as handle:
                    handle.write("\n".join(sorted(doppler)))
            for value in doppler.values():
                for line in str(
                    value or ""
                ).splitlines():  # one mask command per line: a multi-line value after "::add-mask::" would print its later lines as plain log text
                    if line.strip():
                        out(f"::add-mask::{line}")
            held = {n: bitwarden[n] if n in bitwarden else environ[n] for n in names if n in bitwarden or n in environ}
            found = compare(names, held, doppler)
            result.update(
                matched=len(found["matched"]),
                mismatched=found["mismatched"],
                missing_in_doppler=found["missing_in_doppler"],
                missing_in_bitwarden=found["missing_in_bitwarden"],
                not_loaded=found["not_loaded"],
                extra_in_doppler=sorted(set(doppler) - set(names)),
            )
            result["code"] = (
                "match"
                if result["matched"] == len(names)
                else "missing_in_bitwarden"
                if found["missing_in_bitwarden"]
                else "missing_in_doppler"
                if found["missing_in_doppler"]
                else "mismatch"
                if found["mismatched"]
                else "not_loaded"
            )
    out("doppler-compare: " + json.dumps(result, sort_keys=True))
    lines = f"code={result['code']}\nmatched={result['matched']}\ntotal={result['total']}\ndoppler_ms={result['doppler_ms'] if result['doppler_ms'] is not None else ''}\n"
    summary = f"### Bitwarden and Doppler parity\n\n- Code: {result['code']}\n- Matched: {result['matched']} of {result['total']}\n- Mismatched {len(result['mismatched'])}, missing in Doppler {len(result['missing_in_doppler'])}, missing in Bitwarden {len(result['missing_in_bitwarden'])}, not loaded {len(result['not_loaded'])}, extra in Doppler {len(result['extra_in_doppler'])}\n- Doppler read: {result['doppler_ms']} ms\n"
    for path, content in ((environ.get("GITHUB_OUTPUT"), lines), (environ.get("GITHUB_STEP_SUMMARY"), summary)):
        if path:
            with open(path, "a") as handle:
                handle.write(content)
    return 1 if environ.get("FAIL_ON_DRIFT") and result["code"] != "match" else 0


if __name__ == "__main__":
    sys.exit(main())
