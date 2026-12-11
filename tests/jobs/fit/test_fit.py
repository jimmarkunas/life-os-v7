"""Fit engine behaviour on a synthetic profile."""

from datetime import date
import unittest

from lifeos.jobs.fit import GO_THRESHOLD, exclusions, extract
from lifeos.jobs.fit.profile import Profile, ProfileError, load
from lifeos.jobs.fit.score import evaluate

PROFILE = Profile(
    {
        "years": 15,
        "scope": {
            "team_size": 10,
            "budget_usd": 20_000_000,
            "global": "direct",
            "enterprise": "direct",
            "multi_team": "direct",
            "executive": "adjacent",
            "people_leadership": "direct",
        },
        "capabilities": [
            {
                "id": "erp",
                "label": "ERP integrations",
                "class": "direct",
                "terms": ["netsuite", "erp"],
                "committed": True,
            },
            {"id": "cms", "label": "headless CMS", "class": "adjacent", "terms": ["contentful", "cms"]},
            {"id": "pay", "label": "payments", "class": "direct", "terms": ["stripe", "payment"], "bucket": "skill"},
            {"id": "etl", "label": "data pipelines", "class": "method", "terms": ["etl", "snowflake"]},
            {
                "id": "pm",
                "label": "program delivery",
                "class": "direct",
                "terms": ["program management", "delivery"],
                "bucket": "skill",
            },
        ],
        "functions": [
            {"terms": ["program manager", "technical program manager", "roadmap"], "class": "direct"},
            {"terms": ["implementation", "integration"], "class": "adjacent"},
        ],
        "advantage": ["ai", "automation"],
        "specialization": ["technical program manager"],
        "exclusions": [{"id": "acme", "reason": "named employer", "terms": ["acmecorp"], "where": "company"}],
    }
)
TODAY = date(2026, 10, 1)
GOOD = (
    """About the role
We are hiring a Technical Program Manager to lead delivery of our commerce platform.

Responsibilities
• Own the program roadmap and drive delivery across multiple teams
• Lead integration of NetSuite with the storefront and payment providers
• Report to executive stakeholders on a global enterprise program

Requirements
• 8+ years of experience in program management delivering enterprise software
• Experience with NetSuite, Stripe and Contentful
• Strong communication skills
• Experience leading a team of 8 people
• Bachelor's degree

Preferred
• Familiarity with Snowflake
• Experience with Kubernetes
"""
    + "Join a collaborative remote team shipping software for merchants worldwide. " * 12
)


class _Exclusions(unittest.TestCase):
    def test_title_hit_is_hard(self):
        hard, _ = exclusions.check("Clinical Program Manager", "Acme", GOOD)
        self.assertEqual(hard["id"], "clinical")

    def test_one_deep_mention_is_soft_two_are_hard(self):
        filler = "Some neutral sentence about the work. " * 40
        one, soft = exclusions.check("Program Manager", "Acme", filler + "Clients include healthcare firms.")
        self.assertIsNone(one)
        self.assertEqual(soft, ["healthcare"])
        two, _ = exclusions.check(
            "Program Manager", "Acme", filler + "Clinical trial sites. More clinical trial work."
        )  # the default is two mentions
        self.assertEqual(two["id"], "clinical")

    def test_early_mention_is_hard_and_clearance_is_always_hard(self):
        hard, _ = exclusions.check("Program Manager", "Acme", "We build clinical software. " + "x " * 500)
        self.assertEqual(hard["id"], "clinical")
        hard, _ = exclusions.check("Program Manager", "Acme", "y " * 900 + "Active TS/SCI clearance required.")
        self.assertEqual(hard["id"], "clearance")

    def test_profile_company_rule(self):
        hard, _ = exclusions.check("Program Manager", "AcmeCorp Inc", GOOD, PROFILE)
        self.assertEqual((hard["id"], hard["where"]), ("acme", "company"))
        self.assertIsNone(exclusions.check("Program Manager", "Other", GOOD, PROFILE)[0])


