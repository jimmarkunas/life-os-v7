"""The service-owner table: one read-only health check of the LIFE OS hosts, in service_owners.json.

`status()` is what `system_status` reports (words and counts per host). `render()` is docs/platform/service-owners.md:
    python3 -m lifeos.platform.service_owners           write the doc from the JSON
    python3 -m lifeos.platform.service_owners --check   exit 1 when the doc and the JSON differ
"""

import json
from pathlib import Path
import sys

SOURCE = Path(__file__).with_name("service_owners.json")
DOC = Path(__file__).resolve().parents[2] / "docs" / "platform" / "service-owners.md"
UNKNOWN = "unknown"


def load(path=None):
    return json.loads(Path(path or SOURCE).read_text())


def status(data):
    """-> one row per host: reachable, when it was checked, how many services and how many with no known owner; plus the
    unknown services by name. Words and counts only, nothing else from the table."""
    hosts = [
        {
            "host": host["key"],
            "reachable": host["reachable"],
            "checked": host["checked"],
            "services": sum(1 for s in data["services"] if s["host"] == host["key"]),
            "owners_unknown": sum(1 for s in data["services"] if s["host"] == host["key"] and s["owner"] == UNKNOWN),
        }
        for host in data["hosts"]
    ]
    unknown = [{"host": s["host"], "service": s["service"]} for s in data["services"] if s["owner"] == UNKNOWN]
    return {"hosts": hosts, "owners_unknown": unknown, "checked": data["checked"]}


def render(data):
    """-> the Markdown doc, every row from the JSON."""
    lines = [
        "# Service owners (LIFE-1335 P1-01)",
        "",
        "<!-- Generated from lifeos/platform/service_owners.json by `python3 -m lifeos.platform.service_owners`; edit the JSON, not this file. -->",
        "",
        f"{data['about']} Last check: {data['checked']}. `system_status` reports these rows per host.",
        "",
        "## Hosts",
        "",
        "| Host | Reachable | Checked | Evidence |",
        "|---|---|---|---|",
    ]
    lines += [
        f"| {h['name']} | {h['reachable']} | {h['checked']}, {h['by']} | {h['evidence']} |" for h in data["hosts"]
    ]
    for host in data["hosts"]:
        lines += ["", f"## {host['name']}", "", "| Service | What it is | Owner |", "|---|---|---|"]
        lines += [
            f"| {s['service']} | {s['what']} | {s['owner']} |" for s in data["services"] if s["host"] == host["key"]
        ]
    lines += ["", "## Findings", ""]
    lines += [f"{n}. {text}" for n, text in enumerate(data["findings"], 1)]
    return "\n".join(lines) + "\n"


def main(argv):
    text = render(load())
    if "--check" in argv:
        same = DOC.exists() and DOC.read_text() == text
        print("service-owners.md matches service_owners.json" if same else "service-owners.md is stale: regenerate it")
        return 0 if same else 1
    DOC.write_text(text)
    print(f"wrote {DOC.relative_to(DOC.parents[2])}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
