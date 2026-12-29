"""Fidelity sign-in step (gate 47G, Jim Dec 28 2026): Plaid's hosted Link for Fidelity only, one Item, off by default.

Jim only clicks the link this module returns and signs in on Fidelity's own page. Products: Investments, with Transactions
asked only as an optional product so Plaid offers it for a cash account he ticks; Balance comes with any product. The code
exchange puts the access token into the approved name PLAID_FIDELITY_ACCESS_TOKEN through a `sink` and nowhere else: this module
never returns, prints, logs or stores it, and every answer is a fixed word.

The sink is `StoreCredentialSink` (gate 47C, Jim Dec 28 2026, 5:11 PM CT): it pipes the token on standard input to the release's
`store-credential import plaid_fidelity_access_token`, which saves it in Bitwarden under lifeos/edge/ and prints one fixed word.
The gateway reads secrets only from its own encrypted credentials (placed from Bitwarden by `place-credentials`) and has no Doppler
access; the manual parity-sync copies the three names into Doppler. With no sink every call answers `no_secret_store` BEFORE any
Plaid call, so no Item is made that has nowhere to put its token. `python -m lifeos.platform.fidelity_link` runs the step on Oracle:
it prints the link for Jim to click and a fixed word at the end, never a token, key or id.

Plaid shapes (plaid.com/docs/link/hosted-link, /docs/api/link, /docs/api/items): `/link/token/create` with a `hosted_link`
object returns `hosted_link_url`; the public token is at `link_sessions[].results.item_add_results[].public_token` of
`/link/token/get` (kept six hours after the session); `/item/public_token/exchange` returns `access_token`. Plaid documents
no institution filter on `/link/token/create`, so Fidelity is enforced here: a session for any other institution is never
exchanged. The Item is removed again if the sink cannot keep its token."""

import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field

from lifeos.platform import fidelity_read as fr

TOKEN = "PLAID_FIDELITY_ACCESS_TOKEN"
PATHS = ("/link/token/create", "/link/token/get", "/item/public_token/exchange", "/item/remove")
WAIT_SECONDS = 1800  # the hosted link lives 30 minutes
POLL_SECONDS = 10
GRACE_SECONDS = 300
CODES = frozenset(
    {
        "linked",
        "waiting",
        "no_secret_store",
        "already_linked",
        "reference_missing",
        "provider_refused",
        "provider_unreachable",
        "response_invalid",
        "not_finished",
        "not_fidelity",
        "one_item_only",
        "store_failed",
        "store_failed_item_left",
        "timed_out",
    }
)


@dataclass(frozen=True)
class Session:
    """One started link. `link_token` is a short-lived credential: never in a repr, a log line or an answer."""

    url: str = field(repr=False)  # the hosted link is a one-time sign-in address: not in a repr or a log line either
    link_token: str = field(repr=False)


def https_post(path, body, *, opener=urllib.request.urlopen):
    """POST one allowlisted Link or Item call to the production host. -> the parsed body, or a fixed word from CODES."""
    if path not in PATHS:
        raise ValueError("operation_not_allowed")
    request = urllib.request.Request(
        fr.HOST + path, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}, method="POST"
    )
    try:
        with opener(request, timeout=fr.TIMEOUT) as reply:
            parsed = json.loads(reply.read().decode("utf-8"))
    except urllib.error.HTTPError:
        return "provider_refused"
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return "provider_unreachable"
    return parsed if isinstance(parsed, dict) and not parsed.get("error_code") else "provider_refused"


def _ids(resolve):
    """-> {"client_id", "secret"} for a call, or None when either reference is missing or not approved."""
    out = {}
    for name, key in (("PLAID_CLIENT_ID", "client_id"), ("PLAID_PRODUCTION_SECRET", "secret")):
        try:
            value = resolve(name) if name in fr.APPROVED_REFERENCES else None
        except Exception:  # noqa: BLE001 - a resolver error may carry a value
            value = None
        if not isinstance(value, str) or not value.strip():
            return None
        out[key] = value.strip()
    return out


