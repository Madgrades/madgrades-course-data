#!/usr/bin/env bash
# Regenerates the clean tables of the archive's newer sources into OUT, with the pinned extractor:
#   OUT/guide-catalog/<edition>/  from catalog/<edition>/ (each courses.pdf is a release asset)
#   OUT/dapir-top-100/<year>/     from dapir/top-100/<year>/
# Usage: scripts/regen-sources.sh ARCHIVE OUT, where ARCHIVE is a madgrades-pdf-archive checkout.
# Each courses.pdf is downloaded into ARCHIVE once and checked against its files.tsv sha256.
set -euo pipefail

archive=$(cd "$1" && pwd)
mkdir -p "$2"
out=$(cd "$2" && pwd)
cd "$(dirname "$0")/.."  # compose.yaml
assets=https://github.com/Madgrades/madgrades-pdf-archive/releases/download/archive-assets

editions=()
for files in "$archive"/catalog/*/files.tsv; do
  edition=$(basename "$(dirname "$files")")
  read -r sha asset < <(awk -F '\t' '$1 == "courses.pdf" { print $3, $6 }' "$files")
  pdf="$archive/catalog/$edition/courses.pdf"
  if [ ! -f "$pdf" ] || ! echo "$sha  $pdf" | sha256sum --check --status; then
    curl -fsSL --retry 3 -o "$pdf" "$assets/$asset"
    echo "$sha  $pdf" | sha256sum --check --status || { echo "$pdf: sha256 mismatch" >&2; exit 1; }
  fi
  editions+=("/archive/catalog/$edition")
done

run() {
  PDF_ARCHIVE="$archive" docker compose run --rm -u "$(id -u):$(id -g)" -v "$out:/regen" extractor "$@"
}
rm -rf "$out/guide-catalog" "$out/dapir-top-100"
run catalog -o /regen/guide-catalog "${editions[@]}"
run dapir-top100 -o /regen/dapir-top-100 /archive/dapir/top-100
