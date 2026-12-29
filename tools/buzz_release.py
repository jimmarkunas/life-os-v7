"""Reproducible Buzz MCP release from one merged commit: the frozen manifest, its import-closure check, the build and the
hash verification. Stdlib only.

  python3 tools/buzz_release.py closure                 # the files lifeos.buzz.mcp needs at the working tree
  python3 tools/buzz_release.py build <commit> <out.tgz> # every manifest file at that commit, bin/ tools placed
  python3 tools/buzz_release.py verify <commit> <dir>    # sha256 of every file in an installed release dir vs the commit

The release directory holds exactly the manifest: lifeos/... as in the repo and bin/<name> from deploy/buzz-mcp/<name>.
A file that is not in the manifest, or a manifest file whose hash differs, fails verify."""

import argparse
import ast
import hashlib
import io
import pathlib
import re
import subprocess
import sys
import tarfile
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "deploy" / "buzz-mcp" / "release-manifest.txt"
ENTRY = "lifeos.buzz.mcp"
# run from the release by an Oracle unit (lifeos-tool-inventory.service), not imported by the service
JOBS = ("lifeos.platform.tool_inventory", "lifeos.platform.fidelity_link")
DATA = (
    "lifeos/platform/mcp_access.json",
    "lifeos/platform/capability_catalog.json",
    "lifeos/buzz/gateway_ops.json",
    "lifeos/platform/agent_roster.json",
    "lifeos/platform/assistant_rules.md",
    "lifeos/platform/switches.json",
    "lifeos/platform/skills.json",
    "lifeos/platform/service_owners.json",
    "lifeos/platform/buzz_watch_view.html",
    "lifeos/platform/graph_see_view.html",
)
# The V8 brain runs inside this service. Its code lives in life-os-v8 only: this file pins the commit and the sha256 of each file,
# and a release takes them from GitHub (the repository is public) into vendor/. No copy is kept here.
V8, V8_URL = "deploy/buzz-mcp/v8-release.txt", "https://raw.githubusercontent.com/jimmarkunas/life-os-v8"
VENDOR = "deploy/buzz-mcp/vendor"  # packages the service imports that the system Python does not have; shipped as vendor/<package>/...
BIN = ("gateway-watch", "honcho-alert", "place-credentials", "selfhost-probe", "store-credential")


def read_manifest(path=MANIFEST):
    return [line.strip() for line in path.read_text().splitlines() if line.strip() and not line.startswith("#")]


def _imports(source):
    out = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            out.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            out.add(node.module)
            out.update(f"{node.module}.{a.name}" for a in node.names)
    return {m for m in out if m == "lifeos" or m.startswith("lifeos.")}


def _vendored(source, root):
    """-> the release paths of the vendored packages this source imports (none when it imports none)."""
    names = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.add(node.module.split(".")[0])
    out = []
    for name in sorted(names):
        folder = root / VENDOR / name
        if folder.is_dir():
            out += [
                f"vendor/{p.relative_to(root / VENDOR).as_posix()}"
                for p in sorted(folder.rglob("*"))
                if p.is_file() and "__pycache__" not in p.parts
            ]
    return out


def _path(module, root):
    base = root.joinpath(*module.split("."))
    for candidate in (base.with_suffix(".py"), base / "__init__.py"):
        if candidate.exists():
            return candidate
    return None


def v8_files(text):
    """The pin -> (commit, {path: sha256}); a line that is neither is refused."""
    lines = [ln.split() for ln in text.splitlines() if ln.strip() and not ln.startswith("#")]
    if not lines:
        return None, {}
    commit, files = lines[0][0], {path: digest for digest, path in lines[1:]}
    if not re.fullmatch(r"[0-9a-f]{40}", commit) or not all(
        re.fullmatch(r"brain/[a-z_]+\.py", path) and re.fullmatch(r"[0-9a-f]{64}", digest)
        for path, digest in files.items()
    ):
        raise SystemExit("v8_pin_malformed")
    return commit, files


