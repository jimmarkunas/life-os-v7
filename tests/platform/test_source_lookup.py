"""(synthetic fixtures): canonical source lookup."""

from tests.fakes.notion import FakeNotion as SharedNotion


import io
import json
import unittest
import urllib.error
from datetime import datetime, timedelta, timezone

from lifeos.platform import agent_directory as D
from lifeos.platform import source_lookup as S
from tests.platform import agent_directory_fixture as F

NOW = datetime(2026, 11, 22, 20, 0, tzinfo=timezone.utc)
SHA, LAST, BLOB = "a" * 40, "b" * 40, "c" * 40
PAGE = "00000000-0000-0000-0000-000000000102"


def gh(modified=NOW - timedelta(days=2), text="# Policy\nrules"):
    return lambda path, ref: {"commit": SHA, "last_change": LAST, "blob": BLOB, "modified": modified, "text": text}


def nt(modified=NOW - timedelta(hours=3), text="spec body"):
    return lambda page: {"id": page, "title": "Spec", "modified": modified, "text": text}


def refused(args, fetchers):
    with unittest.TestCase().assertRaises(S.LookupError_) as raised:
        S.read_source(args, fetchers, NOW)
    return raised.exception.reason


class GitHubAndNotion(unittest.TestCase):
    def test_a_github_file_returns_its_commit_sha_revision_ct_read_time_and_freshness(self):
        out = S.read_source({"source": "github", "path": "docs/life-os-development-policy.md"}, {"github": gh()}, NOW)
        self.assertEqual(
            (out["revision"]["commit_sha"], out["revision"]["blob_sha"], out["freshness"], out["ref"], out["repo"]),
            (SHA, BLOB, "fresh", "main", S.REPO),
        )
        self.assertRegex(out["read_at"], r"CT$")
        self.assertEqual(out["age_seconds"], 2 * 86400)

    def test_a_notion_page_returns_last_edited_time_and_says_the_api_has_no_page_version(self):
        out = S.read_source({"source": "notion", "page_id": PAGE.upper()}, {"notion": nt()}, NOW)
        self.assertEqual(
            (out["revision"]["last_edited_time"], out["revision"]["page_version"], out["freshness"]),
            ((NOW - timedelta(hours=3)).isoformat(), None, "fresh"),
        )
        self.assertIn("no page version", out["revision"]["page_version_note"])

    def test_a_page_named_as_the_routing_index_names_it_is_read_by_its_id(self):
        """The live failure of Dec 16 2026: component:, notion:MEMORY.md, role and Vision Master names were unknown_source."""
        from unittest import mock

        from lifeos.platform import canon_reading as C

        ids = {
            k: f"{n:032x}"
            for n, k in enumerate(("boot", "memory", "brain", "contract", "role", "home", "jm", "vision"), 1)
        }
        url = lambda k: f"https://app.notion.com/p/{ids[k]}"  # noqa: E731
        index = {
            "landing_page": url("home"),
            "assistant_role": {"memory_pointer": url("memory")},
            "component_owners": [{"component": "Notion / shared knowledge brain", "owner": url("brain")}],
            "routes": [{"key": "production_contract", "url": url("contract")}],
            "role_pages": [{"role": "ChatGPT", "url": url("role")}],
        }
        children = {
            ids["home"]: f"[child_page {ids['jm']} Jim & Matt V3]",
            ids["jm"]: f"[child_page {ids['vision']} Vision Master (Jim)]",
        }
        fetch = lambda page: {"text": children.get(page, "")}  # noqa: E731
        with mock.patch.object(C, "_current_index", return_value=(None, fetch, index, {"page_id": ids["boot"]})):
            for name, key in (
                ("component:Notion / shared knowledge brain", "brain"),
                ("route:production_contract", "contract"),
                ("notion:MEMORY.md", "memory"),
                ("ChatGPT", "role"),
                ("Vision Master", "vision"),
                ("Agent Bootstrap", "boot"),
            ):
                out = S.read_source(
                    {"source": "notion", "page_id": name}, {"notion": nt(), "resolve": C.resolve_page}, NOW
                )
                self.assertEqual((out["page_id"], out["resolved_from"]), (ids[key], name), name)
            self.assertEqual(
                refused({"source": "notion", "page_id": "Nowhere Page"}, {"notion": nt(), "resolve": C.resolve_page}),
                "unknown_source",
            )
        self.assertEqual(
            C.resolve_page(f"https://www.notion.so/Some-Title-{ids['vision']}"),
            {"source": "notion", "page_id": ids["vision"]},
        )

    def test_a_source_older_than_the_callers_limit_is_stale_source(self):
        self.assertEqual(
            refused({"source": "github", "path": "AGENTS.md", "max_age_seconds": 60}, {"github": gh()}), "stale_source"
        )
        self.assertEqual(
            refused({"source": "notion", "page_id": PAGE, "max_age_seconds": 60}, {"notion": nt()}), "stale_source"
        )
        self.assertEqual(
            refused({"source": "github", "path": "AGENTS.md"}, {"github": gh(modified=NOW - timedelta(days=91))}),
            "stale_source",
        )  # the default limit

    def test_unknown_or_malformed_sources_are_unknown_source_and_nothing_is_fetched(self):
        called = []
        fetchers = {"github": lambda *a: called.append(a), "notion": lambda *a: called.append(a)}
        for args in (
            {"source": "jira"},
            {"source": "github", "path": "../etc/passwd"},
            {"source": "github", "path": "/abs"},
            {"source": "github"},
            {"source": "github", "path": "a", "ref": "x..y"},
            {"source": "notion", "page_id": "not-an-id"},
            {"source": "notion"},
            {},
        ):
            self.assertEqual(refused(args, fetchers), "unknown_source", args)
        self.assertEqual(called, [])

    def test_an_unwired_or_failing_fetcher_is_source_unavailable_and_a_bad_limit_is_bad_request(self):
        self.assertEqual(refused({"source": "notion", "page_id": PAGE}, {}), "source_unavailable")
        self.assertEqual(
            refused({"source": "github", "path": "AGENTS.md"}, {"github": lambda p, r: 1 / 0}), "source_unavailable"
        )
        self.assertEqual(
            refused({"source": "github", "path": "AGENTS.md", "max_age_seconds": 0}, {"github": gh()}), "bad_request"
        )
        self.assertEqual(
            refused({"source": "github", "path": "AGENTS.md", "max_age_seconds": True}, {"github": gh()}), "bad_request"
        )

    def test_a_secret_in_the_text_is_refused_and_long_text_is_paged_not_cut(self):
        self.assertEqual(
            refused(
                {"source": "github", "path": "a.md"}, {"github": gh(text="api_key = sk-abcdefghijklmnopqrstuvwxyz")}
            ),
            "output_has_secret",
        )
        out = S.read_source({"source": "github", "path": "a.md"}, {"github": gh(text="x" * 9000)}, NOW)
        self.assertEqual((len(out["content"]), out["truncated"], out["next_offset"]), (S.MAX_TEXT, True, S.MAX_TEXT))
        self.assertEqual((out["total_chars"], out["complete"]), (9000, False))

    def test_a_design_token_label_is_not_a_secret_but_a_real_value_still_is(self):
        page = "## 5.1 Section Headers\n\n**Token: `TYPE_SECTION`**\n\n- Size: 12 pt\n\n**Token: `FRAME-EVIDENCE`**\n"
        out = S.read_source({"source": "github", "path": "design.md"}, {"github": gh(text=page)}, NOW)
        self.assertEqual(out["content"], page)
        for value in ("token: AKIAIOSFODNN7EXAMPLE", "password: hunter_two_x", "secret: TYPE_SECTION9"):
            with self.subTest(value=value):
                self.assertEqual(
                    refused({"source": "github", "path": "a.md"}, {"github": gh(text=value)}), "output_has_secret"
                )


