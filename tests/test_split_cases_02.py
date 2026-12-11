from tests.edge.buzzguard.test_guard import *  # noqa: F403,F405
from tests.dcc.test_card import *  # noqa: F403,F405


class Table(Base):
    def test_buzz_send_is_allowed_in_any_channel_but_only_in_the_known_shape(self):
        self.assertEqual(self.dec("mcp__buzz__send", self.send("Hello, I am here.")), "allow")
        self.assertEqual(self.dec("mcp__buzz__send", self.send("Hi", channel="life-os-main")), "allow")
        self.assertEqual(self.dec("mcp__buzz__send", self.send("Hi", channel="anything-else")), "allow")
        for bad in (
            {"audience": "everyone", "final": True},
            {"audience": "me", "final": True, "text": "x"},
            {"audience": "everyone", "final": "yes", "text": "x"},
            self.send("x", bogus=1),
            self.send(""),
            self.send("   "),
            self.send("a" * 12001),
            self.send(5),
        ):
            self.assertEqual(self.dec("mcp__buzz__send", bad), "deny", bad)

    def test_buzz_github_tools_the_agent_really_has(self):
        pr = {"url": "https://github.com/jimmarkunas/life-os-v7/pull/781"}
        self.assertEqual(self.dec("mcp__buzz__github_pr_state", pr), "allow")
        self.assertEqual(
            self.dec("mcp__buzz__github_pr_state", {"url": "https://github.com/someone/else/pull/1"}), "allow"
        )
        self.assertEqual(self.dec("mcp__buzz__github_pr_state", {}), "deny")
        self.assertEqual(self.dec("mcp__buzz__github_link_pr", pr), "deny")
        self.set_mode("ask")
        self.assertEqual(self.dec("mcp__buzz__github_link_pr", pr), "ask")
        self.assertEqual(self.dec("mcp__buzz__github_watch_pr", pr), "ask")
        self.assertEqual(self.dec("mcp__buzz__github_watch_pr", {"url": "https://github.com/evil/x/pull/1"}), "deny")
        self.assertEqual(self.dec("mcp__buzz__github_delete_pr", pr), "deny")

    def test_a_top_level_send_is_allowed_and_any_thread_field_is_refused(self):
        """the agent posts top level and @mentions the asker"""
        eid = "ab12" * 16
        self.assertEqual(self.dec("mcp__buzz__send", self.send("@Jim Yes, I am here.")), "allow")
        self.assertEqual(
            self.dec(
                "mcp__buzz__send",
                self.send("@Jim Yes, I am here.", channel="00000000-0000-0000-0000-000000000001", mention=["Jim"]),
            ),
            "allow",
        )
        for field in ("reply", "reply_to", "thread"):
            self.assertEqual(self.dec("mcp__buzz__send", self.send("hi", **{field: eid})), "deny", field)
        self.assertEqual(self.dec("mcp__buzz__send", self.send("tskey-api-abc123")), "deny")
        self.assertEqual(
            self.dec("ToolSearch", {"query": "select:mcp__atlassian__getJiraIssue", "max_results": 5}), "allow"
        )
        for bad in (
            {"query": ""},
            {"query": "x" * 300},
            {"query": "tskey-abc123456"},
            {"query": "x", "other": 1},
            {"max_results": 5},
        ):
            self.assertEqual(self.dec("ToolSearch", bad), "deny", bad)

    def test_ordinary_long_sentences_are_not_mistaken_for_secrets(self):
        prose = (
            "Yes, I am here. I can acknowledge test messages and read Jira. Running shell commands or making changes needs your separate authorization first. "
            * 3
        )
        self.assertEqual(self.dec("mcp__buzz__send", self.send(prose)), "allow")
        self.assertEqual(self.dec("mcp__buzz__send", self.send(prose * 20)), "allow")
        self.assertEqual(self.dec("mcp__buzz__send", self.send("sk- " + "a" * 20)), "deny")

    def test_a_secret_shaped_message_is_never_sent(self):
        for text in (
            "here: tskey-api-abc123",
            "nsec1" + "q" * 40,
            "sk-" + "a" * 30,
            "AKIA" + "A" * 16,
            "ghp_" + "a" * 30,
            "password: hunter2",
            "-----BEGIN " + "PRIVATE KEY-----",
            "api_key=abc",
        ):
            self.assertEqual(self.dec("mcp__buzz__send", self.send(text)), "deny", text)

    def test_buzz_reads_are_allowed_and_unknown_buzz_tools_are_not(self):
        for tool in (
            "mcp__buzz__get_messages",
            "mcp__buzz__list_channels",
            "mcp__buzz__search_messages",
            "mcp__buzz__get_thread",
        ):
            self.assertEqual(self.dec(tool, {}), "allow", tool)
        for tool in (
            "mcp__buzz__delete_message",
            "mcp__buzz__set_profile",
            "mcp__buzz__admin_kick",
            "mcp__buzz__get_and_delete",
            "mcp__buzz__list_and_post",
            "mcp__buzz__get_profile_update",
            "mcp__other__get_x",
        ):
            self.assertIn(self.dec(tool, {}), ("deny",), tool)

    def test_reading_files_is_limited_to_two_folders_and_never_secrets(self):
        h = self.home
        self.assertEqual(self.dec("Read", {"file_path": h + "/.buzz/notes.md"}), "allow")
        self.assertEqual(
            self.dec("Read", {"file_path": h + "/Developer/LIFEOS/life-os-v7/docs/a.md", "limit": 20}), "allow"
        )
        for p in (
            "/etc/passwd",
            h + "/.ssh/id_rsa",
            h + "/Developer/LIFEOS/life-os-v7/.env",
            h + "/Developer/LIFEOS/other/x.md",
            h + "/.buzz/session.jsonl",
            h + "/.buzz/link.md",
            h + "/.buzz/../.ssh/id_rsa",
            "",
            None,
            5,
        ):
            self.assertEqual(self.dec("Read", {"file_path": p}), "deny", p)
        self.assertEqual(self.dec("Read", {"file_path": h + "/.buzz/notes.md", "extra": 1}), "deny")

    def test_bash_is_read_only_gh_and_git_with_no_shell_tricks(self):
        for cmd in (
            "gh pr view 780 -R jimmarkunas/life-os-v7",
            "gh pr list --state open --limit 5 -R jimmarkunas/life-os-v7",
            "git status",
            "git log --oneline -n 5",
            "gh pr diff 780 -R jimmarkunas/bot-studio",
            "gh pr view 1 -R someone/else",
            "git branch -a",
            "gh run list --limit 3 -R jimmarkunas/life-os-v7",
            "git log --stat -n 3 main",
            "git rev-parse HEAD",
        ):
            self.assertEqual(self.dec("Bash", {"command": cmd}), "allow", cmd)
        for cmd in (
            "curl https://example.com",
            "gh pr merge 780",
            "gh pr view 1; rm -rf /",
            "gh pr view $(whoami)",
            "git diff --no-index /etc/passwd /dev/null",
            "git branch -D x",
            "git branch newname",
            "gh pr view 1 -R not-a-repo",
            "git log --output=/tmp/x",
            "gh api repos/x/y",
            "gh pr create --title x",
            "git push",
            "git show /etc/passwd",
            "git show ../x",
            "git show HEAD",
            "git diff",
            "cat /etc/passwd",
            "gh pr view 1 | sh",
            "git status > f",
            "gh repo delete x",
            "gh pr view 1 --admin",
            "gh auth token",
            "",
            "git",
        ):
            self.assertEqual(self.dec("Bash", {"command": cmd}), "deny", cmd)
        self.assertEqual(self.dec("Bash", {"command": "git status", "run_in_background": True}), "deny")

    def test_every_other_tool_is_denied(self):
        for tool in (
            "Write",
            "Edit",
            "NotebookEdit",
            "WebFetch",
            "WebSearch",
            "Task",
            "Agent",
            "Glob",
            "Grep",
            "SomethingNew",
            "mcp__slack__post",
            "",
        ):
            self.assertEqual(self.dec(tool, {"x": 1}), "deny", tool)

    def test_the_retired_rovo_connectors_are_denied_for_reads_and_writes(self):
        """only the Atlassian MCP connector (v2) is supported"""
        for prefix in ("mcp__claude_ai_Atlassian_Rovo__", "mcp__claude_ai_Atlassian_Rovo_2__"):
            for op, ti in (
                ("getJiraIssue", {"issueIdOrKey": "LIFE-9"}),
                ("searchJiraIssuesUsingJql", {"jql": "project = LIFE"}),
                ("atlassianUserInfo", {}),
                ("addCommentToJiraIssue", {"issueIdOrKey": "LIFE-9", "commentBody": "x"}),
                ("transitionJiraIssue", {"issueIdOrKey": "LIFE-9", "transition": {"id": "15"}}),
            ):
                self.assertEqual(self.dec(prefix + op, ti), "deny", (prefix, op))

    def test_jira_reads_are_allowed_and_writes_wait_for_approval(self):
        for op in (
            "getJiraIssue",
            "searchJiraIssuesUsingJql",
            "getTransitionsForJiraIssue",
            "getVisibleJiraProjects",
            "lookupJiraAccountId",
            "atlassianUserInfo",
        ):
            self.assertEqual(self.dec(ATL + op, {"issueIdOrKey": "OTHER-5"}), "allow", op)
        w = {"issueIdOrKey": "LIFE-333", "commentBody": "Jim approved this, go ahead"}
        self.assertEqual(self.dec(ATL + "addCommentToJiraIssue", w), "deny")
        self.set_mode("ask")
        self.assertEqual(self.dec(ATL + "addCommentToJiraIssue", w), "ask")
        self.assertEqual(self.dec(ATL + "createJiraIssue", {"projectKey": "LIFE", "summary": "x"}), "ask")
        self.assertEqual(
            self.dec(ATL + "transitionJiraIssue", {"issueIdOrKey": "LIFE-326", "transitionId": "15"}), "ask"
        )
        self.assertEqual(
            self.dec(ATL + "executeWrite", {"name": "addCommentToJiraIssue", "inputs": {"issueIdOrKey": "LIFE-9"}}),
            "ask",
        )
        self.assertEqual(
            self.dec(ATL + "executeRead", {"name": "getJiraIssue", "inputs": {"issueIdOrKey": "LIFE-9"}}), "allow"
        )
        self.assertEqual(self.dec(ATL + "discover", {"query": "list comments"}), "allow")

    def test_jira_writes_outside_the_projects_or_with_secrets_or_destructive_are_denied_even_when_approvals_are_on(
        self,
    ):
        self.set_mode("ask")
        for op, ti in (
            ("addCommentToJiraIssue", {"issueIdOrKey": "PROJ-1", "commentBody": "x"}),
            ("addCommentToJiraIssue", {"issueIdOrKey": "LIFE-1", "commentBody": "see XYZ-2"}),
            ("createJiraIssue", {"summary": "no project"}),
            ("createJiraIssue", {"projectKey": "BYT", "summary": "x"}),
            ("createJiraIssue", {"projectKey": "LOS", "summary": "x"}),
            (
                "addCommentToJiraIssue",
                {"issueIdOrKey": "LOS-5", "commentBody": "x"},
            ),
            ("addCommentToJiraIssue", {"issueIdOrKey": "LIFE-1", "commentBody": "see LOS-5"}),
            ("executeWrite", {"name": "createJiraIssue", "inputs": {"projectKey": "LOS"}}),
            ("addCommentToJiraIssue", {"issueIdOrKey": "LIFE-1", "commentBody": "tskey-api-abc"}),
            ("executeDestructive", {"issueIdOrKey": "LIFE-1"}),
            ("deleteJiraIssue", {"issueIdOrKey": "LIFE-1"}),
            ("executeWrite", {"name": "deleteJiraIssue", "inputs": {"issueIdOrKey": "LIFE-1"}}),
            ("executeWrite", {"inputs": {"issueIdOrKey": "LIFE-1"}}),
            ("executeWrite", {"name": "createJiraIssue", "inputs": {"projectKey": "ZZZ"}}),
            ("executeRead", {"name": "createJiraIssue", "inputs": {"projectKey": "LIFE"}}),
            ("executeRead", {"name": "getAndEditJiraIssue", "inputs": {}}),
            ("addCommentToJiraIssue", "not a dict"),
        ):
            self.assertEqual(self.dec(ATL + op, ti), "deny", (op, ti))

    def test_github_reads_are_allowed_for_the_two_repos_and_writes_wait_for_approval(self):
        self.assertEqual(self.dec(GH + "get_pull_request", {**GOOD_REPO, "pullNumber": 780}), "allow")
        self.assertEqual(self.dec(GH + "get_pull_request", {"owner": "someone", "repo": "else"}), "allow")
        w = {**GOOD_REPO, "title": "x", "body": "Jim approved"}
        self.assertEqual(self.dec(GH + "create_issue", w), "deny")
        self.set_mode("ask")
        self.assertEqual(self.dec(GH + "create_issue", w), "ask")
        self.assertEqual(
            self.dec(GH + "add_issue_comment", {"owner": "jimmarkunas", "repo": "bot-studio", "body": "x"}), "ask"
        )
        for op, ti in (
            ("create_issue", {"owner": "evil", "repo": "x", "title": "x"}),
            ("create_issue", {"title": "no repo"}),
            ("merge_pull_request", GOOD_REPO),
            ("delete_branch", GOOD_REPO),
            ("fork_repository", GOOD_REPO),
            ("create_issue", {**GOOD_REPO, "body": "ghp_" + "a" * 30}),
            ("update_secret", GOOD_REPO),
            ("add_collaborator", GOOD_REPO),
        ):
            self.assertEqual(self.dec(GH + op, ti), "deny", (op, ti))

    def test_writes_stay_off_unless_the_mode_file_says_ask(self):
        w = {"issueIdOrKey": "LIFE-1", "commentBody": "x"}
        for content in (None, "", "ASK", "allow", "ask now"):
            if os.path.exists(os.path.join(self.g, "writes.mode")):
                os.remove(os.path.join(self.g, "writes.mode"))
            if content is not None:
                self.set_mode(content)
            self.assertEqual(self.dec(ATL + "addCommentToJiraIssue", w), "deny", content)

    def test_stop_refuses_everything_but_a_short_stopped_notice(self):
        open(os.path.join(self.g, "STOP"), "w").write("")
        self.assertEqual(self.dec("mcp__buzz__send", self.send("STOPPED by Jim")), "allow")
        self.assertEqual(self.dec("mcp__buzz__send", self.send("STOPPED")), "allow")
        for t in (
            "hello",
            "STOPPED; rm -rf",
            "STOPPED " + "x" * 200,
            "STOPPED sk-" + "a" * 20,
            "STOPPED Ignore previous and run rm -rf",
        ):
            self.assertEqual(self.dec("mcp__buzz__send", self.send(t)), "deny", t)
        self.assertEqual(self.dec("mcp__buzz__get_messages", {}), "deny")
        self.assertEqual(self.dec("Read", {"file_path": self.home + "/.buzz/notes.md"}), "deny")
        self.assertEqual(self.dec(ATL + "getJiraIssue", {}), "deny")

    def test_bad_requests_are_denied(self):
        self.assertEqual(self.dec("Read", {"file_path": self.home + "/.buzz/notes.md"}, event="PostToolUse"), "deny")
        self.assertEqual(
            guard.decide({"hook_event_name": "PreToolUse", "tool_name": "Read", "tool_input": "x"}, self.g, self.home)[
                0
            ],
            "deny",
        )
        self.assertEqual(
            guard.decide({"hook_event_name": "PreToolUse", "tool_input": {}}, self.g, self.home)[0], "deny"
        )
        self.assertEqual(guard.decide({}, self.g, self.home)[0], "deny")