def v8_read(pin, path, opener=urllib.request.urlopen):
    """One pinned V8 file, byte for byte what was reviewed, or a stop."""
    commit, files = v8_files(pin)
    with opener(f"{V8_URL}/{commit}/{path}", timeout=20) as reply:
        data = reply.read(1_000_000)
    if hashlib.sha256(data).hexdigest() != files[path]:
        raise SystemExit("v8_hash_mismatch")
    return data


def closure(root=ROOT):
    """-> sorted release paths: every lifeos module the service imports (packages' __init__ included), the two access
    files it reads, and the bin/ tools."""
    seen, todo, files, vendor = set(), [ENTRY, *JOBS], set(), set()
    while todo:
        module = todo.pop()
        if module in seen:
            continue
        seen.add(module)
        path = _path(module, root)
        if path is None:
            continue
        files.add(path.relative_to(root).as_posix())
        vendor.update(_vendored(path.read_text(), root))
        parts = module.split(".")
        todo += [".".join(parts[:i]) for i in range(1, len(parts))]
        todo += sorted(_imports(path.read_text()))
    vendor.update(f"vendor/{path}" for path in v8_files((root / V8).read_text())[1])
    return sorted(files | set(DATA)) + sorted(vendor) + [f"bin/{name}" for name in BIN]


def source_of(release_path):
    if release_path.startswith("bin/"):
        return f"deploy/buzz-mcp/{release_path[4:]}"
    return f"deploy/buzz-mcp/{release_path}" if release_path.startswith("vendor/") else release_path


def _show(commit, path):
    if path.startswith(f"{VENDOR}/brain/"):
        return v8_read(_show(commit, V8).decode(), path[len(VENDOR) + 1 :])
    return subprocess.run(["git", "-C", str(ROOT), "show", f"{commit}:{path}"], check=True, capture_output=True).stdout


def build(commit, out):
    entries = read_manifest()
    with tarfile.open(out, "w:gz") as tar:
        for rel in entries:
            data = _show(commit, source_of(rel))
            info = tarfile.TarInfo(rel)
            info.size, info.mode, info.mtime = len(data), 0o755 if rel.startswith("bin/") else 0o644, 0
            tar.addfile(info, io.BytesIO(data))
            print(f"{hashlib.sha256(data).hexdigest()}  {rel}")


def verify(commit, directory):
    """-> 0 when the directory holds exactly the manifest at that commit, else 1 (each difference printed)."""
    directory = pathlib.Path(directory)
    want = {rel: hashlib.sha256(_show(commit, source_of(rel))).hexdigest() for rel in read_manifest()}
    have = {
        p.relative_to(directory).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in directory.rglob("*")
        if p.is_file() and "__pycache__" not in p.parts
    }
    bad = [f"missing {r}" for r in sorted(set(want) - set(have))] + [
        f"extra {r}" for r in sorted(set(have) - set(want))
    ]
    bad += [f"hash {r}" for r in sorted(set(want) & set(have)) if want[r] != have[r]]
    for line in bad:
        print(line)
    print(f"verify: {len(want)} manifest files, {len(bad)} differences")
    return 1 if bad else 0


def main(argv=None):
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("closure")
    w = sub.add_parser("v8")  # the pinned V8 files at a commit of this repository, into a folder (the refresh release)
    w.add_argument("commit")
    w.add_argument("directory")
    sub.add_parser("manifest")  # rewrite deploy/buzz-mcp/release-manifest.txt from the closure
    b = sub.add_parser("build")
    b.add_argument("commit")
    b.add_argument("out")
    v = sub.add_parser("verify")
    v.add_argument("commit")
    v.add_argument("directory")
    args = ap.parse_args(argv)
    if args.cmd == "closure":
        print("\n".join(closure()))
        return 0
    if args.cmd == "manifest":
        head = [ln for ln in MANIFEST.read_text().splitlines() if ln.startswith("#")]
        MANIFEST.write_text("\n".join(head + closure()) + "\n")
        return 0
    if args.cmd == "v8":
        pin = _show(args.commit, V8).decode()
        for path in v8_files(pin)[1]:
            target = pathlib.Path(args.directory) / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(v8_read(pin, path))
        return 0
    if args.cmd == "build":
        build(args.commit, args.out)
        return 0
    return verify(args.commit, args.directory)


if __name__ == "__main__":
    sys.exit(main())
