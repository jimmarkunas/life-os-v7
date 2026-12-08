#!/bin/sh
# Build the Notion grooming release tarball from one commit: the lifeos package, the run script and the three units.
#   sh lifeos/edge/notion_grooming/build_release.sh <commit> <out.tgz>
set -eu
commit="${1:?usage: build_release.sh <commit> <out.tgz>}"; out="${2:?usage: build_release.sh <commit> <out.tgz>}"
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
git archive "$commit" lifeos | tar -x -C "$tmp"
mkdir -p "$tmp/bin" "$tmp/deploy"
cp "$tmp/lifeos/edge/notion_grooming/bin/notion-grooming-run" "$tmp/bin/"
cp "$tmp/lifeos/edge/notion_grooming/oracle/"*.service "$tmp/lifeos/edge/notion_grooming/oracle/"*.timer "$tmp/deploy/"
tar -czf "$out" -C "$tmp" .
shasum -a 256 "$out" | cut -d' ' -f1
