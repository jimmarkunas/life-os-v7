"""Engineering impact (LOS8-42, step 59): what a change to one file, tool or service touches, each answer with its source.

  python tools/engineering_impact.py <file | module | stage | Tool:slug | buzz-gateway> [--root DIR]

One read over what the build area already holds, no second map: the import graph and the test selector (tests/quickselect.py,
tests/testindex.py), the Buzz release manifest (tools/buzz_release.py), the workflows and deploy files, and the build records of
the graph (graph_repo_sources: agents, tools, hosts, repositories; only the build kinds, never a routine or a personal kind). Nothing is
written and nothing is stored: tickets, pull requests and proofs stay in Jira and GitHub and are read there. The answer holds
paths, slugs and source references only, never a personal record."""

import argparse
import ast
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from lifeos.platform.graph import graph_index as gi, graph_repo_sources  # noqa: E402
from tests import quickselect, testindex  # noqa: E402
from tools import buzz_release  # noqa: E402

CAP = 40
SHIPPING = (".github/workflows/", "deploy/", "lifeos/edge/")  # what runs or ships a file
CARRIER_DIRS = (
    ".github/workflows",
    "deploy",
    "lifeos/edge",
    "tools",
    "docs",
)  # where a file is named by what runs, ships or documents it
MANIFEST = "deploy/buzz-mcp/release-manifest.txt"
SERVICES = {"buzz-gateway": buzz_release.ENTRY}


def _text(path):
    try:
        return path.read_text(errors="replace")
    except OSError:
        return ""


def _carrier_files(root):
    for folder in CARRIER_DIRS:
        for p in sorted((root / folder).rglob("*")):
            if p.is_file() and p.suffix in {
                ".yml",
                ".yaml",
                ".sh",
                ".service",
                ".timer",
                ".txt",
                ".json",
                ".py",
                ".md",
            }:
                yield p


def _data_files(root):
    return [
        p.relative_to(root).as_posix()
        for p in sorted((root / "lifeos").rglob("*"))
        if p.is_file() and p.suffix in {".json", ".txt", ".md", ".html"}
    ]


def _tools_importing(root, known):
    """{lifeos module: tool scripts under tools/ that import it}; the import graph of quickselect covers lifeos/ only."""
    out = {}
    for p in sorted((root / "tools").glob("*.py")):
        try:
            tree = ast.parse(_text(p))
        except SyntaxError:
            continue
        for dep in quickselect._imported(tree, "tools", known):
            out.setdefault(dep, set()).add(p.relative_to(root).as_posix())
    return out


def _item(name, kind, source):
    return {"item": name, "kind": kind, "source": source}


def _cap(items, limit=CAP):
    items = sorted(items, key=lambda i: (i["kind"], i["item"]))
    return {"total": len(items), "items": items[:limit]}


def build_records(root, today="2026-12-25"):
    """-> (nodes, edges) of the build area as the repository states them, build kinds only."""
    nodes, edges = graph_repo_sources.repo_records(str(root), today)
    served = (
        gi.BUILD_KINDS - gi.ROUTINE_KINDS
    )  # tickets, pull requests and proofs are read live; no personal kind is ever served
    nodes = [n for n in nodes if n["kind"] in served]
    ids = {gi.node_id(n) for n in nodes}
    return nodes, [e for e in edges if e["src"] in ids and e["dst"] in ids]


def _node_answer(root, nid):
    nodes, edges = build_records(root)
    if nid not in {gi.node_id(n) for n in nodes}:
        return None
    out = {"depends_on_it": [], "it_depends_on": []}
    for e in edges:
        if e["dst"] == nid:
            out["depends_on_it"].append(_item(e["src"], e["type"], e["ref"]))
        if e["src"] == nid:
            out["it_depends_on"].append(_item(e["dst"], e["type"], e["ref"]))
    return out


def _find_node(root, text):
    nodes, _ = build_records(root)
    ids = [gi.node_id(n) for n in nodes]
    low = text.lower()
    hit = [i for i in ids if i.lower() == low or i.lower().split(":", 1)[-1] == low]
    return hit[0] if len(hit) == 1 else None