class LiveGitHubReader(unittest.TestCase):
    def test_the_reader_resolves_the_ref_to_a_commit_then_reads_the_file_at_that_commit(self):
        import base64

        seen, sent_headers = [], []

        def opener(request, timeout):
            seen.append(request.full_url)
            sent_headers.append(dict(request.header_items()))

            class Reply:
                def __init__(self, body):
                    self.body = body

                def __enter__(self):
                    return self

                def __exit__(self, *a):
                    return False

                def read(self):
                    return json.dumps(self.body).encode()

            url = request.full_url
            if "/commits/main" in url:
                return Reply({"sha": SHA})
            if "/commits?" in url:
                return Reply([{"sha": LAST, "commit": {"committer": {"date": "2026-11-20T12:00:00Z"}}}])
            return Reply(
                {"type": "file", "encoding": "base64", "sha": BLOB, "content": base64.b64encode(b"hello").decode()}
            )

        got = S.github_fetch(opener, token="secret-read-token")("docs/x.md", "main")
        self.assertTrue(all(h.get("Authorization") == "Bearer secret-read-token" for h in sent_headers))
        sent_headers.clear()
        S.github_fetch(opener)(
            "docs/x.md", "main"
        )  # no token: still a public read, with no Authorization header at all
        self.assertTrue(sent_headers and not any("Authorization" in h for h in sent_headers))
        sent_headers.clear()
        S.github_fetch(opener, token="secret-read-token")("docs/x.md", "main")
        self.assertEqual((got["commit"], got["last_change"], got["blob"], got["text"]), (SHA, LAST, BLOB, "hello"))
        self.assertTrue(seen[2].endswith(f"?ref={SHA}"))
        self.assertTrue(all(u.startswith(f"https://api.github.com/repos/{S.REPO}/") for u in seen))

    def test_a_pull_request_is_read_live_with_its_state_and_check_verdict_and_is_never_stale(self):
        """source=github with pr=<number> answers open, closed or merged and the checks from GitHub itself."""
        pr_text = "pull_request: 2545\nstate: merged\nchecks: passing (3 run(s), 0 failed, 0 not finished)\n"
        fetchers = {
            "github_pr": lambda n: {
                "commit": SHA,
                "last_change": SHA,
                "blob": SHA,
                "modified": NOW - timedelta(days=400),  # an old pull request is still read, not refused
                "text": pr_text,
            }
        }
        out = S.read_source({"source": "github", "pr": 2545}, fetchers, NOW)
        self.assertEqual((out["pr"], out["freshness"], out["revision"]["head_sha"]), (2545, "fresh", SHA))
        self.assertIn("state: merged", out["content"])
        self.assertEqual(out["read_at"], S._ct(NOW))
        for bad in ({"pr": 0}, {"pr": "7"}, {"pr": True}, {"pr": 1.5}):
            self.assertEqual(refused({"source": "github", **bad}, fetchers), "bad_request", bad)
        self.assertEqual(refused({"source": "notion", "pr": 5}, fetchers), "bad_request")
        self.assertEqual(refused({"source": "github", "pr": 5}, {}), "source_unavailable")

    def test_the_pull_request_reader_reports_merged_state_and_failing_checks_from_two_github_calls(self):
        seen = []

        def opener(request, timeout=None):
            seen.append(request.full_url)

            class Reply(io.BytesIO):
                def __enter__(self):
                    return self

                def __exit__(self, *a):
                    return False

            if "/pulls/77" in request.full_url:
                return Reply(
                    json.dumps(
                        {
                            "title": "t",
                            "state": "closed",
                            "draft": False,
                            "merged_at": "2026-12-15T20:00:00Z",
                            "merge_commit_sha": "m" * 40,
                            "head": {"sha": SHA},
                            "base": {"ref": "main"},
                            "created_at": "2026-12-15T19:00:00Z",
                            "updated_at": "2026-12-15T20:00:00Z",
                        }
                    ).encode()
                )
            return Reply(
                json.dumps(
                    {
                        "check_runs": [
                            {"name": "lint", "status": "completed", "conclusion": "success"},
                            {"name": "tests", "status": "completed", "conclusion": "failure"},
                        ]
                    }
                ).encode()
            )

        got = S.github_pr_fetch(opener, token="t0k")(77)
        self.assertIn("state: merged", got["text"])
        self.assertIn("checks: failing (2 run(s), 1 failed, 0 not finished)", got["text"])
        self.assertIn("failed_check: tests", got["text"])
        self.assertEqual(got["commit"], SHA)
        self.assertTrue(all(u.startswith(f"https://api.github.com/repos/{S.REPO}/") for u in seen))

    def test_a_missing_path_is_unknown_source_and_a_server_error_is_source_unavailable(self):
        def failing(code):
            def opener(request, timeout):
                raise urllib.error.HTTPError(request.full_url, code, "x", {}, None)

            return opener

        for code, reason in ((404, "unknown_source"), (500, "source_unavailable")):
            with self.assertRaises(S.LookupError_) as raised:
                S.github_fetch(failing(code))("a.md", "main")
            self.assertEqual(raised.exception.reason, reason)


