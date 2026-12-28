"""Connected search (step 56): find starting points, follow the links, check each fact at its source, answer with evidence.

Three ways are compared, set by GRAPH_SEARCH: `off` (the default: nothing here runs and today's answers are unchanged),
`graph` (starting points from the names the sources gave) and `vectors` (also from vector matches).

Every read goes through `graph_workspace_read.Reader`, so the workspace limit is settled before each search and graph
read. A vector search is one search per allowed workspace, with the limit inside the search, then merged. A
match is only a starting point, never evidence. A vector is kept apart from the records, in `<area>-vec`, with its model,
model version, source version, workspace, dates and state, never the words it was made from."""

import contextvars
import functools
import json
import math
import re
import threading
import time
import urllib.request
from datetime import date, timedelta

from lifeos.platform import clock
from lifeos.platform.graph import graph_aura, graph_index as gi, graph_workspace as gw, graph_workspace_read as gwr

WAYS = ("off", "graph", "vectors")
VECTOR_KINDS = frozenset(("Concept", "Experience", "Evidence", "Outcome", "Asset", "Decision", "Project", "Page"))  # G1
# These are the only user words that survive the approved workspace loader for a vector kind. Page titles are
# deliberately stored as `name`; source text, descriptions and statement fields stay behind. The remaining kinds
# persist only keys or constrained metadata, so they are approved kinds but have no vector text.
VECTOR_TEXT_FIELDS = {"Page": "name"}
MODEL, DIMENSIONS, OLLAMA = "nomic-embed-text", 768, "http://127.0.0.1:11434"  # the free service already on Oracle
DAYS_VALID, NEAR, MAX_STARTS, MAX_FACTS = 30, 10, 10, 10
FILTERED_FROM = (2026, 2)  # Neo4j's first general release of a filter inside a vector search
INDEX = "ws_vectors"


def way(value):
    value = (value or "").strip().lower()
    return value if value in WAYS else "off"


def vec_ns(ns):
    return f"{ns}-vec"


def loader_vector_text(record):
    """The approved kinds and the actual readable field retained by graph_workspace_sources."""
    if record.get("kind") not in VECTOR_KINDS:
        return ""
    field = VECTOR_TEXT_FIELDS.get(record.get("kind"))
    value = record.get(field) if field else None
    return value if isinstance(value, str) else ""


def filtered_supported(version):
    """`version` is what READ_VERSION returns, such as "2026.02.0" or "5.27-aura". Anything unclear is no."""
    found = re.match(r"(\d{4})\.(\d{1,2})", str(version))
    return bool(found) and (int(found[1]), int(found[2])) >= FILTERED_FROM


# ---------------------------------------------------------------------------------------------- statements

_OPTIONS = f"OPTIONS {{indexConfig: {{`vector.dimensions`: {DIMENSIONS}, `vector.similarity_function`: 'cosine'}}}}"
LABEL = {ws: f"WsVec{ws}" for ws in gw.WORKSPACES}
FILTERED_INDEX = (
    f"CYPHER 25 CREATE VECTOR INDEX {INDEX} IF NOT EXISTS FOR (v:WsVector) ON v.embedding "
    f"WITH [v.ns, v.ws, v.state] {_OPTIONS}"
)
WORKSPACE_INDEX = {
    ws: f"CREATE VECTOR INDEX {INDEX}_{ws.lower()} IF NOT EXISTS FOR (v:{label}) ON v.embedding {_OPTIONS}"
    for ws, label in LABEL.items()
}
# The record is read again, in the same statement: a match whose record is gone, hidden or changed since is not one.
_CURRENT = (
    "MATCH (n:WsRecord {ns:$records, id:v.record}) WHERE n.ws = $ws AND n.suppressed = false "
    "AND n.source_version = v.source_version AND v.model = $model AND v.model_version = $model_version "
    "AND v.expires > $today RETURN n.id AS id, v.ws AS ws, score ORDER BY score DESC, id"
)
NEAR_FILTERED = (
    f"CYPHER 25 MATCH (v:WsVector) SEARCH v IN (VECTOR INDEX {INDEX} FOR $vector "
    f"WHERE v.ns = $ns AND v.ws = $ws AND v.state = 'active' LIMIT {NEAR}) SCORE AS score " + _CURRENT
)
NEAR_PER_WORKSPACE = {
    ws: f"CALL db.index.vector.queryNodes('{INDEX}_{ws.lower()}', {NEAR}, $vector) YIELD node AS v, score "
    "WITH v, score WHERE v.ns = $ns AND v.ws = $ws AND v.state = 'active' " + _CURRENT
    for ws in gw.WORKSPACES
}

