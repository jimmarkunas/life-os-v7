"""In-memory retrieval over the current canonical Notion pages."""

from concurrent.futures import ThreadPoolExecutor, wait
import re
import threading
import time

from lifeos.platform import canon_pages
from lifeos.platform.graph import graph_connected

_CHILD = re.compile(r"^\[child_page ([0-9a-f-]{32,36}) (.+)\]$", re.I | re.M)
_LINK = re.compile(
    r"https?://(?:www\.)?(?:notion\.so|app\.notion\.com)/[^\s)\]]*?"
    r"([0-9a-f]{8}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{12})",
    re.I,
)
_HEADING = re.compile(r"^(#{1,6})\s+(.+)$")
_STOP = frozenset(
    "about after again all also and are did does for from had has have how its jim our tell than that the their them "
    "there these they this was were what when where which who whom why with you your".split()
)
_ROUTE = re.compile(
    r"canon|rule|decision|requirement|v8|people|correct|policy|develop|build|knowledge|scope|access", re.I
)
_OUTSIDE_WORKSPACE = re.compile(r"(?<![a-z0-9])(?:bytalos|tgp)(?![a-z0-9])", re.I)
_WORKSPACE_LABEL = re.compile(r"(?im)^\s*(?:workspace|area)\s*[:|]\s*(?:bytalos|tgp)\b")
_HISTORICAL = re.compile(r"\b(?:history|historical|archive|past|previous|superseded|retired|archived)\b", re.I)
_VALUE_GROUPS = (
    frozenset("monday tuesday wednesday thursday friday saturday sunday".split()),
    frozenset("january february march april may june july august september october november december".split()),
    frozenset(("local", "cloud")),
    frozenset(("online", "offline")),
    frozenset(("active", "inactive")),
    frozenset(("open", "closed")),
    frozenset(("public", "private")),
    frozenset(("personal", "business")),
    frozenset(("current", "previous")),
)
_HISTORY_STATE = re.compile(
    r"(?im)^\s*(?:status|state|lifecycle)\s*[:|]\s*(?:historical|superseded|retired|archived)\b"
)
_REQUIREMENT_TITLE = re.compile(r"\breq[-\s#:]?\d+\b|^\s*requirements?\b", re.I)
_NAMED_CANON_TITLE = re.compile(r"^\s*(?:v8\s+master|rules\s+corrections|people\s+check)\b", re.I)
_NOT_SOURCE = re.compile(r"test|question|baseline|data check", re.I)
_QUESTION_FIELD = re.compile(r"(?im)^\s*(?:q|question|prompt|query)\s*[:|]|\|\s*(?:q|question|prompt|query)\s*\|")
_ANSWER_FIELD = re.compile(
    r"(?im)^\s*(?:a|answer|expected(?: answer| evidence)?|correct(?: answer)?|response|result|score)\s*[:|]"
    r"|\|\s*(?:a|answer|expected answer|correct answer|scoring rule|expected evidence|response|result|score)\s*\|"
)
_TEST_TABLE_QUESTION = re.compile(r"\b(?:q|question|prompt|query|input|task)\b", re.I)
_TEST_TABLE_ANSWER = re.compile(
    r"\b(?:a|answer|expected|correct|response|output|result|score|evaluation|evidence)\b", re.I
)
_NEGATIVE = frozenset(("not", "never", "cannot", "without", "prohibited", "forbidden", "denied"))
_POSITIVE = frozenset(("must", "require", "required", "always", "allow", "allowed", "may", "should", "can"))
_NUMBERED = re.compile(r"\b\d+(?:\.\d+)?\s*(?:days?|weeks?|months?|years?|hours?|minutes?)?\b", re.I)
_MAX_PAGES, _MAX_PASSAGES, _MAX_DEPTH = 80, 1400, 3


def _words(text):
    return [w for w in re.findall(r"[a-z0-9]{3,}", str(text).casefold()) if w not in _STOP]


def _test_artifact(title, text):
    if _NOT_SOURCE.search(title):
        return True
    question = _QUESTION_FIELD.search(text) or re.search(r"(?m)^\s*\d+[.)]\s+.{12,}\?\s*$", text)
    answer = _ANSWER_FIELD.search(text) or re.search(r"(?m)^\s*(?:answer|expected|score)\s*[:|]", text, re.I)
    for line in text.splitlines():
        if "|" not in line:
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        joined = " ".join(cells)
        if _TEST_TABLE_QUESTION.search(joined) and _TEST_TABLE_ANSWER.search(joined):
            return True
    return bool(question and answer)


