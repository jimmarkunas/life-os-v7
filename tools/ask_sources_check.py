"""Try the search behind ask_sources on the real pages before a release: on Oracle, with this checkout's code, read only.

  python tools/ask_sources_check.py FOLDER                    read and measure what changed since the last run into FOLDER
                                                              (all of it the first time); print counts, seconds and memory
  python tools/ask_sources_check.py FOLDER --ask QUESTIONS    ask every question of a private file one at a time, then four at
                                                              once; print how many answers stand in the first 3 and first 10
                                                              passages, and the seconds

FOLDER is private to its owner (mode 0700). QUESTIONS is a JSON list of {"set", "question", "answer"}, `answer` being a
pattern that a right passage holds; what came back goes to FOLDER/answers.json (mode 0600). Nothing is sent to the gateway,
so its memory is not asked, and nothing is written to Notion or AuraDB. Output is counts, never a text, title or id. Run
it inside the limits of the service: `systemd-run --user --scope -q -p CPUQuota=50% -p MemoryMax=256M python3 ...`."""

import argparse
import concurrent.futures
import json
import os
import pathlib
import re
import resource
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from lifeos.platform.graph import graph_canon_search as canon, graph_tools  # noqa: E402
from lifeos.platform.notion.notion_adapter import Client  # noqa: E402
from tools.graph_index_sync import NAMES, SOURCE_NAMES, load_secrets  # noqa: E402

AURA = {"uri": "NEO4J_AURA_FREE_URI", "user": "NEO4J_AURA_FREE_USERNAME", "pw": "NEO4J_AURA_FREE_PASSWORD"}
CALLER = "mac-claude-code"  # its live grants decide what is read


def place(facts, pattern):
    """Where the first passage that holds the answer stands, from 1; None when none does."""
    held = [f"{f.get('title')} {f.get('heading')} {f['value']}" for f in facts if f["source"] == "notion"]
    return next((n for n, text in enumerate(held, 1) if re.search(pattern, text, re.I | re.S)), None)


def score(rows):
    """{set: {"questions", "at_3", "at_10"}} of rows with their `set` and `place`."""
    out = {}
    for row in rows:
        one = out.setdefault(row["set"], {"questions": 0, "at_3": 0, "at_10": 0})
        one["questions"] += 1
        one["at_3"] += (row["place"] or 99) <= 3
        one["at_10"] += (row["place"] or 99) <= 10
    return out


def ask(state, row):
    state["shown"] = {}  # every question is a first one; the rest of the state stays, as in the service
    began = time.monotonic()
    out = graph_tools.run("ask_sources", {"question": row["question"], "_client": CALLER}, state)
    facts = [{k: f.get(k) for k in ("source", "title", "heading", "value")} for f in out["facts"]]
    seconds = round(time.monotonic() - began, 2)
    return {
        **row,
        "place": place(facts, row["answer"]),
        "seconds": seconds,
        "status": out["status"],
        "skipped": out.get("skipped"),
        "notice": out.get("notice"),
        "facts": facts,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder", type=pathlib.Path)
    ap.add_argument("--ask", type=pathlib.Path)
    args = ap.parse_args(argv)
    if not args.folder.is_dir() or args.folder.stat().st_mode & 0o077:
        ap.error("the folder must exist with mode 0700")
    secrets = load_secrets({**SOURCE_NAMES, **NAMES})
    client = Client(
        {"NOTION_READONLY_TOKEN": secrets["notion_token"]},
        token_name="NOTION_READONLY_TOKEN",
        allow_missing_source=True,
    )
    began = time.monotonic()
    search = canon.CanonSearch(client, str(args.folder / "notion-search.db"))
    out = {"open_seconds": round(time.monotonic() - began, 2)}
    if args.ask is None:
        search.refresh()
        out["refresh_seconds"] = round(time.monotonic() - began)
    else:
        state = {}
        graph_tools.wire({AURA[k]: secrets[k] for k in AURA}, state)
        state["canon_search"] = search
        rows = json.loads(args.ask.read_text())
        alone = [ask(state, row) for row in rows]
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            together = list(pool.map(lambda row: ask(state, row), rows))
        with open(os.open(args.folder / "answers.json", os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o600), "w") as file:
            json.dump(alone, file, indent=1)
        for name, found in (("one_at_a_time", alone), ("four_at_once", together)):
            slow = sorted(r["seconds"] for r in found)
            seconds = {"seconds_median": slow[len(slow) // 2], "seconds_most": slow[-1]}
            out[name] = {
                **score(found),
                **seconds,
                "late": sum("timeout" in (r["skipped"] or {}).values() for r in found),
            }
    most = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    print(json.dumps({**out, **search.counts(), "memory_mb": round(most / 1024)}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