class GitHubFailureClasses(unittest.TestCase):
    """A transient GitHub failure is tried once more and a persistent one stays source_unavailable; every failed attempt logs only a fixed class, never a secret."""

    TOKEN = "secret-read-token"

    def reader(self, script):
        calls, lines = [], []

        class Reply:
            def __init__(self, body):
                self.body = body

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return json.dumps(self.body).encode()

        def opener(request, timeout):
            calls.append(request.full_url)
            step = script(len(calls), request.full_url)
            if isinstance(step, Exception):
                raise step
            return Reply(step)

        fetch = S.github_fetch(opener, token=self.TOKEN, sleep=lambda _s: None, log=lines.append)
        return fetch, calls, lines

    @staticmethod
    def ok_body(url):
        import base64

        if "/commits/main" in url:
            return {"sha": SHA}
        if "/commits?" in url:
            return [{"sha": LAST, "commit": {"committer": {"date": "2026-11-20T12:00:00Z"}}}]
        return {"type": "file", "encoding": "base64", "sha": BLOB, "content": base64.b64encode(b"hello").decode()}

    @staticmethod
    def http(code, **headers):
        return urllib.error.HTTPError("https://api.github.com/x", code, "x", headers, None)

    def test_a_transient_failure_is_retried_once_and_the_read_still_succeeds_with_the_same_revision(self):
        for first in (
            self.http(502),
            self.http(429),
            self.http(403, **{"Retry-After": "1"}),
            TimeoutError(),
            urllib.error.URLError("down"),
        ):
            self.assert_retried_then_ok(first)

    def assert_retried_then_ok(self, first):
        failed = []

        def script(_n, url):
            if not failed:
                failed.append(url)
                return first
            return self.ok_body(url)

        fetch, calls, lines = self.reader(script)
        got = fetch("docs/x.md", "main")
        self.assertEqual((got["commit"], got["blob"], got["text"]), (SHA, BLOB, "hello"))
        self.assertEqual(len(lines), 1)
        self.assertIn("retry=yes", lines[0])

    def test_a_failure_that_persists_is_source_unavailable_after_exactly_one_retry_and_logs_two_class_only_lines(self):
        fetch, calls, lines = self.reader(lambda n, url: self.http(503))
        with self.assertRaises(S.LookupError_) as raised:
            fetch("docs/x.md", "main")
        self.assertEqual(raised.exception.reason, "source_unavailable")
        self.assertEqual(len(calls), 2)
        self.assertEqual(
            lines,
            [
                "github_read_failed class=http_503 attempt=1 retry=yes",
                "github_read_failed class=http_503 attempt=2 retry=no",
            ],
        )

    def test_a_missing_file_a_plain_403_and_a_bad_request_are_never_retried(self):
        for error, reason in (
            (self.http(404), "unknown_source"),
            (self.http(403), "source_unavailable"),
            (self.http(401), "source_unavailable"),
        ):
            fetch, calls, lines = self.reader(lambda _n, _url, e=error: e)
            with self.assertRaises(S.LookupError_) as raised:
                fetch("docs/x.md", "main")
            self.assertEqual((raised.exception.reason, len(calls), len(lines)), (reason, 1, 1))
            self.assertIn("retry=no", lines[0])

    def test_the_log_never_carries_the_token_a_url_a_path_or_a_header(self):
        fetch, calls, lines = self.reader(lambda n, url: self.http(500, **{"Authorization": self.TOKEN}))
        with self.assertRaises(S.LookupError_):
            fetch("docs/secret-name.md", "main")
        text = " ".join(lines)
        for private in (self.TOKEN, "secret-name", "api.github.com", "Authorization", "http"[:0] + "https"):
            self.assertNotIn(private, text)
        self.assertTrue(all(line.startswith("github_read_failed class=") for line in lines))


