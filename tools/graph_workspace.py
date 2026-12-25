"""Load the made-up records of the workspace graph model and check that no workspace shows in another.

  python tools/graph_workspace.py                    check the records and print counts; nothing is sent
  python tools/graph_workspace.py --apply --live     on Oracle: load them into their own test area in AuraDB, then run the checks there
  python tools/graph_workspace.py --remove           say what a removal would do; nothing is sent
  python tools/graph_workspace.py --remove --apply --live     on Oracle: take the made-up records and the load number out of the test area

It never reads or writes real data or the served areas. Output is counts and true or false. Exit codes: 0 done, 2 refused,
1 failed or a check is false."""

import argparse
import json
import pathlib
import sys
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from lifeos.platform.gate.authorization_gate import Grant  # noqa: E402
from lifeos.platform.graph import graph_aura, graph_index as gi  # noqa: E402
from lifeos.platform.graph import graph_workspace as gw, graph_workspace_read as gwr  # noqa: E402
from lifeos.platform.graph import graph_workspace_sources as gws  # noqa: E402

# The one delete, and its read-back. The area is written into the text: no argument can name another one.
_MARKED = "n.ns = 'gi4-fixture-v1' AND (n:WsLoad OR (n:WsRecord AND n.source STARTS WITH 'fixture:'))"
REMOVE = f"MATCH (n) WHERE {_MARKED} DETACH DELETE n"
LEFT = f"MATCH (n) WHERE {_MARKED} RETURN count(n) AS c"


class LoaderDriver(graph_aura.HttpDriver):
    """The transport that writes, used by this command only: the loader's fixed statements, the removal and the totals."""

    def __init__(self, uri, user, password, **kw):
        super().__init__(uri, user, password, read_only=True, **kw)
        self._allowed = gw.LOADER | {REMOVE, LEFT, gi.READ_TOTAL_NODES, gi.READ_TOTAL_RELS}


def remove(area):
    """Take out the marked made-up records and the load record of the test area. -> counts, read back."""
    if area.read_area(gw.NS_TEST)[2]:
        _refused("NAMESPACE_OCCUPIED")  # a link into another area would go with its record
    before = area.run(LEFT, "READ")[0]["c"]
    if before:
        area.run(REMOVE, "WRITE")
    left = area.run(LEFT, "READ")[0]["c"]
    return {"ns": gw.NS_TEST, "removed": before - left, "left": left}


def _refused(code):
    raise gi.Refused(code)


def made_up_access(**tenants):
    """Made-up readers and grants, e.g. owner=("personal", "tgp"). Nothing here is a grant of the real gateway."""
    end = datetime.now(timezone.utc) + timedelta(days=1)

    def grant(name, tenant):
        principal = name if tenant == "personal" else f"{name}-{tenant}"
        return Grant(f"g-{principal}", principal, tenant, "none", gwr.TOOL, "test", ("read",), "none", end, False)

    return SimpleNamespace(
        clients=tuple({"id": n, "transport": "http", "facts": {"credential": n}} for n in tenants),
        grants=tuple(grant(n, t) for n, ts in tenants.items() for t in ts),
    )


def refused(call):
    try:
        call()
    except gi.Refused:
        return True
    return False


def checks(run):
    """{check: true or false} for the two attacks on every step: one key in three workspaces, and a reader who asks for more."""
    access = made_up_access(owner=("personal", "bytalos", "tgp"), partner=("bytalos",))
    sent = []

    def watched(text, mode, **params):
        sent.append(text)
        return run(text, mode, **params)

    def reader(name, want=None, **kw):
        return gwr.Reader(watched, gw.NS_TEST, "http", {"credential": name}, want, access=lambda: access, **kw)

    def spaces(rows):
        return {r["ws"] for r in rows}

    owner, partner, greedy = reader("owner"), reader("partner"), reader("partner", gw.WORKSPACES)
    key = gw.fixture()[0][0]["key"]
    person = {ws: f"{ws}/Person:{key}" for ws in gw.LIFE}
    company = {n["ws"]: gw.record_id(n) for n in gw.fixture()[0] if n["kind"] == "Company"}
    everyone = owner.search("Person")

    def names(r):
        return r.search("Person", "made-up")

    held = [spaces(r.cached("people", names)) for r in (owner, partner, greedy, reader("owner", ["TGP"]))]
    vector = [spaces(r.per_workspace(lambda ws: [{"ws": ws}])) for r in (owner, partner, greedy)]
    out = {
        "same_key_stays_three_records": len(everyone) == 3 and {r["key"] for r in everyone} == {key},
        "search": all(spaces(r.search(k)) <= {"Bytalos"} for r in (partner, greedy) for k in gw.KINDS),
        "path_inside": len(partner.path(person["Bytalos"], company["Bytalos"]) or ()) == 1,
        "path_never_crosses": all(owner.path(person[a], company[b]) is None for a in person for b in person if a != b),
        "path_hidden": all(r.path(person["Personal"], company["Personal"]) is None for r in (partner, greedy)),
        "count": owner.count("Person") == dict.fromkeys(gw.LIFE, 1)
        and all(r.count("Person") == {"Bytalos": 1} for r in (partner, greedy)),
        "cached": held == [set(gw.LIFE), {"Bytalos"}, {"Bytalos"}, {"TGP"}],
        "vector_and_analysis_scope": vector == [set(gw.LIFE), {"Bytalos"}, {"Bytalos"}],
        "build_is_apart": set(reader("owner", build=True).count("Page")) == {"Build"},
    }
    sent.clear()
    nobody, outside = reader("nobody"), reader("partner", ["Personal"])
    steps = (
        lambda r: r.search("Person"),
        lambda r: r.count("Person"),
        lambda r: r.path(person["Personal"], company["Personal"]),
        lambda r: r.cached("people", names),
        lambda r: r.per_workspace(lambda ws: sent.append(ws) or []),
    )
    out["refused_with_nothing_read"] = (
        all(refused(lambda r=r, s=s: s(r)) for r in (nobody, outside, reader("partner", build=True)) for s in steps)
        and not sent
    )
    return out


def main(argv=None, out=print, area=None, reads=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--remove", action="store_true")
    args = parser.parse_args(argv)
    try:
        nodes, links = gw.validate_all(*gw.fixture())
        action = "remove" if args.remove else "load"
        out(
            json.dumps(
                {
                    "mode": "dry-run",
                    "action": action,
                    "ns": gw.NS_TEST,
                    **gws.counts(list(nodes.values()), list(links.values())),
                }
            )
        )
        if not (args.apply and args.live):
            return 0
        if area is None:
            from tools.graph_index_sync import NAMES, load_secrets

            secrets = load_secrets(NAMES)
            login = secrets["uri"], secrets["user"], secrets["pw"]
            area, reads = gw.AuraArea(LoaderDriver(*login)), gw.AuraArea(gwr.Driver(*login)).run
        if args.remove:
            result = remove(area)
            out(json.dumps({"mode": "live", **result}))
            return 0 if not result["left"] else 1
        out(json.dumps({"mode": "live", **gw.apply(area, gw.NS_TEST, *gw.fixture())}))
        result = checks(reads or area.run)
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