def start(post, resolve, sink, user_key):
    """Create the hosted link. -> (Session, None) or (None, a fixed word). Asks nothing of Plaid when there is no sink."""
    if sink is None:
        return None, "no_secret_store"
    try:
        if sink.has(TOKEN):
            return None, "already_linked"  # one Item only
    except Exception:  # noqa: BLE001
        return None, "no_secret_store"
    ids = _ids(resolve)
    if ids is None:
        return None, "reference_missing"
    answer = post(
        "/link/token/create",
        {
            **ids,
            "client_name": "LIFE OS",
            "language": "en",
            "country_codes": ["US"],
            "user": {"client_user_id": user_key},
            "products": ["investments"],
            "optional_products": ["transactions"],
            "transactions": {"days_requested": 90},
            "account_filters": {
                "investment": {"account_subtypes": ["all"]},
                "depository": {"account_subtypes": ["all"]},
            },
            "hosted_link": {"url_lifetime_seconds": WAIT_SECONDS},
        },
    )
    if isinstance(answer, str):
        return None, answer
    url, token = answer.get("hosted_link_url"), answer.get("link_token")
    if not (isinstance(url, str) and url.startswith("https://") and isinstance(token, str) and token):
        return None, "response_invalid"
    return Session(url, token), None


def finish(post, resolve, sink, session):
    """Exchange the finished session's public token and hand the access token to the sink. -> {"status": a word from CODES}.
    Nothing but a word comes back: no token, id, institution or account."""
    if sink is None:
        return {"status": "no_secret_store"}
    ids = _ids(resolve)
    if ids is None:
        return {"status": "reference_missing"}
    got = post("/link/token/get", {**ids, "link_token": session.link_token})
    if isinstance(got, str):
        return {"status": got}
    sessions = got.get("link_sessions")
    if sessions is None:
        return {"status": "waiting"}  # no session list yet: nobody has opened the link
    if not isinstance(sessions, list):
        return {"status": "response_invalid"}
    added = []
    for one in sessions:
        results = one.get("results") if isinstance(one, dict) else None
        rows = results.get("item_add_results") if isinstance(results, dict) else None
        if isinstance(rows, list):
            added += rows
    if not added:
        return {"status": "waiting"}
    if len(added) != 1 or not isinstance(added[0], dict):
        return {"status": "one_item_only"}
    institution = added[0].get("institution")
    if not isinstance(institution, dict) or institution.get("institution_id") != fr.FIDELITY:
        return {"status": "not_fidelity"}  # never exchanged: no access token for another bank is ever made
    public = added[0].get("public_token")
    if not isinstance(public, str) or not public:
        return {"status": "not_finished"}
    try:
        if sink.has(
            TOKEN
        ):  # checked again right before the exchange: an old session can never make a second connection
            return {"status": "already_linked"}
    except Exception:  # noqa: BLE001
        return {"status": "no_secret_store"}
    swapped = post("/item/public_token/exchange", {**ids, "public_token": public})
    if isinstance(swapped, str):
        return {"status": swapped}
    access = swapped.get("access_token")
    if not isinstance(access, str) or not access:
        return {"status": "response_invalid"}
    try:
        sink.put(TOKEN, access)
    except Exception:  # noqa: BLE001 - what a sink raises may carry the value
        removed = post(
            "/item/remove", {**ids, "access_token": access}
        )  # an Item with nowhere to keep its token is not left
        return {"status": "store_failed" if isinstance(removed, dict) else "store_failed_item_left"}
    return {"status": "linked"}