_ALLOWED = "{v}.ns = $ns AND {v}.ws IN $ws AND {v}.suppressed = false"
# Walk both bounded hops and hydrate their evidence in one network read. Each subquery applies the same namespace,
# workspace and suppression predicates as STEP/RECORDS/LINKS; the reader checks scope immediately before this read and
# validates every returned workspace. The per-hop cap and ordering match STEP.
TRAVERSE = (
    "WITH $vector_starts AS vector_starts "
    "CALL { WITH $words AS words MATCH (n:WsRecord) WHERE "
    + _ALLOWED.format(v="n")
    + " AND any(w IN words WHERE toLower(coalesce(n.name, '')) CONTAINS w) "
    "WITH n ORDER BY n.id LIMIT 10 RETURN collect(n.id) AS named } "
    "WITH reduce(starts = [], id IN vector_starts + named | "
    "CASE WHEN id IN starts THEN starts ELSE starts + id END)[0..10] AS starts "
    "CALL { WITH starts UNWIND starts AS sid "
    "MATCH (a:WsRecord)-[r]-(b:WsRecord) WHERE a.id = sid AND "
    + " AND ".join(_ALLOWED.format(v=v) for v in "abr")
    + " AND a.ws = r.ws AND b.ws = r.ws AND type(r) <> 'MAY_RELATE_TO' "
    "WITH a, r, b ORDER BY r.id, a.id LIMIT 500 "
    "RETURN collect({at:a.id, link:r.id, to:b.id}) AS first } "
    "WITH starts, first, reduce(edge = [], row IN first | "
    "CASE WHEN row.to IN starts OR row.to IN edge THEN edge ELSE edge + row.to END) AS frontier "
    "CALL { WITH frontier UNWIND frontier AS sid "
    "MATCH (a:WsRecord)-[r]-(b:WsRecord) WHERE a.id = sid AND "
    + " AND ".join(_ALLOWED.format(v=v) for v in "abr")
    + " AND a.ws = r.ws AND b.ws = r.ws AND type(r) <> 'MAY_RELATE_TO' "
    "WITH a, r, b ORDER BY r.id, a.id LIMIT 500 "
    "RETURN collect({at:a.id, link:r.id, to:b.id}) AS second } "
    "WITH starts, first, second, "
    "reduce(ids = starts, row IN first + second | "
    "CASE WHEN row.to IN ids THEN ids ELSE ids + row.to END) AS ids, "
    "reduce(links = [], row IN first + second | "
    "CASE WHEN row.link IN links THEN links ELSE links + row.link END) AS link_ids "
    "CALL { WITH ids, starts UNWIND ids AS rid MATCH (n:WsRecord) WHERE n.id = rid AND "
    + _ALLOWED.format(v="n")
    + " RETURN 'record' AS kind, properties(n) AS p, n.ws AS ws, starts AS selected_starts, "
    "null AS type, null AS src, null AS dst "
    "UNION ALL WITH link_ids, starts UNWIND link_ids AS lid "
    "MATCH (a:WsRecord)-[r]-(b:WsRecord) WHERE r.id = lid AND "
    + " AND ".join(_ALLOWED.format(v=v) for v in "abr")
    + " AND a.ws = r.ws AND b.ws = r.ws "
    "RETURN 'link' AS kind, properties(r) AS p, r.ws AS ws, starts AS selected_starts, "
    "type(r) AS type, a.id AS src, b.id AS dst } "
    "RETURN kind, p, ws, selected_starts, type, src, dst"
)