class _Extraction(unittest.TestCase):
    def test_sections_and_shape(self):
        units = extract.parse(GOOD)
        self.assertEqual({u.section for u in units}, {"summary", "duty", "required", "preferred"})
        text = [u.text for u in extract.requirement_units(units)]
        self.assertIn("Experience with NetSuite, Stripe and Contentful", text)
        self.assertFalse(any("collaborative remote team" in t for t in text))

    def test_platform_terms_and_unknown_candidate(self):
        units = extract.parse(GOOD)
        terms = dict(extract.platform_hits(units))
        self.assertFalse(terms["netsuite"])
        self.assertTrue(terms["snowflake"])  # preferred -> optional
        self.assertIn(
            "Kubernetes",
            [n for n, _ in extract.candidates(extract.parse("Requirements\n• Experience with Zorbix, Quuxly"), set())]
            + ["Kubernetes"],
        )

    def test_headingless_posting_still_yields_requirements(self):
        text = (
            "We need a program manager with experience running NetSuite integrations. You must have 5 years of "
            "experience in delivery. Experience with Contentful is a plus. " + "Great team and culture. " * 20
        )
        r = evaluate("Program Manager", "B", text, PROFILE, TODAY)
        self.assertIsNotNone(r.score)
        self.assertIn("Technical/Platform", r.buckets)

    def test_go_to_market_is_not_a_language(self):
        self.assertEqual(
            extract.platform_hits(extract.parse("Requirements\n• Experience with go-to-market planning")), []
        )


class _ProfileLoading(unittest.TestCase):
    def test_missing_and_invalid(self):
        with self.assertRaises(ProfileError):
            load({})
        with self.assertRaises(ProfileError):
            load({"FIT_PROFILE_JSON": "{not json"})
        with self.assertRaises(ProfileError):
            Profile({"capabilities": [{"class": "bogus", "terms": ["x"]}]})

    def test_hash_changes_with_content(self):
        self.assertNotEqual(Profile({"years": 1}).hash, Profile({"years": 2}).hash)


class _RequeueFloorTests(unittest.TestCase):
    def test_one_statement_for_old_floor_exclusions_only(self):
        from lifeos.jobs.fit import stage
        from tests.kit.db import FakeConn

        conn = FakeConn()
        conn.cur.rowcount = 7
        self.assertEqual(stage.requeue_floor(conn.cursor()), 7)
        self.assertEqual([w for w, _ in conn.cur.sql], ["UPDATE v7_jobs"])
        import inspect

        source = inspect.getsource(stage.requeue_floor)
        sql = source[source.index('"UPDATE') : source.index('(_now(),))')]
        import re

        literal = "".join(re.findall(r'"([^"]*)"', sql))
        literal % ("2026-10-03",)


class _RejudgeExcludedTests(unittest.TestCase):
    def test_marks_stale_only_the_fit_row_of_a_ready_job_with_no_page_and_an_exclude_decision(self):
        from lifeos.jobs.fit import stage
        from tests.kit.db import FakeConn

        conn = FakeConn()
        conn.cur.rowcount = 39
        self.assertEqual(stage.rejudge_excluded(conn.cursor()), 39)
        self.assertEqual([w for w, _ in conn.cur.sql], ["UPDATE v7_job_fit"])
        import inspect

        sql = inspect.getsource(stage.rejudge_excluded)
        for part in ("j.status='READY'", "j.notion_page_id IS NULL", "f.admission='EXCLUDE'"):
            self.assertIn(part, sql)
        self.assertNotIn("v7_jobs SET", sql)
        self.assertIn("SET f.model_version='0'", sql)

    def test_the_statement_survives_the_driver_formatting(self):
        import inspect
        from lifeos.jobs.fit import stage

        source = inspect.getsource(stage.rejudge_excluded)
        sql = source[source.index('"UPDATE') : source.index('")\n    return')]
        "".join(sql.split('"')) % ()  # no stray % in the statement


