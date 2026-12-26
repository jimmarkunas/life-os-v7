"""Engineering impact (LOS8-42, step 59): what a change to one file, tool or service touches, each answer with its source.

  python tools/engineering_impact.py <file | module | stage | Tool:slug | buzz-gateway> [--root DIR]

One read over what the build area already holds, no second map: the import graph and the test selector (tests/quickselect.py,
tests/testindex.py), the Buzz release manifest (tools/buzz_release.py), the workflows and deploy files, and the build records of
the graph (graph_repo_sources: agents, tools, hosts, repositories; only the build kinds, never a routine or a personal kind). Nothing is
written and nothing is stored: tickets, pull requests and proofs stay in Jira and GitHub and are read there. The answer holds
paths, slugs and source references only, never a personal record."""

import argparse
import ast
import fnmatch
import json
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from lifeos.platform import codes  # noqa: E402
from lifeos.platform.graph import graph_index as gi, graph_repo_sources  # noqa: E402
from tests import config_scan, quickselect, testindex  # noqa: E402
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


# What changes together by habit, not by import. The first group takes each rule from a check the repository runs (source
# "check:<test>"); where no check says so, from the merged history (source "history:<n> past changes").
GENERATED = (
    "lifeos/platform/mcp_access.json",
    "lifeos/platform/capability_catalog.json",
    "docs/agent/commands.md",
    MANIFEST,
)
GATEWAY_OPS = "lifeos/buzz/gateway_ops.json"
HISTORY_CHANGES, HISTORY_SHARE, HISTORY_MIN, HISTORY_BIG, FIRST_MAX = 60, 0.6, 3, 40, 15


def _config_rows(root):
    """{NAME: (config file, kind)} from every lifeos/<package>/config.txt (the registry tests/contracts/test_config_registry.py checks)."""
    rows = {}
    for p in sorted((root / "lifeos").rglob("config.txt")):
        for line in _text(p).splitlines():
            parts = line.split(None, 2)
            if len(parts) >= 2 and config_scan.NAME.match(parts[0]):
                rows[parts[0]] = (p.relative_to(root).as_posix(), parts[1].split(":", 1)[0])
    return rows


def _code_files(root, words):
    """-> [(file, 'codes' | 'not_codes')] of the lifeos/<package>/ files that hold one of `words` (the declared codes and the names that are not codes)."""
    found = []
    for name, kind in (("codes.json", "codes"), ("not_codes.json", "not_codes")):
        for p in sorted((root / "lifeos").glob("*/" + name)):
            try:
                data = json.loads(_text(p))
            except ValueError:
                continue
            if words & set(data):
                found.append((p.relative_to(root).as_posix(), kind))
    return found


def _doc_line(text):
    """The first docstring paragraph the module index keeps, or None when the text has none or does not parse."""
    try:
        doc = ast.get_docstring(ast.parse(text)) or ""
    except (SyntaxError, ValueError):
        return None
    return " ".join(doc.split("\n\n", 1)[0].split())[:170] or None


def _decision_lines(text):
    """The lines the decisions index is made from: each `## D<n>` heading and each `Amends D<m>.` mark."""
    return [ln.strip() for ln in text.splitlines() if re.match(r"## D\d+\b", ln) or re.search(r"\bAmends D\d+", ln)]