def _historical_page(page):
    title = str(page.get("title") or "")
    top = page.get("top") if isinstance(page.get("top"), list) else []
    leading_callout = "\n".join(
        "\n".join(block.get("lines") or []) for block in top if str(block.get("type") or "") == "callout"
    )
    leading = str(page.get("text") or "")[:1000]
    return bool(_HISTORICAL.search(title) or _HISTORICAL.search(leading_callout) or _HISTORY_STATE.search(leading))


def _outside_workspace(route_key="", role="", title="", text=""):
    return bool(
        _OUTSIDE_WORKSPACE.search(str(route_key))
        or _OUTSIDE_WORKSPACE.search(str(role))
        or _OUTSIDE_WORKSPACE.search(str(title))
        or _WORKSPACE_LABEL.search(str(text))
    )


def _allowed_link_page(title):
    title = str(title or "")
    return bool(_REQUIREMENT_TITLE.search(title) or _NAMED_CANON_TITLE.search(title))


def _historical_passage(section, body):
    return bool(_HISTORICAL.search(str(section)) or _HISTORY_STATE.search(str(body)))


def _page_links(page):
    top = page.get("top")
    if not isinstance(top, list):
        text = str(page.get("text") or "")
        return [match.group(1) for match in _CHILD.finditer(text)] + [match.group(1) for match in _LINK.finditer(text)]
    section, section_stack, refs = "", [], []
    for block in top:
        kind = str(block.get("type") or "")
        body = "\n".join(block.get("lines") or [])
        if kind in ("heading_1", "heading_2", "heading_3"):
            level = int(kind[-1])
            section_stack = section_stack[: level - 1] + [body]
            section = " / ".join(section_stack)
        if _HISTORICAL.search(section) or _historical_passage(section, body):
            continue
        refs.extend(match.group(1) for match in _CHILD.finditer(body))
        refs.extend(match.group(1) for match in _LINK.finditer(body))
    return refs


def _split(text):
    """Keep headings and table rows as self-contained evidence passages."""
    out, section, section_stack, buf = [], "", [], []

    def flush():
        body = "\n".join(buf).strip()
        if body and not _historical_passage(section, body):
            out.append((section, body))
        buf.clear()

    for line in text.splitlines():
        heading = _HEADING.match(line.strip())
        if heading:
            flush()
            level = len(heading.group(1))
            section_stack = section_stack[: level - 1] + [heading.group(2).strip()]
            section = " / ".join(section_stack)
            continue
        if line.lstrip().startswith("|"):
            flush()
            if (
                line.strip()
                and not re.fullmatch(r"\|[\s|:-]+\|?", line.strip())
                and not _historical_passage(section, line)
            ):
                out.append((section, line.strip()))
        elif not line.strip():
            flush()
        else:
            buf.append(line)
    flush()
    return out


def _page_passages(page):
    blocks = page.get("top")
    if not isinstance(blocks, list):
        return _split(page.get("text") or "")
    out, section, section_stack, buf = [], "", [], []

    def flush():
        body = "\n".join(buf).strip()
        if body and not _historical_passage(section, body):
            out.append((section, body))
        buf.clear()

    for block in blocks:
        kind = str(block.get("type") or "")
        body = "\n".join(block.get("lines") or []).strip()
        if kind in ("heading_1", "heading_2", "heading_3"):
            flush()
            level = int(kind[-1])
            section_stack = section_stack[: level - 1] + [body]
            section = " / ".join(section_stack)
        elif kind == "table_row":
            flush()
            if body and not _historical_passage(section, body):
                out.append((section, body))
        elif kind not in ("child_page", "child_database"):
            buf.extend(line for line in body.splitlines() if line)
    flush()
    return out


def _cosine(left, right):
    if not left or len(left) != len(right):
        return 0.0
    dot = sum(a * b for a, b in zip(left, right))
    la, lb = sum(a * a for a in left) ** 0.5, sum(b * b for b in right) ** 0.5
    return dot / (la * lb) if la and lb else 0.0


def provider(search, question, note):
    got = search.search(question, note.get("permitted")) if hasattr(search, "start_warm") else search.search(question)
    note["canon_warm"] = search.consume_warm_request() if hasattr(search, "consume_warm_request") else False
    if isinstance(got, dict) and got.get("loading"):
        note["canon_loading"] = True
        return None
    if got:
        note["canon_partial"] = bool(got.get("partial"))
        if got["facts"]:
            note["canon_text"] = [f["value"] for f in got["facts"]]
        else:
            note["canon_no_match"] = True
    return got


