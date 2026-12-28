from tests.buzz.test_remote_mcp import *  # noqa: F403,F405


class Startup(unittest.TestCase):
    """Runs the unit's real ExecStart, parsed from the unit file, from the staged /opt layout (only lifeos/__init__.py,
    lifeos/buzz/*.py and the old-name.
    """

    UNIT = ROOT / "lifeos" / "edge" / "buzz" / "oracle" / "lifeos-buzz-mcp.service"

    def stage(self):
        stage = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, stage, True)
        (stage / "lifeos").mkdir()
        for f in [ROOT / "lifeos" / "__init__.py", *(ROOT / "lifeos").glob("buzz_*.py")]:
            shutil.copy(f, stage / "lifeos" / f.name)
        (stage / "lifeos" / "buzz").mkdir()
        for f in (ROOT / "lifeos" / "buzz").glob("*.py"):
            shutil.copy(f, stage / "lifeos" / "buzz" / f.name)
        shutil.copy(ROOT / "lifeos" / "buzz" / "gateway_ops.json", stage / "lifeos" / "buzz")
        return stage

    def exec_argv(self, flags=None):
        unit = self.UNIT.read_text()
        argv = shlex.split(next(l for l in unit.splitlines() if l.startswith("ExecStart="))[10:])
        self.assertEqual(argv[0], "/usr/bin/python3")
        return [sys.executable, *(argv[1:] if flags is None else flags)]

    def env(self, stage, **extra):
        return {"PATH": os.environ["PATH"], "PYTHONPATH": str(stage), "PYTHONDONTWRITEBYTECODE": "1", **extra}

    def test_unit_does_not_use_isolated_mode_and_keeps_sandboxing(self):
        unit = self.UNIT.read_text()
        self.assertNotIn(" -I ", unit.split("ExecStart=")[1].splitlines()[0])
        self.assertEqual(unit.count("LoadCredentialEncrypted="), 4)  # exactly the four identity slots
        for line in (
            "NoNewPrivileges=yes",
            "ProtectSystem=strict",
            "User=buzz-mcp",
            "LoadCredentialEncrypted=buzz_key_claude_life_os",
            "LoadCredentialEncrypted=buzz_key_chatgpt_bytalos",
            "Environment=PYTHONPATH=/opt/lifeos-buzz-mcp/current",
        ):
            self.assertIn(line, unit)

    def test_execstart_imports_from_the_staged_layout_without_secrets(self):
        stage = self.stage()
        other = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, other, True)
        done = subprocess.run(
            self.exec_argv(), cwd=other, env=self.env(stage), capture_output=True, text=True, timeout=30
        )
        self.assertEqual(done.returncode, 1)
        self.assertIn("config error", done.stderr)
        self.assertNotIn("ModuleNotFoundError", done.stderr)
        isolated = subprocess.run(
            [sys.executable, "-I", *self.exec_argv()[3:]],
            cwd=other,
            env=self.env(stage),
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertIn("ModuleNotFoundError", isolated.stderr)

    def test_staged_service_serves_loopback_discovery(self):
        stage = self.stage()
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        env = self.env(
            stage,
            BUZZ_MCP_PORT=str(port),
            BUZZ_MCP_PUBLIC_URL=BASE,
            BUZZ_OAUTH_ISSUER=ISS,
            BUZZ_OAUTH_JWKS_URL=ISS + "/jwks",
            BUZZ_OAUTH_CLIENTS="cid-one",
            BUZZ_OAUTH_USERS="user-claude:claude:life-os",
            BUZZ_URL_LIFE_OS=URLS["life-os"],
            BUZZ_KEY_CLAUDE_LIFE_OS=KEY_A.hex(),
        )
        proc = subprocess.Popen(
            self.exec_argv(),
            cwd=tempfile.gettempdir(),
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(proc.kill)
        self.addCleanup(proc.stderr.close)
        for _ in range(100):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/.well-known/oauth-protected-resource") as r:
                    self.assertEqual(json.load(r)["resource"], BASE + "/mcp")
                break
            except OSError:
                self.assertIsNone(proc.poll(), "service exited during startup")
                time.sleep(0.1)
        else:
            self.fail("service never answered")
        self.assertEqual(self.post_status(port), 401)
        proc.kill()
        self.assertNotIn(KEY_A.hex(), proc.stderr.read())

    @staticmethod
    def post_status(port):
        try:
            urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}/mcp", b"{}", method="POST"))
        except urllib.error.HTTPError as e:
            return e.code


class OracleShapes(Server):
    def test_scopes_may_carry_the_audience_prefix_oracle_adds_but_no_other_prefix(self):
        self.start()
        q = BASE + "/mcp"
        self.assertEqual(self.tool(token(scope=f"{q}buzz:read"), "buzz_list_channels", community="life-os")[0], 200)
        self.assertEqual(self.tool(token(scope=f"{q}buzz:write"), "buzz_post_message", **POST)[0], 200)
        for bad in ("https://evil.example/mcpbuzz:write", f"{q}x", "buzz:writer"):
            self.assertEqual(
                self.req(
                    "POST",
                    "/mcp",
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "tools/call",
                        "params": {"name": "buzz_post_message", "arguments": POST},
                    },
                    token(scope=bad),
                )[0],
                403,
            )
        self.assertEqual(len(self.fake.events), 1)  # only the properly scoped write went through

    def test_issuer_trailing_slash_is_equivalent_but_nothing_else(self):
        v = Verifier(
            "https://identity.example.test",
            BASE + "/mcp",
            CLIENTS,
            ISS + "/jwks",
            USERS,
            fetch=lambda u: JWKS,
            clock=lambda: NOW,
        )
        self.assertEqual(
            v.verify("Bearer " + token(iss="https://identity.example.test/"))["client"], "claude"
        )  # Oracle IAM issues iss with a trailing slash
        self.assertEqual(v.verify("Bearer " + token(iss="https://identity.example.test"))["client"], "claude")
        for bad in (
            "https://identity.example.test.evil",
            "https://identity.example.test//x",
            None,
            ["https://identity.example.test"],
            5,
        ):
            with self.assertRaises(AuthError):
                v.verify("Bearer " + token(iss=bad))

    def test_authorization_server_address_is_separate_from_the_issuer(self):
        env = {
            **Config.ENV,
            "BUZZ_OAUTH_ISSUER": "https://identity.example.test/",
            "BUZZ_OAUTH_AS_URL": "https://idcs-x.example.test/",
            "BUZZ_OAUTH_CLIENTS": "cid-oracle",
        }
        auth = buzz_mcp.from_env(env)[1]
        self.assertEqual(
            (auth.issuer, auth.as_url, auth.clients),
            ("https://identity.example.test", "https://idcs-x.example.test", frozenset({"cid-oracle"})),
        )
        self.assertEqual(buzz_mcp.from_env(Config.ENV)[1].as_url, ISS)
        with self.assertRaises(ValueError):
            buzz_mcp.from_env({**env, "BUZZ_OAUTH_AS_URL": "http://insecure.example.test"})


