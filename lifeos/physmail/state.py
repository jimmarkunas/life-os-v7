"""The Physical Mail derivative state: one private snapshot row, rebuilt by replay from the anchor.

A snapshot, not pure replay: the count is exact only if the window holds every still-pending arrival, which
replay cannot prove. Binding is by count: the starting pile and each arrival notice are units, each first-seen
mail number consumes one; a number with no unit left is tolerated only up to GRACE_DAYS after the anchor, then
DEGRADED."""

import copy
import re
from datetime import datetime, timedelta, timezone

from . import chains
from lifeos.platform.clock import CT as CENTRAL_ZONE

SCHEMA = 1
REPLAY = 2  # parser version that built the row: an older row is rebuilt once from the anchor
ANCHOR_DATE = "2026-10-04"
ANCHOR_AT = datetime(2026, 10, 4, 5, 0, tzinfo=timezone.utc)
GRACE_DAYS = 14
AGED_DAYS = 7
KEEP_DAYS = 7
MAX_REVIEW = 100


class StateError(RuntimeError):
    """Raised with a fixed code."""


def new_state(anchor_count, now):
    if not isinstance(anchor_count, int) or not 0 <= anchor_count <= 999:
        raise StateError("PHYSMAIL_ANCHOR_INVALID")
    return {
        "schema": SCHEMA,
        "taken_at": now.isoformat(),
        "anchor_date": ANCHOR_DATE,
        "anchor_count": anchor_count,
        "through": ANCHOR_AT.isoformat(),
        "accepted_at": None,
        "arrivals": {},
        "chains": {},
        "review": [],
        "portal": None,
        "ignored": 0,
        "replay": REPLAY,
    }


def _at(value):
    return datetime.fromisoformat(value)


def apply(state, extracted, now):
    """-> (new state, counts). Pure: merges events keyed by message id; events before the anchor are ignored."""
    st, counts = (
        copy.deepcopy(state),
        {"arrivals_new": 0, "actions_new": 0, "review_new": 0, "review_resolved": 0, "ignored": 0, "before_anchor": 0},
    )
    seen_review = {item["id"] for item in st["review"]}
    for event in extracted:
        kind = event.get("kind")
        if kind == "IGNORED":
            counts["ignored"] += 1
            continue
        if event.get("at") and _at(event["at"]) < ANCHOR_AT:
            counts["before_anchor"] += 1
            continue
        if kind in ("ARRIVAL", "ACTIONS") and event.get("id") in seen_review:
            st["review"] = [item for item in st["review"] if item["id"] != event["id"]]
            seen_review.discard(event["id"])
            counts["review_resolved"] += 1
        if (
            kind in ("ARRIVAL", "ACTIONS")
            and event.get("portal")
            and (st["portal"] is None or _at(event["at"]) >= _at(st.get("portal_at") or ANCHOR_AT.isoformat()))
        ):
            st["portal"], st["portal_at"] = event["portal"], event["at"]
        if kind == "ARRIVAL":
            if event["id"] not in st["arrivals"]:
                st["arrivals"][event["id"]] = {"at": event["at"], "count": event["count"]}
                counts["arrivals_new"] += 1
        elif kind == "ACTIONS":
            for number, verb in event["actions"]:
                chain = st["chains"].setdefault(number, {"events": {}})
                key = f"{event['id']}:{verb}"
                if key not in chain["events"]:
                    chain["events"][key] = [event["at"], verb]
                    counts["actions_new"] += 1
        elif kind == "SHIPMENT":
            ships = st.setdefault("shipments", {})
            known = ships.get(event["number"]) or {}
            # delivered is final: a stale earlier update never reopens a piece
            if not known.get("delivered") and (event["delivered"] or not known or _at(event["at"]) >= _at(known["at"])):
                ships[event["number"]] = {
                    "at": event["at"],
                    "state": event["state"],
                    "delivered": bool(event["delivered"]),
                }
        elif kind == "REVIEW" and event.get("id") and event["id"] not in seen_review:
            st["review"] = (st["review"] + [{"id": event["id"], "at": event.get("at"), "reason": event["reason"]}])[
                -MAX_REVIEW:
            ]
            seen_review.add(event["id"])
            counts["review_new"] += 1
    st["ignored"] += counts["ignored"]
    return st, counts