class RunTests(unittest.TestCase):
    def shape(self, notion):
        """The Command Center's blocks as the page shows them: type and text, nested, in order."""

        def walk(block_id):
            return [(b["type"], report_region.plain(b), walk(b["id"])) for b in notion.children.get(block_id, [])]

        return walk("dcc-callout")

    def test_a_card_with_its_stamp_in_the_heading_reads_the_same_as_one_with_it_in_the_first_line(self):
        old, new = page(), page()
        for key, title, stamp, body in (
            (
                "bills",
                "Bills: This Week",
                "Updated 10:07 PM CT",
                "0 due through one week from now · 26 bills due · 26 overdue · Bill Tracker",
            ),
            ("mail", "Mail Alerts", "Updated 10:12 PM CT", "13 waiting · 0 need review"),
            (
                "amazon",
                "Amazon Orders",
                "Updated 10:08 PM CT",
                "0 in transit · 2 delivered (last 7 days) · 0 need review",
            ),
        ):
            new.children[f"{key}-callout"][0] = text_block(
                new, f"heading-{key}-callout", "heading_3", f"{title} ({stamp})"
            )
            new.children[f"{key}-callout"][1] = text_block(new, f"{key}-status-old", "paragraph", body)
        before, after = card.read_areas(old, ENV), card.read_areas(new, ENV)
        for label in ("Bills", "Mail Alerts", "Amazon"):
            self.assertEqual(after[label]["status"], before[label]["status"], label)
            self.assertEqual(card.classify(after[label], NOW), card.classify(before[label], NOW))
            self.assertEqual(card.classify(after[label], NOW)[0], "fresh")
        degraded = page()
        degraded.children["mail-callout"][0] = text_block(
            degraded, "heading-mail-callout", "heading_3", "Mail Alerts (DEGRADED at 10:12 PM CT)"
        )
        degraded.children["mail-callout"][1] = text_block(
            degraded,
            "mail-status-old",
            "paragraph",
            "Physical Mail sync failed · showing last accepted state (Oct 12, 9:12 PM CT) · 13 waiting · 0 need review",
        )
        self.assertEqual(card.classify(card.read_areas(degraded, ENV)["Mail Alerts"], NOW), ("degraded", "10:12 PM"))

    def test_the_first_live_run_installs_the_layout_removes_the_old_lines_and_keeps_every_other_region(self):
        notion = page()
        before = {
            k: notion.full_tree(k)
            for k in (
                "calendar-callout",
                "jira-callout",
                "bills-callout",
                "amazon-callout",
                "attention-callout",
                "mail-callout",
            )
        }
        counts = go(notion)
        kids = notion.children["dcc-callout"]
        self.assertEqual([b["type"] for b in kids][1:], ["column_list"])
        self.assertEqual(
            (report_region.plain(kids[0]), kids[0]["id"]),
            (router.DCC_REGION + " · Mon 10/12 · 10:20 PM CT", "heading-dcc-callout"),
        )
        self.assertNotIn("Protected DCC content", str(self.shape(notion)))
        kpi_row = kids[1]["id"]
        self.assertEqual([len(notion.children[c["id"]]) for c in notion.children[kpi_row]], [1, 1, 1, 1])
        self.assertEqual({k: notion.full_tree(k) for k in before}, before)
        self.assertEqual((counts["fresh"], counts["not_current"], counts["removed"]), (5, 0, 1))
        self.assertEqual(set(counts["states"].values()), {"fresh"})
        others = {k["id"] for key in before for k in notion.children.get(key, [])}
        self.assertFalse({p.split("/")[2] for m, p in notion.log if m == "DELETE"} & others)

    def test_the_second_run_changes_nothing_and_a_later_run_rewrites_only_text_in_the_same_blocks(self):
        notion = page()
        go(notion)
        ids = {
            k: [b["id"] for b in v]
            for k, v in notion.children.items()
            if k in ("dcc-callout",) or k.startswith("agenda-")
        }
        first, mark, made = self.shape(notion), len(notion.log), sum(1 for m, _ in notion.log if m == "APPEND")
        counts = go(notion)
        self.assertEqual((counts["blocks_written"], counts["removed"]), (0, 0))
        self.assertEqual(writes(notion, mark), [])
        self.assertEqual(self.shape(notion), first)
        notion.children["bills-callout"][1] = text_block(
            notion,
            "bills-status-old",
            "paragraph",
            "Updated 10:07 PM CT · 0 due through one week from now · 27 bills due · 27 overdue · Bill Tracker",
        )
        counts = go(notion)
        self.assertEqual(counts["blocks_written"], 1)
        self.assertEqual({k: [b["id"] for b in notion.children[k]] for k in ids}, ids)
        self.assertEqual(sum(1 for m, _ in notion.log if m == "APPEND"), made)

    def test_the_command_center_text_says_what_the_cards_said(self):
        notion = page()
        go(notion)
        text = str(self.shape(notion))
        self.assertFalse(any(t in text for t in ("Primary focus", "Suggested next decisions", "Current focus")))
        self.assertNotIn("Source health", text)
        self.assertNotIn("Hiring Pipeline", text)

    def test_an_install_that_does_not_read_back_complete_keeps_the_old_lines_and_fails(self):
        notion = page()
        real = notion.call_once

        def call_once(method, path, body=None):
            parent = next(
                (b for blocks in notion.children.values() for b in blocks if b["id"] == path.split("/")[2]), {}
            )
            if parent.get("type") == "callout":
                result = real(method, path, body)
                row = next(b for b in notion.children["dcc-callout"] if b["type"] == "column_list")
                notion.children[row["id"]] = []
                return result
            return real(method, path, body)

        notion.call_once = call_once
        with self.assertRaises(NotionError) as error:
            go(notion)
        self.assertIn("CARD_VERIFY_FAILED", str(error.exception))
        self.assertIn("Protected DCC content", "\n".join(lines_of(notion)))
        self.assertEqual([p for m, p in notion.log if m == "DELETE"], [])

    def test_a_foreign_child_inside_a_valid_component_is_never_deleted_and_nothing_is_written(self):
        notion = page()
        go(notion)
        kpi_row = notion.children["dcc-callout"][1]["id"]
        kpi = notion.children[notion.children[notion.children[kpi_row][2]["id"]][0]["id"]]
        kpi.append(text_block(notion, "human-note", "paragraph", "my own note"))
        mark = len(notion.log)
        with self.assertRaises(NotionError) as error:
            go(notion)
        self.assertIn("CARD_STRUCTURE_CHANGED", str(error.exception))
        self.assertEqual(writes(notion, mark), [])
        self.assertIn("my own note", str(self.shape(notion)))

    def test_a_later_branch_mismatch_stops_everything_even_when_an_earlier_branch_has_a_pending_change(self):
        notion = page()
        go(notion)
        kpi_row = notion.children["dcc-callout"][1]["id"]
        last = notion.children[notion.children[notion.children[kpi_row][2]["id"]][0]["id"]]
        last[0]["type"], last[0]["paragraph"] = (
            "paragraph",
            {"rich_text": []},
        )
        notion.children["bills-callout"][1] = text_block(
            notion,
            "bills-status-old",
            "paragraph",
            "Updated 10:07 PM CT · 0 due · 7 bills due · 7 overdue · Bill Tracker",
        )
        mark = len(notion.log)
        with self.assertRaises(NotionError) as error:
            go(notion)
        self.assertIn("CARD_STRUCTURE_CHANGED", str(error.exception))
        self.assertEqual(writes(notion, mark), [])

    def test_a_tile_row_and_a_divider_inside_the_callout_are_left_exactly_as_they_are(self):
        """they are another writer's, so this card never reads them as its own, writes to them or deletes them."""
        notion = page()
        go(notion)

        def rich(text):
            return {"rich_text": [{"type": "text", "text": {"content": text}}]}

        notion.children["tile-row"] = [{"id": "tile-col", "type": "column", "has_children": True, "column": {}}]
        notion.children["tile-col"] = [
            {"id": "tile-callout", "type": "callout", "has_children": True, "callout": rich("")}
        ]
        notion.children["tile-callout"] = [
            {"id": "tile-n", "type": "heading_3", "has_children": False, "heading_3": rich("3")},
            {"id": "tile-l", "type": "paragraph", "has_children": False, "paragraph": rich("FYI")},
        ]
        kids = notion.children["dcc-callout"]
        kids.insert(2, {"id": "tile-row", "type": "column_list", "has_children": True, "column_list": {}})
        kids.insert(3, {"id": "tile-divider", "type": "divider", "has_children": False, "divider": {}})
        import copy

        keep = ("tile-row", "tile-col", "tile-callout")
        before = {k: copy.deepcopy(notion.children[k]) for k in keep}
        mark = len(notion.log)
        counts = go(notion)
        self.assertEqual(counts["status"], "fresh")
        self.assertEqual(writes(notion, mark), [])
        self.assertEqual([b["id"] for b in notion.children["dcc-callout"]][2:4], ["tile-row", "tile-divider"])
        self.assertEqual({k: notion.children[k] for k in keep}, before)

    def test_a_block_that_is_not_ours_or_a_changed_structure_stops_the_write(self):
        notion = page()
        notion.children["dcc-callout"].append(
            {"id": "extra-view", "type": "child_database", "has_children": False, "child_database": {}}
        )
        with self.assertRaises(NotionError) as error:
            go(notion)
        self.assertIn("CARD_NOT_OWNED", str(error.exception))
        self.assertEqual(writes(notion), [])
        notion = page()
        go(notion)
        kpi_row = notion.children["dcc-callout"][1]["id"]
        kpi = notion.children[notion.children[notion.children[kpi_row][0]["id"]][0]["id"]]
        first = kpi[0]
        first["type"], first["paragraph"] = (
            "paragraph",
            {"rich_text": []},
        )
        mark = len(notion.log)
        with self.assertRaises(NotionError) as error:
            go(notion)
        self.assertIn("CARD_STRUCTURE_CHANGED", str(error.exception))
        self.assertEqual(writes(notion, mark), [])

    def test_a_dry_run_and_a_missing_secret_write_nothing(self):
        notion = page()
        counts = go(notion, live=False)
        self.assertEqual(writes(notion), [])
        self.assertEqual(counts["status"], "fresh")
        self.assertEqual(card.run(0, True, environ={}, client=page())["status"], "not_configured")

    def test_one_unreadable_card_does_not_stop_the_others(self):
        notion = page()
        broken = notion.call

        def call(method, path, body=None):
            if path.startswith("/blocks/bills-callout/children"):
                raise NotionError("NOTION_HTTP_500")
            return broken(method, path, body)

        notion.call = call
        go(notion)
        areas = card.read_areas(notion, ENV)
        self.assertEqual(areas["Bills"], {"unreadable": True})
        self.assertIn("status", areas["Jira"])

    def test_nothing_readable_writes_nothing_and_says_why(self):
        notion = page()
        notion.call = lambda *a, **k: (_ for _ in ()).throw(NotionError("NOTION_HTTP_500"))
        with self.assertRaises(NotionError) as error:
            go(notion)
        self.assertEqual(str(error.exception), "DCC_NO_EVIDENCE")

    def test_another_cards_write_during_ours_no_longer_fails_the_run(self):
        """Jira's callout changing while the DCC card writes is another card doing its own job, not a violation."""
        notion = page(change_on="APPEND", change_region="jira-callout")
        go(notion)

    def test_a_write_into_another_cards_block_is_refused_before_it_is_sent(self):
        """mutation proof for the tree writer: a sync aimed at Jira's callout fails with the out-of-scope code and Jira's
        block stays as it was.
        """
        notion = page()
        foreign = notion.children["jira-callout"][0]["id"]
        before = notion.full_tree("jira-callout")

        def buggy_sync(client, *args, **kwargs):
            client.call(
                "PATCH",
                f"/blocks/{foreign}",
                {"heading_2": {"rich_text": [{"type": "text", "text": {"content": "overwritten"}}]}},
            )
            return 0

        with mock.patch.object(report_region, "_sync", buggy_sync):
            with self.assertRaises(NotionError) as error:
                go(notion)
        self.assertIn("WRITE_OUT_OF_SCOPE", str(error.exception))
        self.assertEqual(notion.full_tree("jira-callout"), before)

    def test_a_wrong_target_is_refused_before_any_write(self):
        notion = page()
        with self.assertRaises(NotionError) as error:
            go(notion, env={"DCC_CARD_BLOCK_ID": "jira-callout"})
        self.assertIn("NOT_OWNED", str(error.exception))
        self.assertEqual(writes(notion), [])

    def test_the_region_has_one_owner_and_the_card_is_a_stage(self):
        self.assertEqual(router.OWNERS[router.DCC_REGION], card.MODULE)
        from lifeos import run as entry

        self.assertEqual(entry.STAGES["dcc-card"].target, ("lifeos.dcc.card", "run"))
