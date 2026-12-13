"""Net size of a branch by area, and how much room `main` has under its two size ceilings.

    python -m lifeos.platform.net_size [base]        (default base: origin/main; compares base...HEAD)
    python -m lifeos.platform.net_size --check base   (the net-size check: exit 1 only when this tree is over a ceiling)

Prints lines added, removed and net for lifeos/, tests/, docs/, workflows and other, then the headroom under each ceiling.
A change's own growth is reported, never a reason to fail. Counts only; stdlib only."""

import subprocess
import sys
from pathlib import Path

AREAS = (
    ("lifeos/", ("lifeos/",)),
    ("tests/", ("tests/",)),
    ("docs/", ("docs/",)),
    ("workflows", (".github/workflows/", ".github/actions/")),
    ("other", ()),
)
REMINDER = "lifeos/ net is above zero: say what this change removes, or why nothing can be removed."
CEILINGS = {
    "lifeos/": 138266,
    "tests/": 168225,
}  # tracked-file lines at main plus 500 (Dec 12 2026), then lifeos/ plus 300 for system_status (Jim, Dec 12 2026), tests/ plus 25 for the twin query script (Jim, Dec 13 2026); only Jim raises one


def area_of(path):
    for name, prefixes in AREAS[:-1]:
        if path.startswith(prefixes):
            return name
    return AREAS[-1][0]


def parse_numstat(text):
    """`git diff --numstat` output -> [(added, removed, path)]."""
    rows = []
    for line in text.splitlines():
        parts = line.split("\t", 2)
        if len(parts) != 3:
            continue
        added, removed, path = parts
        rows.append((int(added) if added.isdigit() else 0, int(removed) if removed.isdigit() else 0, path))
    return rows


def totals(rows):
    """-> {area: [added, removed]} for every area, zero when nothing changed there."""
    out = {name: [0, 0] for name, _ in AREAS}
    for added, removed, path in rows:
        area = out[area_of(path)]
        area[0] += added
        area[1] += removed
    return out


def render(rows, sizes=None):
    found = totals(rows)
    lines = [
        f"- {name}: added {added}, removed {removed}, net {added - removed:+d}"
        for name, (added, removed) in found.items()
    ]
    all_added = sum(added for added, _ in found.values())
    all_removed = sum(removed for _, removed in found.values())
    lines.append(f"- all: added {all_added}, removed {all_removed}, net {all_added - all_removed:+d}")
    if found["lifeos/"][0] - found["lifeos/"][1] > 0:
        lines.append(REMINDER)
    lines += [
        f"- {area} headroom: {CEILINGS[area] - n:+,} of {CEILINGS[area]:,} lines" for area, n in (sizes or {}).items()
    ]
    return "\n".join(lines)


def tracked_lines(root=".", ceilings=None):
    """-> {area: lines in the tracked text files under it}, the unit of `git diff --numstat` (a binary file counts zero)."""
    sizes = {}
    for area in ceilings or CEILINGS:
        names = subprocess.run(
            ["git", "ls-files", "-z", "--", area], cwd=root, capture_output=True, check=True
        ).stdout.split(b"\0")
        total = 0
        for name in filter(None, names):
            data = (Path(root) / name.decode()).read_bytes()
            if b"\0" not in data:
                total += data.count(b"\n") + (1 if data and not data.endswith(b"\n") else 0)
        sizes[area] = total
    return sizes


def diff(base, cwd=None, run=subprocess.run):
    """The branch's numstat against its merge base with `base` (renames count as a delete plus an add)."""
    done = run(
        ["git", "diff", "--numstat", "--no-renames", f"{base}...HEAD"],
        capture_output=True,
        text=True,
        check=True,
        cwd=cwd,
    )
    return done.stdout


def problems(sizes, ceilings=None):
    """-> one line per area this tree puts over its ceiling: the area, the ceiling and the overage."""
    ceilings = ceilings or CEILINGS
    return [
        f"net-size: {area} is {n:,} lines, over its ceiling of {ceilings[area]:,} by {n - ceilings[area]:,}. Remove at least that many lines; only Jim raises a ceiling."
        for area, n in sizes.items()
        if n > ceilings[area]
    ]


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    check = "--check" in args
    if check:
        args.remove("--check")
    base = args[0] if args else "origin/main"
    try:
        text = diff(base)
    except (subprocess.CalledProcessError, OSError):
        print("net_size: git diff failed; is the base branch fetched (git fetch origin main)?")
        return 2
    rows = parse_numstat(text)
    sizes = tracked_lines()
    print(render(rows, sizes))
    over = problems(sizes)
    if over:
        print(*over, sep="\n")
    return 1 if check and over else 0


if __name__ == "__main__":
    sys.exit(main())
