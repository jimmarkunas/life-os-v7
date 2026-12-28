"""Read accepted Followup threads through the existing MySQL store."""

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys

from lifeos.platform import ct_stamp, db
from lifeos.platform.graph import graph_workspace_exclude as exclude

OPS = {
    "followup_threads": (
        "Threads.",
        {},
    ),
}
MAX_THREADS = 100
MAX_AGE_SECONDS = 2 * 60 * 60
NEXT_MOVE = {
    "needs_action": "act",
    "waiting": "wait",
    "upcoming": "wait_until_checkpoint",
    "review": "review",
}
DIRECTION = {"jim": "owed_by_jim", "external": "owed_to_jim", "ambiguous": "ambiguous"}
CLASSES = {"waiting", "owed", "value_add", "outcome_thread"}
# Commitments (step 43): off unless the switch COMMITMENTS says `on`. Then each row also carries the words of the item, the day
# it was seen and the due day ("unknown" when none was stated). The person is read from the words, so it is always a guess;
# when Jim owes and the words name nobody else, the owner is the person. Words the graph loader leaves out are never shown.
# Nothing is stored, sent or created. Only a caller holding the followup_threads read grant gets these rows.
_NAME = r"[A-Z][a-z'\-]+(?: [A-Z][a-z'\-]+){0,2}"
# the person named right after a verb such as Email, Call or Ask is the one the item is owed to ("Email Pat Sample: plan")
# it is tried first, then an owner before a colon, then "to/with NAME" at the end. Send, Give, Show, Share, Pay and Update
# never name the next word by itself ("Send Resume to Pat" is Pat, "Pay Rent" names nobody)
_VERBS = "Email|Call|Ask|Tell|Meet|Text|Message|Ping|Invite|Thank|Remind|Introduce"
_NAMED_AFTER_VERB = re.compile(rf"^(?:{_VERBS})\s+(?:with\s+|to\s+)?({_NAME})(?=\s*:|\s|$)")
_NAMED_OWNER = re.compile(rf"^({_NAME})\s*:")
_NAMED_LAST = re.compile(rf"(?<![A-Za-z])(?:with|to|from) ({_NAME})$")
_NAMED_FIRST = re.compile(rf"^(?:(?:with|to|from) )?({_NAME})(?=\s*:| (?:for|to|about|on|re|the|a|an)\b|$)")
_NOT_A_NAME = frozenset(
    "Add Answer Approval Ask Book Build Call Check Complete Confirm Contract Create Deck Deliver Draft Email Feedback "
    "Final Finish Fix Follow Get Give Intro Introduce Invoice Make My New Order Our Pay Payment Plan Prepare Provide Read "
    "Re Fwd Fw Subject Reply Report Response Return Review Schedule Send Set Share Ship Sign Signed Submit Tell The Their Update Write "
    "Monday Tuesday Wednesday Thursday Friday Saturday Sunday".split()
)


def switched_on(environ=None):
    environ = os.environ if environ is None else environ
    return environ.get("COMMITMENTS") == "on"


def person_in(outcome):
    """-> the person the words of an item seem to name, else None. A guess, never a fact."""
    for pattern in (_NAMED_AFTER_VERB, _NAMED_OWNER, _NAMED_LAST, _NAMED_FIRST):
        found = pattern.search(str(outcome or "").strip())
        if found and not set(found.group(1).split()) & _NOT_A_NAME:
            return found.group(1)
    return None


# the rule of followup.link_ok: a row read from an engineering Jira ticket (any project but JFM) is no commitment
_BROWSE, _OWN_PROJECTS = re.compile(r"/browse/([A-Z][A-Z0-9]+)-\d+"), frozenset({"JFM"})


def link_ok(link):
    found = _BROWSE.search(str(link or ""))
    return found is None or found.group(1) in _OWN_PROJECTS


UNCONFIRMED = "not confirmed by Jim"  # how a row still in review is shown