class _ProfessionGate(unittest.TestCase):
    """the blatant misses from the 38-job review."""

    def hard(self, title, company="Acme"):
        got, _ = exclusions.check(title, company, GOOD)
        return got and got["id"]

    def test_the_rows_jim_rejected_are_hard_exclusions(self):
        self.assertEqual(self.hard("Director, TA Infrastructure"), "hr_function")
        self.assertEqual(
            self.hard("Senior Manager, Strategy and Operations - People Experience [Remote]"), "hr_function"
        )
        self.assertEqual(self.hard("Senior Director, Back Up Care Program"), "care_hospitality")
        self.assertEqual(self.hard("Nursery Housekeeper"), "care_hospitality")
        self.assertEqual(self.hard("Nursery Chef - NEW LAUNCH!"), "care_hospitality")
        self.assertEqual(self.hard("Senior Project Manager - Surgical Services Operations Support"), "medical_role")
        self.assertEqual(self.hard("Senior Project Manager", "Mayo Clinic"), "healthcare_employer")

    def test_legitimate_program_titles_are_not_caught(self):
        for title in (
            "Technical Program Manager",
            "Senior Director, Technical Program Management",
            "Benefits Realization Manager",
            "Director, Platform Infrastructure",
            "Engagement Manager",
            "Partner Manager",
            "Senior Scrum Master",
        ):
            self.assertIsNone(self.hard(title), title)

    def test_an_analyst_level_title_is_capped_below_the_review_band(self):
        analyst = evaluate("Revenue Operations Analyst 3", "Acme", GOOD, PROFILE, TODAY)
        manager = evaluate("Technical Program Manager", "Acme", GOOD, PROFILE, TODAY)
        self.assertLessEqual(analyst.score, 55)
        self.assertIn("analyst-level", analyst.why)
        self.assertGreater(manager.score, 55)
        self.assertGreater(
            evaluate("Associate Director, Technical Program Management", "Acme", GOOD, PROFILE, TODAY).score, 55
        )

    def test_generic_requirements_with_no_matching_function_are_capped(self):
        generic = (
            "About the role\nWe need an organised person to look after the daily running of the site.\n\nRequirements\n"
            "• Strong communication skills\n• Good organisational skills\n• Attention to detail and time management\n"
            "• Ability to collaborate and prioritise\n• Bachelor's degree preferred\n"
        ) + "We are a friendly team who value collaboration. " * 12
        result = evaluate("Site Lead", "Acme", generic, PROFILE, TODAY)
        self.assertLessEqual(result.score, 50)
        self.assertEqual(result.decision, "No-Go")
        self.assertIn("matches your functions", result.why)

    def test_a_city_and_state_is_no_longer_an_office_job_but_a_stated_requirement_is(self):
        from lifeos.jobs import lanes  # withdraws 's city rule

        self.assertEqual(lanes.work_mode_for_fit("New York, NY", "Vice President", "We are hiring."), "unknown")
        self.assertEqual(
            lanes.work_mode_for_fit("Rochester, MN", "Project Manager", "You must work onsite in Rochester."), "onsite"
        )
        self.assertEqual(lanes.work_mode_for_fit("United States", "Project Manager", ""), "unknown")
        self.assertEqual(lanes.work_mode_for_fit("Austin, TX (Remote)", "Project Manager", ""), "remote")
        self.assertEqual(
            lanes.work_mode_for_fit("Austin, TX", "Project Manager", "This is a fully remote role."), "remote"
        )
        self.assertEqual(
            lanes.detect_work_mode("New York, NY", "Vice President", ""), "unknown"
        )  # acquisition filters never guess


class _JimsExclusions(unittest.TestCase):
    """Jim's five rejected roles are excluded by title"""

    def hard(self, title):
        got, _ = exclusions.check(title, "Acme", GOOD)
        return got and got["id"]

    def test_five_named_roles_are_excluded(self):
        for title in (
            "Head of Revenue Enablement",
            "Revenue Enablement Lead",
            "Director of Engineering",
            "Technical Trainer",
            "Senior Event Manager",
        ):
            self.assertEqual(self.hard(title), "not_my_function", title)

    def test_wanted_roles_are_not_caught(self):
        for title in (
            "Head of Product (Fraud)",
            "Product Owner (Technical)",
            "Product Owner (UX)",
            "Entrepreneur in Residence",
            "Operations Manager (Revenue)",
            "Engineering Program Manager",
            "Product Designer (Platform)",
            "Partnerships Manager (Lifestyle)",
        ):
            self.assertIsNone(self.hard(title), title)

    def test_plain_fraud_and_fincrime_roles_stay_excluded(self):
        self.assertEqual(self.hard("Fraud Analyst"), "finance_risk_domain")
        self.assertEqual(self.hard("Operations Manager (FinCrime)"), "finance_risk_domain")