def impact(target, root=ROOT, limit=CAP):
    """-> {target, kind, depends_on_it, it_depends_on, tests, release} (each a list of {item, kind, source} with its total), or
    None when the target is neither a file, a module, a service nor a record of the build area."""
    root = pathlib.Path(root)
    known = quickselect.lifeos_modules(root)
    target = SERVICES.get(target, target)
    path = (target if (root / target).is_file() else None) or (
        known[target].relative_to(root).as_posix() if target in known else None
    )
    if path is None:
        nid = _find_node(root, target)
        found = nid and _node_answer(root, nid)
        return found and {
            "target": nid,
            "kind": "record",
            "depends_on_it": _cap(found["depends_on_it"], limit),
            "it_depends_on": _cap(found["it_depends_on"], limit),
            "tests": _cap([]),
            "release": _cap([]),
        }
    module = next((m for m, p in known.items() if p.relative_to(root).as_posix() == path), None)
    needed_by, needs, tests = [], [], []
    if module:
        reverse = quickselect.reverse_graph(root)
        for dep in quickselect.reached({module}, root) - {module}:  # a hub's closure stops at its direct importers
            how = "imports it" if dep in reverse.get(module, ()) else "imports it through another module"
            needed_by.append(
                _item(known[dep].relative_to(root).as_posix(), how, "repo:" + known[dep].relative_to(root).as_posix())
            )
        for tool in _tools_importing(root, known).get(module, ()):
            needed_by.append(_item(tool, "imports it", "repo:" + tool))
        for other, importers in reverse.items():
            if module in importers:
                needs.append(_item(known[other].relative_to(root).as_posix(), "it imports", "repo:" + path))
        text = _text(root / path)
        for data in _data_files(root):  # a data file the module names by its path or its file name is read by it
            if data != path and (
                data in text or (len(data.rsplit("/", 1)[-1]) >= 8 and data.rsplit("/", 1)[-1] in text)
            ):
                needs.append(_item(data, "it names the file", "repo:" + path))
        stem = module.rsplit(".", 1)[-1]
        names = quickselect.reaching_tests({module}, root) | testindex.importers(module, stem, root)
        direct = testindex.importers(module, stem, root)
        tests += [
            _item(t, "test" if t in direct else "test, through a dependent", "repo:tests/ imports") for t in names
        ]
    else:
        loaders = testindex.data_loaders(path, root)
        for m in loaders:
            needed_by.append(
                _item(
                    known[m].relative_to(root).as_posix(),
                    "names the file",
                    "repo:" + known[m].relative_to(root).as_posix(),
                )
            )
        names = testindex.data_readers(path, root) | quickselect.reaching_tests(loaders & set(known), root)
        tests += [_item(t, "test", "repo:tests/ names or reaches it") for t in names]
    base = pathlib.Path(path).name
    mentions = {path, module} - {None}
    if len(base) >= 8:
        mentions.add(base)
    release = []
    if path in buzz_release.read_manifest(root / MANIFEST):
        release.append(_item(MANIFEST, "buzz-gateway release carries it", "repo:" + MANIFEST))
    for p in _carrier_files(root):
        rel = p.relative_to(root).as_posix()
        docs = rel.startswith("docs/")
        found = any(
            m in _text(p) for m in (mentions - {base} if docs else mentions)
        )  # a doc counts only by path or module
        if found and rel not in (path, MANIFEST):
            ships = rel.startswith(SHIPPING) and p.suffix in {".yml", ".yaml", ".sh", ".service", ".timer"}
            how = "runs or ships it" if ships else "documents it" if docs else "names it"
            (release if ships else needed_by).append(_item(rel, how, "repo:" + rel))
    return {
        "target": path,
        "kind": "file",
        "depends_on_it": _cap(needed_by, limit),
        "it_depends_on": _cap(needs, limit),
        "tests": _cap(tests, limit),
        "release": _cap(release, limit),
    }


def main(argv=None):
    ap = argparse.ArgumentParser(prog="engineering_impact")
    ap.add_argument("target")
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    answer = impact(args.target, args.root)
    if answer is None:
        print("unknown target: not a file, module, service or build record")
        return 1
    if args.json:
        print(json.dumps(answer, indent=1, sort_keys=True))
        return 0
    print(f"{answer['kind']} {answer['target']}")
    for part in ("depends_on_it", "it_depends_on", "tests", "release"):
        print(f"{part.replace('_', ' ')}: {answer[part]['total']}")
        for i in answer[part]["items"]:
            print(f"  {i['item']} ({i['kind']}) <- {i['source']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
