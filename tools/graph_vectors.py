"""The vectors of the made-up records, and the three ways compared on them.

  python tools/graph_vectors.py                    say what a load would do; nothing is sent
  python tools/graph_vectors.py --apply --live     on Oracle, after Jim's yes: make the index or indexes, load the made-up
                                                   records and their vectors into the test area, then run the checks
  python tools/graph_vectors.py --remove --apply --live     take the made-up vectors out of the test area

The one read `CALL dbms.components()` (also in system_status) decides the index: from Neo4j 2026.02 one index with the
workspace filtered inside the search, before that one index per workspace. Output is counts, true or false and fixed codes."""

import argparse
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from lifeos.platform import clock  # noqa: E402
from lifeos.platform.graph import graph_aura, graph_connected as gc, graph_index as gi  # noqa: E402
from lifeos.platform.graph import graph_workspace as gw, graph_workspace_read as gwr  # noqa: E402
from tools.graph_workspace import made_up_access  # noqa: E402

_MARKED = "v.ns = 'gi4-fixture-v1-vec' AND v:WsVector"  # in the text: no argument can name another area
REMOVE = f"MATCH (v) WHERE {_MARKED} DETACH DELETE v"
LEFT = f"MATCH (v) WHERE {_MARKED} RETURN count(v) AS c"


class LoaderDriver(graph_aura.HttpDriver):
    """The transport that writes, used by this command only."""

    def __init__(self, uri, user, password, **kw):
        super().__init__(uri, user, password, read_only=True, **kw)
        self._allowed = gw.LOADER | gc.SYNC | {gc.FILTERED_INDEX, *gc.WORKSPACE_INDEX.values()}
        self._allowed |= {REMOVE, LEFT, gi.READ_VERSION, gi.READ_TOTAL_NODES, gi.READ_TOTAL_RELS}


def made_up_text(record):
    """Made-up words for a made-up record. They are embedded and thrown away."""
    return f"Made-up {record['kind'].lower()} about {record['source'].split(':', 1)[1].replace('-', ' ')}"


def load(area, embed, today):
    """The records, the index the live version allows, and the vectors. -> counts."""
    filtered = gc.filtered_supported(area.run(gi.READ_VERSION, "READ")[0]["version"])
    gw.apply(area, gw.NS_TEST, *gw.fixture())
    for statement in [gc.FILTERED_INDEX] if filtered else [gc.WORKSPACE_INDEX[ws] for ws in gw.LIFE]:
        area.run(statement, "WRITE")
    records = area.read_area(gw.NS_TEST)[0]
    return filtered, gc.sync(area.run, gw.NS_TEST, records, made_up_text, embed, today)


def checks(run, embed, filtered):
    """{check: true or false}: the three ways, and a reader of one workspace asking for what is in all three."""
    access = made_up_access(owner=("personal", "bytalos", "tgp"), partner=("bytalos",))

    def reader(name, want=None):
        return gwr.Reader(run, gw.NS_TEST, "http", {"credential": name}, want, access=lambda: access)

    def search(way):
        return gc.Search(way, embed, filtered, check=gc.made_up_check)

    question = "which made-up idea and project are there"
    partner, greedy = reader("partner"), reader("partner", gw.WORKSPACES)
    out = {"off_is_nothing": search("off").answer(partner, question) is None}
    for way in ("graph", "vectors"):
        for name, who in (("partner", partner), ("greedy", greedy)):
            found = search(way).answer(who, question)
            seen = {r["workspace"] for r in (*found["facts"], *found["records"])}
            out[f"{way}_{name}_stays_inside"] = seen == {"Bytalos"}
        found = search(way).answer(reader("owner"), question)
        out[f"{way}_has_evidence"] = bool(found["facts"]) and all(f["source"] for f in found["facts"])
    vector = embed(question, query=True)
    out["near_stays_inside"] = all(i.startswith("Bytalos/") for i in search("vectors").near(greedy, vector))
    return out


def main(argv=None, out=print, area=None, reads=None, embed=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--remove", action="store_true")
    args = parser.parse_args(argv)
    try:
        nodes, _ = gw.validate_all(*gw.fixture())
        vectors = sum(n["kind"] in gc.VECTOR_KINDS for n in nodes.values())
        action = "remove" if args.remove else "load"
        out(json.dumps({"mode": "dry-run", "action": action, "ns": gc.vec_ns(gw.NS_TEST), "vectors": vectors}))
        if not (args.apply and args.live):
            return 0
        if area is None:
            from tools.graph_index_sync import NAMES, load_secrets

            secrets = load_secrets(NAMES)
            login = secrets["uri"], secrets["user"], secrets["pw"]
            area, reads = gw.AuraArea(LoaderDriver(*login)), gw.AuraArea(gc.Driver(*login)).run
        if args.remove:
            before = area.run(LEFT, "READ")[0]["c"]
            if before:
                area.run(REMOVE, "WRITE")
            left = area.run(LEFT, "READ")[0]["c"]
            out(json.dumps({"mode": "live", "removed": before - left, "left": left}))
            return 0 if not left else 1
        embed = embed or gc.Embedder(timeout=60)
        filtered, counts = load(area, embed, clock.today_ct())
        out(json.dumps({"mode": "live", "filtered_index": filtered, **counts}))
        result = checks(reads or area.run, embed, filtered)
        out(json.dumps({"mode": "checks", **result}))
        return 0 if all(result.values()) else 1
    except gi.Refused as error:
        out(json.dumps({"refused": str(error)}))
        return 2
    except (gi.Failed, gi.Unserved, graph_aura.AuraHttpError) as error:
        out(json.dumps({"failed": str(error)}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
