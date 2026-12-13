"""A coding window's signed claim about itself, checked here, and confirmed or refused by the Mac's own registry.

Inputs: params._meta.lifeos_window on a credentialed tools/call. Outputs: bounded in-memory claims and the Mac-confirmed windows of a credential."""

# The stdio client adds the claim to each tools/call: its own process id and start time, a timestamp, a nonce and an HMAC-SHA256 over those and the request itself,
# keyed by the bearer credential it already holds. The gateway already receives that credential on every request, so it checks the claim with nothing new: no new
# credential, grant or registry. A good signature proves only that a holder of the shared credential made this very request just now; it never proves which window.
# Which window is decided later, when someone asks who may be routed a tool, by asking the Mac (`attest`): the Mac reads its own process table, requires the same
# process to still be running, requires its command line to name the credential, and walks the real parent chain to the registered window. Whatever the caller
# wrote about its window is never read. Kept here: a short, bounded, in-memory list of recent signed claims (credential, pid, start); a restart forgets it and the
# answer is then "unknown". The Mac user account stays the trust boundary: a process of the same user that holds the credential could sign as any process it can
# see, so this is not per-window cryptographic isolation.

from collections import OrderedDict
import hashlib
import hmac
import json
import re
import threading
import time

VERSION = 1
SKEW_SECONDS = 60  # a signed request older (or newer) than this is stale
NONCE_SECONDS = 180  # a nonce is remembered longer than the skew, so a replay inside the window is always seen
CLAIM_SECONDS = 86400  # a claim older than this is ignored; the Mac still confirms the same process is alive on every answer, so an idle live window stays known
NONCE_MAX, CLAIM_MAX, ATTEST_MAX = 4096, 200, 20
CRED = re.compile(r"^[a-z][a-z0-9-]{2,40}$")
START = re.compile(r"^[A-Za-z0-9:_]{10,40}$")
NONCE = re.compile(r"^[0-9a-f]{32}$")
SIG = re.compile(r"^[0-9a-f]{64}$")
KEY = "lifeos_window"
THREAD_KEYS = ("thread_id", "threadid", "session_id", "sessionid")
THREAD = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
clock = time.time  # a test replaces this; everything below asks it, never the system clock directly

_LOCK = threading.Lock()
_NONCES = OrderedDict()  # nonce -> seen at
_CLAIMS = OrderedDict()  # (credential, pid, start) -> (last signed at, Codex chat id or '')


class Refused(Exception):
    """A fixed word: bad_shape, stale, replayed or bad_signature."""


def canonical(message):
    """The request as both sides see it, without the assertion itself."""
    body = json.loads(json.dumps(message))
    meta = (body.get("params") or {}).get("_meta")
    if isinstance(meta, dict):
        meta.pop(KEY, None)
        if not meta:
            body["params"].pop("_meta")
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _signed_text(credential, pid, start, ts, nonce, digest):
    return "\n".join(("lifeos-window-v1", credential, str(pid), start, str(ts), nonce, digest))


def sign(token, credential, pid, start, ts, nonce, message):
    """-> the assertion a client attaches (the message is hashed without any assertion already on it)."""
    digest = hashlib.sha256(canonical(message).encode()).hexdigest()
    mac = hmac.new(token.encode(), _signed_text(credential, pid, start, ts, nonce, digest).encode(), hashlib.sha256)
    return {"v": VERSION, "pid": pid, "start": start, "ts": ts, "nonce": nonce, "sig": mac.hexdigest()}


def take(message):
    """-> (message without the assertion, the assertion or None). Always strips the field so nothing downstream sees it."""
    params = message.get("params") if isinstance(message.get("params"), dict) else None
    meta = params.get("_meta") if params else None
    if not isinstance(meta, dict) or KEY not in meta:
        return message, None
    found = meta.get(KEY)
    stripped = json.loads(json.dumps(message))
    stripped["params"]["_meta"].pop(KEY)
    if not stripped["params"]["_meta"]:
        stripped["params"].pop("_meta")
    return stripped, found


