"""Bitwarden and Doppler parity (LIFE-863 trial, LIFE-1220): read the same secret names from Doppler and compare each by
hash with the value Bitwarden loaded.

    python -m lifeos.platform.doppler_compare
        env: DOPPLER_TOKEN, DOPPLER_PROJECT, DOPPLER_CONFIG, COMPARE_NAMES (comma list), BITWARDEN (JSON name -> value;
        a name not in it is read from the job environment, where a set_env loader exports its values), FAIL_ON_DRIFT
        (any non-empty value: exit 1 unless every name matched)

Bitwarden stays the source of every value; this only compares, by SHA-256 in memory, and never prints a value. A name
Bitwarden did not put in the environment (a set_env false loader keeps values as masked step outputs) is `not_loaded`,
never a false `missing_in_bitwarden`. Doppler names outside COMPARE_NAMES are listed as `extra_in_doppler` (information
only). Output: one `doppler-compare: {...}` line (counts, NAMES, a fixed code, Doppler read time) plus step outputs
`code`, `matched`, `total`, `doppler_ms`. Codes: match, mismatch, missing_in_doppler, missing_in_bitwarden, not_loaded,
doppler_unauthorized, doppler_unreachable, doppler_bad_reply, bad_input. A problem is a code and exit 0, except with
FAIL_ON_DRIFT, which exits 1 on any code but match.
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
    names = [n.strip() for n in str(environ.get("COMPARE_NAMES", "")).split(",") if n.strip()]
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
        "doppler_ms": None,
    }
    if names and token and project and config and bitwarden is not None:
        started = clock()
        status, doppler = fetcher(token, project, config)
        result["doppler_ms"] = round((clock() - started) * 1000)
        if status != "ok":
            result["code"] = status
        else:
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