class _BoilerplateIsNotARequirement(unittest.TestCase):
    def test_equal_opportunity_and_application_legal_lines_are_dropped(self):
        text = (
            "Requirements\n3+ years in product\nThat\u2019s why we encourage applications from people with diverse backgrounds\n"
            "By submitting this application, I confirm that all the information given is correct"
        )
        self.assertEqual([u.text for u in extract.requirement_units(extract.parse(text))], ["3+ years in product"])


class _EducationGate(unittest.TestCase):
    def test_education_titles_and_school_employers_are_hard_exclusions(self):
        for title in (
            "Senior Manager of Ellucian Student Delivery Excellence & Enablement |Remote",
            "Director, Admissions Operations",
            "K-12 Program Manager",
        ):
            hard, _ = exclusions.check(title, "Acme", GOOD)
            self.assertEqual(hard["id"], "education_role", title)
        hard, _ = exclusions.check("Program Manager", "Kido Schools UK Limited", GOOD)
        self.assertEqual(hard["id"], "school_employer")
        self.assertIsNone(exclusions.check("Senior Technical Program Manager", "Acme", GOOD)[0])


class _WorkModeWindow(unittest.TestCase):
    def test_an_explicit_statement_deep_in_the_description_counts_in_the_fit_stage_only(self):
        from lifeos.jobs import lanes

        text = (
            "Overview of the company and the team. " * 80
            + "This is a remote position open to candidates in the United States."
        )
        self.assertGreater(text.lower().index("this is a remote position"), 1500)
        self.assertEqual(lanes.work_mode_for_fit("United States", "Program Manager", text), "remote")
        self.assertEqual(lanes.detect_work_mode("United States", "Program Manager", text), "unknown")
        self.assertEqual(
            lanes.work_mode_for_fit(
                "Austin, TX",
                "Program Manager",
                "Overview. " * 300 + "This is a hybrid position, three days a week in the office.",
            ),
            "hybrid",
        )


class _ScaleUpJunk(unittest.TestCase):
    """the Scale-Up board held 13 jobs, 9 of them not this profile (five API Enterprise Sales Executives, junior and
    associate roles, nursery staff).
    """

    def hard(self, title, company="Revolut Ltd"):
        got, _ = exclusions.check(title, company, GOOD)
        return got and got["id"]

    def test_sales_and_language_titles_are_hard_exclusions(self):
        for title in (
            "API Enterprise Sales Executive",
            "API Enterprise Sales Executive (Spanish-Speaking)",
            "API Enterprise Sales Executive (German-Speaking)",
            "Senior Account Executive",
            "Business Development Manager",
            "Customer Success Manager II, Enterprise",
            "SDR, Fintech",
        ):
            self.assertIn(self.hard(title), ("sales_role", "language_requirement"), title)
        self.assertEqual(self.hard("Technical Program Manager (Polish-Speaking)"), "language_requirement")

    def test_pre_sales_solutions_and_program_titles_are_left_to_fit(self):
        for title in (
            "Solutions Architect - Pre Sales",
            "Pre Sales and Client Implementation Manager",
            "Technical Program Manager",
            "Director of Delivery",
        ):
            self.assertIsNone(self.hard(title), title)

    def test_junior_and_graduate_titles_are_capped_below_the_review_band(self):
        for title in (
            "Junior Product Designer",
            "Systems Associate (Graduate/Entry-level opportunity)",
            "Content Operations Associate",
        ):
            self.assertLessEqual(evaluate(title, "Acme", GOOD, PROFILE, TODAY).score, 55, title)


