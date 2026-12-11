"""Generate lifeos module summaries from each module's first docstring paragraph, capped at 170 characters."""

import ast
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def build():
    modules = {}
    for path in sorted((ROOT / "lifeos").rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        try:
            doc = ast.get_docstring(ast.parse(path.read_text())) or ""
        except SyntaxError:
            continue
        if doc:
            modules[path.relative_to(ROOT).as_posix()] = " ".join(doc.split("\n\n", 1)[0].split())[:170]
    return modules


def main():
    output = ROOT / "docs/platform/module-index.json"
    modules = build()
    output.write_text(json.dumps(modules, ensure_ascii=False, separators=(",", ":")) + "\n")
    print(f"{output.relative_to(ROOT)}: {len(modules)} modules")


if __name__ == "__main__":
    main()
