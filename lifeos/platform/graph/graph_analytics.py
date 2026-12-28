"""Bounded, read-only cross-source findings over one authorized graph workspace.

Analytics are off unless the caller opts in. Only explicit, dated links from
independent sources count; inferred and rule-matched links are never evidence.
The result is ephemeral and the work is linear in the selected records/links.
"""

from collections import defaultdict
from datetime import date
import hashlib
import re

from lifeos.platform.graph import graph_index as gi, graph_workspace as gw

MAX_RECORDS = 10_000
MAX_LINKS = 90_000
MAX_FINDINGS = 20
_DATE = gi._PATTERN["due"]
_TERMINAL = frozenset(("closed", "complete", "completed", "done", "resolved", "cancelled", "canceled"))
_RULE_SOURCE = re.compile(r"(?:^|[^a-z0-9])(?:rule|derived|name-match)(?:$|[^a-z0-9])", re.IGNORECASE)
_HINT_KIND = {
    "multi_job_skill_match": "opportunity",
    "repeat_contact_at_target": "connection",
    "person_at_target": "connection",
    "person_links_target_companies": "connection",
    "person_links_company_goal": "opportunity",
    "industry_employer_cluster": "connection",
    "unused_experience_fit": "opportunity",
    "goal_activity_without_open_task": "neglected",
    "goal_no_open_task_no_recent_activity": "neglected",
    "company_across_sources": "connection",
}
_NEXT = {
    "multi_job_skill_match": "Pick the example that best supports the skill",
    "repeat_contact_at_target": "Decide whether to reconnect",
    "person_at_target": "Review the source and decide whether to reconnect",
    "person_links_target_companies": "Choose which relationship is useful to follow up",
    "person_links_company_goal": "Decide whether this connection can help the goal",
    "industry_employer_cluster": "Review the shared industry connection",
    "unused_experience_fit": "Connect the example to the goal or project if it belongs there",
    "goal_activity_without_open_task": "Add a next task",
    "goal_no_open_task_no_recent_activity": "Choose a next task or review the goal",
    "company_across_sources": "Decide whether these contexts belong together",
}
_USEFULNESS = {
    "multi_job_skill_match": 4,
    "repeat_contact_at_target": 4,
    "person_at_target": 5,
    "person_links_target_companies": 5,
    "person_links_company_goal": 5,
    "industry_employer_cluster": 4,
    "unused_experience_fit": 4,
    "goal_activity_without_open_task": 3,
    "goal_no_open_task_no_recent_activity": 3,
    "company_across_sources": 3,
}
STALE_DAYS = 45


def _source_group(source):
    """Count the underlying system/list once, even when it has several source labels."""
    folded = source.casefold()
    if folded in ("notion:target-companies", "drive:target-companies"):
        return "target-companies"
    return folded.split(":", 1)[0]


def _name(node):
    return str(node.get("name") or node.get("kind") or "record").strip()


def _evidence(edge):
    """Return safe provenance for a direct, explicit assertion, or None."""
    source = edge.get("source")
    day = edge.get("seen_on")
    if not isinstance(day, str) or day == gw.UNKNOWN or not _DATE.fullmatch(day):
        day = edge.get("true_from")
    if (
        edge.get("basis") != "confirmed"
        or edge.get("type") == "MAY_RELATE_TO"
        or not isinstance(source, str)
        or not source
        or _RULE_SOURCE.search(source)
        or not isinstance(edge.get("source_version"), str)
        or not edge["source_version"]
        or not isinstance(day, str)
        or day == gw.UNKNOWN
        or not _DATE.fullmatch(day)
    ):
        return None
    return {"source": source, "source_version": edge["source_version"], "date": day}


