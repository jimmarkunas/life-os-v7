from tests.platform.test_graph_tools import *  # noqa: F403,F405
from tests.platform.test_followup_fetchers import *  # noqa: F403,F405


class EligibleOwner(unittest.TestCase):
    """check=eligible_owner: the graph finds candidates, the live grant file decides who may be routed, Concord's claims say who is free."""

    def setUp(self):
        window_assertion.forget_all()
        clock = window_assertion.clock
        window_assertion.clock = lambda: 1_800_000_000
        self.addCleanup(setattr, window_assertion, "clock", clock)
        prov = {
            "ws": "Personal",
            "evidence_at": "2026-11-30",
            "basis": "confirmed",
            "ref": "repo:lifeos/platform/mcp_access.json",
        }
        nodes = [{"kind": "Tool", "slug": "memory_recall"}, {"kind": "Workspace", "slug": "personal"}] + [
            {"kind": "Agent", "slug": a} for a in ("mac-claude-code", "codex", "ghost-agent")
        ]
        edges = [
            {"type": "USES", "src": f"Agent:{a}", "dst": "Tool:memory_recall", **prov}
            for a in ("mac-claude-code", "codex", "ghost-agent")
        ]
        self.client, self.store = Counting(), gi.MemoryStore()
        gi.apply(self.client, self.store, gt.NS_BUILD, nodes, edges, T0)

    def ask(self, caller="mac-claude-code", access=None, claims=None, attest=None, **over):
        st = {
            **state(self.client, self.store),
            "access": access or mcp_access.load(),
            "claims": claims,
            "attest": attest,
        }
        args = {
            "question": "Who can be routed memory recall?",
            "check": "eligible_owner",
            "entity": "Tool:memory_recall",
            "_client": caller,
            **over,
        }
        return gt.run("ask_sources", args, st)

    def test_grants_are_checked_live_and_an_agent_the_graph_lists_without_a_grant_is_not_eligible(self):
        out = self.ask()
        grants = {c["agent"]: c["grant"] for c in out["candidates"]}
        self.assertEqual(grants, {"codex": "live", "ghost-agent": "none", "mac-claude-code": "live"})
        self.assertEqual((out["eligible"], out["route"]), ([], []))  # a live grant alone is a candidate, never eligible
        self.assertEqual(
            (out["status"], out["claims"], out["skipped"]), ("DEGRADED", "unknown", {"claims": "unknown"})
        )  # the caller holds agent_status (Dec 2 2026), so claims are asked for; none are wired here
        raw = json.loads(mcp_access.FILE.read_text())
        raw["grants"] = [g for g in raw["grants"] if (g["principal"], g["tool"]) != ("mac-claude-code", "agent_status")]
        out = self.ask(access=mcp_access.load(json.dumps(raw)))
        self.assertEqual((out["claims"], out["skipped"]), ("denied", {"claims": "denied"}))  # no agent_status grant

    def test_a_write_grant_counts_as_holding_the_tool(self):
        """routing asks who holds the tool, not which verb: a dispatch tool is granted as a write"""
        self.assertTrue(
            gt._grant_live(
                mcp_access.load(), "claude-chat", "agent_dispatch", datetime(2026, 12, 1, tzinfo=timezone.utc)
            )
        )
        self.assertFalse(
            gt._grant_live(mcp_access.load(), "openclaw", "agent_dispatch", datetime(2026, 12, 1, tzinfo=timezone.utc))
        )

    def test_a_revoked_grant_removes_the_agent_even_though_the_graph_still_lists_it(self):
        doc = json.loads((ROOT / "lifeos/platform/mcp_access.json").read_text())
        for grant in doc["grants"]:
            if grant["principal"] == "codex" and grant["tool"] == "memory_recall":
                grant["revoked"] = True
        access = mcp_access.load(json.dumps(doc), (ROOT / "lifeos/platform/capability_catalog.json").read_text())
        free = {
            "agents": [{"agent": a, "claim": "", "online": True} for a in ("codex", "mac-claude-code", "ghost-agent")]
        }
        out = self.ask(access=access, claims=lambda a: free)
        self.assertEqual(out["eligible"], ["mac-claude-code"])
        self.assertEqual({c["agent"]: c["grant"] for c in out["candidates"]}["codex"], "none")

    def test_a_caller_with_the_claim_grant_gets_free_and_claimed_and_a_claimed_agent_is_not_routed(self):
        rows = {
            "agents": [
                {"agent": "codex", "claim": "LIFE-9 build", "online": True},
                {"agent": "mac-claude-code", "claim": "", "online": True},
            ]
        }
        out = self.ask(caller="claude", claims=lambda a: rows)
        claims = {c["agent"]: c["claim"] for c in out["candidates"]}
        self.assertEqual(claims, {"codex": "claimed", "ghost-agent": "unknown", "mac-claude-code": "free"})
        self.assertEqual(
            (out["eligible"], out["route"], out["status"], out["claims"]),
            (["mac-claude-code"], ["mac-claude-code"], "OK", "checked"),
        )

    def rows(self, **by):
        return {"agents": [{"agent": a, **v} for a, v in by.items()]}

    def test_only_a_live_grant_with_an_online_unclaimed_status_row_is_eligible_and_routed(self):
        free = {"claim": "", "online": True}
        cases = {
            "free": ({"codex": free, "mac-claude-code": free}, ["codex", "mac-claude-code"], "OK"),
            "busy": ({"codex": {**free, "claim": "x"}, "mac-claude-code": free}, ["mac-claude-code"], "OK"),
            "offline": ({"codex": {**free, "online": False}, "mac-claude-code": free}, ["mac-claude-code"], "OK"),
            "online not stated": ({"codex": {"claim": ""}, "mac-claude-code": free}, ["mac-claude-code"], "OK"),
            "everyone busy": (
                {"codex": {**free, "claim": "x"}, "mac-claude-code": {**free, "claim": "y"}},
                [],
                "UNKNOWN",
            ),
        }
        for name, (rows, eligible, status) in cases.items():
            out = self.ask(caller="claude", claims=lambda a, r=rows: self.rows(**r))
            self.assertEqual((out["eligible"], out["route"], out["status"]), (eligible, eligible, status), name)

    def test_a_missing_or_ambiguous_status_row_is_unknown_with_a_reason_never_eligible_never_ok(self):
        free = {"claim": "", "online": True}
        out = self.ask(caller="claude", claims=lambda a: self.rows(**{"mac-claude-code": free}))  # codex has no row
        claims = {c["agent"]: (c["claim"], c.get("reason")) for c in out["candidates"]}
        self.assertEqual(claims["codex"], ("unknown", "no_status_row_for_principal"))
        self.assertEqual(
            (out["eligible"], out["status"], out["skipped"]),
            (["mac-claude-code"], "DEGRADED", {"claims": "no_status_row_for_principal"}),
        )
        twice = {
            "agents": [{"agent": "codex", **free}, {"agent": "codex", **free}, {"agent": "mac-claude-code", **free}]
        }
        out = self.ask(caller="claude", claims=lambda a: twice)
        self.assertEqual({c["agent"]: c["claim"] for c in out["candidates"]}["codex"], "ambiguous")
        self.assertNotIn("codex", out["eligible"] + out["route"])

    def test_window_names_are_never_matched_to_principals_by_similarity(self):
        # the live status lists windows by their own names; a principal with only window rows is unknown, so nothing is routed
        windows = self.rows(**{"vsc-cc3": {"claim": "", "online": True}, "orca-cc1": {"claim": "", "online": True}})
        out = self.ask(caller="claude", claims=lambda a: windows)
        self.assertEqual((out["eligible"], out["route"], out["status"]), ([], [], "DEGRADED"))
        self.assertEqual({c["claim"] for c in out["candidates"] if c["grant"] == "live"}, {"unknown"})

    def test_a_denied_or_unreadable_claim_source_routes_nothing(self):
        raw = json.loads(mcp_access.FILE.read_text())
        raw["grants"] = [g for g in raw["grants"] if (g["principal"], g["tool"]) != ("mac-claude-code", "agent_status")]
        out = self.ask(access=mcp_access.load(json.dumps(raw)))
        self.assertEqual((out["eligible"], out["route"], out["status"], out["claims"]), ([], [], "DEGRADED", "denied"))

    def test_graph_relevance_is_not_a_grant_even_with_a_free_status_row(self):
        free = {"claim": "", "online": True}
        out = self.ask(
            caller="claude", claims=lambda a: self.rows(**{"ghost-agent": free, "codex": free, "mac-claude-code": free})
        )
        self.assertEqual({c["agent"]: c["grant"] for c in out["candidates"]}["ghost-agent"], "none")
        self.assertNotIn("ghost-agent", out["eligible"] + out["route"])

    # --- a window the Mac itself confirmed for the caller's credential (a signed claim, then the Mac's own process table) ---

    def sign_in(self, cred="mac-claude-code", pid=4242, n=1):
        token = f"lm1.{cred}." + "A" * 43
        message = {"jsonrpc": "2.0", "id": n, "method": "tools/call", "params": {"name": "buzz_read"}}
        claim = window_assertion.sign(
            token, cred, pid, "Fri_Dec_4_20:58:10_2026", 1_800_000_000, f"{pid + n:032x}", message
        )
        window_assertion.check(claim, token, cred, message)

    def mac(self, by_pid):
        """a fake Mac: {pid: window name and id}, or {pid: a refusal word}"""

        def attest(cred, pid, start):
            got = by_pid.get(pid, "no_window")
            if isinstance(got, str):
                return {"refused": got}
            return {
                "agent": got[0],
                "id": got[1],
                "surface": "vscode",
                "window_start": "Fri_Dec_4_20:00:00_2026",
                "concord": got[2] if len(got) > 2 else "-",
            }

        return attest

    def window_row(self, name="vsc-cc3", ident="61803", **over):
        return {"agent": name, "window": ident, "online": True, "ticket": "-", "state": "idle", "claim": "", **over}

    def test_a_verified_idle_window_with_no_claim_is_the_only_target_and_nothing_is_dispatched(self):
        self.sign_in()
        rows = {"agents": [self.window_row(), self.window_row("vsc-cc2", "63086", state="working")]}
        out = self.ask(caller="claude", claims=lambda a: rows, attest=self.mac({4242: ("vsc-cc3", "61803")}))
        self.assertEqual(out["targets"], [{"agent": "mac-claude-code", "window": "vsc-cc3", "id": "61803"}])
        self.assertEqual((out["eligible"], out["route"]), (["mac-claude-code"], ["vsc-cc3"]))
        mine = next(c for c in out["candidates"] if c["agent"] == "mac-claude-code")
        self.assertEqual((mine["claim"], mine["windows"][0]["state"]), ("free", "free"))
        self.assertNotIn("dispatch", json.dumps(out))  # the resolver reads; it never sends

    def test_a_shared_principal_counts_only_its_separately_verified_windows_and_never_another_windows_claim(self):
        self.sign_in(pid=4242)
        self.sign_in(pid=4343, n=2)
        rows = {
            "agents": [
                self.window_row("vsc-cc3", "61803", ticket="LIFE-9", state="working"),
                self.window_row("vsc-cc2", "63086"),
                self.window_row("vsc-cc1", "77440"),  # idle, but nobody verified it
            ]
        }
        attest = self.mac({4242: ("vsc-cc3", "61803"), 4343: ("vsc-cc2", "63086")})
        out = self.ask(caller="claude", claims=lambda a: rows, attest=attest)
        mine = next(c for c in out["candidates"] if c["agent"] == "mac-claude-code")
        self.assertEqual({w["window"]: w["state"] for w in mine["windows"]}, {"vsc-cc3": "busy", "vsc-cc2": "free"})
        self.assertEqual(
            out["route"], ["vsc-cc2"]
        )  # the busy window's claim is not the free window's, and vsc-cc1 is unverified

    def test_busy_offline_missing_or_ambiguous_windows_are_never_free(self):
        self.sign_in()
        attest = self.mac({4242: ("vsc-cc3", "61803")})
        cases = {
            "claimed": ([self.window_row(claim="LIFE-9 build")], "claimed"),
            "ticket": ([self.window_row(ticket="LIFE-9")], "claimed"),
            "working": ([self.window_row(state="working")], "claimed"),
            "offline": ([self.window_row(online=False)], "offline"),
            "no row": ([], "unknown"),
            "wrong id": (
                [self.window_row(ident="99999")],
                "unknown",
            ),  # a spoofed or reused name with another window id
            "two rows": ([self.window_row(), self.window_row()], "unknown"),
        }
        for name, (agents, claim) in cases.items():
            out = self.ask(caller="claude", claims=lambda a, r={"agents": agents}: r, attest=attest)
            mine = next(c for c in out["candidates"] if c["agent"] == "mac-claude-code")
            self.assertEqual((mine["claim"], out["route"], out["targets"]), (claim, [], []), name)

    def test_a_status_row_without_concords_claim_field_is_never_free_whatever_else_it_says(self):
        self.sign_in()
        attest = self.mac({4242: ("vsc-cc3", "61803")})
        mac_only = self.window_row()
        mac_only.pop("claim")  # what the Mac's own list gives for a window Concord does not list: no claim field at all
        for label, row in (
            ("omitted", mac_only),
            ("none", self.window_row(claim=None)),
            ("number", self.window_row(claim=0)),
            ("list", self.window_row(claim=[])),
        ):
            out = self.ask(caller="claude", claims=lambda a, r={"agents": [row]}: r, attest=attest)
            mine = next(c for c in out["candidates"] if c["agent"] == "mac-claude-code")
            self.assertEqual(
                (
                    mine["claim"],
                    mine.get("reason"),
                    mine["windows"][0]["state"],
                    out["route"],
                    out["targets"],
                    out["status"],
                ),
                ("unknown", "no_claim_evidence", "no_claim_evidence", [], [], "DEGRADED"),
                label,
            )
        out = self.ask(caller="claude", claims=lambda a: {"agents": [self.window_row()]}, attest=attest)
        self.assertEqual(out["route"], ["vsc-cc3"])  # with Concord's own empty claim it is free

    def test_the_real_status_shape_gives_a_claim_field_only_to_a_row_concord_itself_lists(self):
        from lifeos.platform import orchestrator

        class Mac:
            @staticmethod
            def sessions():
                row = {"surface": "vscode", "ticket": "-", "key": "-", "started": "x", "screen": "idle"}
                return {
                    "sessions": [{**row, "agent": "vsc-cc3", "id": "61803"}, {**row, "agent": "vsc-cc2", "id": "63086"}]
                }

        data = {"agents": [{"agent": "vsc-cc2", "id": "c-2", "online": False, "claim": ""}]}
        out = orchestrator._with_windows(data, {"_client": "mac-claude-code"}, {"mac": Mac})
        rows = {r["agent"]: r for r in out["agents"]}
        self.assertNotIn("claim", rows["vsc-cc3"])  # Mac only: no claim evidence of any kind
        self.assertEqual(rows["vsc-cc2"]["claim"], "")  # Concord's own empty claim survives the merge
        self.assertEqual(
            (
                gt._window_state("checked", out["agents"], "vsc-cc3", "61803"),
                gt._window_state("checked", out["agents"], "vsc-cc2", "63086"),
            ),
            ("no_claim_evidence", "free"),
        )

    # --- a window bound to its own per-session Concord agent id ---

    CID = "claude-code:1fa45d5b"

    def bound_rows(self, claim="", **mac):
        """a Mac-only live row for the window, and Concord's own id row for the id the window recorded"""
        live = self.window_row()
        live.pop("claim")
        live.update(mac)
        return {"agents": [live, {"agent": "", "id": self.CID, "online": True, "claim": claim, "last": ""}]}

    def test_a_window_bound_to_its_own_concord_id_is_free_only_when_concords_list_holds_nothing_for_that_id(self):
        self.sign_in()
        attest = self.mac({4242: ("vsc-cc3", "61803", self.CID)})
        out = self.ask(caller="claude", claims=lambda a: self.bound_rows(), attest=attest)
        self.assertEqual(out["targets"], [{"agent": "mac-claude-code", "window": "vsc-cc3", "id": "61803"}])
        self.assertEqual(
            (out["route"], out["status"]), (["vsc-cc3"], "DEGRADED")
        )  # the other principals remain unresolved, as they should
        for label, rows in (
            ("held", self.bound_rows(claim="LIFE-9")),
            ("ticketed", self.bound_rows(ticket="LIFE-9")),
            ("working", self.bound_rows(state="working")),
            ("offline", self.bound_rows(online=False)),
        ):
            out = self.ask(caller="claude", claims=lambda a, r=rows: r, attest=attest)
            self.assertEqual((out["route"], out["targets"]), ([], []), label)

    def test_an_idle_window_whose_concord_presence_expired_is_judged_by_the_registry_and_the_complete_active_list(self):
        self.sign_in()
        attest = self.mac({4242: ("vsc-cc3", "61803", self.CID)})
        live = self.bound_rows()["agents"][0]
        for label, registered, mac, want in (
            ("registered, holds nothing", [{"id": self.CID, "claim": ""}], {}, ("free", ["vsc-cc3"])),
            ("registered, holds a task", [{"id": self.CID, "claim": "LIFE-9"}], {}, ("claimed", [])),
            (
                "registered but the Mac says working",
                [{"id": self.CID, "claim": ""}],
                {"state": "working"},
                ("claimed", []),
            ),
            ("no active list, so no claim text", [{"id": self.CID}], {}, ("unknown", [])),
            ("never registered", [{"id": "codex:other", "claim": ""}], {}, ("unknown", [])),
            ("registered twice", [{"id": self.CID, "claim": ""}] * 2, {}, ("unknown", [])),
        ):
            rows = {"agents": [{**live, **mac}], "registered": registered}
            out = self.ask(caller="claude", claims=lambda a, r=rows: r, attest=attest)
            mine = next(c for c in out["candidates"] if c["agent"] == "mac-claude-code")
            self.assertEqual((mine["claim"], out["route"]), want, label)

    def test_the_concord_binding_is_never_guessed_missing_or_duplicate_ids_give_no_evidence(self):
        self.sign_in()
        for label, concord, rows in (
            ("not recorded", "-", self.bound_rows()),
            ("ambiguous", "ambiguous", self.bound_rows()),
            (
                "concord presence is away",
                self.CID,
                {"agents": [self.bound_rows()["agents"][0], {**self.bound_rows()["agents"][1], "online": False}]},
            ),
            ("no concord row for the id", self.CID, {"agents": [self.bound_rows()["agents"][0]]}),
            (
                "two concord rows",
                self.CID,
                {"agents": [*self.bound_rows()["agents"], {"agent": "", "id": self.CID, "claim": ""}]},
            ),
            (
                "no claim field on the id row",
                self.CID,
                {"agents": [self.bound_rows()["agents"][0], {"agent": "", "id": self.CID}]},
            ),
            (
                "the shared generic id",
                "-",
                {"agents": [self.bound_rows()["agents"][0], {"agent": "", "id": "codex", "claim": ""}]},
            ),
        ):
            out = self.ask(
                caller="claude", claims=lambda a, r=rows: r, attest=self.mac({4242: ("vsc-cc3", "61803", concord)})
            )
            mine = next(c for c in out["candidates"] if c["agent"] == "mac-claude-code")
            self.assertEqual(
                (mine["windows"][0]["state"], out["route"], out["targets"]), ("no_claim_evidence", [], []), label
            )

    def test_two_windows_of_one_principal_with_their_own_ids_are_judged_independently(self):
        self.sign_in(pid=4242)
        self.sign_in(pid=4343, n=2)
        other = "claude-code:2bb2bb22"
        rows = {
            "agents": [
                {**self.window_row("vsc-cc3", "61803"), "claim": None},
                {**self.window_row("vsc-cc2", "63086"), "claim": None},
                {"agent": "", "id": self.CID, "online": True, "claim": "LIFE-1150"},  # this window's id holds a task
                {"agent": "", "id": other, "online": True, "claim": ""},
            ]
        }
        for r in rows["agents"][:2]:
            r.pop("claim")
        attest = self.mac({4242: ("vsc-cc3", "61803", self.CID), 4343: ("vsc-cc2", "63086", other)})
        out = self.ask(caller="claude", claims=lambda a: rows, attest=attest)
        mine = next(c for c in out["candidates"] if c["agent"] == "mac-claude-code")
        self.assertEqual({w["window"]: w["state"] for w in mine["windows"]}, {"vsc-cc3": "busy", "vsc-cc2": "free"})
        self.assertEqual(out["route"], ["vsc-cc2"])

    def test_a_window_started_for_a_ticket_is_free_only_when_finished_and_its_concord_claim_is_empty(self):
        self.sign_in()
        attest = self.mac({4242: ("vsc-cc3", "61803", self.CID)})
        for label, mac, claim, want in (
            ("finished and no claim", {"ticket": "LIFE-9", "state": "finished"}, "", ["vsc-cc3"]),
            ("finished but Concord holds a task", {"ticket": "LIFE-9", "state": "finished"}, "LIFE-9", []),
            ("idle with a ticket may be mid-ticket", {"ticket": "LIFE-9", "state": "idle"}, "", []),
            ("still working", {"ticket": "LIFE-9", "state": "working"}, "", []),
            ("a ticketless window must be idle, not finished", {"ticket": "-", "state": "finished"}, "", []),
        ):
            out = self.ask(caller="claude", claims=lambda a, r=self.bound_rows(claim=claim, **mac): r, attest=attest)
            self.assertEqual(out["route"], want, label)

    def test_incomplete_or_failed_claim_evidence_is_not_free_for_a_verified_window_or_an_exact_name_row(self):
        self.sign_in()
        attest = self.mac({4242: ("vsc-cc3", "61803")})

        def failing(_a):
            raise OSError("concord down")

        out = self.ask(caller="claude", claims=failing, attest=attest)
        self.assertEqual((out["claims"], out["route"], out["targets"]), ("unknown", [], []))
        by_name = {
            "agents": [{"agent": "codex", "online": True, "ticket": "-"}]
        }  # an exact-name row with no claim field
        out = self.ask(caller="claude", claims=lambda a: by_name)
        codex = next(c for c in out["candidates"] if c["agent"] == "codex")
        self.assertEqual(
            (codex["claim"], codex["reason"], "codex" in out["route"]), ("unknown", "no_claim_evidence", False)
        )

    def test_an_unverified_session_is_unknown_with_the_macs_reason_and_is_never_eligible(self):
        for word in (
            "proxy_reused",
            "credential_mismatch",
            "no_window",
            "ambiguous_window",
            "proxy_gone",
            "attest_unavailable",
        ):
            window_assertion.forget_all()
            self.sign_in()  # a gone or reused client is forgotten once the Mac says so, so each word needs its own signed call
            out = self.ask(
                caller="claude", claims=lambda a: {"agents": [self.window_row()]}, attest=self.mac({4242: word})
            )
            mine = next(c for c in out["candidates"] if c["agent"] == "mac-claude-code")
            self.assertEqual(
                (mine["claim"], mine["reason"], out["route"], out["status"]),
                ("unknown", "session_unverified:" + word, [], "DEGRADED"),
                word,
            )

            def down(cred, pid, start):
                raise OSError("down")

        window_assertion.forget_all()
        self.sign_in()
        out = self.ask(caller="claude", claims=lambda a: {"agents": [self.window_row()]}, attest=down)
        self.assertEqual((out["route"], out["targets"]), ([], []))

    def test_a_window_verified_for_one_principal_never_counts_for_another_and_a_revoked_grant_removes_it(self):
        self.sign_in("mac-claude-code")
        rows = {"agents": [self.window_row()]}
        attest = self.mac({4242: ("vsc-cc3", "61803")})
        out = self.ask(caller="claude", claims=lambda a: rows, attest=attest)
        codex = next(c for c in out["candidates"] if c["agent"] == "codex")
        self.assertNotIn("windows", codex)  # no signed claim of its own
        self.assertEqual({t["agent"] for t in out["targets"]}, {"mac-claude-code"})
        doc = json.loads(mcp_access.FILE.read_text())
        for grant in doc["grants"]:
            if grant["principal"] == "mac-claude-code" and grant["tool"] == "memory_recall":
                grant["revoked"] = True
        access = mcp_access.load(json.dumps(doc), (ROOT / "lifeos/platform/capability_catalog.json").read_text())
        out = self.ask(caller="claude", access=access, claims=lambda a: rows, attest=attest)
        self.assertEqual((out["targets"], "mac-claude-code" in out["route"]), ([], False))

    def test_without_the_attest_path_or_a_claim_source_nothing_is_a_target_and_the_workspace_stays_personal(self):
        self.sign_in()
        rows = {"agents": [self.window_row()]}
        out = self.ask(caller="claude", claims=lambda a: rows)  # an older gateway wiring: no attest
        self.assertEqual((out["targets"], out["route"]), ([], []))
        out = self.ask(caller="claude", attest=self.mac({4242: ("vsc-cc3", "61803")}))  # no readable claims
        self.assertEqual((out["targets"], out["route"], out["claims"]), ([], [], "unknown"))
        with self.assertRaises(gt.GraphError):
            self.ask(caller="claude", workspace="Bytalos", claims=lambda a: rows)

    def test_an_unreadable_claim_source_is_unknown_never_free_and_bad_input_or_no_grant_is_refused(self):
        def down(_a):
            raise OSError("down")

        out = self.ask(caller="claude", claims=down)
        self.assertEqual((out["claims"], {c["claim"] for c in out["candidates"]}), ("unknown", {"unknown"}))
        with self.assertRaises(gt.GraphError):
            self.ask(entity="Agent:codex")
        self.assertEqual(self.ask(caller="nobody")["status"], "denied")