def check(assertion, token, credential, message, now=None):
    """Verify one assertion against the request it came with (`message` already stripped). Records a good claim; raises Refused(word) otherwise.
    -> (pid, start)."""
    now = clock() if now is None else now
    if not (
        isinstance(assertion, dict)
        and set(assertion) == {"v", "pid", "start", "ts", "nonce", "sig"}
        and assertion["v"] == VERSION
        and isinstance(assertion["pid"], int)
        and not isinstance(assertion["pid"], bool)
        and 1 < assertion["pid"] < 10**9
        and isinstance(assertion["start"], str)
        and START.match(assertion["start"])
        and isinstance(assertion["ts"], int)
        and not isinstance(assertion["ts"], bool)
        and isinstance(assertion["nonce"], str)
        and NONCE.match(assertion["nonce"])
        and isinstance(assertion["sig"], str)
        and SIG.match(assertion["sig"])
        and isinstance(credential, str)
        and CRED.match(credential)
    ):
        raise Refused("bad_shape")
    if abs(now - assertion["ts"]) > SKEW_SECONDS:
        raise Refused("stale")
    digest = hashlib.sha256(canonical(message).encode()).hexdigest()
    want = hmac.new(
        token.encode(),
        _signed_text(
            credential, assertion["pid"], assertion["start"], assertion["ts"], assertion["nonce"], digest
        ).encode(),
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(want, assertion["sig"]):
        raise Refused("bad_signature")
    with _LOCK:
        for old in [n for n, at in _NONCES.items() if now - at > NONCE_SECONDS]:
            del _NONCES[old]
        if assertion["nonce"] in _NONCES:
            raise Refused("replayed")
        _NONCES[assertion["nonce"]] = now
        while len(_NONCES) > NONCE_MAX:
            _NONCES.popitem(last=False)
        key = (credential, assertion["pid"], assertion["start"])
        _CLAIMS.pop(key, None)
        _CLAIMS[key] = (now, thread_id(message.get("params") or {}))
        while len(_CLAIMS) > CLAIM_MAX:
            _CLAIMS.popitem(last=False)
    return assertion["pid"], assertion["start"]


def intake(message, authorization, who, audit, claim=None):
    """The gateway's one call per credentialed tools/call: strip the claim, check it with the bearer token, remember it or audit the fixed refusal word. Never raises,
    never changes the request but to remove the field. -> the message to process."""
    message, claimed = take(message)
    if claimed is not None:
        try:
            pid, start = check(claimed, authorization[len("Bearer ") :], who["facts"]["credential"], message)
            if (
                claim is not None
            ):  # this request's own proven bridge process, for signing its post with its window's key
                claim.update(
                    credential=who["facts"]["credential"], pid=pid, start=start, thread=thread_id(message["params"])
                )
        except Refused as refusal:
            audit(
                {
                    "client": who["client"],
                    "identity": None,
                    "sub": who["sub"],
                    "tool": None,
                    "community": None,
                    "outcome": "window_assertion_refused",
                    "reason": str(refusal),
                }
            )
    return message


def thread_id(params, depth=0):
    """The Codex chat id in a call's `_meta` (Codex names the chat there; the bridge signs it with the rest of the request), else ''."""
    found = params.get("_meta") if depth == 0 else params
    if depth < 4 and isinstance(found, dict):
        for key, item in found.items():
            if key.lower() in THREAD_KEYS and isinstance(item, str) and THREAD.fullmatch(item):
                return item
        return next(filter(None, (thread_id(item, depth + 1) for item in found.values())), "")
    return ""


def claims_for(credential, now=None):
    """-> the recent signed claims of one credential, newest first, at most ATTEST_MAX: [(pid, start)]."""
    now = clock() if now is None else now
    with _LOCK:
        found = [
            (k[1], k[2]) for k, at in reversed(_CLAIMS.items()) if k[0] == credential and now - at[0] <= CLAIM_SECONDS
        ]
    return found[:ATTEST_MAX]


def thread_of(credential, pid, start):
    """-> the Codex chat id the last signed claim of this process carried, else ''."""
    with _LOCK:
        return _CLAIMS.get((credential, pid, start), (0, ""))[1]


def attest_from(mac):
    """-> `attest(credential, pid, start)` built on the Mac's own `window_of` and `sessions` (the Mac decides; nothing the caller wrote is read): the window name
    the Mac gives the signing process, found exactly once in the Mac's live window list, with that window's id and surface. Anything else is a fixed refusal."""

    def attest(credential, pid, start, thread=""):
        try:
            name = mac.window_of(credential, pid, start, thread)
            listing = mac.sessions() if name else {}
        except Exception:  # noqa: BLE001  an unreachable Mac is unknown, never a guess
            return {"refused": "attest_unavailable"}
        if not name:
            return {"refused": "window_unknown"}
        rows = [r for r in listing.get("sessions") or [] if isinstance(r, dict) and r.get("agent") == name]
        if len(rows) != 1 or not rows[0].get("id"):
            return {"refused": "window_not_live" if not rows else "window_ambiguous"}
        return {
            "agent": name,
            "id": str(rows[0]["id"]),
            "surface": str(rows[0].get("surface") or "-"),
            "window_start": "-",
        }

    return attest


def forget(credential, pid, start):
    """Drop one remembered claim (the Mac says that process is gone or was reused), so a dead client is asked about once and never again."""
    with _LOCK:
        _CLAIMS.pop((credential, pid, start), None)


def forget_all():
    """Tests only."""
    with _LOCK:
        _NONCES.clear()
        _CLAIMS.clear()


def verified_windows(credential, attest, now=None):
    """-> {(name, id): {"surface", "window_start"}} of the windows the Mac itself confirms for this credential's recent signed claims, and the refusal words
    seen. `attest(credential, pid, start)` is the Mac's answer ({"agent","id","surface","window_start"} or {"refused": word}); nothing is trusted but that answer.
    Two claims that resolve to the same window are one window; a window named by two different start times is ambiguous and dropped."""
    found, refused = {}, set()
    for pid, start in claims_for(credential, now):
        try:
            answer = attest(credential, pid, start, *filter(None, [thread_of(credential, pid, start)]))
        except Exception:  # noqa: BLE001  an unreachable Mac is unknown, never a guess
            answer = {"refused": "attest_unavailable"}
        if not isinstance(answer, dict) or "agent" not in answer:
            word = (
                str((answer or {}).get("refused", "attest_unavailable"))
                if isinstance(answer, dict)
                else "attest_unavailable"
            )
            refused.add(word)
            if word in ("proxy_gone", "proxy_reused"):
                forget(credential, pid, start)
            continue
        key = (answer["agent"], answer["id"])
        same = {"window_start": answer["window_start"], "concord": answer.get("concord", "-")}
        if key in found and {k: found[key][k] for k in same} != same:
            found[key]["ambiguous"] = True
            continue
        found.setdefault(key, {"surface": answer["surface"], **same})
    # one Concord id for two different windows is never trusted for either
    taken = {}
    for key, info in found.items():
        if info["concord"] not in ("-", ""):
            taken.setdefault(info["concord"], []).append(key)
    for keys in taken.values():
        if len(keys) > 1:
            for key in keys:
                found[key]["concord"] = "ambiguous"
    return {k: v for k, v in found.items() if not v.get("ambiguous")}, sorted(refused)
