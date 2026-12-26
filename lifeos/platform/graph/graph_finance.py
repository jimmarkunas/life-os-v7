"""The finance structure of the workspace graph (step 64), with made-up data only. No gateway tool uses it yet.

The graph holds records and links and no value: no amount, balance, transaction, name or account number. The loader takes
only the fields below, in forms a number cannot hide in. Labels and values come from a `Provider` at question time and
nothing is kept. A record arrives with its source's own id; the loader hashes it into the key, keeps no id and takes no
key from outside. The hash is plain, so only a 32-character hex id or a UUID with a letter in it is taken: anything else
could be a number or a name, guessed back from the key. Ids, workspaces and the reader's scope are those of
`graph_workspace`; a link never joins two workspaces.

A `Provider` is any live source with a `name` and `values(ws, ids) -> {id: {"ws", "label", "amount", "met", "due"}}`, each field but
`ws` None when the source does not have it. A real one must also check the reader's own grant on its source."""

import re

from lifeos.platform.graph import graph_index as gi, graph_life_key, graph_workspace as gw, graph_workspace_read as gwr

WORKSPACES = gw.LIFE
KINDS = ("FinancialGoal", "Obligation", "IncomeStream", "Milestone", "Asset")
LINKS = {
    "FUNDS": gw._pairs("IncomeStream Asset", "FinancialGoal Milestone Obligation"),
    "REQUIRES": gw._pairs("FinancialGoal Milestone", "Milestone Obligation"),
    "DUE_BEFORE": gw._pairs("Obligation Milestone", "Milestone FinancialGoal"),
    "DEPENDS_ON": gw._pairs(
        "FinancialGoal Milestone Obligation IncomeStream", "Milestone Obligation IncomeStream Asset"
    ),
}
ASKS = ("blockers", "requires", "depends_on", "due_before", "funders", "funds", "total")
MISSING = "missing"
_NODE_FIELDS = {"kind", "ws", "id", "source", "source_version"}
_LINK_FIELDS = {"type", "src", "dst", *gw.LINK_FIELDS} - {"suppressed"}
# No number fits either: a source is the one made-up set and its version is v1.
_FORMS = {"source": re.compile(r"fixture:finance"), "source_version": re.compile(r"v1")}
_DAY = gi._PATTERN["due"]
# 32 hex characters or a UUID, with a letter, and no run of 12 digits: an account number padded out to an id keeps its digits.
_ID = re.compile(r"(?=.*[a-f])(?!.*[0-9]{12})(?:[0-9a-f]{32}|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})", re.I)


def _refuse(code):
    raise gi.Refused(code)  # a code alone: what was offered is never repeated


def _check(row, fields):
    if set(row) - {"suppressed"} - fields:
        _refuse("PROPERTY_NOT_ALLOWED")
    if fields - set(row):
        _refuse("PROPERTY_MISSING")
    if str(row["source"]).split(":")[0] != "fixture":
        _refuse("REAL_DATA_NOT_APPROVED")  # gate G2
    for name, form in _FORMS.items():
        if not (isinstance(row[name], str) and form.fullmatch(row[name])):
            _refuse("VALUE_NOT_ALLOWED")
    if not isinstance(row.get("suppressed", False), bool):
        _refuse("VALUE_NOT_ALLOWED")


def load(nodes, links):
    """-> ({id: record}, [links]) of the active rows, or Refused with nothing loaded."""
    records = {}
    for node in nodes:
        _check(node, _NODE_FIELDS)
        if node["kind"] not in KINDS:
            _refuse("NODE_KIND_NOT_ALLOWED")
        if node["ws"] not in WORKSPACES:
            _refuse("WORKSPACE_NOT_ALLOWED")
        if not (isinstance(node["id"], str) and _ID.fullmatch(node["id"])):
            _refuse("VALUE_NOT_ALLOWED")
        record = {k: v for k, v in node.items() if k != "id"}
        record["key"] = graph_life_key.key(node["kind"].lower(), node["id"])
        if gw.record_id(record) in records:
            _refuse("VALUE_NOT_ALLOWED")  # two ids that hash to one record would merge them
        records[gw.record_id(record)] = record
    for link in links:
        _check(link, _LINK_FIELDS)
        if link["type"] not in LINKS:
            _refuse("EDGE_NOT_ALLOWED")
        if link["src"] not in records or link["dst"] not in records:
            _refuse("EDGE_ENDPOINT_NOT_ALLOWED")
        if {link["ws"]} != {records[link[end]]["ws"] for end in ("src", "dst")}:
            _refuse("EDGE_CROSSES_WORKSPACES")
        if (records[link["src"]]["kind"], records[link["dst"]]["kind"]) not in LINKS[link["type"]]:
            _refuse("EDGE_ENDPOINT_NOT_ALLOWED")
        dates = [link[name] for name in ("true_from", "true_until", "seen_on")]
        if any(day != gw.UNKNOWN and not (isinstance(day, str) and _DAY.fullmatch(day)) for day in dates):
            _refuse("VALUE_NOT_ALLOWED")
        if link["basis"] not in ("confirmed", "inferred") or link["confidence"] not in ("high", "medium", "low"):
            _refuse("VALUE_NOT_ALLOWED")
    active = {i: n for i, n in records.items() if not n.get("suppressed")}
    return active, [e for e in links if not e.get("suppressed") and e["src"] in active and e["dst"] in active]


