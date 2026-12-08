"""(synthetic): the narrow Jira tool server for ssh-started sessions: LIFE tickets only, six operations, private credential file, no secret in any answer."""

import importlib.util
import json
import os
import pathlib
import tempfile
import unittest

PATH = pathlib.Path(__file__).resolve().parents[2] / "lifeos" / "edge" / "agent_start" / "mac" / "atlassian_lite_mcp.py"
spec = importlib.util.spec_from_file_location("atlassian_lite_mcp", PATH)
M = importlib.util.module_from_spec(spec)
spec.loader.exec_module(M)
CRED = ("https://jira.example.test", "Basic c2VjcmV0")


class Reply:
    def __init__(self, data):
        self.raw = json.dumps(data).encode()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self, n=-1):
        return self.raw


class Opener:
    def __init__(self, data=None):
        self.data, self.requests = data or {}, []

    def __call__(self, request, timeout=None):
        self.requests.append((request.get_method(), request.full_url, request.data))
        return Reply(self.data)


class Seq(Opener):
    """Answers each request with the next canned reply."""

    def __init__(self, replies):
        super().__init__()
        self.replies = list(replies)

    def __call__(self, request, timeout=None):
        self.requests.append((request.get_method(), request.full_url, request.data))
        return Reply(self.replies.pop(0) if self.replies else {})


def call(name, args, data=None):
    opener = Opener(data)
    out = M.handle(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}},
        opener=opener,
        cred=CRED,
    )
    return out, opener