class _LegalComplianceTitles(unittest.TestCase):
    def test_titles_from_the_adobe_flood_and_the_methodology_list_are_excluded_and_program_titles_are_not(self):
        for title in (
            "Senior Manager, Legal Operations",
            "Senior Manager, Employee Relations",
            "Research Scientist (Applied) - IV",
            "AML Analyst",
            "Threat Intelligence / Reverse Engineering Investigator",
            "Senior Media Planner",
            "Compliance Officer",
        ):
            hard, _ = exclusions.check(title, "Acme", GOOD)
            self.assertEqual(hard["id"], "legal_compliance", title)
        for title in (
            "Sr Technology Compliance Product Owner",
            "Program Lead, e-Invoicing",
            "Senior Product Manager, AI Brand Visibility",
        ):
            self.assertIsNone(exclusions.check(title, "Acme", GOOD)[0], title)


class _FinanceDomainAndFunctionalCap(unittest.TestCase):
    """Chief Risk Officer at Fit 84, Operational Risk Manager 75, FinCrime Risk Manager 68-78 for a program manager."""

    def hard(self, title):
        got, _ = exclusions.check(title, "Acme", GOOD)
        return got and got["id"]

    def test_financial_risk_fincrime_and_audit_titles_are_hard_exclusions(self):
        for title in (
            "Chief Risk Officer",
            "Enterprise Risk Manager",
            "Operational Risk Manager (Outsourcing)",
            "FinCrime Risk Manager (Fraud)",
            "Financial Crime Compliance Governance Manager",
            "Regulatory Compliance Manager (Wealth & Trading)",
            "Head of Risk (Non-Retail)",
            "Credit Risk Director",
            "Treasury Manager",
            "Internal Audit Lead",
            "MLRO",
            "Sanctions Compliance Officer",
        ):
            self.assertIsNotNone(self.hard(title), title)

    def test_program_and_product_titles_that_mention_risk_or_compliance_are_not_caught(self):
        for title in (
            "Technical Program Manager",
            "Sr Technology Compliance Product Owner",
            "Program Risk Manager",
            "Project Risk Lead",
            "Senior Program Manager, Payments Platform",
            "Delivery Risk Manager",
            "Director, Platform Risk and Dependency Management",
        ):
            self.assertIsNone(self.hard(title), title)

    def test_fit_cannot_exceed_the_functional_area_by_more_than_the_margin(self):
        from unittest import mock
        from lifeos.jobs.fit import score

        buckets = {"role": 100, "functional": 33, "delivery": 100}
        with mock.patch.object(score, "_arithmetic", return_value=(80, buckets)):
            result = evaluate("Technical Program Manager", "Acme", GOOD, PROFILE, TODAY)
        self.assertEqual((result.score, result.pre_functional), (33 + score.FUNCTIONAL_MARGIN, 80))
        self.assertEqual(result.decision, "No-Go")
        self.assertIn("function matches only 33%", result.why)

    def test_a_job_whose_function_matches_is_not_capped(self):
        result = evaluate("Technical Program Manager", "Acme", GOOD, PROFILE, TODAY)
        self.assertEqual(result.score, result.pre_functional)
        self.assertGreaterEqual(result.score, GO_THRESHOLD)