def seen_day(first_seen):
    """The Central day a thread was first seen (the meeting day, or the item's own date), else "unknown"."""
    try:
        moment = datetime.fromisoformat(str(first_seen).replace("Z", "+00:00"))
    except ValueError:
        return "unknown"
    if moment.tzinfo is None:
        return "unknown"
    return moment.astimezone(ct_stamp.CENTRAL).date().isoformat()


def date_basis(basis, overridden, due):
    """`jim` set it, the `source` holds it, a `guess`, or `unknown` when there is no date."""
    if not due:
        return "unknown"
    return "jim" if overridden else "source" if basis == "source" else "guess"


class FollowupThreadsError(ValueError):
    """A fixed, safe read refusal."""


def _refuse(reason):
    """One journal line naming which check refused (a fixed word, never a row, id or link), then the refusal."""
    print(f"followup_threads_refused reason={reason}", file=sys.stderr)
    return FollowupThreadsError("source_unavailable")


def describe_thread(thread, generated_at):
    """Return the permitted fields only. The words of a thread are added only while the switch is on (see above)."""
    state, owner, klass = thread.get("state"), thread.get("owner"), thread.get("klass")
    ident, refs = thread.get("thread_id"), thread.get("source_refs")
    if (
        not isinstance(ident, str)
        or len(ident) != 64
        or klass not in CLASSES
        or owner not in DIRECTION
        or state not in NEXT_MOVE
        or not isinstance(refs, list)
        or not refs
        or not all(isinstance(ref, str) and ref.startswith(("https://", "concord://")) for ref in refs)
    ):
        raise _refuse("thread_invalid")
    checkpoint = thread.get("effective_checkpoint") or None
    commitment = {}
    if "outcome" in thread:  # read only while the switch is on
        # words the graph loader would leave out (TGP, a subject line, a secret, a client record, Bytalos in Personal) name nobody
        words = [thread["outcome"]]
        out = exclude.left_out(words) or exclude.names_bytalos(words)  # this read is Personal only
        person = None if out else person_in(thread["outcome"])
        basis = "guess" if person else "unknown"
        if not person and not out and owner == "jim":  # Jim owes and nobody else is named
            person, basis = "Jim", "owner"
        commitment = {
            "person": person,
            "person_basis": basis,
            "words": None if out else str(thread["outcome"]),
            "words_left_out": bool(out),
            "seen": seen_day(thread.get("first_seen")),
            "due": checkpoint or "unknown",
            "date_basis": date_basis(thread.get("checkpoint_basis"), thread.get("overridden"), checkpoint),
            **({"confirmed": UNCONFIRMED} if state == "review" else {}),
        }
    return {
        **commitment,
        "id": ident,
        "class": klass,
        "direction": DIRECTION[owner],
        "owner": owner,
        "next_move": NEXT_MOVE[state],
        "checkpoint_due": checkpoint,
        "state": state,
        "source_refs": refs,
        "freshness_ct": ct_stamp.when(generated_at),
    }


def route(op, args, tenant):
    if op not in OPS:
        raise FollowupThreadsError("unknown_operation")
    return tenant, "read", "followup", "buzz"


def run(op, args, state):
    if op != "followup_threads":
        raise FollowupThreadsError("unknown_operation")
    limit = 50
    now = datetime.now(timezone.utc)
    try:
        scopes, thread_rows = _read_personal(switched_on())
        if not scopes:
            raise _refuse("no_payload")
        out, stamps, stale = [], [], 0
        for account, payload in scopes:
            try:
                generated = datetime.fromisoformat(payload["generated_at"])
            except (KeyError, TypeError, ValueError):
                raise _refuse("payload_time_invalid") from None
            age = (now - generated.astimezone(timezone.utc)).total_seconds()
            if payload.get("state") not in ("PASS", "DEGRADED"):
                raise _refuse("payload_state")
            if age < -300:
                raise _refuse("payload_future")
            if age > MAX_AGE_SECONDS:
                # A scope the last run did not refresh (an account no longer configured, or one whose run failed)
                # is counted, never served: its threads may be out of date.
                stale += 1
                continue
            stamps.append(generated)
            current = [describe_thread(thread, generated) for thread in thread_rows.get(account, [])]
            if payload["state"] == "DEGRADED" and not current:
                raise _refuse("degraded_empty")
            out.extend(current)
    except FollowupThreadsError:
        raise
    except (OSError, ValueError, TypeError, db.StoreError) as error:
        raise _refuse(f"store_{type(error).__name__}") from None
    if not stamps:
        raise _refuse("payload_stale")
    if stale:
        print(f"followup_threads_stale_scopes n={stale}", file=sys.stderr)
    out.sort(key=lambda row: (row["checkpoint_due"] or "9999", row["id"]))
    selected = out[:limit]
    return {
        "threads": selected,
        "count": len(selected),
        "truncated": len(out) > len(selected),
        "stale_scopes": stale,
        "freshness_ct": ct_stamp.when(max(stamps)) if stamps else None,
    }