# the loader's side: what is stored, and how an old vector stops being searched (the vector goes, the node stays)
READ_VECTORS = (
    "MATCH (v:WsVector {ns:$ns}) RETURN v.record AS record, v.source_version AS source_version, v.model AS model, "
    "v.model_version AS model_version, v.expires AS expires, v.state AS state, v.ws AS ws"
)
WRITE_VECTOR = {
    ws: "UNWIND $rows AS row MERGE (v:WsVector {ns:$ns, record:row.record}) "
    f"REMOVE v:{':'.join(other for other in LABEL.values() if other != label)} "  # a record that moved keeps no old label
    f"SET v = row.p, v.ns = $ns, v.record = row.record, v:{label}"
    for ws, label in LABEL.items()
}
DROP_VECTOR = (
    "UNWIND $rows AS row MATCH (v:WsVector {ns:$ns, record:row.record}) REMOVE v.embedding SET v.state = 'removed'"
)

READS = frozenset({NEAR_FILTERED, *NEAR_PER_WORKSPACE.values(), TRAVERSE, gi.READ_VERSION})
SYNC = frozenset({READ_VECTORS, DROP_VECTOR, gw.LOAD_BUMP, *WRITE_VECTOR.values()})


class Driver(gwr.Driver):
    """The reader's transport with this module's reads added. It cannot write."""

    def __init__(self, uri, user, password, **kw):
        super().__init__(uri, user, password, **kw)
        self._allowed = self._allowed | READS


# ---------------------------------------------------------------------------------------------- embeddings


# The question vectors of one call, when the caller sets a dict: the rule pages and the memory check embed it once
QUERIES = contextvars.ContextVar("graph_queries", default=None)
# The one local model answers in turn. A question's own vector decides whether anything fits it, so it goes before the texts
# that are only put in order by theirs: with several questions at once it otherwise waited behind all of them.
_TURN, _QUESTIONS = threading.Condition(), [0]


class Embedder:
    """The local nomic-embed-text model. `version` is the digest Ollama reports for it, so a changed model is seen."""

    def __init__(self, opener=urllib.request.urlopen, timeout=3):
        self._opener, self._timeout, self._version = opener, timeout, None

    def _call(self, path, body=None):
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(OLLAMA + path, data, {"Content-Type": "application/json"})
        try:
            with self._opener(request, timeout=self._timeout) as reply:
                return json.loads(reply.read(1_000_000))
        except (OSError, ValueError):
            raise gi.Unserved("EMBEDDING_UNREACHABLE") from None

    @property
    def version(self):
        if self._version is None:
            models = self._call("/api/tags").get("models") or []
            found = [m.get("digest") for m in models if str(m.get("name", "")).split(":")[0] == MODEL]
            if not found or not found[0]:
                raise gi.Unserved("EMBEDDING_MODEL_MISSING")
            self._version = str(found[0])[:12]
        return self._version

    def __call__(self, text, query=False):
        held = QUERIES.get() if query else None
        if held is not None and text in held:
            return held[text]
        task = "search_query" if query else "search_document"  # the two prefixes the model was trained with
        with _TURN:
            if query:
                _QUESTIONS[0] += 1
            else:
                _TURN.wait_for(lambda: not _QUESTIONS[0], self._timeout)
        try:
            reply = self._call("/v1/embeddings", {"model": MODEL, "input": f"{task}: {text}"})
        finally:
            if query:
                with _TURN:
                    _QUESTIONS[0] -= 1
                    _TURN.notify_all()
        try:
            vector = [float(x) for x in reply["data"][0]["embedding"]]
        except (KeyError, IndexError, TypeError, ValueError):
            raise gi.Unserved("EMBEDDING_BAD_REPLY") from None
        if len(vector) != DIMENSIONS:
            raise gi.Unserved("EMBEDDING_BAD_REPLY")
        if held is not None:
            held[text] = vector
        return vector


class Near:
    """How close texts are in meaning to a question: a number from 0 to 1 for each, None for one that was not measured. All
    of it takes `seconds` at most, and a silent service gives only None. Vectors are kept in memory alone, never written."""

    KEPT = 500

    def __init__(self, embed=None):
        self._embed, self._held = embed or Embedder(timeout=2), {}

    def _vector(self, text, query):
        held = self._held.get((text, query))
        if held is None:
            vector = self._embed(text, query)
            size = math.hypot(*vector) or 1.0
            held = [x / size for x in vector]
            if len(self._held) >= self.KEPT:
                self._held.clear()
            self._held[text, query] = held
        return held

    def __call__(self, pairs, seconds):
        """`pairs`: (question, text), the most important first."""
        found, due = {}, time.monotonic() + seconds

        def work():
            for n, (question, text) in enumerate(pairs):
                if time.monotonic() >= due:
                    return
                try:
                    asked, said = self._vector(question, True), self._vector(text, False)
                except Exception:  # noqa: BLE001  silent or broken: what is not measured keeps its place
                    return
                found[n] = sum(a * b for a, b in zip(asked, said, strict=True))

        if pairs and seconds > 0:
            worker = threading.Thread(target=contextvars.copy_context().run, args=(work,), daemon=True)
            worker.start()
            worker.join(seconds)
        done = dict(found)
        return [done.get(n) for n in range(len(pairs))]