def _value(row, name):
    """A live value, or "missing". Zero and False are values; nothing else stands in for an absent one."""
    value = row.get(name)
    kinds = {"label": str, "due": str, "met": bool, "amount": (int, float)}[name]
    if not isinstance(value, kinds) or (name == "amount" and isinstance(value, bool)):
        return MISSING
    return value


def _linked(links, ask, start, records):
    """The ids an ask is about, from one record."""
    out = [(e["type"], e["dst"]) for e in links if e["src"] == start]
    into = [(e["type"], e["src"]) for e in links if e["dst"] == start]
    if ask == "blockers":  # everything that must happen first, however far down
        seen, todo = [], [start]
        while todo:
            here = todo.pop(0)
            first = [e["dst"] for e in links if e["src"] == here and e["type"] in ("REQUIRES", "DEPENDS_ON")]
            first += [e["src"] for e in links if e["dst"] == here and e["type"] == "DUE_BEFORE"]
            for i in first:
                if i != start and i not in seen:
                    seen.append(i)
                    todo.append(i)
        return [i for i in seen if records[i]["kind"] in ("Milestone", "Obligation")]
    if ask in ("requires", "depends_on", "funds"):
        return [i for kind, i in out if kind == ask.upper()]
    return [i for kind, i in into if kind == ("DUE_BEFORE" if ask == "due_before" else "FUNDS")]


class Finance(gwr.Reader):
    """One signed-in reader's questions. The scope is the workspace reader's own, worked out before the source is asked."""

    def __init__(self, loaded, provider, transport, facts, **kw):
        super().__init__(None, "finance-fixture", transport, facts, **kw)
        self._records, self._links = loaded
        self._provider = provider

    def ask(self, ask, label):
        """-> {"answers": [{"ws", "rows", ["total"]}], "unavailable": [{"ws", "source"}]}, one answer for each workspace the reader may
        see that holds a record of that label. Nothing is stored or cached."""
        if ask not in ASKS:
            _refuse("VALUE_NOT_ALLOWED")
        _, scope = self._scope()
        answers, unavailable = [], []
        for ws in (w for w in scope if w in WORKSPACES):
            ids = [i for i, n in self._records.items() if n["ws"] == ws]
            try:
                if not isinstance(label, str):
                    raise TypeError
                values = self._provider.values(ws, ids)
                if ids and not values:
                    raise LookupError
                seen = {row.get("ws") for row in values.values()}
            except Exception:  # noqa: BLE001  a source that cannot answer is said so, never read as empty
                unavailable.append({"ws": ws, "source": self._provider.name})
                continue
            if seen - {ws}:
                raise gi.Failed("ROW_OUTSIDE_SCOPE")
            named = {i: _value(values.get(i, {}), "label") for i in ids}
            for start in (i for i in ids if named[i] != MISSING and named[i].casefold() == label.casefold()):
                rows = []
                for i in _linked(self._links, ask, start, self._records):
                    row = values.get(i, {})
                    fields = {name: _value(row, name) for name in ("label", "amount", "met", "due")}
                    if ask == "blockers" and fields["met"] is True:
                        continue
                    rows.append({"id": i, "kind": self._records[i]["kind"], **fields})
                answer = {"ws": ws, "rows": rows}
                if ask == "total":  # one missing part, or no funder on record, and there is no total
                    amounts = [row["amount"] for row in rows]
                    answer["total"] = MISSING if not amounts or MISSING in amounts else sum(amounts)
                answers.append(answer)
        return {"answers": answers, "unavailable": unavailable}