def _finding(workspace, kind, facts, evidence, count, sentence, today):
    """Build an actionable finding and rank its rule weight, source breadth, recency, and corroboration."""
    unique = {(row["source"], row["date"]): row for row in evidence if row["date"] != gw.UNKNOWN}
    rows = sorted(unique.values(), key=lambda row: (row["source"], row["date"]))
    groups = {_source_group(row["source"]) for row in rows}
    if len(groups) < 2:
        return None
    dates = sorted({row["date"] for row in rows if row["date"] != gw.UNKNOWN})
    source_names = ", ".join(sorted(groups))
    date_text = dates[0] if dates[0] == dates[-1] else f"{dates[0]} to {dates[-1]}"
    sentence = (
        sentence.rstrip(".")
        + f"; {count} items supported by {len(rows)} dated assertions from {source_names} on {date_text}"
    )
    key_text = "|".join((workspace, kind, *sorted(facts), *sorted(groups), *dates))
    key = hashlib.sha256(key_text.encode()).hexdigest()[:16]
    evidence_rows = [dict(row, seen=row["date"]) for row in rows]
    latest = date.fromisoformat(dates[-1])
    age = max(0, (today - latest).days)
    freshness = 2 if age <= 30 else 1 if age <= 90 else 0
    usefulness = _USEFULNESS[kind] + min(1, max(0, len(groups) - 2)) + freshness + min(2, max(0, count - 1))
    sentence = sentence.rstrip(".") + "."
    return {
        "key": key,
        "kind": _HINT_KIND[kind],
        "finding_kind": kind,
        "facts": sorted(set(facts)),
        "evidence": evidence_rows,
        "count": count,
        "score": usefulness,
        "usefulness": usefulness,
        "sources": sorted(groups),
        "dates": dates,
        "workspaces": [workspace],
        "title": sentence,
        "sentence": sentence,
        "why_now": f"dated evidence from {source_names} ({date_text})",
        "next": _NEXT[kind],
        "effort": "low",
        "due": None,
        "confirmed": True,  # only confirmed links count as evidence
        "prediction": False,
    }


def _task_state(node):
    status = node.get("status")
    if not isinstance(status, str) or not status.strip() or status.strip().casefold() == gw.UNKNOWN:
        return None
    return status.strip().casefold() not in _TERMINAL


