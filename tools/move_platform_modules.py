"""Move lifeos/platform modules into sub-packages and rewrite every reference (LIFE-1300 item 52).

Reads the table in tools/platform_module_map.md. `git mv` moves each module; imports, patch strings and file paths are
rewritten in every tracked text file. Running it again changes nothing. Run from a clean checkout:

    python3 tools/move_platform_modules.py          # move and rewrite
    python3 tools/move_platform_modules.py --check  # only check the table covers every module
"""

import ast
import collections
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
PLATFORM = ROOT / "lifeos" / "platform"
TABLE = ROOT / "tools" / "platform_module_map.md"
OWN = {"tools/move_platform_modules.py", "tools/platform_module_map.md"}
# files that list platform modules by bare file name; their entries become "<dir>/<name>.py"
BARE_LISTS = (
    "lifeos/platform/drift.py",
    "lifeos/edge/ticker/oracle/install-ticker.sh",
)


def table():
    """> {module: directory}; "." means it stays."""
    out = {}
    for line in TABLE.read_text().splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) != 3 or not cells[1].isdigit():
            continue
        names = cells[2].split()
        if len(names) != int(cells[1]):
            sys.exit(f"table: row {cells[0]} says {cells[1]} modules and lists {len(names)}")
        for name in names:
            if name in out:
                sys.exit(f"table: {name} is listed twice")
            out[name] = cells[0]
    return out


def check(mapping):
    """> {module: current path}; stops when a module and the table disagree."""
    found = {}
    for path in PLATFORM.rglob("*.py"):
        if path.name == "__init__.py":
            continue
        if path.stem in found:
            sys.exit(f"two files are named {path.stem}.py: a moved module was re-added at the old path?")
        found[path.stem] = path
    missing, extra = sorted(set(found) - set(mapping)), sorted(set(mapping) - set(found))
    if missing or extra:
        sys.exit(f"table does not match lifeos/platform: not in the table {missing}; no such file {extra}")
    return found


def tracked():
    names = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, check=True, capture_output=True, text=True).stdout
    return [n for n in names.split("\0") if n and n not in OWN and (ROOT / n).is_file()]


def split_imports(text, moved, counts):
    """Rewrite `from lifeos.platform import a, b` statements whose names moved (any indent, any line count)."""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return text
    lines = text.splitlines(keepends=True)
    nodes = [
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.ImportFrom)
        and n.module == "lifeos.platform"
        and not n.level
        and any(a.name in moved for a in n.names)
    ]
    for node in sorted(nodes, key=lambda n: n.lineno, reverse=True):
        groups = collections.defaultdict(list)
        for alias in node.names:
            spelled = alias.name + (f" as {alias.asname}" if alias.asname else "")
            groups[moved.get(alias.name, ".")].append(spelled)
        head = lines[node.lineno - 1].encode()[: node.col_offset].decode()
        tail = lines[node.end_lineno - 1].encode()[node.end_col_offset :].decode()
        indent = head if not head.strip() else ""
        comment = tail.rstrip("\n") if tail.lstrip().startswith("#") else ""
        if indent != head and len(groups) > 1:
            sys.exit(f"cannot split an import that shares its line: {head.strip()}")
        statements = [
            f"from lifeos.platform{'' if d == '.' else '.' + d} import {', '.join(groups[d])}" for d in sorted(groups)
        ]
        end = comment + "\n" if comment else tail
        new = head + f"{comment}\n{indent}".join(statements) + end
        lines[node.lineno - 1 : node.end_lineno] = [new]
        counts["import statements"] += 1
    return "".join(lines)


def rules(moved):
    """> [(pattern, replacement, what)] for dotted names and file paths; each leaves an already moved name alone."""
    members = collections.defaultdict(set)
    for name, folder in moved.items():
        members[folder].add(name)
    out = []
    for name, folder in sorted(moved.items(), key=lambda kv: -len(kv[0])):
        skip = ""
        if name in members:  # the new package has the old module's name (jira, gate)
            subs = "|".join(sorted(members[name], key=len, reverse=True))
            skip = rf"(?!\.(?:{subs})\b)(?!\s+import\s+\(?\s*(?:{subs})\b)"
        out.append((rf"\blifeos\.platform\.{name}\b{skip}", f"lifeos.platform.{folder}.{name}", "dotted names"))
        out.append((rf"\blifeos/platform/{name}\.py\b", f"lifeos/platform/{folder}/{name}.py", "file paths"))
        out.append(
            (
                rf"""(["']lifeos["']\s*[/,]\s*["']platform["']\s*[/,]\s*)(["']){name}\.py\2""",
                rf"""\1\2{folder}\2 / \2{name}.py\2""",
                "file paths",
            )
        )
    return [(re.compile(p), r, w) for p, r, w in out]