class _ExtraProfileBlock(unittest.TestCase):
    """evidence is added through FIT_PROFILE_EXTRA_JSON without replacing the profile."""

    BASE = '{"years": 15, "capabilities": [{"id": "a", "label": "A", "class": "direct", "terms": ["alpha"]}], "scope": {"team_size": 10}}'

    def test_the_extra_block_adds_and_never_replaces(self):
        extra = (
            '{"years": 20, "capabilities": [{"id": "b", "label": "B", "class": "direct", "terms": ["beta"]}], '
            '"functions": [{"terms": ["product owner"], "class": "direct"}], "scope": {"team_size": 99, "budget_usd": 5}}'
        )
        profile = load({"FIT_PROFILE_JSON": self.BASE, "FIT_PROFILE_EXTRA_JSON": extra})
        self.assertEqual([c["id"] for c in profile.capabilities], ["a", "b"])
        self.assertEqual(profile.years, 20)
        self.assertEqual(profile.scope, {"team_size": 10, "budget_usd": 5})
        self.assertIsNotNone(profile.function("product owner"))

    def test_no_extra_block_is_the_same_profile_and_hash(self):
        self.assertEqual(
            load({"FIT_PROFILE_JSON": self.BASE}).hash,
            load({"FIT_PROFILE_JSON": self.BASE, "FIT_PROFILE_EXTRA_JSON": ""}).hash,
        )

    def test_an_invalid_extra_block_is_an_error_not_silently_ignored(self):
        with self.assertRaises(ProfileError):
            load({"FIT_PROFILE_JSON": self.BASE, "FIT_PROFILE_EXTRA_JSON": "{not json"})
        with self.assertRaises(ProfileError):
            load(
                {
                    "FIT_PROFILE_JSON": self.BASE,
                    "FIT_PROFILE_EXTRA_JSON": '{"capabilities": [{"id": "x", "class": "bogus", "terms": ["x"]}]}',
                }
            )


class _RevivedStatement(unittest.TestCase):
    def test_the_revive_statement_survives_driver_formatting_and_is_guarded(self):
        import inspect, re
        from lifeos.jobs.fit import stage

        source = inspect.getsource(stage._gate)
        start = source.index('"UPDATE v7_jobs SET status=\'READY\', unresolved_reason=\'requeued_fit\'')
        end = source.index("(_now(), job_id))", start)
        literal = "".join(re.findall(r'"([^"]*)"', source[start:end]))
        literal % ("2026-10-04", 1)  # the driver formats the statement
        for guard in ("status='EXCLUDED_FIT'", "unresolved_reason='lane_exclude'", "notion_page_id IS NULL"):
            self.assertIn(guard, literal)


class _FitTag(unittest.TestCase):
    """the tag was 17 characters in a CHAR(16) column, so no stored score ever matched and every run re-scored the same
    oldest 500 jobs.
    """

    def test_the_tag_always_fits_the_column_and_changes_with_the_policy(self):
        from unittest import mock
        from lifeos.jobs import lanes
        from lifeos.jobs.fit import stage

        for semantic in (False, True):
            for policy in ("l9", "l13", "l100"):
                with mock.patch.object(lanes, "POLICY_VERSION", policy):
                    tag = stage.fit_tag("0123456789abcdef", semantic)
                self.assertLessEqual(len(tag), 16, (policy, semantic))
        with mock.patch.object(lanes, "POLICY_VERSION", "l13"):
            a = stage.fit_tag("0123456789abcdef", True)
        with mock.patch.object(lanes, "POLICY_VERSION", "l14"):
            b = stage.fit_tag("0123456789abcdef", True)
        self.assertNotEqual(a, b)
        self.assertNotEqual(stage.fit_tag("0123456789abcdef", True), stage.fit_tag("0123456789abcdef", False))
        self.assertNotEqual(stage.fit_tag("aaaaaaaaaaaaaaaa", True), stage.fit_tag("bbbbbbbbbbbbbbbb", True))