def make_notion(fail=None):
    fake = SharedNotion()

    def get_page(self, page_id):
        self.calls.append(("GET", f"/pages/{page_id}"))
        if self.fail:
            raise S.NotionError(self.fail)
        return {
            "last_edited_time": "2026-11-20T12:00:00.000Z",
            "properties": {
                "Name": {"type": "title", "title": [{"plain_text": "Spec"}]},
                "Other": {"type": "rich_text", "rich_text": []},
            },
        }

    fake.handle('get_page', get_page)

    def call(self, method, path, body=None):
        self.calls.append((method, path))
        return {
            "results": [
                {"type": "paragraph", "paragraph": {"rich_text": [{"plain_text": "line one"}]}},
                {"type": "divider", "divider": {}},
                {"type": "heading_1", "heading_1": {"rich_text": [{"plain_text": "Head"}]}},
            ]
        }

    fake.handle('call', call)

    def query_data_source(self, source_id, body):
        self.calls.append(("QUERY", source_id))
        page = lambda r: {
            "properties": {
                "Agent ID": {"type": "rich_text", "rich_text": [{"plain_text": r["Agent ID"]}]},
                **{
                    k: (
                        {"type": "multi_select", "multi_select": [{"name": n} for n in json.loads(v)]}
                        if k == "Space"
                        else {"type": "select", "select": {"name": v}}
                    )
                    for k, v in r.items()
                    if k in ("Platform", "Record Type", "Space", "Discovery State", "Reachability")
                },
                **{
                    k: {"type": "rich_text", "rich_text": [{"plain_text": v}]}
                    for k, v in r.items()
                    if k
                    in (
                        "Agent",
                        "Host",
                        "Interface",
                        "Evidence",
                        "Identity Alias",
                        "Invocation Route",
                        "Permission Boundary",
                    )
                },
                "Last Checked": {"type": "date", "date": {"start": r["date:Last Checked:start"]}},
            }
        }
        return {"results": [page(r) for r in F.rows()[:3]] + [{"archived": True, "properties": {}}], "has_more": False}

    fake.handle('query_data_source', query_data_source)
    fake.calls, fake.fail = [], fail
    return fake