def untargeted(natural, target, vague):
    return natural and not target and not vague


def include_notion(wanted, natural, target, vague):
    if untargeted(natural, target, vague):
        wanted.add("notion")
    return wanted


def provider_map(order, canon_query, question, state, args, now, note, fallback):
    return {
        source: (lambda _q, source=source: provider(state["canon_search"], question, note))
        if source == "notion" and canon_query
        else (lambda _q, source=source: fallback(source, args, state, now))
        for source in order
    }


def canonical_memory_wins(result, canon_texts):
    """Let a matching canon passage own overlapping recalled claims."""
    if not canon_texts or "notion" not in result["used"]:
        return result
    kept, conflicts = [], []
    for fact in result["facts"]:
        text = f"{fact.get('subject', '')} {fact.get('value', '')}"
        words = set(_words(text))
        matches = []
        for canonical in canon_texts:
            terms = set(_words(canonical))
            if len(terms & words) >= 2:
                c_numbers = set(_NUMBERED.findall(canonical))
                m_numbers = set(_NUMBERED.findall(str(fact.get("value", ""))))
                c_stance, m_stance = _stance(terms), _stance(words)
                c_values = set(_words(canonical))
                m_values = set(_words(str(fact.get("value", ""))))
                slot_differs = _value_slot_differs(c_values, m_values)
                differs = (
                    (c_stance and m_stance and c_stance != m_stance)
                    or (c_numbers and m_numbers and c_numbers != m_numbers)
                    or slot_differs
                )
                matches.append(bool(differs))
        if fact.get("source") == "honcho" and matches:
            # Canon owns an overlapping claim; only call it a conflict when the
            # recalled value actually disagrees with the current passage.
            if any(matches):
                conflicts.append(fact)
            else:
                kept.append(fact)
        else:
            kept.append(fact)
    if conflicts:
        result["facts"] = kept
        result["conflicts"].extend(
            {"subject": fact["subject"], "derived_source": "honcho", "canonical_source": "notion"} for fact in conflicts
        )
    elif len(kept) != len(result["facts"]):
        result["facts"] = kept
    return result


def _stance(tokens):
    if _NEGATIVE & tokens:
        return "negative"
    return "positive" if _POSITIVE & tokens else None


def _value_slot_differs(left, right):
    return any((left & group) and (right & group) and (left & group) != (right & group) for group in _VALUE_GROUPS)