def inline_imports(text, moved, counts):
    """The same split for imports written inside strings and shell lines, which the syntax tree does not see."""

    def swap(match):
        names = [n.strip() for n in match.group(1).split(",")]
        if not any(n.split(" as ")[0] in moved for n in names):
            return match.group(0)
        groups = collections.defaultdict(list)
        for n in names:
            groups[moved.get(n.split(" as ")[0], ".")].append(n)
        counts["imports in strings"] += 1
        return "; ".join(
            f"from lifeos.platform{'' if d == '.' else '.' + d} import {', '.join(groups[d])}" for d in sorted(groups)
        )

    return re.sub(r"\bfrom lifeos\.platform import (\w+(?: as \w+)?(?:, *\w+(?: as \w+)?)*)", swap, text)


def deeper(text, counts):
    """A moved file sits one folder lower: keep every path it builds from __file__ where it was."""
    fixes = (
        (r"Path\(__file__\)\.with_name\(", r"Path(__file__).parents[1].joinpath("),
        (
            r"Path\(__file__\)\.resolve\(\)\.parents\[(\d+)\]",
            lambda m: f"Path(__file__).resolve().parents[{int(m.group(1)) + 1}]",
        ),
        (
            r"os\.path\.dirname\(os\.path\.abspath\(__file__\)\)",
            "os.path.dirname(os.path.dirname(os.path.abspath(__file__)))",
        ),
        (r"os\.path\.dirname\(__file__\)", "os.path.dirname(os.path.dirname(__file__))"),
    )
    for pattern, replacement in fixes:
        text, n = re.subn(pattern, replacement, text)
        counts["__file__ paths"] += n
    return text


def main(argv):
    mapping = table()
    found = check(mapping)
    moved = {name: folder for name, folder in mapping.items() if folder != "."}
    if "--check" in argv:
        print(f"table ok: {len(found)} modules, {len(moved)} move, {len(found) - len(moved)} stay")
        return 0
    counts = collections.Counter()
    moved_now = set()
    for name, folder in sorted(moved.items()):
        target = PLATFORM / folder / f"{name}.py"
        if found[name] == target:
            continue
        target.parent.mkdir(exist_ok=True)
        subprocess.run(["git", "mv", str(found[name]), str(target)], cwd=ROOT, check=True)
        moved_now.add(target.relative_to(ROOT).as_posix())
        counts["modules moved"] += 1
    for folder in sorted(set(moved.values())):
        init = PLATFORM / folder / "__init__.py"
        if not init.exists():
            init.write_text(f'"""Platform modules for {folder} (moved here by LIFE-1300)."""\n')
            subprocess.run(["git", "add", str(init)], cwd=ROOT, check=True)
    compiled = rules(moved)
    changed_python = []
    for name in tracked():
        path = ROOT / name
        try:
            before = path.read_bytes().decode()
        except UnicodeDecodeError:
            continue
        text = before
        if name.endswith(".py"):
            text = split_imports(text, moved, counts)
        text = inline_imports(text, moved, counts)
        for pattern, replacement, what in compiled:
            text, n = pattern.subn(replacement, text)
            counts[what] += n
        if name in moved_now:
            text = deeper(text, counts)
        if name in BARE_LISTS:
            for module, folder in moved.items():
                text, n = re.subn(rf"""(?<=[\s"'])({module}\.py)(?=[\s"'])""", rf"{folder}/\1", text)
                counts["bare file names"] += n
        if text != before:
            path.write_bytes(text.encode())
            counts["files changed"] += 1
            if name.endswith(".py"):
                changed_python.append(name)
    if changed_python:  # long lines and import blocks the rewrite made; CI's format check wants them wrapped
        done = subprocess.run([sys.executable, "-m", "ruff", "format", "--no-cache", *changed_python], cwd=ROOT)
        if done.returncode:
            print("note: ruff is not importable here: run `ruff format` on the changed files", file=sys.stderr)
    for what in (
        "modules moved",
        "import statements",
        "imports in strings",
        "dotted names",
        "file paths",
        "__file__ paths",
        "bare file names",
        "files changed",
    ):
        print(f"{what}: {counts[what]}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