class LiveNotion(unittest.TestCase):
    def test_a_page_is_read_with_title_text_and_last_edited_time_using_reads_only(self):
        client = make_notion()
        out = S.read_source({"source": "notion", "page_id": PAGE}, {"notion": S.notion_fetch(client)}, NOW)
        self.assertEqual(
            (out["title"], out["content"], out["revision"]["last_edited_time"]),
            ("Spec", "line one\nHead", "2026-11-20T12:00:00+00:00"),
        )
        self.assertEqual(
            [c[0] for c in client.calls], ["GET", "GET", "GET"]
        )  # page, its blocks, page again (revision check)

    def test_a_404_is_unknown_source_and_any_other_failure_is_source_unavailable(self):
        for code, reason in (
            ("NOTION_HTTP_404", "unknown_source"),
            ("NOTION_HTTP_403", "source_unavailable"),
            ("NOTION_NETWORK", "source_unavailable"),
        ):
            self.assertEqual(
                refused({"source": "notion", "page_id": PAGE}, {"notion": S.notion_fetch(make_notion(fail=code))}),
                reason,
            )

    def test_directory_rows_become_native_rows_and_a_lookup_shows_the_directory_status(self):
        client = make_notion()
        rows = S.directory_rows(client, "00000000-0000-0000-0000-00000000010a")()
        self.assertEqual(len(rows), 3)  # the archived row is dropped
        self.assertEqual(rows[0]["Space"], ["Personal"])
        out = S.lookup_agent(
            {"agent_id": rows[0]["Agent ID"]}, lambda: rows, datetime(2026, 11, 16, 12, 0, tzinfo=D.CENTRAL)
        )
        self.assertEqual(
            (out["agent"]["agent_id"], out["status"], out["authorizes"]),
            (rows[0]["Agent ID"], "configured-untested", []),
        )
        self.assertEqual(client.calls, [("QUERY", "00000000-0000-0000-0000-00000000010a")])

    def test_wire_turns_notion_on_only_with_the_token_and_the_directory_only_with_its_source_id(self):
        state = {"fetchers": {}, "rows": None}
        S.wire({}, state)
        self.assertEqual((sorted(state["fetchers"]), state["rows"]), (["github", "github_pr"], None))
        state = {"fetchers": {}, "rows": None}
        S.wire({"NOTION_READONLY_TOKEN": "tok-synthetic-12345"}, state)
        self.assertEqual(
            (sorted(state["fetchers"]), state["rows"]), (["github", "github_pr", "notion", "resolve"], None)
        )  # resolve: a page the routing index names, through the same token
        state = {"fetchers": {}, "rows": None}
        S.wire(
            {
                "NOTION_READONLY_TOKEN": "tok-synthetic-12345",
                "LIFEOS_NOTION_AGENT_DIRECTORY_SOURCE": "00000000-0000-0000-0000-00000000010a",
            },
            state,
        )
        self.assertTrue(callable(state["rows"]))

    def test_the_module_has_no_write_route_to_notion(self):
        from pathlib import Path

        code = "\n".join(line.split("#")[0] for line in (Path(S.__file__)).read_text().splitlines())
        for word in ("update_page", "update_block", "create(", "PATCH", "DELETE", "\"PUT\"", "\"POST\""):
            self.assertNotIn(word, code, word)


class AgentLookup(unittest.TestCase):
    NOW = datetime(2026, 11, 16, 12, 0, tzinfo=D.CENTRAL)

    def look(self, **args):
        return S.lookup_agent(args, lambda: F.rows(), self.NOW)

    def test_a_lookup_shows_the_directory_status_class_and_never_upgrades_it(self):
        out = self.look(agent_id="bot_hermes_claude-hermes")
        self.assertEqual(
            (out["agent"]["agent_id"], out["status"], out["authorizes"]),
            ("bot_hermes_claude-hermes", "configured-untested", []),
        )
        self.assertNotEqual(out["status"], "routable-verified")  # no proof is ever supplied here
        for row in F.rows():
            try:
                self.assertNotEqual(self.look(agent_id=row["Agent ID"])["status"], "routable-verified", row["Agent ID"])
            except S.LookupError_:
                pass

    def test_refusals_carry_the_directorys_fixed_reasons(self):
        for args, reason in (
            ({"agent_id": "nobody_here"}, "unknown_agent"),
            ({"alias": "*"}, "broadcast_refused"),
            ({}, "bad_request"),
            ({"agent_id": "a", "alias": "b"}, "bad_request"),
        ):
            with self.assertRaises(S.LookupError_) as raised:
                self.look(**args)
            self.assertEqual(raised.exception.reason, reason, args)

    def test_an_unwired_directory_is_directory_unavailable_and_a_failing_one_too(self):
        for fetch in (None, lambda: 1 / 0):
            with self.assertRaises(S.LookupError_) as raised:
                S.lookup_agent({"agent_id": "bot_hermes_claude-hermes"}, fetch, self.NOW)
            self.assertEqual(raised.exception.reason, "directory_unavailable")


