"""One people source's job on Oracle: `graph_people_job.py gmail|calendar|granola|memory|linkedin|contacts`.

Reads only that source and writes only its rows into the people table. `contacts` takes the Mac reader's JSON lines on stdin.
Output is one line of counts and fixed codes; a source that could not be read exits 0 after recording why (the table holds the
state), a store or secrets fault exits 1 so the unit's failure alert runs.
"""

import json
import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(1, str(ROOT / "tools"))
if (ROOT / "vendor").is_dir():
    sys.path.append(str(ROOT / "vendor"))

import graph_index_sync as sync  # noqa: E402 - the one place the bws secrets are read
from lifeos.platform import people_table  # noqa: E402
from lifeos.platform.graph import graph_life_live, graph_people_jobs, graph_people_sources  # noqa: E402


STATE = pathlib.Path("/var/lib/lifeos-graph-refresh")


def main(argv, environ=os.environ, stdin=sys.stdin, state=STATE):
    if len(argv) != 1 or argv[0] not in people_table.SOURCES:
        print(json.dumps({"refused": "USAGE_SOURCE_" + "_".join(people_table.SOURCES)}))
        return 2
    source = argv[0]
    if (
        state / f"people-pause-{source}"
    ).exists():  # a paused source is not read; its held rows and last success stay as they are
        print(json.dumps({"source": source, "paused": 1}))
        return 0
    try:
        graph_people_sources.use_hostinger_settings(
            sync.load_secrets({}, optional=graph_people_sources.HOSTINGER_NAMES)
        )
        table = people_table.Table()
        read = None
        if source in ("gmail", "calendar", "granola", "memory"):
            read = graph_life_live.gateway_read((environ.get("LIFEOS_GATEWAY_KEY") or "").strip())
            read = graph_people_sources._paced(read) if read else None
        contacts = graph_people_jobs.contacts_from_lines(stdin) if source == "contacts" else None
        result = graph_people_jobs.run_job(source, table, read=read, contacts=contacts)
    except Exception as exc:  # noqa: BLE001 - class name only
        print(json.dumps({"source": source, "failed": type(exc).__name__}))
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
