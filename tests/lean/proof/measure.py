"""Before and after, measured the same way for both sets (LOS8-33 pilot). Not a test; run by hand:

    python3 -m tests.lean.proof.measure lines|seconds|reached|faults|all

old = the 219 job and hiring tests of tests/small_set.txt; new = everything under tests/jobs/lean and tests/hiring/lean.

lines:   non-blank lines of test code each set needs: its test methods, the rest of their classes (setUp, helpers,
         bases), and every module-level definition in a tests.* module they reach by name, followed transitively.
seconds: wall time of one unittest run of the set in a fresh process, the median of three.
reached: share of the executable lines of lifeos/jobs and lifeos/hiring that one run of the set executes.
faults:  each fault in faults.json is put alone into a throwaway copy of the folder (never this worktree); a set
         catches it when a test that passed before fails there.
"""

import ast
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent
PY = sys.executable
CODE = ("lifeos/jobs", "lifeos/hiring")


def old_ids():
    return [
        line.strip()
        for line in (ROOT / "tests/small_set.txt").read_text().splitlines()
        if line.startswith(("tests.jobs.", "tests.hiring."))
    ]


def new_ids():
    import unittest

    found = []

    def walk(suite):
        for item in suite:
            if isinstance(item, unittest.TestSuite):
                walk(item)
            else:
                found.append(item.id())

    for folder in ("tests/jobs/lean", "tests/hiring/lean"):
        if (ROOT / folder).is_dir():
            walk(unittest.defaultTestLoader.discover(str(ROOT / folder), top_level_dir=str(ROOT)))
    return [i for i in found if not i.startswith("unittest.loader")]


def ids(which):
    return old_ids() if which == "old" else new_ids()


# lines --------------------------------------------------------------------------------------------------------------
def _module_path(name):
    path = ROOT / (name.replace(".", "/") + ".py")
    return path if path.exists() else (ROOT / name.replace(".", "/") / "__init__.py")


class _Module:
    cache = {}

    def __init__(self, name):
        self.name, self.path = name, _module_path(name)
        self.src = self.path.read_text().splitlines() if self.path.exists() else []
        tree = ast.parse("\n".join(self.src)) if self.src else ast.Module(body=[], type_ignores=[])
        self.defs, self.imports, self.loose = {}, {}, []
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                self.defs[node.name] = node
            elif isinstance(node, ast.Assign) and all(isinstance(t, ast.Name) for t in node.targets):
                for target in node.targets:
                    self.defs[target.id] = node
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                for alias in node.names:
                    if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("tests"):
                        self.imports[alias.asname or alias.name] = (node.module, alias.name)
                    elif isinstance(node, ast.Import) and alias.name.startswith("tests"):
                        self.imports[alias.asname or alias.name] = (alias.name, None)
            else:
                self.loose.append(node)  # module-level statements run on import: always needed

    @classmethod
    def get(cls, name):
        if name not in cls.cache:
            cls.cache[name] = _Module(name)
        return cls.cache[name]


def _lines(module, node):
    return {(module.name, n) for n in range(node.lineno, node.end_lineno + 1) if module.src[n - 1].strip()}


def _names(node):
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name)} | {
        n.value.id for n in ast.walk(node) if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)
    }


def needed_lines(test_ids):
    seen, todo, lines = set(), [], set()

    def need(module_name, name):
        if (module_name, name) in seen:
            return
        seen.add((module_name, name))
        module = _Module.get(module_name)
        if name is None:  # a whole module imported as a module: its loose statements
            for node in module.loose:
                lines.update(_lines(module, node))
            return
        if name in module.defs:
            todo.append((module, module.defs[name]))
        elif name in module.imports:
            target, inner = module.imports[name]
            need(target, inner) if inner else need(target, None)
        elif _module_path(f"{module_name}.{name}").exists():
            need(f"{module_name}.{name}", None)

    for test_id in test_ids:
        parts = test_id.split(".")
        module_name, cls_name = ".".join(parts[:-2]), parts[-2]
        module = _Module.get(module_name)
        for node in module.loose:
            lines.update(_lines(module, node))
        cls = module.defs.get(cls_name)
        if cls is None:
            continue
        method = next((m for m in cls.body if isinstance(m, ast.FunctionDef) and m.name == parts[-1]), None)
        rest = [m for m in cls.body if not (isinstance(m, ast.FunctionDef) and m.name.startswith("test"))]
        head = range(cls.lineno, (cls.body[0].lineno if cls.body else cls.end_lineno + 1))
        lines.update((module_name, n) for n in head if module.src[n - 1].strip())
        for node in rest + ([method] if method else []):
            lines.update(_lines(module, node))
            for name in _names(node):
                need(module_name, name)
        for base in cls.bases:
            for name in _names(base):
                need(module_name, name)
        if method is None:  # inherited test: the base classes carry it
            for base in cls.bases:
                for name in _names(base):
                    need(module_name, name)
    while todo:
        module, node = todo.pop()
        lines.update(_lines(module, node))
        for name in _names(node):
            need(module.name, name)
    return len(lines)