def _changed(root, path, text, rev, extract):
    """Whether what `extract` reads from `path` differs between `rev` and the working file (a file missing at `rev` is new).
    False when it is the same, or when git cannot say: the tool then cannot see the change and words the hint "only if"."""
    try:
        git = subprocess.run(
            ["git", "-C", str(root), "show", f"{rev}:{path}"], capture_output=True, text=True, timeout=30, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return False
    if git.returncode == 0:
        return extract(git.stdout) != extract(text)
    exists = subprocess.run(
        ["git", "-C", str(root), "cat-file", "-e", f"{rev}^{{commit}}"], capture_output=True, check=False, timeout=30
    )
    return exists.returncode == 0  # the revision is readable and the file is not in it: the file is new


CREDENTIAL_LIST, PLACE_CREDENTIALS = "lifeos/platform/credential_list.py", "deploy/buzz-mcp/place-credentials"


def _credential_patterns(root, path):
    """The setting-name patterns the credential list gives for a file (`LIFEOS_ACQ_*` for the store settings)."""
    found = []
    for row in re.findall(r"\{'file': '([^']+)', 'match': \[([^\]]*)\]", _text(root / CREDENTIAL_LIST)):
        if row[0] == path:
            found += re.findall(r"'([^']+)'", row[1])
    return found


def _operation_part(text, ops):
    """What of a module says which gateway operations it holds: the operation names it quotes and its module-level OPS."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return None
    table = [
        ast.get_source_segment(text, n)
        for n in tree.body
        if isinstance(n, (ast.Assign, ast.AnnAssign))
        and any(getattr(t, "id", None) == "OPS" for t in (n.targets if isinstance(n, ast.Assign) else [n.target]))
    ]
    return sorted(n for n in ops if f'"{n}"' in text), table


def _checks(root, path, text, rev="HEAD"):
    """-> the files a check of the repository demands be changed or looked at together with `path`, each with its reason."""
    out = []

    def add(item, why, check):
        if item != path:
            out.append(_item(item, why, "check:" + check))

    py = path.endswith(".py")
    if py and path.startswith("lifeos/"):
        add(
            "docs/platform/module-index.json",
            "generated, one line per module from its first docstring paragraph: this module is new or its first paragraph changed, so regenerate (python tools/module_index.py)"
            if _changed(root, path, text, rev, _doc_line)
            else "generated, one line per module from its first docstring paragraph: needed only if the module is added, removed or renamed, or that paragraph changes; an edit inside a function needs nothing (python tools/module_index.py)",
            "tests/contracts/test_generated_indexes.py",
        )
    if py and path.startswith("lifeos/"):
        for file, kind in _code_files(root, set(codes.candidates(text))):
            add(
                file,
                "declares the code-shaped words this file emits"
                if kind == "codes"
                else "lists a code-shaped word of this file that is a configuration name, not a code, so the code check passes",
                "tests/contracts/test_codes.py",
            )
    if py and path.startswith("lifeos/"):
        names, _ = config_scan.reads_in(text)
        rows, files = _config_rows(root), {}
        for name in sorted(names):
            if name in rows:
                files.setdefault(rows[name][0], []).append(f"{name} ({rows[name][1]})")
        for file, named in files.items():
            add(
                file,
                "registers the environment names it reads: " + ", ".join(named[:3]) + (" …" if len(named) > 3 else ""),
                "tests/contracts/test_config_registry.py",
            )
    if path == "docs/index-source.json":
        for index in ("INDEX.md", "docs/index.json", "docs/README.md"):
            add(
                index,
                "generated from docs/index-source.json: regenerate (python tools/gen_indexes.py)",
                "tests/contracts/test_generated_indexes.py",
            )
    if path == "docs/DECISIONS.md" or fnmatch.fnmatch(path, "docs/archive/DECISIONS-*.md"):
        add(
            "docs/DECISIONS_INDEX.md",
            "generated, one line per decision heading: a heading or an Amends mark changed, so regenerate (python tools/gen_indexes.py)"
            if _changed(root, path, text, rev, _decision_lines)
            else "generated, one line per decision heading: needed only if a `## D<n>` heading or an `Amends D<m>.` line is added, removed or changed; other edits need nothing (python tools/gen_indexes.py)",
            "tests/contracts/test_generated_indexes.py",
        )
    if py and path.startswith("lifeos/"):
        for pattern in _credential_patterns(root, path):
            prefix = pattern.rstrip("*")
            if (
                len(prefix) >= 6
                and "*" not in prefix
                and _changed(
                    root, path, text, rev, lambda t, prefix=prefix: [ln for ln in t.splitlines() if prefix in ln]
                )
            ):  # a store setting the file reads by pattern changed: the list of credentials and the place that sets them
                add(
                    CREDENTIAL_LIST,
                    f"lists the settings this file reads by the pattern {pattern}",
                    "tests/contracts/test_config_registry.py",
                )
                if prefix in _text(root / PLACE_CREDENTIALS):
                    add(
                        PLACE_CREDENTIALS,
                        f"places the {prefix}* settings the service reads",
                        "tests/contracts/test_config_registry.py",
                    )
    ops = []
    try:
        ops = [o["name"] for o in json.loads(_text(root / GATEWAY_OPS)).get("operations", [])]
    except ValueError:
        pass
    defines = (
        py
        and path.startswith("lifeos/")
        and not path.startswith("lifeos/edge/")  # the edge gateways keep their own OPS
        and sum(f'"{n}"' in text for n in ops) >= 3
        and (path == "lifeos/buzz/mcp.py" or re.search(r"^OPS\b", text, re.M) is not None)
    )  # a handler module: it registers the operations by name in a module-level OPS
    if (
        path == GATEWAY_OPS
        or path == "lifeos/buzz/gateway_ops.py"
        or (defines and _changed(root, path, text, rev, lambda t: _operation_part(t, ops)))
    ):  # a handler module regenerates the tables only when an operation in it changes
        for item in (GATEWAY_OPS, *GENERATED):
            add(
                item,
                "the operation list is the one source; the access table, the capability catalog, the commands page and the release manifest are generated from it (python tools/generate_gateway_ops.py)",
                "tests/platform/test_gateway_ops.py",
            )
    if path in (*GENERATED, "lifeos/platform/capability_catalog.json"):
        add(
            GATEWAY_OPS,
            "the generated table is never edited by hand: its source is the operation list",
            "tests/platform/test_gateway_ops.py",
        )
    return out


def _history(root, path, rev="HEAD"):
    """-> files that changed with `path` in most of its past changes (at least HISTORY_MIN of them, and HISTORY_SHARE of the changes
    that were not sweeping), each with how often. Reads only the repository's merged history."""
    git = ["git", "-C", str(root)]
    try:
        shas = subprocess.run(
            [*git, "log", "--no-merges", f"-n{HISTORY_CHANGES}", "--format=%H", rev, "--", path],
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
        ).stdout.split()
        together = {}
        used = 0
        for sha in shas:
            files = subprocess.run(
                [*git, "show", "--no-renames", "--name-only", "--format=", sha],
                capture_output=True,
                text=True,
                timeout=30,
                check=True,
            ).stdout.split()
            if len(files) > HISTORY_BIG:
                continue
            used += 1
            for f in set(files) - {path}:
                together[f] = together.get(f, 0) + 1
    except (OSError, subprocess.SubprocessError):
        return []
    return [
        _item(f, f"changed with it in {n} of its last {used} changes", f"history:{n} of {used}")
        for f, n in sorted(together.items(), key=lambda kv: (-kv[1], kv[0]))
        if n >= HISTORY_MIN and n / used >= HISTORY_SHARE and (root / f).exists()
    ]


def _item(name, kind, source):
    return {"item": name, "kind": kind, "source": source}


def _cap(items, limit=CAP, order=None):
    """The first `limit` items (all when limit is None) in `order` (default: kind, then name); `left` says how many are not shown."""
    items = sorted(items, key=order or (lambda i: (i["kind"], i["item"])))
    shown = items if limit is None else items[:limit]
    return {"total": len(items), "left": len(items) - len(shown), "items": shown}


# --- what a workflow runs and passes, and the registries that name a file
REGISTRY_DIR = "lifeos/platform"
_PY_M = re.compile(r"\bpython3?\s+-m\s+([\w.]+)([^\n]*)")
_PY_FILE = re.compile(r"\bpython3?\s+((?:tools|lifeos|scripts)/[\w/.\-]+\.py)")
_LOCAL_ACTION = re.compile(r"^\s*(?:-\s+)?uses:\s*['\"]?(\./\.github/actions/[^'\"\s]+)", re.M)
_ACTION_SCRIPT = re.compile(r"\$GITHUB_ACTION_PATH/([\w/.\-]+\.py)")
_ENV_KEY = re.compile(r"^\s+([A-Z][A-Z0-9_]{3,}):", re.M)
_WORKFLOWS_DIR = re.compile(r"\.github[\"']?\s*/\s*[\"']?workflows")


def _action_users(root, path):
    """-> [file] of every workflow and local action that uses the local action holding `path`, directly or through
    another local action."""
    found = re.match(r"(\.github/actions/[^/]+)/", path)
    if not found:
        return []
    uses = {}  # file -> the local actions it uses
    for pattern in (".github/workflows/*.y*ml", ".github/actions/*/action.y*ml"):
        for p in sorted(root.glob(pattern)):
            uses[p.relative_to(root).as_posix()] = {a.rstrip("/") for a in _LOCAL_ACTION.findall(_text(p))}
    wanted, users, grew = {"./" + found[1]}, set(), True
    while grew:
        grew = False
        for file, actions in uses.items():
            if file not in users and file != path and actions & wanted:
                users.add(file)
                grew = True
                if file.startswith(".github/actions/"):
                    wanted.add("./" + file.rsplit("/", 1)[0])
    return sorted(users)


def _workflow_follows(root, path, text, known):
    """-> [(file, how)] a workflow file runs (`python -m <module>`, `lifeos.run <stage>`, `python <file>`) and the settings it passes
    (an environment name the config registry holds): the registering config file and the modules that read the name."""
    found, run_text = [], _text(root / "lifeos/run.py")
    for module, rest in _PY_M.findall(text):
        modules, how = [module], f"the workflow runs it (python -m {module})"
        if module == "lifeos.run":
            found.append(("lifeos/run.py", "the workflow runs it (python -m lifeos.run)"))
            stage = re.match(r"\s+([\w-]+)", rest)
            target = stage and re.search(r'"%s":\s*lazy\("([\w.]+)"' % re.escape(stage.group(1)), run_text)
            modules = [target.group(1)] if target else []
            how = f"the workflow runs it (lifeos.run {stage.group(1)})" if stage else how
        for m in modules:
            if m in known:
                found.append((known[m].relative_to(root).as_posix(), how))
    for file in _PY_FILE.findall(text):
        if (root / file).is_file():
            found.append((file, "the workflow runs it"))
    pending, seen_actions = list(_LOCAL_ACTION.findall(text)), set()
    while pending:
        action = pending.pop()
        action_dir = (root / action).resolve()
        try:
            action_dir.relative_to(root.resolve())
        except ValueError:
            continue
        if action_dir in seen_actions or not action_dir.is_dir():
            continue
        seen_actions.add(action_dir)
        definition = next((p for p in (action_dir / "action.yml", action_dir / "action.yaml") if p.is_file()), None)
        if definition is None:
            continue
        action_text = _text(definition)
        found.append((definition.relative_to(root).as_posix(), "the workflow uses this local action"))
        for script in _ACTION_SCRIPT.findall(action_text):
            script_path = action_dir / script
            if script_path.is_file():
                found.append((script_path.relative_to(root).as_posix(), "the local action runs it"))
        for script in _PY_FILE.findall(action_text):
            if (root / script).is_file():
                found.append((script, "the local action runs it"))
        pending.extend(_LOCAL_ACTION.findall(action_text))
    rows = _config_rows(root)
    readers = quickselect.lifeos_modules(root)
    reading, kept = {}, {}  # file -> the settings it reads; config file -> the settings it registers
    for name in sorted(set(_ENV_KEY.findall(text)) & set(rows)):
        kept.setdefault(rows[name][0], []).append(name)
        for module, source in testindex.lifeos_texts(root).items():
            if f'"{name}"' in source and module in readers:
                reading.setdefault(readers[module].relative_to(root).as_posix(), []).append(name)
    for file, names in kept.items():
        found.append((file, "registers the setting " + _some(names) + " the workflow passes"))
    for file, names in reading.items():
        found.append((file, "reads the setting " + _some(names) + " the workflow passes"))
    return list(dict(((f, h), None) for f, h in found))


def _some(names):
    return ", ".join(names[:3]) + (" ..." if len(names) > 3 else "")


def _job_names(root, path, text):
    """The names a workflow's jobs go by: its job ids, its stem, and the keys the schedule and timeout registries give them."""
    base = pathlib.Path(path).name
    names = {pathlib.Path(path).stem, *re.findall(r"^  ([A-Za-z][\w-]*):\s*$", text.split("\njobs:", 1)[-1], re.M)}
    try:
        names |= {
            j.get("key")
            for j in json.loads(_text(root / "lifeos/platform/scheduled_jobs.json"))["jobs"]
            if j.get("source") == base
        }
        names |= {
            k.split("::", 1)[1]
            for k in json.loads(_text(root / "lifeos/platform/timeouts.json"))["jobs"]
            if k.startswith(base + "::")
        }
    except (ValueError, KeyError, TypeError):
        pass
    return {n for n in names if isinstance(n, str) and len(n) >= 6}


def _by_closeness(item):
    """What the target runs first, then the settings it passes and where they are kept, then who reads them, then the rest."""
    kind = item["kind"]
    tier = 3
    for n, start in enumerate(("the workflow runs", "registers the setting", "reads the setting")):
        if kind.startswith(start):
            tier = n
    return (tier, kind, item["item"])


def _registry_hits(root, path, module, skip):
    """-> files of lifeos/platform/*.json and the gateway operation list that name `path` (or its module, or its file name), the
    gateway operation a module of the same name carries, and that operation's grant in the access table."""
    base, stem = pathlib.Path(path).name, pathlib.Path(path).stem
    needles = {path} | ({base} if len(base) >= 8 else set()) | ({module} if module else set())
    files = [*sorted((root / REGISTRY_DIR).glob("*.json")), root / GATEWAY_OPS]
    try:
        gateway = json.loads(_text(root / GATEWAY_OPS))
    except ValueError:
        gateway = {}
    op = stem if any(o.get("name") == stem for o in gateway.get("operations", [])) else None
    grant = (gateway.get("tool_purpose") or {}).get(op)
    out = []
    for f in files:
        rel, body = f.relative_to(root).as_posix(), _text(f)
        if rel == path or rel in skip:
            continue
        if any(n in body for n in needles):
            out.append(_item(rel, "a registry names it", "repo:" + rel))
        elif op and rel == GATEWAY_OPS:
            out.append(_item(rel, f"holds its gateway operation {op}", "repo:" + rel))
        elif grant and rel == "lifeos/platform/mcp_access.json" and f'"{grant}"' in body:
            out.append(_item(rel, f"holds the grant {grant} of its gateway operation {op}", "repo:" + rel))
    return out


def _distance(module, root):
    """{lifeos module: steps from `module` up the import graph}, `module` itself 0."""
    reverse, dist, frontier, step = quickselect.reverse_graph(root), {module: 0}, {module}, 0
    while frontier:
        step += 1
        frontier = {x for f in frontier for x in reverse.get(f, ())} - set(dist)
        dist.update(dict.fromkeys(frontier, step))
    return dist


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


def impact(target, root=ROOT, limit=CAP, rev="HEAD"):
    """-> {target, kind, depends_on_it, it_depends_on, tests, release} (each a list of {item, kind, source} with its total), or
    None when the target is neither a file, a module, a service nor a record of the build area."""
    root = pathlib.Path(root).resolve()  # one spelling of the root: every path found below is resolved against it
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
            "must_change_or_check": {"total": 0, "left": 0, "items": []},
            "may_be_affected": _cap([]),
            "depends_on_it": _cap(found["depends_on_it"], limit),
            "it_depends_on": _cap(found["it_depends_on"], limit),
            "tests": _cap([]),
            "release": _cap([]),
        }
    module = next((m for m, p in known.items() if p.relative_to(root).as_posix() == path), None)
    needed_by, needs, tests = [], [], {}  # tests: {dotted or path name: (rank, item)}; the nearest rank wins

    def add_test(name, rank, how, source):
        name = name.replace(".", "/") + ".py" if name.startswith("tests.") else name  # a test is named by its file
        if name not in tests or rank < tests[name][0]:
            tests[name] = (rank, _item(name, how, source))

    text = _text(root / path)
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
        for data in _data_files(root):  # a data file the module names by its path or its file name is read by it
            if data != path and (
                data in text or (len(data.rsplit("/", 1)[-1]) >= 8 and data.rsplit("/", 1)[-1] in text)
            ):
                needs.append(_item(data, "it names the file", "repo:" + path))
        stem = module.rsplit(".", 1)[-1]
        direct = testindex.importers(module, stem, root)
        dist, refs = _distance(module, root), quickselect.test_references(root)
        for t in quickselect.reaching_tests({module}, root) | direct:
            if t in direct:
                add_test(t, (0, 0, t), "test", "repo:tests/ imports")
            else:
                near = min((dist[m] for m in refs.get(t, ()) if m in dist), default=99)
                add_test(t, (2, near, t), "test, through a dependent", "repo:tests/ imports")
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
        for t in testindex.data_readers(path, root):
            add_test(t, (0, 0, t), "test", "repo:tests/ names or reaches it")
        for t in quickselect.reaching_tests(loaders & set(known), root):
            add_test(t, (2, 0, t), "test", "repo:tests/ names or reaches it")
        if path.startswith(".github/workflows/") and path.endswith((".yml", ".yaml")):
            for file, how in _workflow_follows(root, path, text, known):
                if file != path:
                    needs.append(_item(file, how, "repo:" + path))
            jobs = _job_names(root, path, text)
            for name, body in testindex.test_texts(root).items():
                if any(f'"{j}"' in body or f"'{j}'" in body for j in jobs):
                    add_test(name, (0, 1, name), "test, names a job of it", "repo:tests/ names a job of " + path)
                if _WORKFLOWS_DIR.search(body):
                    add_test(
                        name,
                        (1, 0 if name.startswith("tests.workflows.") else 1, name),
                        "test, reads every workflow",
                        "repo:tests/ reads .github/workflows",
                    )
    for file in _action_users(root, path):
        needed_by.append(_item(file, "uses this local action", "repo:" + file))
    base = pathlib.Path(path).name
    mentions = {path, module} - {None}
    if len(base) >= 8:
        mentions.add(base)
    release = []
    try:
        shipped = path in buzz_release.read_manifest(root / MANIFEST)
    except OSError:  # an old commit has no manifest: nothing ships it
        shipped = False
    if shipped:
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
    first = {}
    for it in [*_checks(root, path, text, rev), *_history(root, path, rev)]:
        first.setdefault(it["item"], it)  # a check outranks the history
    first = list(first.values())[:FIRST_MAX]
    for it in first:  # a table the change regenerates is read by modules and tests of its own
        if it["item"] in (GATEWAY_OPS, *GENERATED):
            loaders = testindex.data_loaders(it["item"], root)
            for t in testindex.data_readers(it["item"], root) | quickselect.reaching_tests(loaders & set(known), root):
                add_test(
                    t, (3, 0, t), "test of a table the change regenerates", "repo:tests/ names or reaches " + it["item"]
                )
    for p in sorted(
        (root / "tests").rglob("test_*.py")
    ):  # a test file that star-imports a test runs that test's cases too
        rel = p.relative_to(root).as_posix()
        for dotted in re.findall(r"^from (tests\.[\w.]+) import \*", _text(p), re.M):
            if dotted.replace(".", "/") + ".py" in tests and rel not in tests:
                add_test(rel, (4, 0, rel), "test, star-imports a test", "repo:" + rel)
    for name, (rank, _) in list(tests.items()):  # a test a named test star-imports holds cases that run with it
        if rank[0] <= 1:
            for dotted in re.findall(r"^from (tests\.[\w.]+) import \*", _text(root / name), re.M):
                add_test(dotted, (1, 0, dotted), "test, star-imported by a test that names it", "repo:" + name)
    # what the change must change (a check demands it) apart from what it may touch (the history, a registry, an "only if" hint)
    must = [i for i in first if i["source"].startswith("check:") and "only if" not in i["kind"]]
    named = {i["item"] for i in first}
    may = [i for i in first if i not in must]
    may += [i for i in _registry_hits(root, path, module, named | {i["item"] for i in must})]
    held = {i["item"] for i in tests.values() for i in [i[1]]}
    may = [i for i in may if i["item"] not in held]  # a test is said under tests, once
    named |= {i["item"] for i in may}
    needed_by = [i for i in needed_by if i["item"] not in named]
    test_items = [i for _, i in tests.values() if i["item"] not in named or i["item"] in held]
    release = [i for i in release if i["item"] not in named or i["item"] == MANIFEST]  # shipped stays said
    return {
        "target": path,
        "kind": "file",
        "must_change_or_check": {"total": len(must), "left": 0, "items": must},
        "may_be_affected": _cap(may, None),
        "depends_on_it": _cap(needed_by, limit),
        "it_depends_on": _cap(needs, limit, _by_closeness),
        "tests": _cap(test_items, limit, lambda i: tests[i["item"]][0]),
        "release": _cap(release, limit),
    }


def main(argv=None):
    ap = argparse.ArgumentParser(prog="engineering_impact")
    ap.add_argument("target")
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--json", action="store_true")
    ap.add_argument(
        "--limit", type=int, default=CAP, help="items shown in each list; the answer says how many are left"
    )
    ap.add_argument("--all", action="store_true", help="show every item")
    ap.add_argument("--rev", default="HEAD", help="compare the file with this revision (the change is what differs)")
    args = ap.parse_args(argv)
    answer = impact(args.target, args.root, None if args.all else args.limit, args.rev)
    if answer is None:
        print("unknown target: not a file, module, service or build record")
        return 1
    if args.json:
        print(json.dumps(answer, indent=1, sort_keys=True))
        return 0
    print(f"{answer['kind']} {answer['target']}")
    for part in ("must_change_or_check", "may_be_affected", "depends_on_it", "it_depends_on", "tests", "release"):
        print(f"{part.replace('_', ' ')}: {answer[part]['total']}")
        for i in answer[part]["items"]:
            print(f"  {i['item']} ({i['kind']}) <- {i['source']}")
        if answer[part]["left"]:
            print(f"  ... {answer[part]['left']} more not shown (--all shows every item)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
