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
    "person_bridges_targets": "connection",
    "person_connects_goal": "connection",
    "former_colleague_cluster": "connection",
    "unused_experience_fit": "opportunity",
    "goal_activity_without_open_task": "neglected",
    "goal_task_without_activity": "risk",
    "company_across_sources": "connection",
}
_NEXT = {
    "multi_job_skill_match": "Pick the example that best supports the skill",
    "repeat_contact_at_target": "Decide whether to reconnect",
    "person_bridges_targets": "Choose which target relationship to follow up",
    "person_connects_goal": "Decide whether to connect the goal to this relationship",
    "former_colleague_cluster": "Review the shared company connection",
    "unused_experience_fit": "Choose an example for the target role",
    "goal_activity_without_open_task": "Add a next task",
    "goal_task_without_activity": "Decide whether the open task still advances the goal",
    "company_across_sources": "Decide whether these contexts belong together",
}
_USEFULNESS = {
    "multi_job_skill_match": 6,
    "repeat_contact_at_target": 7,
    "person_bridges_targets": 7,
    "person_connects_goal": 7,
    "former_colleague_cluster": 5,
    "unused_experience_fit": 7,
    "goal_activity_without_open_task": 4,
    "goal_task_without_activity": 3,
    "company_across_sources": 5,
}
PER_RULE = MAX_FINDINGS // 3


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


