"""Meaning, measured on Oracle: how close a text is to a question, with the local nomic-embed-text model. Nothing leaves the
machine and no vector is written down. The connected search of step 56 was removed on Dec 29 2026: it was never on."""

import contextvars
import json
import math
import threading
import time
import urllib.request

from lifeos.platform.graph import graph_index as gi

MODEL, DIMENSIONS, OLLAMA = "nomic-embed-text", 768, "http://127.0.0.1:11434"  # the free service already on Oracle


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