class Mapping(unittest.TestCase):
    def test_jira_rows_pass_the_normalizer(self):
        client = fake_jira(
            [
                {
                    "issues": [
                        {
                            "key": "LIFE-7",
                            "fields": {"summary": "Sample ticket", "updated": "2026-11-16T14:00:40.594-0600"},
                        }
                    ],
                    "isLast": True,
                }
            ]
        )
        out = delta("jira", client)
        self.assertEqual(
            (out.status, [(i["native_id"], i["link"], i["title"], i["observed_at"]) for i in out.items]),
            ("ok", [("LIFE-7", JIRA_BASE + "/browse/LIFE-7", "Sample ticket", "2026-11-16T20:00:40.594000+00:00")]),
        )
        self.assertEqual(client.calls[0][1][0], "/rest/api/3/search/jql")

    def test_jira_follows_the_page_token(self):
        client = fake_jira(
            [
                {
                    "issues": [{"key": "LIFE-1", "fields": {"updated": "2026-11-16T10:00:00.000+0000"}}],
                    "nextPageToken": "tok",
                    "isLast": False,
                },
                {"issues": [{"key": "LIFE-2", "fields": {"updated": "2026-11-16T11:00:00.000+0000"}}], "isLast": True},
            ]
        )
        rows = run("jira", client)
        self.assertEqual([r["key"] for r in rows], ["LIFE-1", "LIFE-2"])
        self.assertEqual(client.calls[1][1][1]["nextPageToken"], "tok")

    def test_calendar_rows_and_no_attendees_or_description(self):
        client = FakeCal(
            [
                {
                    "id": "ev1",
                    "htmlLink": "https://calendar.example.com/ev1",
                    "updated": "2026-11-16T15:00:00.000Z",
                    "summary": "Planning call",
                    "description": "private notes",
                    "attendees": [{"email": "x@example.com"}],
                }
            ]
        )
        out = delta("calendar", client)
        self.assertEqual((out.status, out.items[0]["native_id"], out.items[0]["title"]), ("ok", "ev1", "Planning call"))
        self.assertNotIn("attendees", repr(run("calendar", client)))
        self.assertNotIn("private notes", repr(run("calendar", client)))

    def test_gmail_uses_metadata_only(self):
        client = make_gmail(
            {
                "m1": {
                    "id": "m1",
                    "internalDate": "1794860000000",
                    "payload": {
                        "headers": [
                            {"name": "Subject", "value": "Sample subject"},
                            {"name": "From", "value": "a@example.com"},
                        ]
                    },
                }
            }
        )
        out = delta("gmail", client)
        self.assertEqual((out.status, out.items[0]["native_id"], out.items[0]["title"]), ("ok", "m1", "Sample subject"))
        self.assertTrue(out.items[0]["link"].startswith("https://mail.google.com/"))
        self.assertNotIn("a@example.com", repr(run("gmail", client)))

    def test_outlook_rows(self):
        client = FakeOutlook(
            [
                {
                    "id": "o1",
                    "webLink": "https://outlook.example.com/o1",
                    "receivedDateTime": "2026-11-16T16:00:00Z",
                    "subject": "Sample",
                }
            ]
        )
        out = delta("outlook", client)
        self.assertEqual((out.status, out.items[0]["native_id"], out.items[0]["title"]), ("ok", "o1", "Sample"))
        self.assertEqual(client.calls[0]["fields"], F.OUTLOOK_FIELDS)

    def test_todoist_rows(self):
        client = FakeTodoist(
            [
                {
                    "id": "t1",
                    "content": "Send the sample summary",
                    "updated_at": "2026-11-16T17:00:00Z",
                    "description": "private",
                }
            ]
        )
        out = delta("todoist", client)
        self.assertEqual(
            (out.status, out.items[0]["native_id"], out.items[0]["title"], out.items[0]["link"]),
            ("ok", "t1", "Send the sample summary", "https://app.todoist.com/app/task/t1"),
        )
        self.assertNotIn("private", repr(run("todoist", client)))

    def test_notion_and_interview_rows_cover_every_shared_page(self):
        client = make_notion(
            [
                page("22222222-2222-2222-2222-222222222222", "2026-11-16T13:00:00.000Z", "Page two"),
                page("11111111-1111-1111-1111-111111111111", "2026-11-16T12:00:00.000Z", "Page one"),
            ],
            size=1,
        )
        out = delta("notion", client)
        self.assertEqual((out.status, sorted(i["title"] for i in out.items)), ("ok", ["Page one", "Page two"]))
        self.assertEqual([(c[0], c[1]) for c in client.calls], [("POST", "/search")] * 2)
        self.assertEqual(client.calls[0][2]["sort"], {"direction": "descending", "timestamp": "last_edited_time"})
        out = delta(
            "interview_os",
            make_notion([page("33333333-3333-3333-3333-333333333333", "2026-11-16T14:00:00.000Z", "Interview page")]),
        )
        self.assertEqual((out.status, out.items[0]["title"]), ("ok", "Interview page"))

    def test_notion_skips_the_integrations_own_edits_and_looks_back_one_day_on_a_first_read(self):
        recent, old = (
            (NOW - timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
            (NOW - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
        )
        client = make_notion(
            [
                page("22222222-2222-2222-2222-222222222222", recent, "Mine", by="person-1"),
                page("33333333-3333-3333-3333-333333333333", recent, "Robot", by="bot-self"),
                page("11111111-1111-1111-1111-111111111111", old, "Two days old", by="person-1"),
            ]
        )
        self.assertEqual([r["title"] for r in run("notion", client)], ["Mine"])
        broken = make_notion([page("22222222-2222-2222-2222-222222222222", recent, "Robot", by="bot-self")])
        broken.call = lambda method, path, body=None: (
            (_ for _ in ()).throw(RuntimeError("no"))
            if method == "GET"
            else SharedNotion.call(broken, method, path, body)
        )
        self.assertEqual(
            [r["title"] for r in run("notion", broken)], ["Robot"]
        )  # an unreadable own id means nothing is skipped

    def test_notion_search_stops_at_the_checkpoint(self):
        client = make_notion(
            [
                page("22222222-2222-2222-2222-222222222222", "2026-11-16T20:30:00.000Z", "New"),
                page("11111111-1111-1111-1111-111111111111", "2026-11-16T10:00:00.000Z", "Old"),
                page("44444444-4444-4444-4444-444444444444", "2026-11-16T09:00:00.000Z", "Older"),
            ],
            size=1,
        )
        rows = run("notion", client, since=NOW - timedelta(hours=1))
        self.assertEqual([r["title"] for r in rows], ["New"])
        self.assertEqual(len(client.calls), 2)  # it did not page past the first older page

    def test_notion_search_is_row_capped_and_bounded(self):
        rows = [
            page(f"{i:08d}-0000-0000-0000-000000000000", "2026-11-16T20:30:00.000Z", "p") for i in range(F.MAX_ROWS + 5)
        ]
        self.assertEqual(len(run("notion", make_notion(rows, size=100))), F.MAX_ROWS + 1)
        endless = make_notion(
            [page("55555555-5555-5555-5555-555555555555", "2026-11-16T20:30:00.000Z", "p")] * (F.MAX_PAGES * 100 + 1),
            size=100,
        )
        self.assertEqual(len(run("notion", endless)), F.MAX_ROWS + 1) if F.MAX_ROWS < F.MAX_PAGES * 100 else None