class Transport(Server):
    def test_streamable_http_shapes(self):
        self.start(origins=("https://claude.ai",))
        tok = token()
        self.assertEqual(self.req("POST", "/mcp", {"method": "notifications/initialized"}, tok)[0], 202)
        self.assertEqual(
            self.req("POST", "/mcp", {"jsonrpc": "2.0", "id": 5, "result": {}}, tok)[0], 202
        )  # a client's reply to a server request
        self.assertEqual(
            self.req("POST", "/mcp", {"id": 1, "method": "ping"}, tok, MCP_Protocol_Version="1999-01-01")[0], 400
        )
        self.assertEqual(
            self.req("POST", "/mcp", {"id": 1, "method": "ping"}, tok, MCP_Protocol_Version="2025-11-25")[0], 200
        )  # OpenAI's client sends the newer version on every call after the handshake it was answered
        self.assertEqual(self.req("POST", "/mcp", {"id": 1, "method": "ping"}, tok, Accept="text/html")[0], 400)
        self.assertEqual(
            self.req("POST", "/mcp", {"id": 1, "method": "ping"}, tok, Origin="https://evil.example")[0], 403
        )
        self.assertEqual(self.req("POST", "/mcp", {"id": 1, "method": "ping"}, tok, Origin="https://claude.ai")[0], 200)
        self.assertEqual(self.req("POST", "/mcp", b"not json", tok)[0], 400)
        self.assertEqual(self.req("POST", "/mcp", b"[1]", tok)[0], 400)
        self.assertEqual(self.req("POST", "/mcp", b"x" * (buzz_mcp.MAX_BODY + 1), tok)[0], 400)
        self.assertEqual(self.req("POST", "/other", {"id": 1}, tok)[0], 404)
        status, _, hdr = self.req("GET", "/mcp", tok=tok)
        self.assertEqual((status, hdr["Allow"]), (405, "POST"))
        self.assertEqual(
            self.rpc(tok, "initialize", {"protocolVersion": "2099-01-01"})[1]["result"]["protocolVersion"],
            buzz_mcp.PROTOCOL,
        )
        instructions = self.rpc(tok, "initialize", {"protocolVersion": buzz_mcp.PROTOCOL})[1]["result"]["instructions"]
        self.assertIn("memory_recall", instructions)
        self.assertIn("calendar_events", instructions)
        self.assertLess(len(instructions), 6000)

    def test_no_secret_is_logged_or_returned(self):
        self.start()
        tok = token(sub="user-chatgpt", scope="buzz:read buzz:write")
        self.fake.fail_query = True
        results = [
            self.tool(tok, "buzz_list_channels", community="life-os"),
            self.tool(tok, "buzz_post_message", **POST),
        ]
        blob = json.dumps([self.audit, results])
        for secret in (tok, tok.split(".")[2], *(k.hex() for k in KEYS.values()), POST["text"]):
            self.assertNotIn(secret, blob)


