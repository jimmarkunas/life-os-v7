"""Generate the gateway's published operation indexes and release manifest from one source."""

import argparse
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from lifeos.buzz import gateway_ops  # noqa: E402
import buzz_release  # noqa: E402
import module_index  # noqa: E402

SOURCE = ROOT / "lifeos/buzz/gateway_ops.json"
ACCESS = ROOT / "lifeos/platform/mcp_access.json"
CATALOG = ROOT / "lifeos/platform/capability_catalog.json"
COMMANDS = ROOT / "docs/agent/commands.md"
MANIFEST = ROOT / "deploy/buzz-mcp/release-manifest.txt"
START = "<!-- gateway-ops:start -->"
END = "<!-- gateway-ops:end -->"


def source_data():
    data = gateway_ops.load()
    operations = data["operations"]
    names = [row["name"] for row in operations]
    if len(names) != len(set(names)):
        raise ValueError("duplicate_gateway_operation")
    by_name = set(names)
    if any(row["tool"] not in by_name for row in data["grants"]):
        raise ValueError("gateway_grant_without_operation")
    purposes = data["tool_purpose"]
    if any(row["tool"] not in purposes or purposes[row["tool"]] != row["purpose"] for row in data["grants"]):
        raise ValueError("gateway_grant_purpose_drift")
    from lifeos.buzz import mcp

    source_reads = {row["name"] for row in operations if row["kind"] == "read"}
    source_writes = {row["name"] for row in operations if row["kind"] == "publish"}
    if source_reads != set(mcp.READ) or source_writes != set(mcp.PUBLISH):
        raise ValueError("gateway_operation_implementation_drift")
    return data


def render_commands(text, data):
    if text.count(START) != 1 or text.count(END) != 1:
        raise ValueError("gateway_ops_markers_missing_or_duplicated")
    reads = sorted(row["name"] for row in data["operations"] if row["kind"] == "read")
    writes = sorted(row["name"] for row in data["operations"] if row["kind"] == "publish")
    block = (
        "### Gateway operations (generated)\n\n"
        f"- `buzz_read`: {', '.join(reads)}\n"
        f"- `buzz_publish`: {', '.join(writes)}\n"
        "- Operation schemas and identity grants: `lifeos/buzz/gateway_ops.json`. "
        "The access table, capability catalog and release manifest are generated from it.\n"
    )
    before, rest = text.split(START, 1)
    _, after = rest.split(END, 1)
    return before + START + "\n" + block + END + after


def render_catalog(data):
    """Keep the catalog's compact row layout while sourcing every row from gateway_ops.json."""
    fields = [*data["catalog_header"].items(), ("capabilities", data["capabilities"])]
    lines = ["{"]
    for field_index, (name, value) in enumerate(fields):
        suffix = "," if field_index < len(fields) - 1 else ""
        if isinstance(value, list):
            lines.append(f"  {json.dumps(name)}: [")
            lines.extend(
                "    "
                + json.dumps(row, ensure_ascii=False, separators=(", ", ": "))
                + ("," if i < len(value) - 1 else "")
                for i, row in enumerate(value)
            )
            lines.append("  ]" + suffix)
        else:
            lines.append(f"  {json.dumps(name)}: {json.dumps(value, ensure_ascii=False)}" + suffix)
    lines.append("}")
    return "\n".join(lines) + "\n"


def expected():
    data = source_data()
    access = json.loads(ACCESS.read_text())
    access["grants"] = data["grants"]
    access["tool_purpose"] = data["tool_purpose"]
    commands = render_commands(COMMANDS.read_text(), data)
    header = [line for line in MANIFEST.read_text().splitlines() if line.startswith("#")]
    manifest = "\n".join(header + buzz_release.closure()) + "\n"
    return {
        ACCESS: json.dumps(access, ensure_ascii=False, indent=1) + "\n",
        CATALOG: render_catalog(data),
        ROOT / "docs/platform/module-index.json": module_index.render(),
        COMMANDS: commands,
        MANIFEST: manifest,
    }


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="fail if any generated output is stale")
    parser.add_argument("--dry-run", action="store_true", help="show generated outputs without writing them")
    args = parser.parse_args(argv)
    outputs = expected()
    stale = [path for path, text in outputs.items() if not path.exists() or path.read_text() != text]
    if args.check:
        if stale:
            print("stale gateway operation outputs:")
            print("\n".join(f"  {path.relative_to(ROOT)}" for path in stale))
            return 1
        print("gateway operation outputs are current")
        return 0
    if args.dry_run:
        print("dry run; generated outputs that would change:")
        print("\n".join(f"  {path.relative_to(ROOT)}" for path in stale) or "  (none)")
        return 0
    for path, text in outputs.items():
        if path in stale:
            path.write_text(text)
    print("generated " + ", ".join(path.relative_to(ROOT).as_posix() for path in stale))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
