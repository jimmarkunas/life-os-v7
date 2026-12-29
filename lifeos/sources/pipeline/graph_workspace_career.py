"""Project approved Career Evidence rows into the gated workspace graph."""

import re

from lifeos.platform.graph import graph_index as gi, graph_workspace as gw, graph_workspace_exclude as exclude
from lifeos.platform.graph.graph_life_key import id_key, key, term
from lifeos.platform.graph.graph_sources import SourceError

SOURCE = "notion:career-evidence"
_SPLIT = re.compile(r"[,;\n]+")
_COLUMNS = frozenset(
    (
        "Employer or client",
        "Role and level",
        "Industry",
        "Programs delivered",
        "Outcomes",
        "Source links",
        "Systems and tools",
        "Status",
        "On resume",
        "Dates (start and end)",
        "Scale (team size, budget, users)",
        "Jim's review",
    )
)


def _raw(value):
    if isinstance(value, str):
        return value
    if not isinstance(value, dict):
        return ""
    chunks = value.get("title") or value.get("rich_text") or []
    if isinstance(chunks, list):
        return "".join(str(chunk.get("plain_text") or "") for chunk in chunks if isinstance(chunk, dict))
    return ""


def _plain(value):
    return " ".join(_raw(value).split())


def _parts(value):
    parts = []
    for raw in _SPLIT.split(value or ""):
        piece = " ".join(raw.split())
        if piece and piece.strip("-–—− "):
            parts.append(piece)
    return parts


def _choice(value):
    return str(((value or {}).get("select") or (value or {}).get("status") or {}).get("name") or "").strip().casefold()


def _link(kind, src, dst, today, basis="confirmed"):
    return {
        "type": kind,
        "src": src,
        "dst": dst,
        "ws": "Personal",
        "true_from": gw.UNKNOWN,
        "true_until": gw.UNKNOWN,
        "seen_on": today,
        "source": SOURCE,
        "source_version": today,
        "basis": basis,
        "confidence": "high" if basis == "confirmed" else "medium",
        "suppressed": False,
    }