class Config(unittest.TestCase):
    FOUR = {
        f"BUZZ_KEY_{i}_{c}": KEYS[i.lower(), c.lower().replace("_", "-")].hex()
        for i in ("CLAUDE", "CHATGPT")
        for c in ("LIFE_OS", "BYTALOS")
    }
    ENV = {
        "BUZZ_MCP_PUBLIC_URL": BASE + "/",
        "BUZZ_OAUTH_ISSUER": ISS,
        "BUZZ_OAUTH_JWKS_URL": ISS + "/jwks",
        "BUZZ_OAUTH_CLIENTS": "cid-one",
        "BUZZ_OAUTH_USERS": "user-claude:claude:life-os+bytalos,user-chatgpt:chatgpt:life-os+bytalos,svc+x@example.com:chatgpt:life-os",
        "BUZZ_URL_LIFE_OS": URLS["life-os"] + "/",
        "BUZZ_URL_BYTALOS": URLS["bytalos"],
        **FOUR,
    }

    def test_from_env_builds_four_identities_defaults_to_no_writes_and_rejects_unsafe_config(self):
        relays, auth, base, origins = buzz_mcp.from_env(self.ENV)
        self.assertEqual(
            (
                {i: {c: nip98.pubkey(k) for c, k in r.keys.items()} for i, r in relays.items()},
                {r.writes.__len__() for r in relays.values()},
            ),
            (
                {
                    **{i: {c: nip98.pubkey(KEYS[i, c]) for c in ("life-os", "bytalos")} for i in ("claude", "chatgpt")},
                    "openclaw": {},
                    "claude-code": {},
                    "codex": {},
                },
                {0},
            ),
        )
        self.assertEqual(
            (base, origins, auth.audience, auth.clients), (BASE, (), BASE + "/mcp", frozenset({"cid-one"}))
        )
        self.assertEqual(auth.users["svc+x@example.com"], ("chatgpt", frozenset({"life-os"})))
        url_ids = buzz_mcp.from_env(
            {**self.ENV, "BUZZ_OAUTH_CLIENTS": "https://chatgpt.com/oauth/client.json, dcr-abc123"}
        )[1]
        self.assertEqual(
            url_ids.clients, frozenset({"https://chatgpt.com/oauth/client.json", "dcr-abc123"})
        )  # a client id may be a URL
        no_chatgpt = {k: v for k, v in self.ENV.items() if "CHATGPT_BYTALOS" not in k}
        self.assertEqual(
            {i: set(r.keys) for i, r in buzz_mcp.from_env(no_chatgpt)[0].items()},
            {
                "claude": {"life-os", "bytalos"},
                "chatgpt": {"life-os"},
                "openclaw": set(),
                "claude-code": set(),
                "codex": set(),
            },
        )
        bad = [
            {**self.ENV, "BUZZ_MCP_PUBLIC_URL": "http://edge.example.test"},
            {**self.ENV, "BUZZ_MCP_PUBLIC_URL": BASE + "/mcp"},
            {**self.ENV, "BUZZ_OAUTH_ISSUER": ""},
            {**self.ENV, "BUZZ_OAUTH_JWKS_URL": "http://x"},
            {**self.ENV, "BUZZ_OAUTH_USERS": "user-claude:admin:life-os"},
            {**self.ENV, "BUZZ_OAUTH_USERS": "user-claude:shared:life-os"},
            {**self.ENV, "BUZZ_OAUTH_USERS": ""},
            {**self.ENV, "BUZZ_OAUTH_USERS": "user-claude:claude:other"},
            {**self.ENV, "BUZZ_OAUTH_USERS": "user-claude"},
            {**self.ENV, "BUZZ_OAUTH_USERS": "user-claude:claude"},
            {**self.ENV, "BUZZ_OAUTH_CLIENTS": ""},
            {**self.ENV, "BUZZ_KEY_CLAUDE_LIFE_OS": "nothex"},
            {**self.ENV, "BUZZ_AUTH_TAG": "x"},
            {**self.ENV, "BUZZ_KEY_LIFE_OS": KEY_A.hex()},
            {
                **self.ENV,
                "BUZZ_KEY_CHATGPT_BYTALOS": self.FOUR["BUZZ_KEY_CLAUDE_BYTALOS"],
            },  # one key may not fill two identity slots
            {k: v for k, v in self.ENV.items() if not k.startswith("BUZZ_KEY_")},
        ]
        for env in bad:
            with self.assertRaises(ValueError) as c:
                buzz_mcp.from_env(env)
            self.assertNotIn("nothex", str(c.exception))
            self.assertNotIn(KEY_A.hex(), str(c.exception))

    def test_systemd_credentials_overlay_the_environment(self):
        import tempfile, pathlib

        with tempfile.TemporaryDirectory() as d:
            pathlib.Path(d, "buzz_key_chatgpt_bytalos").write_text(KEYS["chatgpt", "bytalos"].hex() + "\n")
            env = buzz_mcp.credentials({**self.ENV, "BUZZ_KEY_CHATGPT_BYTALOS": "", "CREDENTIALS_DIRECTORY": d})
        self.assertEqual(nip98.secret_from(env["BUZZ_KEY_CHATGPT_BYTALOS"]), KEYS["chatgpt", "bytalos"])
        self.assertEqual(buzz_mcp.credentials({"A": "1"}), {"A": "1"})


