"""WP7: shared evidence-backed current understanding of one subject.

Pure functions over facts the retrieval already returned (see memory_router.discover). A claim is kept only with a
citation; when two facts give the same subject different values the newest dated revision wins and the older one is
listed as superseded. Nothing is written to Notion here.
"""


def synthesize(facts, as_of):
    """-> {"as_of", "claims": [{"subject", "value", "cite", "revised"}], "superseded": [...], "unsupported": n}."""
    best, superseded, unsupported = {}, [], 0
    for fact in facts or []:
        if not fact.get("cite") or not fact.get("subject") or "value" not in fact:
            unsupported += 1
            continue
        current = best.get(fact["subject"])
        if current is None or str(fact.get("revised") or "") > str(current.get("revised") or ""):
            if current is not None:
                superseded.append(current)
            best[fact["subject"]] = fact
        else:
            superseded.append(fact)
    claims = [
        {"subject": s, "value": f["value"], "cite": f["cite"], "revised": f.get("revised") or ""}
        for s, f in sorted(best.items())
    ]
    return {"as_of": as_of, "claims": claims, "superseded": superseded, "unsupported": unsupported}
