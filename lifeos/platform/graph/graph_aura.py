"""Aura over HTTPS with the standard library only: the transport the gateway and the loader use for the graph index.

It posts one fixed statement at a time to the instance's query endpoint (the database there is named like the instance) with
the existing Aura login. It sends only statements on its allowlist, so a reader built with `read_only` cannot send a write
and nothing it is given can become free text. It looks like the small part of a driver `graph_index.AuraClient` uses
(`session(...).run(text, **params).data()`). Every failure is a fixed code; a server message or a value is never repeated."""

import base64
import json
import urllib.error
import urllib.request

from lifeos.platform.graph import graph_index as gi

HOST_SUFFIX = ".databases.neo4j.io"
READS = frozenset(
    {
        gi.READ_NODES,
        gi.READ_EDGES,
        gi.READ_TOTAL_NODES,
        gi.READ_TOTAL_RELS,
        gi.PILOT_NODES,
        gi.PILOT_EDGES,
        gi.READ_VERSION,
        gi.READ_AREA_NODES,
        gi.READ_AREA_RELS,
        gi.READ_GDS_PROCEDURES,
    }
)
WRITES = frozenset({*gi.NODE_WRITE.values(), *gi.EDGE_WRITE.values()})
DELETES = frozenset(
    {*gi.NODE_DELETE.values(), *gi.EDGE_DELETE.values()}
)  # only for the bounded cleanup, and only when asked
MAX_REPLY = 16_000_000


class AuraHttpError(Exception):
    """The message is a fixed code: AURA_STATEMENT_REFUSED, AURA_UNREACHABLE, AURA_REJECTED or AURA_BAD_REPLY."""


def endpoint(uri):
    """-> the query URL for a `neo4j+s://<instance>.databases.neo4j.io` address; anything else raises AURA_REJECTED."""
    host = str(uri).split("://", 1)[-1].split(":")[0].split("/")[0].strip().lower()
    instance = host[: -len(HOST_SUFFIX)] if host.endswith(HOST_SUFFIX) else ""
    if not instance or "." in instance or not all(c.isalnum() for c in instance):
        raise AuraHttpError("AURA_REJECTED")
    return f"https://{host}/db/{instance}/query/v2"


class HttpDriver:
    def __init__(
        self, uri, user, password, read_only=True, opener=urllib.request.urlopen, timeout=60, allow_delete=False
    ):
        if read_only and allow_delete:
            raise AuraHttpError("AURA_REJECTED")  # a read-only driver never gains a delete
        self._url = endpoint(uri)
        self._auth = "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()
        self._allowed = (READS if read_only else READS | WRITES) | (DELETES if allow_delete else frozenset())
        self._opener, self._timeout = opener, timeout

    def session(self, database=None, default_access_mode=None):
        driver = self

        class Session:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def run(self, text, **params):
                return driver._run(text, params)

        return Session()

    def _run(self, text, params):
        if text not in self._allowed:
            raise AuraHttpError("AURA_STATEMENT_REFUSED")
        request = urllib.request.Request(
            self._url,
            json.dumps({"statement": text, "parameters": params}).encode(),
            {"Content-Type": "application/json", "Accept": "application/json", "Authorization": self._auth},
        )
        try:
            with self._opener(request, timeout=self._timeout) as reply:
                body = json.loads(reply.read(MAX_REPLY))
        except urllib.error.HTTPError:
            raise AuraHttpError("AURA_REJECTED") from None
        except (OSError, ValueError):
            raise AuraHttpError("AURA_UNREACHABLE") from None
        data = body.get("data") if isinstance(body, dict) else None
        if (
            not isinstance(data, dict)
            or not isinstance(data.get("fields"), list)
            or not isinstance(data.get("values"), list)
        ):
            raise AuraHttpError("AURA_BAD_REPLY")
        fields = data["fields"]
        rows = [dict(zip(fields, values, strict=False)) for values in data["values"]]

        class Result:
            @staticmethod
            def data():
                return rows

        return Result()