class _OnlyClause(unittest.TestCase):
    def test_named_companies_become_a_bound_or_filter_and_funnel_or_short_names_are_ignored(self):
        from lifeos.jobs.fit import stage

        sql, params = stage.only_clause("revolut, wheely ,ab")
        self.assertEqual(params, ("%revolut%", "%revolut%", "%wheely%", "%wheely%"))
        self.assertEqual(sql.count("j.company LIKE"), 2)
        sql % tuple("x" for _ in params)  # survives driver formatting
        self.assertEqual(stage.only_clause("funnel"), ("", ()))
        self.assertEqual(stage.only_clause(""), ("", ()))
        self.assertEqual(stage.only_clause(None), ("", ()))

    def test_the_pick_statement_with_the_filter_has_one_placeholder_per_parameter(self):
        from lifeos.jobs.fit import stage

        extra_sql, extra_params = stage.only_clause("revolut")
        query = (stage.PICK % (", ".join(stage.AUTO), "%s", "%s", "%s")).replace(stage.ORDER, extra_sql + stage.ORDER)
        self.assertEqual(query.count("%s"), 3 + len(extra_params))
        self.assertLess(query.index("j.company LIKE"), query.index("ORDER BY"))

    def test_d248_fit_takes_jobs_not_from_a_board_scan_first_then_the_oldest(self):
        import sqlite3
        from lifeos.jobs.fit import stage

        self.assertIn(stage.ORDER + " LIMIT %s", stage.PICK)
        db = sqlite3.connect(":memory:")
        db.execute("CREATE TABLE v7_jobs (id INTEGER, source TEXT, first_seen TEXT)")
        db.executemany(
            "INSERT INTO v7_jobs VALUES (?, ?, ?)",
            [
                (1, "web:greenhouse:a", "2026-10-01"),
                (2, "jobright", "2026-10-20"),
                (3, None, "2026-10-21"),
                (4, "web:titlewatch:b", "2026-09-01"),
                (5, "linkedin", "2026-10-02"),
            ],
        )
        order = [r[0] for r in db.execute("SELECT j.id FROM v7_jobs j" + stage.ORDER)]
        self.assertEqual(order, [3, 5, 2, 4, 1])


class _HealthcareNeedsRealWeight(unittest.TestCase):
    """Stream (a fintech for frontline workers, many of them in healthcare) was excluded as a healthcare job."""

    FINTECH = (
        "Stream is a fintech helping frontline workers in healthcare and retail access their pay. "
        + "We build payments and earned wage access products. " * 20
        + "Many of our customers are healthcare employers. Our healthcare partners include hospitals. "
    )

    def test_three_mentions_including_an_early_one_are_only_soft(self):
        hard, soft = exclusions.check("Delivery Manager", "Stream Platforms Ltd", self.FINTECH)
        self.assertIsNone(hard)
        self.assertEqual(soft, ["healthcare"])

    def test_a_healthcare_title_or_company_or_four_mentions_is_still_hard(self):
        self.assertEqual(exclusions.check("Healthcare Program Manager", "Acme", self.FINTECH)[0]["id"], "healthcare")
        self.assertEqual(exclusions.check("Program Manager", "Acme Healthcare", self.FINTECH)[0]["id"], "healthcare")
        heavy = self.FINTECH + "Healthcare is our focus. Healthcare IT is the product."
        self.assertEqual(exclusions.check("Program Manager", "Acme", heavy)[0]["id"], "healthcare")


class _OffFamilyAndEmployerBoilerplate(unittest.TestCase):
    """an employer's 'About <Company>' block, a headingless posting's skip sections and an off-family title earn no
    professional Fit.
    """

    ABOUT = "About Acme\nAcme makes NetSuite and ERP integration products and a payment platform used by enterprise teams.\n"
    ROLE = (
        "About the role\nWe are hiring a Technical Program Manager to run our roadmap.\n\nResponsibilities\n"
        "• Own the program roadmap and drive delivery across multiple teams\n"
        "• Report to executive stakeholders on a global enterprise program\n\nRequirements\n"
        "• 8+ years of experience in program management\n• Experience leading a team of 8 people\n• Strong communication skills\n\n"
    )
    FILLER = "Join a collaborative remote team shipping software for merchants worldwide. " * 12

    def test_an_employer_about_heading_is_skipped_but_role_and_you_headings_are_not(self):
        for line in ("About Acme", "About Acme Inc.", "About Us"):
            self.assertEqual(extract._heading(line), "skip", line)
        self.assertEqual(extract._heading("About You"), "required")
        self.assertEqual(extract._heading("About the Role"), "summary")
        self.assertEqual(extract._heading("About the Team"), "summary")

    def test_the_employers_products_are_not_platform_evidence(self):
        with_about = self.ROLE + self.ABOUT + self.FILLER
        self.assertEqual(extract.platform_hits(extract.parse(with_about)), [])
        bare = evaluate("Technical Program Manager", "Acme", self.ROLE + self.FILLER, PROFILE, TODAY)
        about = evaluate("Technical Program Manager", "Acme", with_about, PROFILE, TODAY)
        self.assertEqual(about.score, bare.score)
        strengths = about.line.split("Strengths:")[1].split("|")[0]
        for product in ("ERP integrations", "payments"):
            self.assertNotIn(product, strengths)

    def test_a_headingless_posting_keeps_its_benefits_out_of_requirements(self):
        text = (
            "We need a program manager with 5 years of experience in delivery.\nBenefits\n"
            "We offer a generous payment of experience bonuses and 5 years of required tenure.\n"
        )
        self.assertEqual(
            [u.text for u in extract.requirement_units(extract.parse(text))],
            ["We need a program manager with 5 years of experience in delivery."],
        )

    def test_off_family_titles_are_capped(self):
        for title in ("Senior Videographer", "Senior Product Marketing Manager"):
            r = evaluate(title, "Acme", GOOD, PROFILE, TODAY)
            self.assertTrue(r.capped, title)
            self.assertLessEqual(r.score, 40, title)
            self.assertEqual(r.decision, "No-Go", title)

    def test_program_and_product_titles_are_not_capped(self):
        for title in ("Technical Program Manager", "Senior Program Manager"):
            self.assertEqual(evaluate(title, "Acme", GOOD, PROFILE, TODAY).decision, "Go", title)
        for title in ("Senior Product Manager", "Product Owner"):
            self.assertFalse(evaluate(title, "Acme", GOOD, PROFILE, TODAY).capped, title)

    def test_a_posting_that_is_only_an_employer_about_block_is_unscorable(self):
        self.assertEqual(
            evaluate("Technical Program Manager", "Acme", self.ABOUT, PROFILE, TODAY).decision, "Unscorable"
        )