def _cross_source_findings(records, edges, workspace, today):
    by_id = records
    findings = []

    # Demonstrated skills are useful only when the requirement and more than one
    # distinct work record agree, and their provenance spans independent sources.
    required = defaultdict(list)
    demonstrated = defaultdict(list)
    for edge, proof in edges:
        pair = (by_id[edge["src"]]["kind"], by_id[edge["dst"]]["kind"])
        if edge["type"] == "REQUIRES" and pair == ("Role", "Skill"):
            required[edge["dst"]].append((edge, proof))
        elif edge["type"] == "DEMONSTRATES" and pair == ("Experience", "Skill"):
            demonstrated[edge["dst"]].append((edge, proof))
    for skill in sorted(required.keys() & demonstrated.keys()):
        work_rows = demonstrated[skill]
        work_ids = {row[0]["src"] for row in work_rows}
        if len(work_ids) < 2:
            continue
        rows = [*work_rows, *required[skill]]
        role_names = sorted({_name(by_id[edge["src"]]) for edge, _ in required[skill]})
        work_names = sorted({_name(by_id[edge["src"]]) for edge, _ in work_rows})
        skill_name = _name(by_id[skill])
        item = _finding(
            workspace,
            "multi_job_skill_match",
            [skill, *work_ids, *(row[0]["src"] for row in required[skill])],
            [row[1] for row in rows],
            len(work_ids),
            f"{skill_name} is requested by {', '.join(role_names)} and appears in {', '.join(work_names)}; review which example best supports it",
            today,
        )
        if item:
            findings.append(item)

    # A contact signal needs repeated, separate meetings and a current workplace
    # that is linked to a target role or to its industry.
    target_companies = defaultdict(list)
    target_industries = defaultdict(list)
    company_industries = defaultdict(list)
    workplaces = defaultdict(list)
    attended = defaultdict(list)
    for edge, proof in edges:
        pair = (by_id[edge["src"]]["kind"], by_id[edge["dst"]]["kind"])
        if (
            edge["type"] == "AT"
            and pair == ("Role", "Company")
            and edge.get("source", "").casefold() in {"notion:target-companies", "drive:target-companies"}
        ):
            target_companies[edge["dst"]].append((edge, proof))
        elif (
            edge["type"] == "IN_INDUSTRY"
            and pair == ("Role", "Industry")
            and edge.get("source", "").casefold() in {"notion:target-companies", "drive:target-companies"}
        ):
            target_industries[edge["dst"]].append((edge, proof, edge["src"]))
        elif edge["type"] == "IN_INDUSTRY" and pair == ("Company", "Industry"):
            company_industries[edge["src"]].append((edge, proof))
        elif edge["type"] == "WORKS_AT" and pair == ("Person", "Company"):
            workplaces[edge["src"]].append((edge, proof))
        elif edge["type"] == "ATTENDED" and pair == ("Person", "Meeting"):
            attended[edge["src"]].append((edge, proof))
    target_source_labels = {"notion:target-companies", "drive:target-companies"}
    for company_id, company_node in by_id.items():
        source = company_node.get("source", "").casefold()
        version = company_node.get("source_version", "")
        if company_node.get("kind") == "Company" and source in target_source_labels and _DATE.fullmatch(version):
            target_companies[company_id].append(
                (None, {"source": company_node["source"], "source_version": version, "date": version})
            )
    for person, work_rows in workplaces.items():
        meetings = attended.get(person, ())
        meeting_ids = {edge["dst"] for edge, _ in meetings}
        for work_edge, work_proof in work_rows:
            company = work_edge["dst"]
            target_rows = target_companies.get(company, ())
            industry_rows = []
            for company_edge, company_proof in company_industries.get(company, ()):
                target_rows_for_industry = target_industries.get(company_edge["dst"], ())
                if target_rows_for_industry:
                    industry_rows.extend((edge, proof) for edge, proof, _role in target_rows_for_industry)
                    industry_rows.append((company_edge, company_proof))
            targets = [*target_rows, *industry_rows]
            if not targets:
                continue
            evidence = [work_proof, *(proof for _, proof in meetings), *(proof for _, proof in targets)]
            person_name, company_name = _name(by_id[person]), _name(by_id[company])
            age = (today - date.fromisoformat(work_proof["date"])).days
            fact_name = (
                "LinkedIn employment fact" if "linkedin" in work_proof["source"].casefold() else "employment fact"
            )
            age_note = f"; {fact_name} is {age} days old" if age >= 0 else ""
            item = _finding(
                workspace,
                "person_at_target",
                [person, company],
                evidence,
                max(1, len(meeting_ids)),
                f"{person_name} is linked to target company {company_name} by {work_edge['type']} ({work_proof['source']}, {work_proof['date']}{age_note}); review whether to reconnect",
                today,
            )
            if item:
                findings.append(item)

    # A person explicitly linked to two target companies is a useful bridge. Both
    # workplaces and both target-role links are evidence; matching names is never used.
    for person, work_rows in workplaces.items():
        targets = []
        for edge, proof in work_rows:
            company = edge["dst"]
            for target_edge, target_proof in target_companies.get(company, ()):
                targets.append((company, edge, proof, target_edge, target_proof))
        companies = sorted({row[0] for row in targets})
        if len(companies) < 2:
            continue
        evidence = [proof for _, _, proof, _, _ in targets] + [proof for _, _, _, _, proof in targets]
        company_names = sorted({_name(by_id[company]) for company in companies})
        item = _finding(
            workspace,
            "person_links_target_companies",
            [person, *companies],
            evidence,
            len(companies),
            f"{_name(by_id[person])} is explicitly linked to target companies {', '.join(company_names)}; review the shared connection",
            today,
        )
        if item:
            findings.append(item)

    # A company-to-goal path is shown as its explicit edges, never as a guessed
    # person-to-goal relationship: Person WORKS_AT Company <-AT- Role SUPPORTS Goal.
    supported_goals = defaultdict(list)
    for edge, proof in edges:
        pair = (by_id[edge["src"]]["kind"], by_id[edge["dst"]]["kind"])
        if edge["type"] == "SUPPORTS" and pair == ("Role", "Goal"):
            supported_goals[edge["src"]].append((edge["dst"], edge, proof))
    for person, work_rows in workplaces.items():
        for work_edge, work_proof in work_rows:
            company = work_edge["dst"]
            for target_edge, target_proof in target_companies.get(company, ()):
                if target_edge is None:
                    continue
                for goal, supports_edge, supports_proof in supported_goals.get(target_edge["src"], ()):
                    item = _finding(
                        workspace,
                        "person_links_company_goal",
                        [person, company, target_edge["src"], goal],
                        [work_proof, target_proof, supports_proof],
                        1,
                        f"{_name(by_id[person])} works at target company {_name(by_id[company])}; a role there explicitly supports {_name(by_id[goal])}",
                        today,
                    )
                    if item:
                        findings.append(item)

    # A prior employer is relevant only when explicit company and target-role
    # industry links agree. A two-person employer cluster is one finding.
    employer_people = defaultdict(list)
    for edge, proof in edges:
        if edge["type"] == "WORKED_FOR" and by_id[edge["src"]]["kind"] == "Person":
            ended = edge.get("true_until")
            end_day = date.fromisoformat(ended) if isinstance(ended, str) and _DATE.fullmatch(ended) else None
            if end_day and end_day <= today:
                employer_people[edge["dst"]].append((edge["src"], edge, proof))
    company_industries = defaultdict(list)
    for edge, proof in edges:
        pair = (by_id[edge["src"]]["kind"], by_id[edge["dst"]]["kind"])
        if edge["type"] == "IN_INDUSTRY" and pair == ("Company", "Industry"):
            company_industries[edge["src"]].append((edge["dst"], edge, proof))
    target_industry_ids = set(target_industries)
    for company, people in employer_people.items():
        for industry, company_edge, company_proof in company_industries.get(company, ()):
            target_rows = [(edge, proof) for edge, proof, _role in target_industries.get(industry, ())]
            if industry not in target_industry_ids or not target_rows:
                continue
            people_by_id = {person: (edge, proof) for person, edge, proof in people}
            if not people_by_id:
                continue
            evidence = [
                company_proof,
                *(proof for _, proof in people_by_id.values()),
                *(proof for _, proof in target_rows),
            ]
            people_names = sorted(_name(by_id[person]) for person in people_by_id)
            item = _finding(
                workspace,
                "industry_employer_cluster",
                [company, industry, *people_by_id],
                evidence,
                len(people_by_id),
                f"{len(people_by_id)} past-employer connection(s) link {_name(by_id[company])} to target industry {_name(by_id[industry])}: {', '.join(people_names)}",
                today,
            )
            if item:
                findings.append(item)

    # Evidence and experience surface only through explicit shared Skill/Evidence
    # edges. A title/name similarity alone can never make a match.
    required = defaultdict(list)
    for edge, proof in edges:
        if edge["type"] == "REQUIRES" and by_id[edge["src"]]["kind"] in ("Goal", "Project"):
            required[edge["dst"]].append((edge["src"], edge, proof))
    used_experience = {
        edge["src"] for edge, _ in edges if edge["type"] == "PART_OF" and by_id[edge["src"]]["kind"] == "Experience"
    }
    demonstrated = defaultdict(list)
    experience_support = defaultdict(list)
    for edge, proof in edges:
        pair = (by_id[edge["src"]]["kind"], by_id[edge["dst"]]["kind"])
        if edge["type"] == "DEMONSTRATES" and pair == ("Experience", "Skill"):
            demonstrated[edge["dst"]].append((edge["src"], edge, proof))
        elif edge["type"] == "SUPPORTED_BY" and pair == ("Experience", "Evidence"):
            experience_support[edge["src"]].append((edge["dst"], proof))
    for target, requirement_rows in required.items():
        if by_id[target]["kind"] != "Skill":  # a required Evidence record is already used by that goal or project
            continue
        candidates = demonstrated.get(target, ())
        for experience, match_edge, match_proof in candidates:
            if experience in used_experience:
                continue
            for goal_or_project, requirement_edge, requirement_proof in requirement_rows:
                support_rows = experience_support.get(experience, ())
                support_names = sorted({_name(by_id[evidence]) for evidence, _proof in support_rows})
                evidence_note = f"; supported by {', '.join(support_names)}" if support_names else ""
                item = _finding(
                    workspace,
                    "unused_experience_fit",
                    [experience, target, goal_or_project],
                    [match_proof, *(proof for _evidence, proof in support_rows), requirement_proof],
                    1,
                    f"Unused experience {_name(by_id[experience])} demonstrates {_name(by_id[target])}{evidence_note}; {_name(by_id[goal_or_project])} explicitly requires it",
                    today,
                )
                if item:
                    findings.append(item)

    # Activity is explicit meeting/page evidence about a goal. Tasks are counted
    # through direct links and via a project's SUPPORTS edge. Any open or unknown
    # task keeps the goal rule silent.
    goal_activity = defaultdict(list)
    project_activity = defaultdict(list)
    goal_tasks = defaultdict(list)
    projects_for_goal = defaultdict(list)
    goal_path_evidence = defaultdict(list)
    for edge, proof in edges:
        pair = (by_id[edge["src"]]["kind"], by_id[edge["dst"]]["kind"])
        if edge["type"] == "ABOUT" and pair in (("Meeting", "Goal"), ("Page", "Goal")):
            goal_activity[edge["dst"]].append((edge["src"], proof))
        elif edge["type"] == "ABOUT" and pair in (("Meeting", "Project"), ("Page", "Project")):
            project_activity[edge["dst"]].append((edge["src"], proof))
        elif edge["type"] == "PART_OF" and pair == ("Task", "Goal"):
            goal_tasks[edge["dst"]].append((edge["src"], proof))
            goal_activity[edge["dst"]].append((edge["src"], proof))
        elif edge["type"] == "SUPPORTS" and pair == ("Project", "Goal"):
            projects_for_goal[edge["src"]].append((edge["dst"], proof))
    for edge, proof in edges:
        if (
            edge["type"] == "PART_OF"
            and by_id[edge["src"]]["kind"] == "Task"
            and by_id[edge["dst"]]["kind"] == "Project"
        ):
            for goal, supports_proof in projects_for_goal.get(edge["dst"], ()):
                goal_tasks[goal].append((edge["src"], proof))
                goal_activity[goal].append((edge["src"], proof))
                goal_path_evidence[goal].append(supports_proof)
    for project, rows in project_activity.items():
        for goal, supports_proof in projects_for_goal.get(project, ()):
            goal_activity[goal].extend(rows)
            goal_path_evidence[goal].append(supports_proof)
    for goal in sorted(set(goal_activity) | set(goal_tasks)):
        activities = goal_activity.get(goal, ())
        activity_ids = {ident for ident, _ in activities}
        task_rows = goal_tasks.get(goal, ())
        open_tasks = [(ident, proof) for ident, proof in task_rows if _task_state(by_id[ident]) is True]
        unknown_tasks = any(_task_state(by_id[ident]) is None for ident, _ in task_rows)
        if len(activity_ids) >= 3 and not open_tasks and not unknown_tasks:
            item = _finding(
                workspace,
                "goal_activity_without_open_task",
                [goal, *activity_ids],
                [proof for _, proof in activities] + goal_path_evidence[goal],
                len(activity_ids),
                f"Goal {_name(by_id[goal])} has {len(activity_ids)} dated activities and no open task; add a next task",
                today,
            )
            if item:
                findings.append(item)
        elif not open_tasks and not unknown_tasks and activities:
            latest = max(date.fromisoformat(proof["date"]) for _, proof in activities)
            if (today - latest).days > STALE_DAYS:
                item = _finding(
                    workspace,
                    "goal_no_open_task_no_recent_activity",
                    [goal, *activity_ids],
                    [proof for _, proof in activities] + goal_path_evidence[goal],
                    len(activity_ids),
                    f"Goal {_name(by_id[goal])} has no open task and no linked activity in the last {STALE_DAYS} days; last dated activity was {latest.isoformat()}",
                    today,
                )
                if item:
                    findings.append(item)

    # A company signal requires evidence in at least two independently sourced
    # work, mail, and meeting categories; repeated rows from one source count once.
    company_edges = defaultdict(list)
    for edge, proof in edges:
        left, right = by_id[edge["src"]]["kind"], by_id[edge["dst"]]["kind"]
        if "Company" in (left, right):
            company = edge["src"] if left == "Company" else edge["dst"]
            company_edges[company].append((edge, proof))
    for company, rows in company_edges.items():
        categories = set()
        for _, proof in rows:
            source = proof["source"].casefold()
            if source.startswith("gmail:"):
                categories.add("mail")
            elif source.startswith(("calendar:", "granola:")):
                categories.add("meetings")
            elif source.startswith(
                ("jira:jfm", "notion:career-evidence", "notion:target-companies", "drive:target-companies")
            ):
                categories.add("jobs")
        if len(categories) < 2:
            continue
        item = _finding(
            workspace,
            "company_across_sources",
            [company],
            [proof for _, proof in rows],
            len(categories),
            f"{_name(by_id[company])} has dated evidence across {', '.join(sorted(categories))}; review whether these contexts belong together",
            today,
        )
        if item:
            findings.append(item)
    return findings


