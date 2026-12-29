#!/bin/sh
# Build the refresh release tarball from one commit: the lifeos package, the sync and cleanup tools, the vendored driver, the alert counter and the units (the refresh and its five people jobs).
#   sh lifeos/edge/graph_refresh/build_release.sh <commit> <out.tgz>
set -eu
commit="${1:?usage: build_release.sh <commit> <out.tgz>}"; out="${2:?usage: build_release.sh <commit> <out.tgz>}"
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
git archive "$commit" lifeos tools/graph_index_sync.py tools/graph_people_job.py tools/graph_index_clean.py tools/graph_index_clean_scheduled.py tools/brain_refresh.py deploy/buzz-mcp/vendor lifeos/edge/graph_refresh | tar -x -C "$tmp"
mkdir -p "$tmp/bin" "$tmp/deploy"
cp "$tmp/lifeos/edge/graph_refresh/bin/graph-refresh-alert" "$tmp/bin/"
cp "$tmp/lifeos/edge/graph_refresh/oracle/"*.service "$tmp/lifeos/edge/graph_refresh/oracle/"*.timer "$tmp/deploy/"
mv "$tmp/deploy/buzz-mcp/vendor" "$tmp/vendor"; rm -rf "$tmp/deploy/buzz-mcp"
python3 "$(dirname "$0")/../../../tools/buzz_release.py" v8 "$commit" "$tmp/vendor"
tar -czf "$out" -C "$tmp" .
shasum -a 256 "$out" | cut -d' ' -f1
