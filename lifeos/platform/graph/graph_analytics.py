"""Small, read-only graph findings over one already-authorized workspace slice.

Analytics stay off unless the caller opts in. Findings cite the source and date
of every link they use; prediction rows are labelled and dismissed keys are
filtered before ranking. No records, embeddings, or findings are persisted here.
"""

from collections import defaultdict
import hashlib
import math

from lifeos.platform.graph import graph_index as gi, graph_workspace as gw

MAX_RECORDS = 500
MAX_FINDINGS = 20
MIN_SIMILARITY = 0.5


def _evidence(edge):
    day = edge.get("seen_on") or edge.get("true_from")
    source = edge.get("source")
    version = edge.get("source_version")
    if not isinstance(source, str) or not source or not isinstance(version, str) or not version:
        return None
    if not isinstance(day, str) or day == gw.UNKNOWN or not gi._PATTERN["due"].fullmatch(day):
        return None
    return {"source": source, "source_version": version, "date": day}


def _finding(workspace, kind, facts, evidence, score, predicted=False):
    identity = "|".join((workspace, kind, *sorted(facts), *(f"{e['source']}@{e['date']}" for e in evidence)))
    key = hashlib.sha256(identity.encode()).hexdigest()[:16]
    return {
        "key": key,
        "workspace": workspace,
        "kind": kind,
        "facts": sorted(facts),
        "evidence": sorted(evidence, key=lambda e: (e["source"], e["date"])),
        "score": score,
        "prediction": bool(predicted),
    }


def _similarity(left, right):
    """Cosine similarity of sparse, binary adjacency-feature embeddings."""
    common = len(left & right)
    return common / math.sqrt(len(left) * len(right)) if left and right else 0.0


def analyze(nodes, links, *, workspace, dismissed=(), enabled=False, limit=MAX_FINDINGS):
    """Find converging patterns and evidence-backed similar-neighbour predictions.

    `nodes` and `links` are the selected, loaded rows for one workspace. The
    explicit `enabled` switch defaults off; callers must pass dismissal keys
    from their existing decision surface. The returned rows are ephemeral.
    """
    if not enabled:
        return []
    if workspace not in ("Personal", "Bytalos"):
        raise gi.Refused("WORKSPACE_NOT_ALLOWED")
    if not 1 <= limit <= MAX_FINDINGS:
        raise gi.Refused("VALUE_NOT_ALLOWED:limit")
    records = {gw.record_id(n): n for n in nodes if n.get("ws") == workspace and not n.get("suppressed")}
    if len(records) > MAX_RECORDS or len(records) != sum(
        1 for n in nodes if n.get("ws") == workspace and not n.get("suppressed")
    ):
        raise gi.Refused("VALUE_NOT_ALLOWED:records")
    if any(n.get("ws") != workspace for n in nodes if not n.get("suppressed")):
        raise gi.Failed("ROW_OUTSIDE_SCOPE")

    active = []
    for edge in links:
        if edge.get("suppressed"):
            continue
        if edge.get("ws") != workspace:
            raise gi.Failed("ROW_OUTSIDE_SCOPE")
        if edge.get("src") not in records or edge.get("dst") not in records:
            continue
        proof = _evidence(edge)
        if proof:
            active.append((edge, proof))

    candidates, incoming, signatures = [], defaultdict(list), defaultdict(set)
    for edge, proof in active:
        src, dst, rel = edge["src"], edge["dst"], edge["type"]
        fact = f"{records[src]['kind']}:{src} {rel} {records[dst]['kind']}:{dst}"
        incoming[(rel, dst)].append((fact, proof))
        signatures[src].add(("out", rel, records[dst]["kind"]))
        signatures[dst].add(("in", rel, records[src]["kind"]))

    # A converging pattern is a factual finding only when two source-backed links agree.
    for (rel, dst), rows in sorted(incoming.items()):
        if len(rows) < 2:
            continue
        facts = [row[0] for row in rows]
        evidence = [row[1] for row in rows]
        candidates.append(_finding(workspace, "pattern", facts, evidence, len(evidence)))

    # A compact adjacency signature acts as a deterministic embedding. Similarity
    # only proposes a link; both existing paths remain visible as its evidence.
    ids = sorted(records)
    for offset, left in enumerate(ids):
        for right in ids[offset + 1 :]:
            if records[left]["kind"] != records[right]["kind"] or not signatures[left] or not signatures[right]:
                continue
            similarity = _similarity(signatures[left], signatures[right])
            if similarity < MIN_SIMILARITY:
                continue
            left_edges = [(e, p) for e, p in active if e["src"] == left or e["dst"] == left]
            right_edges = [(e, p) for e, p in active if e["src"] == right or e["dst"] == right]
            if not left_edges or not right_edges:
                continue
            facts = [
                f"{records[e['src']]['kind']}:{e['src']} {e['type']} {records[e['dst']]['kind']}:{e['dst']}"
                for e, _ in (left_edges[:1] + right_edges[:1])
            ]
            evidence = [p for _, p in (left_edges[:1] + right_edges[:1])]
            candidates.append(_finding(workspace, "similarity", facts, evidence, round(similarity, 3), predicted=True))

    hidden = set(dismissed)
    return sorted((f for f in candidates if f["key"] not in hidden), key=lambda f: (-f["score"], f["key"]))[:limit]