def analyze(nodes, links, allowed, today, *, dismissed=(), enabled=False, limit=MAX_FINDINGS):
    """Find cross-source patterns in one selected, already-authorized graph slice.

    Processing is O(records + links), with input caps matching the 10k/90k
    workspace shape. The feature is opt-in and returns no partial result.
    """
    if not enabled:
        return []
    workspaces = sorted(set(allowed or ()) & {"Personal", "Bytalos"})
    if not workspaces:
        raise gi.Refused("WORKSPACE_NOT_ALLOWED")
    if not 1 <= limit <= MAX_FINDINGS:
        raise gi.Refused("VALUE_NOT_ALLOWED:limit")

    records = {}
    record_count = 0
    for node in nodes:
        record_count += 1
        if record_count > MAX_RECORDS:
            raise gi.Refused("VALUE_NOT_ALLOWED:records")
        if node.get("suppressed"):
            continue
        if node.get("ws") not in workspaces:
            raise gi.Failed("ROW_OUTSIDE_SCOPE")
        ident = gw.record_id(node)
        if ident in records:
            raise gi.Failed("DUPLICATE_RECORD")
        records[ident] = node

    edges = []
    link_count = 0
    for edge in links:
        link_count += 1
        if link_count > MAX_LINKS:
            raise gi.Refused("VALUE_NOT_ALLOWED:links")
        if edge.get("suppressed"):
            continue
        if edge.get("ws") not in workspaces:
            raise gi.Failed("ROW_OUTSIDE_SCOPE")
        if edge.get("src") not in records or edge.get("dst") not in records:
            continue
        proof = _evidence(edge)
        if proof:
            edges.append((edge, proof))

    hidden = set(dismissed)
    findings = []
    for workspace in workspaces:
        scoped_records = {key: node for key, node in records.items() if node.get("ws") == workspace}
        scoped_edges = [(edge, proof) for edge, proof in edges if edge.get("ws") == workspace]
        findings.extend(_cross_source_findings(scoped_records, scoped_edges, workspace, today))
    unique = {item["key"]: item for item in findings if item["key"] not in hidden}
    ranked = sorted(
        unique.values(),
        key=lambda item: (
            -item["usefulness"],
            -date.fromisoformat(item["dates"][-1]).toordinal() if item["dates"] else 0,
            -item["count"],
            item["key"],
        ),
    )
    per_rule = max(1, limit // 3)
    selected, over, counts = [], [], defaultdict(int)
    for item in ranked:
        rule = item["finding_kind"]
        if counts[rule] >= per_rule:
            over.append(item)
            continue
        selected.append(item)
        counts[rule] += 1
        if len(selected) == limit:
            break
    return (
        selected + over[: limit - len(selected)]
    )  # each kind had its share: the next best of any kind fill what is left