def records(raw_rows, today):
    """-> (workspace rows, links, fixed-code exclusions), checking each complete raw row first."""
    nodes, edges, rejected = {}, {}, []
    goal = {
        "kind": "Goal",
        "ws": "Personal",
        "key": key("goal", "Job search"),
        "source": SOURCE,
        "source_version": today,
        "name": "Job search",
    }
    goal_id = gw.record_id(goal)
    saw_job = False
    for page in raw_rows:
        props = page.get("properties") if isinstance(page, dict) else None
        if not isinstance(props, dict) or not isinstance(page.get("id"), str):
            raise SourceError("SOURCE_INCOMPLETE")
        # Notion page and rich-text hrefs are metadata, not prose. Keep their words
        # visible to the exclusion rules, but split long URLs as the existing readers do.
        from lifeos.sources.pipeline.graph_workspace_readers import _words

        checked = _words(page)
        reason = "WORKSPACE_UNCLEAR" if exclude.names_bytalos(checked) else exclude.career_left_out(checked)
        if reason:
            rejected.append({"source": SOURCE, "kind": "Experience", "reason": reason})
            continue
        if not _COLUMNS.issubset(props):
            raise SourceError("SOURCE_INCOMPLETE")
        if _choice(props.get("Status")) != "reviewed" or _choice(props.get("On resume")) == "no":
            continue

        employer = _plain(props.get("Employer or client"))[: gi.TEXT_LIMIT]
        role_title = _plain(props.get("Role and level"))[: gi.TEXT_LIMIT]
        industry = _raw(props.get("Industry"))
        systems = _raw(props.get("Systems and tools"))
        program = _plain(props.get("Programs delivered"))
        outcome = _plain(props.get("Outcomes"))
        evidence = _plain(props.get("Source links"))
        if not employer:
            rejected.append({"source": SOURCE, "kind": "Experience", "reason": "SOURCE_SHAPE"})
            continue

        row_id = page["id"]
        company = {
            "kind": "Company",
            "ws": "Personal",
            "key": key("co", term(employer)),
            "source": SOURCE,
            "source_version": today,
            "name": employer,
        }
        role = {  # a row with no job title is still a job: it keeps its place, its skills and its industry, unnamed
            "kind": "Role",
            "ws": "Personal",
            "key": id_key("role", row_id),
            "source": SOURCE,
            "source_version": today,
            **({"name": role_title} if role_title else {}),
        }
        edges[gw.link_id(_link("AT", gw.record_id(role), gw.record_id(company), today))] = _link(
            "AT", gw.record_id(role), gw.record_id(company), today
        )
        edges[gw.link_id(_link("SUPPORTS", gw.record_id(role), goal_id, today, "inferred"))] = _link(
            "SUPPORTS", gw.record_id(role), goal_id, today, "inferred"
        )

        for node in (goal, company, role):
            nodes[gw.record_id(node)] = node
        saw_job = True
        if industry:
            for value in _parts(industry):
                node = {
                    "kind": "Industry",
                    "ws": "Personal",
                    "key": key("industry", term(value)),
                    "source": SOURCE,
                    "source_version": today,
                    "name": value[: gi.TEXT_LIMIT],
                }
                nodes[gw.record_id(node)] = node
                edge = _link("IN_INDUSTRY", gw.record_id(role), gw.record_id(node), today)
                edges[gw.link_id(edge)] = edge
                # The row names the industry of the job; the employer's own industry is read from it, so the link is a guess.
                edge = _link("IN_INDUSTRY", gw.record_id(company), gw.record_id(node), today, "inferred")
                edges[gw.link_id(edge)] = edge
        skill_nodes = []
        if systems:
            for value in _parts(systems):
                node = {
                    "kind": "Skill",
                    "ws": "Personal",
                    "key": key("skill", term(value)),
                    "source": SOURCE,
                    "source_version": today,
                    "name": value[: gi.TEXT_LIMIT],
                }
                nodes[gw.record_id(node)] = node
                skill_nodes.append(node)
                edge = _link("USES", gw.record_id(role), gw.record_id(node), today)
                edges[gw.link_id(edge)] = edge

        if program:
            experience = {
                "kind": "Experience",
                "ws": "Personal",
                "key": id_key("experience", row_id),
                "source": SOURCE,
                "source_version": today,
                "name": program[: gi.TEXT_LIMIT],
            }
            nodes[gw.record_id(experience)] = experience
            if company:
                edge = _link("AT", gw.record_id(experience), gw.record_id(company), today)
                edges[gw.link_id(edge)] = edge
            for skill in skill_nodes:
                edge = _link("DEMONSTRATES", gw.record_id(experience), gw.record_id(skill), today)
                edges[gw.link_id(edge)] = edge
            if evidence:
                proof = {
                    "kind": "Evidence",
                    "ws": "Personal",
                    "key": id_key("evidence", row_id),
                    "source": SOURCE,
                    "source_version": today,
                    "name": employer[: gi.TEXT_LIMIT],
                }
                nodes[gw.record_id(proof)] = proof
                for start in (experience,):
                    edge = _link("SUPPORTED_BY", gw.record_id(start), gw.record_id(proof), today)
                    edges[gw.link_id(edge)] = edge
            if outcome:
                result = {
                    "kind": "Outcome",
                    "ws": "Personal",
                    "key": id_key("outcome", row_id),
                    "source": SOURCE,
                    "source_version": today,
                    "name": outcome[: gi.TEXT_LIMIT],
                }
                nodes[gw.record_id(result)] = result
                edge = _link("LED_TO", gw.record_id(experience), gw.record_id(result), today)
                edges[gw.link_id(edge)] = edge
                if evidence:
                    edge = _link("SUPPORTED_BY", gw.record_id(result), gw.record_id(proof), today)
                    edges[gw.link_id(edge)] = edge

    if not saw_job:
        nodes.pop(goal_id, None)
    return list(nodes.values()), list(edges.values()), rejected