if __name__ == "__main__":
    unittest.main()


class PagedBlocks:
    """A Notion client serving block pages by cursor, nested children, a code block, a table and a child page."""

    def __init__(self, tree, edited=("2026-11-20T12:00:00.000Z",)):
        self.tree, self.edited, self.calls, self.pages = tree, list(edited), [], 0

    def get_page(self, page_id):
        self.pages += 1
        stamp = self.edited[min(self.pages - 1, len(self.edited) - 1)]
        return {"last_edited_time": stamp, "properties": {"Name": {"type": "title", "title": [{"plain_text": "Big"}]}}}

    def call(self, method, path, body=None):
        self.calls.append(path)
        parent, _, query = path.partition("/children?")
        parent = parent.rsplit("/", 1)[1]
        cursor = dict(p.split("=") for p in query.split("&")).get("start_cursor")
        pages = self.tree[parent]
        index = int(cursor) if cursor else 0
        more = index + 1 < len(pages)
        return {"results": pages[index], "has_more": more, "next_cursor": str(index + 1) if more else None}


def para(text, bid=None, children=False):
    return {
        "id": bid or "p",
        "type": "paragraph",
        "has_children": children,
        "paragraph": {"rich_text": [{"plain_text": text}]},
    }


class CompleteRetrieval(unittest.TestCase):
    """A page longer than one block page and one 4,000-character slice is read whole and reassembles exactly."""

    def big_tree(self):
        code = '{"a": 1,\n\n "b": [1, 2]}'
        return {
            PAGE.replace("-", ""): [
                [para("alpha " * 40, f"a{i}") for i in range(100)],  # a full first block page
                [
                    {
                        "id": "c",
                        "type": "code",
                        "has_children": False,
                        "code": {"language": "json", "rich_text": [{"plain_text": code}]},
                    },
                    para("parent", "n", children=True),
                    {"id": "kid", "type": "child_page", "has_children": True, "child_page": {"title": "Part 2"}},
                    {"id": "t", "type": "table", "has_children": True, "table": {}},
                ],
            ],
            "n": [[para("nested one", "n1")]],
            "t": [
                [
                    {
                        "id": "r1",
                        "type": "table_row",
                        "has_children": False,
                        "table_row": {"cells": [[{"plain_text": "h1"}], [{"plain_text": "h2"}]]},
                    }
                ]
            ],
            "kid": [[para("MUST NOT APPEAR", "x")]],
        }

    def read_all(self, client, size):
        fetch = S.notion_fetch(client)
        offset, parts, sha = 0, [], None
        while True:
            args = {"source": "notion", "page_id": PAGE, "offset": offset, "max_chars": size}
            if sha:
                args["expect_sha256"] = sha
            out = S.read_source(args, {"notion": fetch}, NOW)
            parts.append(out["content"])
            sha = out["content_sha256"]
            if not out["truncated"]:
                return "".join(parts), out
            offset = out["next_offset"]

    def test_every_block_page_and_nested_block_is_read_in_order_and_child_pages_are_markers(self):
        client = PagedBlocks(self.big_tree())
        text, last = self.read_all(client, 4000)
        lines = text.split("\n")
        self.assertEqual(lines[0], "alpha " * 40)
        self.assertEqual(len([x for x in lines if x.startswith("alpha")]), 100)
        tail = "\n".join(lines[100:])
        self.assertEqual(
            tail,
            '```json\n{"a": 1,\n\n "b": [1, 2]}\n```\nparent\nnested one\n[child_page kid Part 2]\nh1 | h2',
        )
        self.assertNotIn("MUST NOT APPEAR", text)
        self.assertEqual(last["total_chars"], len(text))
        self.assertGreater(len(text), 4 * S.MAX_TEXT)

    def test_pages_of_any_size_reassemble_to_the_same_bytes_and_hash(self):
        whole = self.read_all(PagedBlocks(self.big_tree()), S.MAX_PAGE)[0]
        for size in (1000, 4000, 7777):
            text, out = self.read_all(PagedBlocks(self.big_tree()), size)
            self.assertEqual(text, whole)
            self.assertEqual(out["content_sha256"], __import__("hashlib").sha256(whole.encode()).hexdigest())

    def test_continuation_pages_reuse_one_walk_instead_of_reading_the_page_again(self):
        client = PagedBlocks(self.big_tree())
        self.read_all(client, 1000)
        self.assertEqual(len(client.calls), 4)  # 2 block pages + nested + table, once; not once per slice

    def test_a_pinned_hash_that_no_longer_matches_is_revision_changed(self):
        fetch = S.notion_fetch(PagedBlocks(self.big_tree()))
        args = {"source": "notion", "page_id": PAGE, "expect_sha256": "0" * 64}
        self.assertEqual(refused(args, {"notion": fetch}), "revision_changed")

    def test_a_page_edited_while_it_is_read_is_revision_changed_not_a_mixed_text(self):
        client = PagedBlocks(self.big_tree(), edited=("2026-11-20T12:00:00.000Z", "2026-11-20T12:01:00.000Z"))
        self.assertEqual(
            refused({"source": "notion", "page_id": PAGE}, {"notion": S.notion_fetch(client)}), "revision_changed"
        )

    def test_more_pages_promised_without_a_cursor_or_past_the_bounds_is_incomplete_source(self):
        class NoCursor(PagedBlocks):
            def call(self, method, path, body=None):
                return {"results": [para("x")], "has_more": True, "next_cursor": None}

        self.assertEqual(
            refused({"source": "notion", "page_id": PAGE}, {"notion": S.notion_fetch(NoCursor({}))}),
            "incomplete_source",
        )
        deep = {
            PAGE.replace("-", ""): [[para("a", "d0", True)]],
            **{f"d{i}": [[para("a", f"d{i + 1}", True)]] for i in range(20)},
        }
        self.assertEqual(
            refused({"source": "notion", "page_id": PAGE}, {"notion": S.notion_fetch(PagedBlocks(deep))}),
            "incomplete_source",
        )

    def test_bad_paging_arguments_are_bad_request_and_the_secret_gate_covers_every_page(self):
        f = {"github": gh(text="x" * 9000)}
        for bad in (
            {"offset": -1},
            {"offset": 9000},
            {"offset": True},
            {"max_chars": 0},
            {"max_chars": S.MAX_PAGE + 1},
            {"expect_sha256": "zz"},
        ):
            self.assertEqual(refused({"source": "github", "path": "a.md", **bad}, f), "bad_request")
        late = gh(text="x" * 8000 + " api_key = sk-abcdefghijklmnopqrstuvwxyz")
        self.assertEqual(
            refused({"source": "github", "path": "a.md", "offset": 4000}, {"github": late}), "output_has_secret"
        )

    def test_no_default_read_changes_for_a_short_source(self):
        out = S.read_source({"source": "github", "path": "a.md"}, {"github": gh(text="short")}, NOW)
        self.assertEqual(
            (out["content"], out["truncated"], out["next_offset"], out["complete"]), ("short", False, None, True)
        )