class FirstClassMemoryTools(Server):
    """`memory_recall` and the other memory operations as their own MCP tools: listed only to a caller granted them,
    run through the same gate as the `buzz_read` alias, and answered with the operation's own data."""

    SECRETS, access, tok = Credentials.SECRETS, Credentials.access, Credentials.tok

    def names(self, cid):
        status, out = self.rpc(self.tok(cid), "tools/list")
        self.assertEqual(status, 200)
        return [t["name"] for t in out["result"]["tools"]]

    def test_codex_lists_exactly_discovery_publish_the_alias_and_recall(self):
        self.start(access=self.access())
        self.assertEqual(
            sorted(self.names("codex")),
            [
                "buzz_capabilities",
                "buzz_publish",
                "buzz_read",
                "graph_see",
                "jim_context",
                "memory_ask",
                "memory_correct",
                "memory_recall",
                "memory_revoke",
                "memory_store",
                "todoist_projects",
                "todoist_tasks",
            ],
        )

    def test_each_client_lists_only_the_memory_tools_it_is_granted(self):
        self.start(access=self.access())
        jira = set(self.names("jira-capture"))
        self.assertLessEqual({"memory_revoke"}, jira)
        self.assertFalse({"memory_store", "memory_correct", "memory_recall"} & jira)
        for cid in ("mac-claude-code", "hermes-librarian"):
            self.assertLessEqual({"memory_recall", "memory_store"}, set(self.names(cid)), cid)

    def test_a_listed_memory_tool_carries_its_schema_and_hints(self):
        self.start(access=self.access())
        status, out = self.rpc(self.tok("codex"), "tools/list")
        recall = next(t for t in out["result"]["tools"] if t["name"] == "memory_recall")
        self.assertEqual(recall["inputSchema"]["properties"]["workspace"], {"type": "string", "enum": ["Personal"]})
        self.assertIn("query", recall["inputSchema"]["required"])
        self.assertTrue(recall["annotations"]["readOnlyHint"])

    def test_a_first_class_recall_reaches_the_gate_as_personal_and_its_reply_has_no_envelope(self):
        self.start(access=self.access())
        status, out = self.tool(self.tok("codex"), "memory_recall", workspace="Personal", query="probe", community="x")
        self.assertEqual(status, 200)
        self.assertNotIn("contract", out)
        self.assertNotIn(out.get("reason"), ("unknown_tenant", "no_grant"))
        allow = self.receipts[-2] if self.receipts[-1]["outcome"] != "allow" else self.receipts[-1]
        self.assertEqual((allow["tenant"], allow["principal_fp"]), ("personal", G.fingerprint("codex")))

    def test_another_workspace_and_an_ungranted_tool_are_refused_with_a_fixed_code(self):
        self.start(access=self.access())
        status, out = self.tool(self.tok("codex"), "memory_recall", workspace="Bytalos", query="probe")
        self.assertEqual((status, out["error"]), (200, "access_denied"))
        self.assertNotIn("contract", out)
        status, out = self.tool(
            self.tok("graph-refresh"), "memory_store", workspace="Personal", text="probe", source="x"
        )
        self.assertEqual((status, out["error"]), (200, "access_denied"))
        self.assertIn(out["reason"], ("no_grant", "catalog_unknown_capability"))  # refused before any source call
        self.assertNotIn("probe", json.dumps(out))

    def test_a_first_class_reply_always_carries_ok(self):
        self.start(access=self.access())
        status, out = self.tool(self.tok("codex"), "memory_recall", workspace="Personal", query="p")
        self.assertEqual(status, 200)
        self.assertIn(out["ok"], (True, False))

    def test_capabilities_and_tools_list_agree_and_no_memory_name_is_left_under_buzz_read(self):
        self.start(access=self.access())
        for cid in ("codex", "mac-claude-code", "hermes-librarian"):
            tok = self.tok(cid)
            listed = {t["name"] for t in self.rpc(tok, "tools/list")[1]["result"]["tools"]}
            data = self.tool(tok, "buzz_capabilities")[1]["data"]
            memory = {n for n in listed if n.startswith("memory_")}
            self.assertEqual(set(data["tools"]), memory, cid)
            self.assertTrue(memory, cid)
            self.assertFalse({n for n in data["read"] if n.startswith("memory_")}, cid)
            self.assertFalse([e for e in data["tools"].values() if "unavailable" in e])
        self.assertEqual(
            set(self.tool(self.tok("codex"), "buzz_capabilities")[1]["data"]["tools"]),
            {"memory_ask", "memory_correct", "memory_recall", "memory_revoke", "memory_store"},
        )

    def test_tools_list_is_audited_with_counts_only_and_first_class_calls_are_labelled(self):
        self.start(access=self.access())
        _, out = self.rpc(self.tok("codex"), "tools/list")
        line = next(r for r in self.audit if r.get("tool") == "tools/list")
        self.assertEqual((line["tools"], line["memory_tools"]), (len(out["result"]["tools"]), True))
        self.assertEqual(set(line) - {"client", "sub"}, {"tool", "tools", "memory_tools", "outcome"})
        self.tool(self.tok("codex"), "memory_recall", workspace="Personal", query="SECRET-QUERY")
        self.assertEqual(self.audit[-1]["path"], "first_class")
        self.tool(
            self.tok("codex"),
            "buzz_read",
            operation="memory_recall",
            arguments={"workspace": "Personal", "query": "SECRET-QUERY"},
        )
        self.assertEqual(self.audit[-1]["path"], "alias_resolved")
        self.assertNotIn("SECRET-QUERY", json.dumps(self.audit))