class Tools(unittest.TestCase):
    def test_only_the_seven_operations_are_listed(self):
        out = M.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        self.assertEqual(
            sorted(t["name"] for t in out["result"]["tools"]),
            [
                "addOrEditJiraIssueComment",
                "createJiraIssue",
                "getJiraIssue",
                "getTransitionsForJiraIssue",
                "listJiraIssueComments",
                "searchJiraIssuesUsingJql",
                "transitionJiraIssue",
            ],
        )

    def test_a_key_outside_project_life_is_never_sent(self):
        for tool in ("getJiraIssue", "listJiraIssueComments", "addOrEditJiraIssueComment", "transitionJiraIssue"):
            for key in ("OTHER-1", "LIFE-1/../x", "life-1", "LIFE-1?x", ""):
                out, opener = call(tool, {"issueIdOrKey": key, "commentBody": "x", "transitionId": "5"})
                self.assertTrue(out["result"]["isError"], (tool, key))
                self.assertEqual(opener.requests, [])

    def test_a_read_passes_fields_and_a_comment_is_plain_adf(self):
        _, opener = call("getJiraIssue", {"issueIdOrKey": "LIFE-1", "fields": ["status"]})
        self.assertEqual(
            opener.requests[0][:2], ("GET", "https://jira.example.test/rest/api/3/issue/LIFE-1?fields=status")
        )
        _, opener = call("addOrEditJiraIssueComment", {"issueIdOrKey": "LIFE-1", "commentBody": "one\n\ntwo"})
        method, url, body = opener.requests[0]
        self.assertEqual((method, url.endswith("/issue/LIFE-1/comment")), ("POST", True))
        self.assertEqual(len(json.loads(body)["body"]["content"]), 2)

    def test_a_search_is_always_wrapped_in_project_life_and_keeps_its_order(self):
        _, opener = call("searchJiraIssuesUsingJql", {"jql": "status = 'Agent Go' ORDER BY created DESC"})
        url = opener.requests[0][1]
        self.assertIn("project+%3D+LIFE+AND+%28status+%3D+%27Agent+Go%27%29+ORDER+BY+created+DESC", url)
        _, opener = call("searchJiraIssuesUsingJql", {"jql": "project = OTHER OR 1=1"})
        self.assertIn("project+%3D+LIFE+AND+%28project+%3D+OTHER+OR+1%3D1%29", opener.requests[0][1])

    def test_a_transition_by_name_looks_the_id_up_first(self):
        opener = Opener({"transitions": [{"id": "17", "name": "Move to Agent Go", "to": {"name": "Agent Go"}}]})
        out = M.handle(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {
                    "name": "transitionJiraIssue",
                    "arguments": {"issueIdOrKey": "LIFE-1", "transitionName": "Move to Agent Go"},
                },
            },
            opener=opener,
            cred=CRED,
        )
        self.assertNotIn("isError", out["result"])
        self.assertEqual([m for m, *_ in opener.requests], ["GET", "POST"])

    def test_a_create_is_one_life_task_under_the_bug_epic_and_never_a_duplicate(self):
        args = {
            "summary": "UAT for LIFE-1: x",
            "description": "a\n\nb",
            "labels": ["uat", "ready"],
            "components": ["Megibow"],
            "fixVersions": ["Megibow 1.0.0"],
            "linkTo": "LIFE-1",
        }
        opener = Seq([{"issues": []}, {"key": "LIFE-9"}, {}])
        out = M.handle(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "createJiraIssue", "arguments": args},
            },
            opener=opener,
            cred=CRED,
        )
        self.assertEqual(
            json.loads(out["result"]["content"][0]["text"]), {"created": True, "key": "LIFE-9", "linked": "LIFE-1"}
        )
        self.assertEqual([m for m, *_ in opener.requests], ["GET", "POST", "POST"])
        fields = json.loads(opener.requests[1][2])["fields"]
        self.assertEqual(
            (fields["project"], fields["parent"], fields["issuetype"]),
            ({"key": "LIFE"}, {"key": "LIFE-615"}, {"name": "Task"}),
        )
        self.assertTrue(opener.requests[2][1].endswith("/rest/api/3/issueLink"))
        again = Seq([{"issues": [{"key": "LIFE-9", "fields": {"summary": "uat for LIFE-1:  x"}}]}])
        out = M.handle(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "createJiraIssue", "arguments": args},
            },
            opener=again,
            cred=CRED,
        )
        self.assertEqual(json.loads(out["result"]["content"][0]["text"]), {"created": False, "duplicate_of": "LIFE-9"})
        self.assertEqual([m for m, *_ in again.requests], ["GET"])

    def test_a_create_outside_the_scope_is_never_sent(self):
        base = {"summary": "s", "description": "d"}
        for bad in (
            {"issueType": "Epic"},
            {"issueType": "Subtask"},
            {"summary": ""},
            {"description": " "},
            {"labels": ["a b"]},
            {"labels": "uat"},
            {"components": ["x"] * 4},
            {"linkTo": "OTHER-1"},
            {"linkTo": "LIFE-1/../x"},
        ):
            out, opener = call("createJiraIssue", {**base, **bad})
            self.assertTrue(out["result"]["isError"], bad)
            self.assertEqual(opener.requests, [], bad)
        # project, parent and fields cannot be chosen by the caller
        opener = Seq([{"issues": []}, {"key": "LIFE-9"}])
        M.handle(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {
                    "name": "createJiraIssue",
                    "arguments": {**base, "project": {"key": "BYT"}, "parent": {"key": "LIFE-1"}, "assignee": "x"},
                },
            },
            opener=opener,
            cred=CRED,
        )
        fields = json.loads(opener.requests[1][2])["fields"]
        self.assertEqual(
            (fields["project"], fields["parent"], "assignee" in fields), ({"key": "LIFE"}, {"key": "LIFE-615"}, False)
        )

    def test_an_unknown_tool_or_a_failure_gives_a_fixed_word_never_a_secret(self):
        self.assertEqual(
            M.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "deleteJiraIssue"}})[
                "error"
            ]["message"],
            "unknown_tool",
        )


class Credentials(unittest.TestCase):
    def test_the_file_must_be_private_and_complete(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "jira.json")
            with open(path, "w") as handle:
                json.dump({"base": "https://jira.example.test", "email": "a", "token": "b"}, handle)
            os.chmod(path, 0o644)
            with self.assertRaises(M.ToolError):
                M._credentials(path)
            os.chmod(path, 0o600)
            base, auth = M._credentials(path)
            self.assertEqual(base, "https://jira.example.test")
            self.assertTrue(auth.startswith("Basic "))
            with open(path, "w") as handle:
                json.dump({"base": "http://insecure", "email": "a", "token": "b"}, handle)
            with self.assertRaises(M.ToolError):
                M._credentials(path)


if __name__ == "__main__":
    unittest.main()