def run(post, resolve, sink, user_key, announce, *, sleep=time.sleep, clock=time.monotonic):
    """Start, give Jim the link through `announce(url)`, then wait for him to finish on Fidelity's page. -> {"status": word}."""
    session, word = start(post, resolve, sink, user_key)
    if session is None:
        return {"status": word}
    announce(session.url)
    asked = []

    def tracked(path, body):
        asked.append(path)
        return post(path, body)

    deadline = clock() + WAIT_SECONDS + GRACE_SECONDS  # a sign-in finished as the link expires is still collected
    last = "timed_out"
    while clock() < deadline:
        sleep(POLL_SECONDS)
        result = finish(tracked, resolve, sink, session)
        word = result["status"]
        # a failed status check is asked again: ending here would strand a sign-in Jim is in the middle of.
        # A failure after it (the exchange) stays final.
        retry = word in ("provider_refused", "provider_unreachable") and asked[-1] == "/link/token/get"
        if word != "waiting" and not retry:
            return result
        last = word if retry else "timed_out"
    return {"status": last}


STORE = "/opt/lifeos-buzz-mcp/current/bin/store-credential"
PLACE = "/opt/lifeos-buzz-mcp/current/bin/place-credentials"
VAULT_USER, VAULT_ENV = (
    "ubuntu",
    "/home/ubuntu/.config/bws/openclaw.env",
)  # the same vault owner `place-credentials` runs bws as
CREDENTIAL = "plaid_fidelity_access_token"  # the one name `store-credential import` accepts for this token


class StoreCredentialSink:
    """The access token goes to `store-credential import` on its standard input only: never an argument of this process, an
    environment variable, a file, a log line or an answer. Any failure raises a fixed word (the caller then removes the Item)."""

    def __init__(self, run=subprocess.run, store=STORE, place=PLACE):
        self._run, self._store, self._place = run, store, place

    def has(self, name):
        """True when the vault already holds `lifeos/edge/<name>`: names only are listed, never a value."""
        done = self._run([self._place, "--list-names", name], capture_output=True, text=True, timeout=60, check=False)
        if done.returncode != 0:
            raise RuntimeError("store_unavailable")
        return f"'lifeos/edge/{name}'" in done.stdout

    def put(self, name, value):
        if name != TOKEN:
            raise RuntimeError("store_failed")
        done = self._run(
            [self._store, "import", CREDENTIAL], input=value.encode(), capture_output=True, timeout=60, check=False
        )
        out = done.stdout.decode(errors="replace") if isinstance(done.stdout, bytes) else str(done.stdout)
        if done.returncode != 0 or out.split()[-1:] != ["ok"]:  # `exists`, `failed` or anything else: not stored
            raise RuntimeError("store_failed")


def vault_values(run=subprocess.run, user=VAULT_USER, envfile=VAULT_ENV):
    """-> {name: value} for the two Plaid keys, read by the vault owner's own bws (its token is read there, never here); {} on failure.
    Only those two values are kept; the rest of the listing is dropped at once."""
    done = run(
        ["sudo", "-u", user, "-H", "sh", "-c", 'set -a; . "$1"; set +a; exec bws secret list -o json', "_", envfile],
        capture_output=True,
        timeout=60,
        check=False,
    )
    try:
        rows = json.loads(done.stdout) if done.returncode == 0 else []
        wanted = {f"lifeos/edge/{n}": n for n in ("PLAID_CLIENT_ID", "PLAID_PRODUCTION_SECRET")}
        return {
            wanted[r["key"]]: r["value"] for r in rows if r.get("key") in wanted and isinstance(r.get("value"), str)
        }
    except (ValueError, TypeError, AttributeError, KeyError):
        return {}


def main(runner=subprocess.run, post=https_post, out=None, sleep=time.sleep):
    """The step on Oracle: print the link, wait for Jim to finish on Fidelity's page, print one fixed word. -> exit code."""
    out = out or sys.stdout
    keys = vault_values(runner)
    result = run(
        post, keys.get, StoreCredentialSink(runner), "jim", lambda url: print(url, file=out, flush=True), sleep=sleep
    )
    print("fidelity-link: " + result["status"], file=out, flush=True)
    return 0 if result["status"] == "linked" else 1


if __name__ == "__main__":
    sys.exit(main())