def _status_of(chain):
    return chains.fold([tuple(v) for v in chain["events"].values()])


def _shipment_view(state, tracking):
    if not isinstance(tracking, dict) or not isinstance(tracking.get("number"), str):
        return tracking
    ship = (state.get("shipments") or {}).get(re.sub(r"\s+", "", tracking["number"]))
    if not ship:
        return tracking
    view = {**tracking, "state": ship["state"]}
    if ship.get("delivered"):
        view["delivered"] = _at(ship["at"]).astimezone(CENTRAL_ZONE).strftime("%Y-%m-%d")
    return view


def pieces(state):
    """The active pieces, one per vendor mail number: [{number, status, verb, at, tracking}], needs-a-look first."""
    out = []
    for number, chain in state["chains"].items():
        status = _status_of(chain)
        if status == chains.DONE:
            continue
        at, verb = max(chain["events"].values())
        out.append(
            {
                "number": number,
                "status": status,
                "verb": verb,
                "at": at,
                "tracking": _shipment_view(state, chain.get("tracking")),
            }
        )
    rank = {chains.REVIEW: 0, chains.WAITING: 1, chains.OPEN: 2}
    return sorted(
        out, key=lambda p: (rank[p["status"]], -int(p["number"]) if p["number"].isdigit() else 0, p["number"])
    )


TRACKING_FIELDS = ("bundle", "carrier", "service", "number", "url", "state", "delivered")


def record_tracking(state, number, entry, source, now):
    """-> (new state, recorded). Attaches shipment tracking to ONE forwarded piece waiting for tracking;
    idempotent."""
    st = copy.deepcopy(state)
    chain = st["chains"].get(str(number))
    if chain is None or _status_of(chain) != chains.WAITING:
        return st, False
    clean = {k: entry[k].strip()[:120] for k in TRACKING_FIELDS if isinstance(entry.get(k), str) and entry[k].strip()}
    if (
        not clean.get("number")
        or not re.fullmatch(r"[A-Za-z0-9 -]{6,40}", clean["number"])
        or (clean.get("url") and not clean["url"].startswith("https://"))
    ):
        return st, False
    if {k: v for k, v in (chain.get("tracking") or {}).items() if k in TRACKING_FIELDS} == clean:
        return st, False
    chain["tracking"] = {**clean, "source": source, "recorded_at": now.isoformat()}
    return st, True


def disposed(state, since=None):
    """{"recycled": n, "shredded": n} for pieces whose chain is DONE; with `since`, only recent ones."""
    out = {"recycled": 0, "shredded": 0}
    for chain in state["chains"].values():
        if _status_of(chain) == chains.DONE:
            if since is not None and _at(max(v[0] for v in chain["events"].values())) < since:
                continue
            verbs = {v[1] for v in chain["events"].values()}
            out["recycled" if "RECYCLE" in verbs else "shredded"] += 1
    return out


def summary(state, now):
    chain_status = {number: _status_of(chain) for number, chain in state["chains"].items()}
    units = state["anchor_count"] + sum(a["count"] for a in state["arrivals"].values())
    first_seen = sorted((min(v[0] for v in state["chains"][n]["events"].values()), n) for n in state["chains"])
    bound = min(units, len(first_seen))
    excess = first_seen[bound:]
    limit = ANCHOR_AT + timedelta(days=GRACE_DAYS)
    degraded = "UNBOUND_ITEM" if any(_at(t) > limit for t, _ in excess) else None
    waiting = {n: s for n, s in chain_status.items() if s == chains.WAITING}
    aged = sum(
        1
        for n in waiting
        if _at(max(v[0] for v in state["chains"][n]["events"].values())) < now - timedelta(days=AGED_DAYS)
    )
    return {
        "unidentified": units - bound,
        "opened": sum(1 for s in chain_status.values() if s == chains.OPEN),
        "waiting_tracking": len(waiting),
        "aged": aged,
        "done": sum(1 for s in chain_status.values() if s == chains.DONE),
        "identified": len(chain_status),
        "review": sum(1 for s in chain_status.values() if s == chains.REVIEW) + len(state["review"]),
        "degraded_reason": degraded,
    }