# ---------------------------------------------------------------------------------------------- the refresh


def sync(run, ns, records, text_of, embed, today):
    """Make the vectors of `ns` match `records` ({id: record}, hidden ones included) as read after a load. Old vectors are
    removed before anything is embedded, so a failed embedding never leaves one searchable. -> counts only."""
    area, version = vec_ns(ns), embed.version
    wanted = {i: n for i, n in records.items() if n["kind"] in VECTOR_KINDS and not n.get("suppressed") and text_of(n)}
    have = {r["record"]: r for r in run(READ_VECTORS, "READ", ns=area)}

    def current(i):
        row, node = have.get(i), wanted.get(i)
        return bool(row and node) and (
            (row["state"], row["ws"], row["source_version"], row["model"], row["model_version"])
            == ("active", node["ws"], node["source_version"], MODEL, version)
            and row["expires"] > today.isoformat()
        )

    stale = [{"record": i} for i, r in have.items() if r["state"] == "active" and not current(i)]
    missing = [i for i in wanted if not current(i)]
    if stale or missing:
        run(gw.LOAD_BUMP, "WRITE", ns=ns)  # no held answer outlives this
    if stale:
        run(DROP_VECTOR, "WRITE", ns=area, rows=stale)
    for ws in gw.WORKSPACES:
        rows = [
            {
                "record": i,
                "p": {
                    "ws": ws,
                    "embedding": embed(text_of(wanted[i])),
                    "model": MODEL,
                    "model_version": version,
                    "source_version": wanted[i]["source_version"],
                    "made": today.isoformat(),
                    "expires": (today + timedelta(days=DAYS_VALID)).isoformat(),
                    "state": "active",
                },
            }
            for i in missing
            if wanted[i]["ws"] == ws
        ]
        if rows:
            run(WRITE_VECTOR[ws], "WRITE", ns=area, rows=rows)
    if stale or missing:
        run(gw.LOAD_BUMP, "WRITE", ns=ns)
    return {"wanted": len(wanted), "embedded": len(missing), "removed": len(stale)}


# ---------------------------------------------------------------------------------------------- the question

_PLAIN = frozenset(
    "about and are did does for from had has have how its jim our tell the their them there these they was were what "
    "when where which who whom why with you your".split()
)


def words(question):
    return [w for w in dict.fromkeys(re.findall(r"[a-z0-9]{3,}", question.lower())) if w not in _PLAIN][:8]


