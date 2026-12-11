"""Check added diff lines for the secret-shaped values covered by the privacy contract."""

import sys

from tests.contracts.test_privacy import secret_shape_findings


def scan_diff(diff):
    files, name, added = [], None, []

    def keep_file():
        if name is not None:
            files.append((name, "\n".join(added)))

    for line in diff.splitlines():
        if line.startswith("+++ "):
            keep_file()
            name = line[6:] if line.startswith("+++ b/") else None
            added = []
        elif name is not None and line.startswith("+") and not line.startswith("+++"):
            added.append(line[1:])
    keep_file()
    return secret_shape_findings(files)


def main(diff=None):
    findings = scan_diff(sys.stdin.read() if diff is None else diff)
    if findings:
        for name, kind in findings:
            print(f"{name}: {kind}", file=sys.stderr)
        print(f"secret diff scan: failed ({len(findings)} finding(s)); values are not printed", file=sys.stderr)
        return 1
    print("secret diff scan: clean")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