class HistoricalAndAttachments(unittest.TestCase):
    """A pinned historical read of an old page, and native attachment ids in the text."""

    OLD = NOW - timedelta(days=700)  # past the one-year limit

    def old_page(self, text="old body"):
        return {"notion": lambda page: {"id": page, "title": "Old", "modified": self.OLD, "text": text}}

    def test_an_old_page_is_stale_without_a_pin_and_readable_with_its_exact_revision(self):
        args = {"source": "notion", "page_id": PAGE}
        self.assertEqual(refused({**args, "max_age_seconds": 31_536_000}, self.old_page()), "stale_source")
        out = S.read_source({**args, "as_of_revision": self.OLD.isoformat()}, self.old_page(), NOW)
        self.assertEqual((out["content"], out["freshness"], out["max_age_seconds"]), ("old body", "historical", None))
        self.assertEqual((out["pinned_revision"], out["age_seconds"] > 31_536_000), (self.OLD.isoformat(), True))
        z = self.OLD.strftime("%Y-%m-%dT%H:%M:%S.000Z")  # the form Notion prints
        self.assertEqual(S.read_source({**args, "as_of_revision": z}, self.old_page(), NOW)["freshness"], "historical")

    def test_a_pin_that_is_not_the_pages_revision_or_not_a_time_is_refused(self):
        args = {"source": "notion", "page_id": PAGE}
        other = (self.OLD + timedelta(minutes=1)).isoformat()
        self.assertEqual(refused({**args, "as_of_revision": other}, self.old_page()), "revision_changed")
        for bad in ("yesterday", "2026-11-22T00:00:00", 5):
            self.assertEqual(refused({**args, "as_of_revision": bad}, self.old_page()), "bad_request")
        gh_args = {"source": "github", "path": "a.md", "as_of_revision": self.OLD.isoformat()}
        self.assertEqual(refused(gh_args, {"github": gh()}), "bad_request")

    def test_a_pinned_read_keeps_paging_secret_and_hash_safeguards(self):
        args = {"source": "notion", "page_id": PAGE, "as_of_revision": self.OLD.isoformat()}
        out = S.read_source({**args, "max_chars": 3}, self.old_page("x" * 10), NOW)
        self.assertEqual((out["content"], out["next_offset"]), ("xxx", 3))
        self.assertEqual(refused({**args, "expect_sha256": "0" * 64}, self.old_page()), "revision_changed")
        self.assertEqual(refused(args, self.old_page("api_key = sk-abcdefghijklmnopqrstuvwxyz")), "output_has_secret")
        self.assertEqual(
            S.read_source({"source": "notion", "page_id": PAGE}, {"notion": nt()}, NOW)["freshness"], "fresh"
        )

    def test_a_historical_logical_read_skips_age_only_for_a_pinned_child(self):
        from tests.platform import test_reconstruction as T

        old = NOW - timedelta(days=700)
        c1, c2 = "part one", "part two"
        original = c1 + "\n\n" + c2
        body = f"intro\n[child_page {T.C1} One]\n[child_page {T.C2} Two]"

        def build(pin2):
            seg2 = {"type": "child", "page_id": T.C2, **({"revision": old.isoformat()} if pin2 else {})}
            seg1 = {"type": "child", "page_id": T.C1, "revision": old.isoformat()}
            master = body + "\n" + T.manifest_block(T.manifest_for(original, [seg1, seg2], serializer=S.SERIALIZER))
            texts = {T.R.page_key(T.MASTER): master, T.R.page_key(T.C1): c1, T.R.page_key(T.C2): c2}
            return {"notion": lambda key: {"id": key, "title": "T", "modified": old, "text": texts[key]}}

        args = {"source": "notion", "page_id": T.MASTER, "view": "logical", "as_of_revision": old.isoformat()}
        self.assertEqual(S.read_source(args, build(True), NOW)["content"], original)
        self.assertEqual(refused(args, build(False)), "stale_source")

    def page_with_media(self):
        class Media(PagedBlocks):
            pass

        tree = {
            PAGE.replace("-", ""): [
                [
                    para("before", "a"),
                    {
                        "id": "img-1",
                        "type": "image",
                        "has_children": False,
                        "image": {"type": "external", "external": {"url": "https://secret.example/x.png?sig=abc"}},
                    },
                    {
                        "id": "pdf-1",
                        "type": "file",
                        "has_children": False,
                        "file": {"type": "file", "file": {"url": "https://s3.example/y?X-Amz-Signature=zzz"}},
                    },
                    para("after", "b"),
                ]
            ]
        }
        return Media(tree)

    def test_block_ids_adds_native_ids_and_kinds_never_addresses_and_default_text_is_unchanged(self):
        client = self.page_with_media()
        fetch = S.notion_fetch(client)
        args = {"source": "notion", "page_id": PAGE}
        plain = S.read_source(args, {"notion": fetch}, NOW)
        self.assertEqual(plain["content"], "before\n[image]\n[file]\nafter")
        with_ids = S.read_source({**args, "block_ids": "true"}, {"notion": fetch}, NOW)
        self.assertEqual(with_ids["content"], "before\n[image img-1 external]\n[file pdf-1 file]\nafter")
        self.assertNotIn("secret.example", with_ids["content"] + plain["content"])
        self.assertNotIn("Signature", with_ids["content"])
        self.assertNotEqual(plain["content_sha256"], with_ids["content_sha256"])
        again = S.read_source(args, {"notion": fetch}, NOW)  # the plain text is not poisoned by the id read
        self.assertEqual(again["content_sha256"], plain["content_sha256"])

    def test_block_ids_arguments_are_checked_and_never_combined_with_the_logical_view(self):
        ok = {"notion": nt()}
        self.assertEqual(refused({"source": "notion", "page_id": PAGE, "block_ids": "yes"}, ok), "bad_request")
        self.assertEqual(
            refused({"source": "notion", "page_id": PAGE, "block_ids": "true", "view": "logical"}, ok), "bad_request"
        )
        self.assertEqual(
            S.read_source({"source": "notion", "page_id": PAGE, "block_ids": "false"}, ok, NOW)["content"], "spec body"
        )