class Search:
    """Check each returned row against the approved source table and versions in this authorized graph snapshot."""

    GONE = ""

    def __init__(self, way_, embed=None, filtered=False, today=None, check=None):
        self.way, self.embed, self.filtered, self.check = way(way_), embed, filtered, check
        self.today = today or clock.today_ct

    def answer(self, reader, question):
        """-> None when the switch is off, else {"way", "facts", "records", "not_checked", "left_out"}."""
        if self.way == "off":
            return None
        today = self.today()
        found = self._gather(reader, question, today)
        return self._checked(found, today, question)

    def near(self, reader, vector):
        """Record ids nearest to `vector`: one search per allowed workspace, the limit inside it, then merged."""

        def one(ws):
            if ws not in reader._scope()[1]:  # a grant may have ended since the loop began
                return []
            statement = NEAR_FILTERED if self.filtered else NEAR_PER_WORKSPACE[ws]
            return reader._run(
                statement,
                "READ",
                ns=vec_ns(reader._ns),
                records=reader._ns,
                ws=ws,
                vector=vector,
                model=MODEL,
                model_version=self.embed.version,
                today=self.today().isoformat(),
            )

        rows = reader.per_workspace(one)
        return [r["id"] for r in sorted(rows, key=lambda r: (-r["score"], r["id"]))]

    def _gather(self, reader, question, today):
        """Find starts, then walk and hydrate the bounded graph in one scope-checked read."""

        starts = []
        if self.way == "vectors":
            starts = [*self.near(reader, self.embed(question, query=True)), *starts]
        starts = list(dict.fromkeys(starts))[:MAX_STARTS]
        asked = words(question)
        _, scope = reader._scope()
        rows = reader._run(TRAVERSE, "READ", ns=reader._ns, ws=list(scope), words=asked, vector_starts=starts)
        if any(row.get("ws") not in scope for row in rows):
            raise gi.Failed("ROW_OUTSIDE_SCOPE")
        records = [{"p": row["p"]} for row in rows if row["kind"] == "record"]
        found_starts = rows[0]["selected_starts"] if rows else []
        links = [
            {"p": row["p"], "type": row["type"], "src": row["src"], "dst": row["dst"]}
            for row in rows
            if row["kind"] == "link"
        ]
        by_id = {r["p"]["id"]: r["p"] for r in records}
        ids = [*(i for i in found_starts if i in by_id), *(i for i in sorted(by_id) if i not in found_starts)]
        return {
            "records": [by_id[i] for i in ids if i in by_id],
            "links": [{**r["p"], "type": r["type"], "src": r["src"], "dst": r["dst"]} for r in links],
            "starts": found_starts,
        }

    def _checked(self, found, today, question=""):
        states = {}
        rows = [*found["records"], *found["links"]]

        def state(row):
            workspace, source = row.get("ws"), row.get("source")
            version = row.get("source_version")
            key = (workspace, source, version)
            if key not in states:
                approved = workspace in gw.WORKSPACES and gw.g2_approved(workspace, source)
                if self.check is None:
                    valid = approved and isinstance(version, str) and bool(version)
                else:  # test fixture checker; live wiring never supplies this
                    now = self.check(source)
                    valid = now is not None and now == version
                states[key] = "same" if valid else "unknown"
            return states[key]

        records = {n["id"]: n for n in found["records"]}
        current = {i: n for i, n in records.items() if state(n) == "same"}

        def label(i):
            return current[i].get("name") or i.split("/", 1)[1].split(":", 1)[0]

        def person(i):
            return current[i].get("kind") == "Person"

        def named_in_question(row):
            name = row.get("name")
            if not isinstance(name, str) or not name.strip():
                return False
            name_words = re.findall(r"[a-z0-9]+", name.casefold())
            question_words = re.findall(r"[a-z0-9]+", question.casefold())
            width = len(name_words)
            return bool(width) and any(question_words[n : n + width] == name_words for n in range(len(question_words)))

        def cite(row):
            return {"source": row["source"], "source_version": row["source_version"]}

        links = [
            e
            for e in found["links"]
            if e["src"] in current
            and e["dst"] in current
            and state(e) == "same"
            and (e["true_until"] == gw.UNKNOWN or date.fromisoformat(e["true_until"][:10]) >= today)
        ]
        shown_links = links[:MAX_FACTS]
        person_ids = {i for i, row in current.items() if person(i) and named_in_question(row)}
        person_ids.update(
            endpoint
            for edge in shown_links
            for endpoint in (edge["src"], edge["dst"])
            if endpoint in current and person(endpoint)
        )
        # A Person has no safe label without its name. Never fall back to a kind or identifier for one.
        person_ids = {i for i in person_ids if isinstance(current[i].get("name"), str) and current[i]["name"].strip()}
        shown_links = [
            edge
            for edge in shown_links
            if all(
                not (endpoint in current and person(endpoint)) or endpoint in person_ids
                for endpoint in (edge["src"], edge["dst"])
            )
        ]
        person_roles = {}
        for edge in shown_links:
            if edge["type"] != "CONTACT_FOR":
                continue
            if edge["src"] in person_ids and edge["dst"] in current and current[edge["dst"]].get("kind") == "Role":
                person_roles.setdefault(edge["src"], set()).add(label(edge["dst"]))
            if edge["dst"] in person_ids and edge["src"] in current and current[edge["src"]].get("kind") == "Role":
                person_roles.setdefault(edge["dst"], set()).add(label(edge["src"]))
        rows = [*records.values(), *found["links"]]
        return {
            "way": self.way,
            "facts": [
                {
                    "workspace": e["ws"],
                    "subject": label(e["src"]),
                    "link": e["type"],
                    "object": label(e["dst"]),
                    "from_id": e["src"],
                    "to_id": e["dst"],
                    "basis": e["basis"],
                    "true_from": e["true_from"],
                    "seen_on": e["seen_on"],
                    **cite(e),
                }
                for e in shown_links
            ],
            "records": [
                {
                    "id": i,
                    "workspace": current[i]["ws"],
                    "name": label(i),
                    **({"role": sorted(person_roles.get(i, ()))} if person(i) else {}),
                    **cite(current[i]),
                }
                for i in found["starts"]
                if i in current and (not person(i) or i in person_ids)
            ],
            "not_checked": sorted({r["source"] for r in rows if state(r) == "unknown"}),
            "left_out": sum(state(r) == "changed" for r in rows),
        }