def _finding(workspace, kind, facts, evidence, count, sentence):
    """Build one actionable, adapter-shaped finding from dated assertions only."""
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
    sentence = sentence.rstrip(".") + "."
    return {
        "key": key,
        "kind": _HINT_KIND[kind],
        "finding_kind": kind,
        "facts": sorted(set(facts)),
        "evidence": evidence_rows,
        "count": count,
        "score": len(groups),
        "priority": _USEFULNESS[kind] + min(len(groups), 4) + min(max(int(count), 0), 5),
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


def _moving(node):
    return str(node.get("status") or "").strip().casefold() in {"in progress", "doing", "active"}


def _target_companies(by_id, edges):
    direct, company_industries, role_industries = defaultdict(list), defaultdict(list), defaultdict(list)
    for edge, proof in edges:
        left, right = by_id[edge["src"]]["kind"], by_id[edge["dst"]]["kind"]
        # A role at an employer is not by itself evidence that the employer is
        # a target; only the approved target-company sources make that claim.
        if (
            edge["type"] == "AT"
            and (left, right) == ("Role", "Company")
            and edge.get("source", "").casefold() in {"notion:target-companies", "drive:target-companies"}
        ):
            direct[edge["dst"]].append(proof)
        elif edge["type"] == "IN_INDUSTRY" and (left, right) == ("Company", "Industry"):
            company_industries[edge["src"]].append((edge["dst"], proof))
        elif edge["type"] == "IN_INDUSTRY" and (left, right) == ("Role", "Industry"):
            role_industries[edge["dst"]].append(proof)
    targets = defaultdict(list, {company: list(proofs) for company, proofs in direct.items()})
    for company, rows in company_industries.items():
        for industry, company_proof in rows:
            for role_proof in role_industries.get(industry, ()):
                targets[company].extend((company_proof, role_proof))
    return targets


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
        elif edge["type"] == "IN_INDUSTRY" and pair == ("Role", "Industry"):
            target_industries[edge["dst"]].append((edge, proof))
        elif edge["type"] == "IN_INDUSTRY" and pair == ("Company", "Industry"):
            company_industries[edge["src"]].append((edge, proof))
        elif edge["type"] == "WORKS_AT" and pair == ("Person", "Company"):
            workplaces[edge["src"]].append((edge, proof))
        elif edge["type"] == "ATTENDED" and pair == ("Person", "Meeting"):
            attended[edge["src"]].append((edge, proof))
    for person, work_rows in workplaces.items():
        meetings = attended.get(person, ())
        meeting_ids = {edge["dst"] for edge, _ in meetings}
        if len(meeting_ids) < 2:
            continue
        for work_edge, work_proof in work_rows:
            company = work_edge["dst"]
            target_rows = target_companies.get(company, ())
            industry_rows = []
            for company_edge, company_proof in company_industries.get(company, ()):
                industry_rows.extend(target_industries.get(company_edge["dst"], ()))
                industry_rows.append((company_edge, company_proof))
            targets = target_rows or industry_rows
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
                "repeat_contact_at_target",
                [person, company, *meeting_ids],
                evidence,
                len(meeting_ids),
                f"{person_name} works at {company_name} and attended {len(meeting_ids)} separate meetings{age_note}; review whether to reconnect with {person_name} about {company_name}",
            )
            if item:
                findings.append(item)

    # A person can be a useful bridge when two independently stated employment
    # facts connect them to target companies. Name matching alone never enters
    # `edges`, because `_evidence` rejects it above.
    target_proofs = _target_companies(by_id, edges)
    employment = defaultdict(list)
    former_at = defaultdict(list)
    for edge, proof in edges:
        pair = (by_id[edge["src"]]["kind"], by_id[edge["dst"]]["kind"])
        if pair == ("Person", "Company") and edge["type"] in ("WORKS_AT", "WORKED_FOR"):
            employment[edge["src"]].append((edge, proof))
            if edge["type"] == "WORKED_FOR":
                former_at[edge["dst"]].append((edge["src"], edge, proof))
    for person, rows in employment.items():
        target_rows = [(edge, proof) for edge, proof in rows if edge["dst"] in target_proofs]
        companies = {edge["dst"] for edge, _ in target_rows}
        if len(companies) >= 2:
            evidence = [proof for _, proof in target_rows]
            evidence.extend(proof for company in companies for proof in target_proofs[company])
            company_names = sorted({_name(by_id[company]) for company in companies})
            item = _finding(
                workspace,
                "person_bridges_targets",
                [person, *companies],
                evidence,
                len(companies),
                f"{_name(by_id[person])} has employment links to {len(companies)} target companies ({', '.join(company_names)}); review which relationship could help",
            )
            if item:
                findings.append(item)

    # A repeated meeting can connect a known person, a target employer and a
    # goal without inventing a Person-to-Goal edge.
    about_company, about_goal = defaultdict(list), defaultdict(list)
    for edge, proof in edges:
        if edge["type"] != "ABOUT":
            continue
        source_kind, target_kind = by_id[edge["src"]]["kind"], by_id[edge["dst"]]["kind"]
        if source_kind == "Meeting" and target_kind == "Company":
            about_company[edge["src"]].append((edge["dst"], proof))
        elif source_kind == "Meeting" and target_kind in ("Goal", "Project"):
            about_goal[edge["src"]].append((edge["dst"], proof))
    for person, meeting_rows in attended.items():
        work_by_company = defaultdict(list)
        for edge, proof in employment.get(person, ()):
            if edge["dst"] in target_proofs:
                work_by_company[edge["dst"]].append(proof)
        for meeting_edge, meeting_proof in meeting_rows:
            meeting = meeting_edge["dst"]
            for company, company_about in about_company.get(meeting, ()):
                if company not in work_by_company or not about_goal.get(meeting):
                    continue
                for goal, goal_proof in about_goal[meeting]:
                    evidence = [
                        *work_by_company[company],
                        meeting_proof,
                        company_about,
                        goal_proof,
                        *target_proofs[company],
                    ]
                    item = _finding(
                        workspace,
                        "person_connects_goal",
                        [person, company, meeting, goal],
                        evidence,
                        1,
                        f"{_name(by_id[person])} links target company {_name(by_id[company])} and {_name(by_id[goal])} through a meeting; review whether the relationship advances this goal",
                    )
                    if item:
                        findings.append(item)

    # Former colleagues form an actionable cluster only where a target-company
    # record independently confirms the company is relevant.
    for company, rows in former_at.items():
        people = {person for person, _, _ in rows}
        if len(people) < 2 or company not in target_proofs:
            continue
        evidence = [proof for _, _, proof in rows] + target_proofs[company]
        names = sorted({_name(by_id[person]) for person in people})
        group = ", ".join(names[:3]) + (f" and {len(names) - 3} others" if len(names) > 3 else "")
        item = _finding(
            workspace,
            "former_colleague_cluster",
            [company, *people],
            evidence,
            len(people),
            f"{group} have former-work links to target company {_name(by_id[company])}; review the shared alumni connection",
        )
        if item:
            findings.append(item)

    # Match an unassigned experience and its outcomes to a target role through
    # the same explicit skill. No title or name similarity is used as proof.
    target_roles = defaultdict(list)
    for edge, proof in edges:
        if (
            edge["type"] == "AT"
            and by_id[edge["src"]]["kind"] == "Role"
            and edge["dst"] in target_proofs
            and edge.get("source", "").casefold() in {"notion:target-companies", "drive:target-companies"}
        ):
            target_roles[edge["src"]].append((edge, proof))
    required_by_role = defaultdict(list)
    demonstrated_by_skill = defaultdict(list)
    outcomes_by_experience = defaultdict(list)
    supported = defaultdict(list)
    used_experiences = set()
    for edge, proof in edges:
        left, right = by_id[edge["src"]]["kind"], by_id[edge["dst"]]["kind"]
        if edge["type"] == "REQUIRES" and (left, right) == ("Role", "Skill"):
            required_by_role[edge["src"]].append((edge["dst"], proof))
        elif edge["type"] == "DEMONSTRATES" and (left, right) == ("Experience", "Skill"):
            demonstrated_by_skill[edge["dst"]].append((edge["src"], proof))
        elif edge["type"] == "LED_TO" and (left, right) == ("Experience", "Outcome"):
            outcomes_by_experience[edge["src"]].append((edge["dst"], proof))
        elif edge["type"] == "SUPPORTED_BY" and left in ("Experience", "Outcome") and right == "Evidence":
            supported[edge["src"]].append((edge["dst"], proof))
        elif edge["type"] == "PART_OF" and left == "Experience" and right in ("Project", "Goal"):
            used_experiences.add(edge["src"])
    for role, targets in target_roles.items():
        for skill, requirement_proof in required_by_role.get(role, ()):
            for experience, demonstrated_proof in demonstrated_by_skill.get(skill, ()):
                if experience in used_experiences:
                    continue
                outcome_rows = outcomes_by_experience.get(experience, ())
                evidence_rows = list(supported.get(experience, ()))
                outcome_ids = {outcome for outcome, _ in outcome_rows}
                evidence_rows.extend(row for outcome in outcome_ids for row in supported.get(outcome, ()))
                evidence = [
                    requirement_proof,
                    demonstrated_proof,
                    *(proof for _, proof in targets),
                    *(proof for _, proof in outcome_rows),
                    *(proof for _, proof in evidence_rows),
                ]
                artifact_names = [_name(by_id[experience])]
                artifact_names.extend(_name(by_id[outcome]) for outcome in sorted(outcome_ids))
                item = _finding(
                    workspace,
                    "unused_experience_fit",
                    [role, skill, experience, *outcome_ids],
                    evidence,
                    len(artifact_names),
                    f"{', '.join(artifact_names)} supports {_name(by_id[skill])} required by target role {_name(by_id[role])} but has no project or goal link; review whether to use this evidence",
                )
                if item:
                    findings.append(item)

    # Activity is explicit meeting/page evidence about a goal. Tasks are counted
    # separately so a status-less row cannot be mistaken for an open commitment.
    goal_activity = defaultdict(list)
    goal_tasks = defaultdict(list)
    for edge, proof in edges:
        pair = (by_id[edge["src"]]["kind"], by_id[edge["dst"]]["kind"])
        if edge["type"] == "ABOUT" and pair in (("Meeting", "Goal"), ("Page", "Goal")):
            goal_activity[edge["dst"]].append((edge["src"], proof))
        elif edge["type"] == "PART_OF" and pair == ("Task", "Goal"):
            goal_tasks[edge["dst"]].append((edge["src"], proof))
    for goal in sorted(set(goal_activity) | set(goal_tasks)):
        activities = goal_activity.get(goal, ())
        activity_ids = {ident for ident, _ in activities}
        recent_activity = any(0 <= (today - date.fromisoformat(proof["date"])).days <= 60 for _, proof in activities)
        task_rows = goal_tasks.get(goal, ())
        open_tasks = [(ident, proof) for ident, proof in task_rows if _task_state(by_id[ident]) is True]
        unknown_tasks = any(_task_state(by_id[ident]) is None for ident, _ in task_rows)
        if len(activity_ids) >= 3 and not open_tasks and not unknown_tasks:
            item = _finding(
                workspace,
                "goal_activity_without_open_task",
                [goal, *activity_ids],
                [proof for _, proof in activities],
                len(activity_ids),
                f"Goal {_name(by_id[goal])} has {len(activity_ids)} dated activities and no open task; add a next task",
            )
            if item:
                findings.append(item)
        elif (
            open_tasks
            and not unknown_tasks
            and not recent_activity
            and not any(_moving(by_id[ident]) for ident, _ in open_tasks)
        ):
            item = _finding(
                workspace,
                "goal_task_without_activity",
                [goal, *(ident for ident, _ in open_tasks), *activity_ids],
                [proof for _, proof in open_tasks] + [proof for _, proof in activities],
                len(open_tasks),
                f"Goal {_name(by_id[goal])} has {len(open_tasks)} open task(s) and little dated activity; review whether {_name(by_id[open_tasks[0][0]])} still advances it",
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
        begins = edge.get("true_from")
        ends = edge.get("true_until")
        if begins not in (None, gw.UNKNOWN) and _DATE.fullmatch(str(begins)) and date.fromisoformat(begins) > today:
            continue
        if ends not in (None, gw.UNKNOWN) and _DATE.fullmatch(str(ends)) and date.fromisoformat(ends) < today:
            continue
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
            -item["priority"],
            -item["score"],
            -item["count"],
            -date.fromisoformat(item["dates"][-1]).toordinal(),
            item["key"],
        ),
    )
    selected, per_rule = [], defaultdict(int)
    for item in ranked:
        if per_rule[item["finding_kind"]] >= PER_RULE:
            continue
        selected.append(item)
        per_rule[item["finding_kind"]] += 1
        if len(selected) >= limit:
            break
    return selected