# seconds and reached --------------------------------------------------------------------------------------------------
RUNNER = r"""
import json, sys, unittest
ids = json.load(open(sys.argv[1]))
suite = unittest.defaultTestLoader.loadTestsFromNames(ids)
result = unittest.TestResult()
suite.run(result)
bad = sorted({t.id() for t, _ in result.failures + result.errors})
print(json.dumps({"ran": result.testsRun, "bad": bad}))
"""

REACHED = r"""
import json, os, sys, unittest
roots = [os.path.join(os.getcwd(), c) for c in sys.argv[2].split(",")]
hit = set()
tool = sys.monitoring.COVERAGE_ID
sys.monitoring.use_tool_id(tool, "measure")
def line(code, number):
    if any(code.co_filename.startswith(r) for r in roots):
        hit.add((code.co_filename, number))
    return sys.monitoring.DISABLE
sys.monitoring.register_callback(tool, sys.monitoring.events.LINE, line)
sys.monitoring.set_events(tool, sys.monitoring.events.LINE)
ids = json.load(open(sys.argv[1]))
unittest.defaultTestLoader.loadTestsFromNames(ids).run(unittest.TestResult())
sys.monitoring.set_events(tool, 0)
print(json.dumps(sorted(hit)))
"""


def _run(script, test_ids, *extra, cwd=ROOT):
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as ids_file:
        json.dump(test_ids, ids_file)
    try:
        out = subprocess.run(
            [PY, "-c", script, ids_file.name, *extra], cwd=cwd, capture_output=True, text=True, timeout=900
        )
    finally:
        os.unlink(ids_file.name)
    return json.loads(out.stdout.strip().splitlines()[-1])


def seconds(test_ids, runs=3):
    times = []
    for _ in range(runs):
        start = time.perf_counter()
        _run(RUNNER, test_ids)
        times.append(time.perf_counter() - start)
    return round(statistics.median(times), 1)


def executable():
    lines = set()
    for folder in CODE:
        for path in (ROOT / folder).rglob("*.py"):
            todo = [compile(path.read_text(), str(path), "exec")]
            while todo:
                code = todo.pop()
                lines.update((str(path), n) for _, _, n in code.co_lines() if n is not None and n > 0)
                todo.extend(c for c in code.co_consts if hasattr(c, "co_lines"))
    return lines


def reached(test_ids):
    hit = {tuple(h) for h in _run(REACHED, test_ids, ",".join(CODE))}
    every = executable()
    return round(100 * len(hit & every) / len(every), 1)


# faults ---------------------------------------------------------------------------------------------------------------
def _copy():
    """A throwaway copy of the folder's code and tests: faults go there, never into this worktree."""
    copy = Path(tempfile.mkdtemp(prefix="lean-faults-"))
    skip = shutil.ignore_patterns(".git", "__pycache__", "node_modules", ".venv")
    for part in ("lifeos", "tests", "tools", "pyproject.toml", "mypy.ini"):
        source = ROOT / part
        if source.is_dir():
            shutil.copytree(source, copy / part, ignore=skip)
        elif source.exists():
            shutil.copy2(source, copy / part)
    return copy


def faults(sets):
    listed = json.loads((HERE / "faults.json").read_text())
    copy = _copy()
    try:
        base = {name: set(_run(RUNNER, test_ids, cwd=copy)["bad"]) for name, test_ids in sets.items()}
        caught = {name: [] for name in sets}
        for n, fault in enumerate(listed, 1):
            path = copy / fault["file"]
            original = path.read_text()
            if original.count(fault["old"]) != 1:
                raise SystemExit(f"fault {n} does not match exactly once in {fault['file']}")
            path.write_text(original.replace(fault["old"], fault["new"]))
            for name, test_ids in sets.items():
                if set(_run(RUNNER, test_ids, cwd=copy)["bad"]) - base[name]:
                    caught[name].append(n)
            path.write_text(original)
            marks = "  ".join(f"{name}={'caught' if n in caught[name] else 'missed'}" for name in sets)
            print(f"fault {n:2}: {marks}", flush=True)
    finally:
        shutil.rmtree(copy, ignore_errors=True)
    return {name: len(c) for name, c in caught.items()}, caught, len(listed), {k: sorted(v) for k, v in base.items()}


def main(what):
    sets = {"old": ids("old"), "new": ids("new")}
    report = {name: {"tests": len(test_ids)} for name, test_ids in sets.items()}
    for name, test_ids in sets.items():
        if not test_ids:
            continue
        if what in ("lines", "all"):
            report[name]["lines"] = needed_lines(test_ids)
        if what in ("seconds", "all"):
            report[name]["seconds"] = seconds(test_ids)
        if what in ("reached", "all"):
            report[name]["reached_pct"] = reached(test_ids)
    if what in ("faults", "all") and all(sets.values()):
        counts, caught, total, base = faults(sets)
        for name in sets:
            report[name]["faults_caught"] = f"{counts[name]} of {total}"
            report[name]["caught"] = caught[name]
            report[name]["failing_before"] = base[name]
    print(json.dumps(report, indent=1))


if __name__ == "__main__":
    os.chdir(ROOT)
    main(sys.argv[1] if len(sys.argv) > 1 else "all")