# ---------------------------------------------------------------------------------------------- the gateway


@functools.lru_cache(maxsize=1)
def _made_up():
    nodes, links = gw.fixture()
    return {r["source"]: r["source_version"] for r in (*nodes, *links)}


def made_up_check(source):
    """Test-only checker for the marked fixture area; live wiring uses the G2 table above."""
    return _made_up().get(source)


def wire(environ, login, embed=None):
    """-> the gateway's connected search, or None: the switch is off, or the graph login is missing."""
    chosen = way(environ.get("GRAPH_SEARCH"))
    if chosen == "off" or not all(login):
        return None
    driver = gw.AuraArea(Driver(*login, timeout=5))
    search = Search(chosen, embed or (Embedder() if chosen == "vectors" else None))
    try:
        search.filtered = filtered_supported(driver.run(gi.READ_VERSION, "READ")[0]["version"])
    except Exception:  # noqa: BLE001  an unknown version uses the form that works on every version
        search.filtered = False
    return {"run": driver.run, "search": search}


def for_caller(wired, client_id, question, budget=None):
    """The `connected` part of an ask_sources answer for one signed-in caller. It never breaks the answer around it, and with
    a `budget` (seconds left to the whole answer) it runs in a worker and waits only that long: when the time is out the
    answer is "unavailable" and carries nothing else."""
    if not wired or not isinstance(client_id, str):
        return None
    if budget is None:
        return _for_caller(wired, client_id, question)
    box = {}
    context = contextvars.copy_context()
    worker = threading.Thread(
        target=context.run, args=(lambda: box.update(out=_for_caller(wired, client_id, question)),), daemon=True
    )
    if budget > 0:
        worker.start()
        worker.join(budget)
    return box.get("out") if "out" in box else {"way": wired["search"].way, "status": "DEADLINE_EXCEEDED"}


def _failure_code(error):
    """Return only a fixed, harmless code. Never forward a provider exception message or row content."""
    if isinstance(error, gi.Unserved):
        return "NO_LOAD" if error.args and error.args[0] == "NO_LOAD" else "GRAPH_ERROR"
    if isinstance(error, gi.Failed):
        return "GRAPH_ERROR"
    if isinstance(error, graph_aura.AuraHttpError):
        code = error.args[0] if error.args else ""
        return (
            code
            if code in {"AURA_UNREACHABLE", "AURA_REJECTED", "AURA_BAD_REPLY", "AURA_STATEMENT_REFUSED"}
            else "GRAPH_ERROR"
        )
    return "GRAPH_ERROR"


def _for_caller(wired, client_id, question):
    for facts in ({"credential": client_id}, {"oauth_client": client_id}):
        reader = gwr.Reader(wired["run"], gw.NS_REAL, "http", facts, want=("Personal", "Bytalos"))
        try:
            reader._scope()
        except gi.Refused as error:
            if str(error) == "READER_UNKNOWN":
                continue
            return {"way": wired["search"].way, "status": "denied"}
        except Exception:  # noqa: BLE001  an unreadable grant file is a no
            break
        try:
            result = wired["search"].answer(reader, question)
            empty = not result["facts"] and not result["records"]
            return {**result, "status": "NO_RESULTS" if empty else "OK"}
        except gi.Refused:
            return {"way": wired["search"].way, "status": "denied"}
        except Exception as error:  # noqa: BLE001  map to a fixed code, never expose a message or a value
            return {"way": wired["search"].way, "status": _failure_code(error)}
    return {"way": wired["search"].way, "status": "denied"}
