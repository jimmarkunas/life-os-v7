"""Additive reconciliation of typed weekly counts with newly found activities. Pure.

A typed count is a human total with no event identities, so it can never be matched to mail or calendar items by
number. The state remembers baseline evidence, additions and unresolved keys. Changing a number alone never claims
the human resolved ambiguous keys; a visible one-shot confirmation is required. Shown = typed + len(added), so replays
add nothing and older or backfilled evidence stays out of the total until reviewed.
"""

from datetime import timezone

from lifeos.megibow import classify as C

KIND = "RECON"


class ReconcileError(ValueError):
    """Fixed reconciliation failure codes."""


def _utc(moment):
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def state_key(week, activity):
    return C.key_hash("recon", week.isoformat(), activity)


def cell(manual, keys, state, now, resolve=False, revision=None):
    """Keep unresolved evidence out of totals until an explicit row-level resolution is supplied."""
    if manual is None:
        if state and state.get("manual") is not None:
            if resolve:
                raise ReconcileError("MEGIBOW_RECON_RESOLUTION_STALE")
            new = {**state, "manual": None}
            new.pop("confirmation", None)
            return 0, new, 0
        return 0, None, 0
    changed_manual = not state or state.get("manual") != manual
    baseline = set() if not state else set(state.get("baseline") or [])
    added = set() if not state or changed_manual else set(state.get("added") or [])
    ambiguous = set(keys) if not state or state.get("manual") is None else set(state.get("ambiguous") or [])
    confirmation = state.get("confirmation") if state else None
    if resolve:
        if confirmation:
            if confirmation.get("revision") != revision:
                raise ReconcileError("MEGIBOW_RECON_RESOLUTION_STALE")
            approved = set(confirmation.get("keys") or [])
        else:
            if changed_manual or not state:
                raise ReconcileError("MEGIBOW_RECON_RESOLUTION_STALE")
            approved = set(state.get("ambiguous") or [])
            if not approved or not revision:
                raise ReconcileError("MEGIBOW_RECON_RESOLUTION_STALE")
            confirmation = {"revision": revision, "keys": sorted(approved)}
    else:
        confirmation = None
    if state and changed_manual:
        ambiguous |= set(state.get("ambiguous") or []) | set(state.get("added") or [])
    recorded = _utc(now) if changed_manual else state["recorded"]
    known = baseline | added | ambiguous
    for key, when in keys.items():
        if key not in known:
            (added if _utc(when) > recorded else ambiguous).add(key)
    if resolve:
        baseline |= ambiguous & approved
        ambiguous -= approved
    new = {
        "manual": manual,
        "baseline": sorted(baseline),
        "added": sorted(added),
        "ambiguous": sorted(ambiguous),
        "recorded": recorded,
    }
    if confirmation:
        new["confirmation"] = confirmation
    return len(added), (None if new == state else new), len(ambiguous)


def run(rows, found, states, now, cutover):
    """rows: weekly.read result; found: {(week, activity): {key: datetime}}; states: {state_key: dict}.
    -> (extra {week: {activity: n}}, changed {state_key: state}, review [(week, activity, n)])."""
    extra, changed, review = {}, {}, []
    for week, row in rows.items():
        if week < cutover:
            continue  # imported history stays as typed
        for activity in C.ACTIVITIES:
            key = state_key(week, activity)
            added, new, ambiguous = cell(
                (row.get("over") or {}).get(activity),
                found.get((week, activity)) or {},
                states.get(key),
                now,
                bool(row.get("resolve")),
                row.get("revision"),
            )
            if added:
                extra.setdefault(week, {})[activity] = added
            if new is not None:
                changed[key] = new
            if ambiguous:
                review.append((week, activity, ambiguous))
    return extra, changed, review
