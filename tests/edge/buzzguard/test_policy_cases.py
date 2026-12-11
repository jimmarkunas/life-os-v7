from tests.edge.buzzguard.test_guard import *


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
