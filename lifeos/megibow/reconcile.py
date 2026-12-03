"""Additive reconciliation of Jim's typed weekly counts with newly found activities (LIFE-1184). Pure.

A typed count is a human total with no event identities, so it can never be matched to mail or calendar items by
number. Per (week, activity) the state remembers the typed value, the evidence keys that were already known when it was
typed (`baseline`) and the keys found after that and provably distinct (`added`). Shown = typed + len(added): a replay
adds nothing (sets), a correction of the typed number re-baselines (the human has seen everything found so far), and a
key that is not provably newer than the typed value goes to `ambiguous` for review, never into the total.
"""

from datetime import timezone

from lifeos.megibow import classify as C

KIND = "RECON"


def _utc(moment):
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def state_key(week, activity):
    return C.key_hash("recon", week.isoformat(), activity)


def cell(manual, keys, state, now):
    """manual: typed int or None; keys: {evidence key: activity datetime} found now for this cell (the whole window,
    or empty once the week has left it); state: saved dict or None; now: aware datetime.
    -> (extra added count, new state or None when nothing changes, ambiguous count)."""
    if manual is None:
        if state and state.get("manual") is not None:
            return 0, {**state, "manual": None}, 0  # typed value cleared: a later re-type starts again
        return 0, None, 0
    if not state or state.get("manual") != manual:
        first = not state or state.get("manual") is None
        found = sorted(keys)
        # first sight of a typed value that already has detections is ambiguous; a correction settles them
        ambiguous = found if first and found else []
        baseline = [] if first and found else found
        return (
            0,
            {
                "manual": manual,
                "baseline": baseline,
                "added": [],
                "ambiguous": ambiguous,
                "recorded": _utc(now),
            },
            len(ambiguous),
        )
    known = set(state["baseline"]) | set(state["added"]) | set(state["ambiguous"])
    added, ambiguous = set(state["added"]), set(state["ambiguous"])
    recorded = state["recorded"]
    for key, when in keys.items():
        if key in known:
            continue
        (added if _utc(when) > recorded else ambiguous).add(key)  # older than the typed value: backfilled
    new = {**state, "added": sorted(added), "ambiguous": sorted(ambiguous)}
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
                (row.get("over") or {}).get(activity), found.get((week, activity)) or {}, states.get(key), now
            )
            if added:
                extra.setdefault(week, {})[activity] = added
            if new is not None:
                changed[key] = new
            if ambiguous:
                review.append((week, activity, ambiguous))
    return extra, changed, review