def store_settings(environ=None):
    """The LIFEOS_ACQ_* store settings: the process environment, then the service's own systemd credentials
    (lifeos_acq_<field> files, which the gateway never copies into the environment)."""
    env = dict(os.environ if environ is None else environ)
    folder = env.get("CREDENTIALS_DIRECTORY")
    for path in Path(folder).iterdir() if folder and Path(folder).is_dir() else ():
        if path.name.startswith("lifeos_acq_"):
            env.setdefault(path.name.upper(), path.read_text().strip())
    return env


def vendor_driver():
    """The release carries PyMySQL in vendor/ (the gateway's system Python has no packages)."""
    vendor = str(Path(__file__).resolve().parents[2] / "vendor")
    if vendor not in sys.path and Path(vendor).is_dir():
        sys.path.append(vendor)


def _read_personal(commitments=False):
    """Bounded read of the accepted payloads and open rows; creates or changes no schema/data."""
    vendor_driver()
    with db.connect(store_settings()) as connection:
        cursor = connection.cursor()
        cursor.execute(
            "SELECT scope_key, payload, generated_at, state FROM v7_followup_payload "
            "WHERE LEFT(scope_key,9)='personal|' ORDER BY scope_key LIMIT 20"
        )
        scopes, accounts = [], []
        for key, raw, stamp, status in cursor.fetchall():
            account = key[9:] if isinstance(key, str) else ""
            payload = json.loads(raw)
            if (
                not account
                or payload.get("workspace") != "personal"
                or payload.get("account") != account
                or payload.get("generated_at") != stamp
                or payload.get("state") != status
            ):
                raise _refuse("payload_mismatch")
            scopes.append((account, payload))
            accounts.append(account)
        if not accounts:
            return scopes, {}
        marks = ",".join(["%s"] * len(accounts))
        cursor.execute(
            "SELECT t.account,t.thread_id,t.klass,t.owner,t.state,t.resolution,t.source_refs,t.checkpoint_at,o.checkpoint_at"
            f"{',t.outcome,t.checkpoint_basis,t.first_seen' if commitments else ''} "
            f"FROM v7_followup_threads t LEFT JOIN v7_followup_overrides o ON o.thread_id=t.thread_id "
            f"WHERE t.workspace=%s AND t.account IN ({marks}) ORDER BY t.thread_id LIMIT 1000",
            ("personal", *accounts),
        )
        grouped = {account: [] for account in accounts}
        for account, ident, klass, owner, status, resolution, refs, checkpoint, override, *words in cursor.fetchall():
            # a row read only from engineering tickets is no commitment; one with a meeting or JFM link stays
            if resolution == "open" and account in grouped and any(link_ok(r) for r in json.loads(refs)):
                grouped[account].append(
                    {
                        "thread_id": ident,
                        "klass": klass,
                        "owner": owner,
                        "state": status,
                        "source_refs": json.loads(refs),
                        "effective_checkpoint": override or checkpoint,
                        **(
                            {
                                "outcome": words[0],
                                "checkpoint_basis": words[1],
                                "first_seen": words[2],
                                "overridden": bool(override),
                            }
                            if words
                            else {}
                        ),
                    }
                )
    return scopes, grouped


__all__ = ["OPS", "FollowupThreadsError", "describe_thread", "route", "run"]