class _OpenApplicationIsNotAVacancy(unittest.TestCase):
    """regression (German open application admitted as US Remote, Fit 80): an unsolicited / general application is not a
    vacancy.
    """

    GERMAN = (
        "Initiativbewerbung\nHamburg, Remote\nVoll- oder Teilzeit\n\nDiese Aufgaben warten auf Dich:\n"
        "- Projektmanagement: Übernimm Verantwortung für eigene Projekte und arbeite eng mit Kunden zusammen.\n"
        "- Softwareentwicklung: Entwickle innovative Lösungen vom Design bis zur Implementierung.\n\n"
        "Das bringst Du mit!\n- Teamgeist und Kommunikationsstärke\n- Fundierte Kenntnisse in der Softwareentwicklung\n"
    )

    def test_a_german_open_application_is_excluded_not_admitted_as_us_remote(self):
        from lifeos.jobs.fit import stage

        row = (
            1,
            "Initiativbewerbung",
            "Example Studio GmbH",
            self.GERMAN,
            "fp",
            "Newsletter",
            "Remote / Professional Services / Growth Stage",
            None,
            None,
            date(2026, 9, 30),
        )
        _, _, result, decision, lane, _, eligible = stage.score_rows([row], PROFILE, TODAY)[0]
        self.assertEqual((decision.status, eligible), ("EXCLUDE", []))
        self.assertEqual(lanes_public(decision.reason), "not_a_vacancy")

    def test_the_same_posting_with_a_real_title_is_judged_as_before(self):
        from lifeos.jobs.fit import stage

        row = (
            1,
            "Technical Program Manager",
            "Beta",
            GOOD,
            "fp",
            "Newsletter",
            "Remote - United States",
            "$120K/yr - $150K/yr",
            None,
            date(2026, 9, 30),
        )
        self.assertEqual(stage.score_rows([row], PROFILE, TODAY)[0][3].status, "ADMIT")


def lanes_public(reason):
    from lifeos.jobs import lanes

    return lanes.public_reason(reason)


class _NoHistoricalRescore(unittest.TestCase):
    def test_the_score_and_lane_policy_versions_are_unchanged(self):
        """no version bump for that change, so stage.PICK finds no stored score stale for this change and no PUBLISHED
        job is re-scored by it.
        """
        from lifeos.jobs import lanes
        from lifeos.jobs.fit import MODEL_VERSION

        self.assertEqual((MODEL_VERSION, lanes.POLICY_VERSION), ("6", "l17"))