class CanonSearch:
    """Route-selected canonical pages, refreshed in memory when Notion revisions change."""

    def __init__(self, environ, fetch, embed=None):
        self.environ, self.fetch = environ, fetch
        self.embed = embed or graph_connected.Embedder()
        self._lock = threading.RLock()
        self._refresh_lock = threading.Lock()
        self._pages, self._passages = {}, []
        self._warming = False
        self._warm_done = threading.Event()
        self._warm_done.set()
        self._grant_ready = threading.Event()
        self._warm_authorizer = None
        self._semantic_available = None
        self._warm_partial = False
        self._last_warm = float("-inf")
        self._warm_requested = False

    def consume_warm_request(self):
        with self._lock:
            requested, self._warm_requested = self._warm_requested, False
            return requested

    def _discover(self, permitted):
        def check():
            if permitted and not permitted():
                raise PermissionError("source_read_denied")

        check()
        _, fetch, index, _ = canon_pages._current_index(self.environ)
        check()
        roots = set()
        incomplete = False
        for route in index.get("routes", []):
            if not isinstance(route, dict) or not _ROUTE.search(str(route.get("key", ""))):
                continue
            if _outside_workspace(route_key=route.get("key", "")) or _HISTORICAL.search(str(route.get("key", ""))):
                continue
            try:
                check()
                resolved = canon_pages.resolve_page("route:" + str(route.get("key", "")), self.environ)
                check()
            except canon_pages.CanonReadError:
                incomplete = True
                continue
            if resolved.get("source") == "notion":
                roots.add(resolved["page_id"])
        for role in index.get("role_pages", []):
            if isinstance(role, dict) and _ROUTE.search(str(role.get("role", ""))):
                if _outside_workspace(role=role.get("role", "")) or _HISTORICAL.search(str(role.get("role", ""))):
                    continue
                try:
                    check()
                    resolved = canon_pages.resolve_page("role:" + str(role.get("role", "")), self.environ)
                    check()
                except canon_pages.CanonReadError:
                    incomplete = True
                    continue
                if resolved.get("source") == "notion":
                    roots.add(resolved["page_id"])
        # Bootstrap routes are the only roots. Follow only linked requirement/rule pages from them;
        # arbitrary Notion search results are not eligible sources.
        approved_roots = set(roots)
        todo, seen, pages = [(key, 0) for key in roots], set(), {}
        while todo and len(seen) < _MAX_PAGES:
            page_id, depth = todo.pop(0)
            page_id = page_id.replace("-", "").lower()
            if page_id in seen:
                continue
            seen.add(page_id)
            try:
                check()
                got = fetch(page_id)
                check()
            except Exception:  # noqa: BLE001  one unreadable page cannot empty other sources
                incomplete = True
                continue
            title, text = str(got.get("title") or ""), str(got.get("text") or "")
            if page_id not in approved_roots and not _allowed_link_page(title):
                continue
            if _outside_workspace(title=title, text=text) or _historical_page(got):
                continue
            if _test_artifact(title, text):
                continue
            pages[page_id] = got
            if depth >= _MAX_DEPTH:
                incomplete = incomplete or bool(_page_links(got))
                continue
            for page_ref in _page_links(got):
                todo.append((page_ref, depth + 1))
        incomplete = incomplete or bool(todo)
        return pages, incomplete

    def warm(self, permitted=None):
        """Refresh the process-local corpus; safe to call at startup or after a question."""
        if not self._refresh_lock.acquire(blocking=False):
            return
        try:
            if time.monotonic() - self._last_warm < 30:
                return
            pages, incomplete = self._discover(permitted)
            passages = []
            with self._lock:
                old_vectors = {
                    (row["page_id"], row["revision"], row["section"], row["text"]): row.get("vector")
                    for row in self._passages
                    if row.get("vector")
                }
            semantic_available = self._semantic_available is not False
            capped = False
            for page_id, page in pages.items():
                for section, body in _page_passages(page):
                    if len(passages) >= _MAX_PASSAGES:
                        incomplete = True
                        capped = True
                        break
                    row = {
                        "page_id": page_id,
                        "title": page.get("title") or "Canonical page",
                        "revision": page["modified"].isoformat(),
                        "section": section,
                        "text": body[:5000],
                        "terms": set(_words(section + " " + body)),
                    }
                    prior = old_vectors.get((page_id, row["revision"], section, row["text"]))
                    if prior:
                        row["vector"] = prior
                    elif semantic_available:
                        try:
                            row["vector"] = self.embed(" ".join((row["title"], section, body[:5000])))
                        except Exception:  # noqa: BLE001  lexical ranking remains available
                            semantic_available = False
                            row["vector"] = None
                    else:
                        row["vector"] = None
                    passages.append(row)
                if capped:
                    break
            with self._lock:
                self._pages, self._passages = pages, passages
                self._warm_partial = incomplete
                self._semantic_available = semantic_available
                self._last_warm = time.monotonic()
        finally:
            self._refresh_lock.release()

    def start_warm(self, permitted=None, wait_for_permission=False):
        with self._lock:
            if self._warming:
                return
            self._warming = True
            self._warm_done.clear()
            self._warm_authorizer = permitted
            if permitted:
                self._grant_ready.set()
            else:
                self._grant_ready.clear()

        def run():
            try:
                permission = permitted
                if wait_for_permission and permission is None:
                    self._grant_ready.wait()
                    with self._lock:
                        permission, self._warm_authorizer = self._warm_authorizer, None
                        self._grant_ready.clear()
                if permission:
                    self.warm(permission)
            except Exception:  # noqa: BLE001  the reader remains unavailable without a thread traceback
                pass
            finally:
                with self._lock:
                    self._warming = False
                    self._warm_done.set()

        threading.Thread(target=run, name="canon-page-warm", daemon=True).start()

    def search(self, question, permitted=None):
        if permitted is None or not permitted():
            return None
        with self._lock:
            if self._warming and self._warm_authorizer is None:
                self._warm_authorizer = permitted
                self._grant_ready.set()
            passages = list(self._passages)
            partial = self._warm_partial
        if not passages:
            with self._lock:
                self._warm_requested = True
            # The first authorized request may wait briefly for the background
            # corpus build; the provider's outer budget still bounds the call.
            self.start_warm(permitted)
            self._warm_done.wait(timeout=3.0)
            with self._lock:
                passages = list(self._passages)
                partial = self._warm_partial
            if not passages:
                if not self._warm_done.is_set():
                    return {"facts": [], "freshness": "loading", "loading": True}
                return None
        query_terms = set(_words(question))
        query_vector = None
        if self._semantic_available:
            try:
                query_vector = self.embed(question, query=True)
            except Exception:  # noqa: BLE001
                self._semantic_available = False

        ranked = []
        lexical_only = query_vector is None
        for row in passages:
            lexical = len(query_terms & row["terms"]) / max(1, len(query_terms))
            semantic = _cosine(query_vector, row["vector"]) if query_vector and row["vector"] else 0.0
            score = (0.62 * semantic + 0.38 * lexical) if query_vector and row["vector"] else lexical
            if (lexical_only and lexical > 0) or score >= 0.12:
                ranked.append((score, row))
        ranked.sort(key=lambda item: (-item[0], item[1]["title"], item[1]["section"]))
        candidates = []
        for _, row in ranked:
            if row["page_id"] not in {item["page_id"] for item in candidates}:
                candidates.append(row)
            if len(candidates) == 3:
                break
        if not candidates:
            with self._lock:
                self._warm_requested = True
            return {
                "facts": [],
                "freshness": "fresh",
                "partial": partial,
                "revision": {
                    "source": "notion",
                    "pages": [{"page": p["title"], "last_edited_time": p["revision"]} for p in passages[:1]],
                },
            }

        # Validate the candidate revisions in parallel. A changed page is re-split before it can be cited.
        def current(row):
            try:
                if permitted and not permitted():
                    return None
                page = self.fetch(row["page_id"])
                if permitted and not permitted():
                    return None
                if (
                    not page
                    or _historical_page(page)
                    or _outside_workspace(title=page.get("title", ""), text=page.get("text", ""))
                ):
                    return None
                return page
            except Exception:  # noqa: BLE001
                return None

        pool = ThreadPoolExecutor(max_workers=3)
        futures = [pool.submit(current, row) for row in candidates]
        done, pending = wait(futures, timeout=4)
        refreshed = [future.result() if future in done else None for future in futures]
        pool.shutdown(wait=False, cancel_futures=True)
        valid = []
        for row, page in zip(candidates, refreshed):
            if not page:
                continue
            revision = page["modified"].isoformat()
            if revision != row["revision"]:
                # Replace all passages for the changed page before ranking it again.
                replacement = []
                for section, body in _page_passages(page):
                    terms = set(_words(section + " " + body))
                    replacement.append(
                        {
                            "page_id": row["page_id"],
                            "title": page.get("title") or "Canonical page",
                            "revision": revision,
                            "section": section,
                            "text": body[:5000],
                            "terms": terms,
                            "vector": None,
                        }
                    )
                with self._lock:
                    self._passages = [p for p in self._passages if p["page_id"] != row["page_id"]] + replacement
                refreshed_rows = []
                for item in replacement:
                    lexical = len(query_terms & item["terms"]) / max(1, len(query_terms))
                    semantic = _cosine(query_vector, item["vector"]) if query_vector and item["vector"] else 0.0
                    score = (0.62 * semantic + 0.38 * lexical) if query_vector and item["vector"] else lexical
                    if score >= 0.12:
                        refreshed_rows.append((score, item))
                if refreshed_rows:
                    valid.append(max(refreshed_rows, key=lambda item: item[0])[1])
            else:
                valid.append(row)
        if not valid:
            if any(page is None for page in refreshed):
                return None
            with self._lock:
                self._warm_requested = True
            return {"facts": [], "freshness": "fresh", "revision": {"source": "notion", "pages": []}}
        selected = valid[:3]
        facts = [
            {
                "subject": f"{row['title']} — {row['section'] or 'page'}",
                "value": row["text"],
                **({"confidence": "uncertain"} if lexical_only or row.get("vector") is None else {}),
            }
            for row in selected
        ]
        revision = {
            "source": "notion",
            "pages": [{"page": r["title"], "last_edited_time": r["revision"]} for r in selected],
        }
        with self._lock:
            self._warm_requested = True
        failed = any(page is None for page in refreshed)
        return {
            "facts": facts,
            "freshness": "fresh",
            "revision": revision,
            "partial": bool(partial or pending or failed),
        }


def wire(environ, fetch):
    return CanonSearch(environ, fetch)
