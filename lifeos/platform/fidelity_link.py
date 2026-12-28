"""Fidelity sign-in step (gate 47G, Jim Dec 28 2026): Plaid's hosted Link for Fidelity only, one Item, off by default.

Jim only clicks the link this module returns and signs in on Fidelity's own page. Products: Investments, with Transactions
asked only as an optional product so Plaid offers it for a cash account he ticks; Balance comes with any product. The code
exchange puts the access token into the approved name PLAID_FIDELITY_ACCESS_TOKEN through a `sink` and nowhere else: this module
never returns, prints, logs or stores it, and every answer is a fixed word.

The sink is the one thing that does not exist today. The gateway reads secrets only from its own encrypted credentials (placed
from Bitwarden by `place-credentials`) and has no Doppler read or write; Doppler is written only by the manual parity-sync
workflow. So `sink` is None by default and every call answers `no_secret_store` BEFORE any Plaid call: no Item is created that
has nowhere to put its token. Which sink to add is Jim's decision (see the PR body); adding none changes nothing here.

Plaid shapes (plaid.com/docs/link/hosted-link, /docs/api/link, /docs/api/items): `/link/token/create` with a `hosted_link`
object returns `hosted_link_url`; the public token is at `link_sessions[].results.item_add_results[].public_token` of
`/link/token/get` (kept six hours after the session); `/item/public_token/exchange` returns `access_token`. Plaid documents
no institution filter on `/link/token/create`, so Fidelity is enforced here: a session for any other institution is never
exchanged. The Item is removed again if the sink cannot keep its token."""

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field

from lifeos.platform import fidelity_read as fr

TOKEN = "PLAID_FIDELITY_ACCESS_TOKEN"
PATHS = ("/link/token/create", "/link/token/get", "/item/public_token/exchange", "/item/remove")
WAIT_SECONDS = 1800  # the hosted link lives 30 minutes
POLL_SECONDS = 10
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
        "timed_out",
    }
)


@dataclass(frozen=True)
class Session:
    """One started link. `link_token` is a short-lived credential: never in a repr, a log line or an answer."""

    url: str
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
    swapped = post("/item/public_token/exchange", {**ids, "public_token": public})
    if isinstance(swapped, str):
        return {"status": swapped}
    access = swapped.get("access_token")
    if not isinstance(access, str) or not access:
        return {"status": "response_invalid"}
    try:
        sink.put(TOKEN, access)
    except Exception:  # noqa: BLE001 - what a sink raises may carry the value
        post(
            "/item/remove", {**ids, "access_token": access}
        )  # an Item with nowhere to keep its token is not left behind
        return {"status": "store_failed"}
    return {"status": "linked"}


def run(post, resolve, sink, user_key, announce, *, sleep=time.sleep, clock=time.monotonic):
    """Start, give Jim the link through `announce(url)`, then wait for him to finish on Fidelity's page. -> {"status": word}."""
    session, word = start(post, resolve, sink, user_key)
    if session is None:
        return {"status": word}
    announce(session.url)
    deadline = clock() + WAIT_SECONDS
    while clock() < deadline:
        sleep(POLL_SECONDS)
        result = finish(post, resolve, sink, session)
        if result["status"] != "waiting":
            return result
    return {"status": "timed_out"}
