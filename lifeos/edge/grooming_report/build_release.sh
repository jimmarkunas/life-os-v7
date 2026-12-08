#!/bin/sh
# Build the grooming report release tarball from one commit: the lifeos package, the sync helper, the vendored driver, the run script and the four units.
#   sh lifeos/edge/grooming_report/build_release.sh <commit> <out.tgz>
set -eu
commit="${1:?usage: build_release.sh <commit> <out.tgz>}"; out="${2:?usage: build_release.sh <commit> <out.tgz>}"
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
git archive "$commit" lifeos tools/graph_index_sync.py deploy/buzz-mcp/vendor | tar -x -C "$tmp"
mkdir -p "$tmp/bin" "$tmp/deploy"
cp "$tmp/lifeos/edge/grooming_report/bin/grooming-report-run" "$tmp/bin/"
cp "$tmp/lifeos/edge/grooming_report/oracle/"*.service "$tmp/lifeos/edge/grooming_report/oracle/"*.timer "$tmp/deploy/"
mv "$tmp/deploy/buzz-mcp/vendor" "$tmp/vendor"; rm -rf "$tmp/deploy/buzz-mcp"
tar -czf "$out" -C "$tmp" .
shasum -a 256 "$out" | cut -d' ' -f1
