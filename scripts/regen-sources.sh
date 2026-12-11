#!/usr/bin/env bash
# Regenerates the raw layer of the archive's newer sources into OUT, with the pinned extractor:
#   OUT/raw/guide-catalog/<edition>/   each Guide courses PDF's entries as printed
#   OUT/raw/guide-programs/<edition>/  each Guide undergraduate PDF's contents, headings and
#                                       requirement table lines as printed
#   OUT/raw/cdr-major-codes/<edition>.csv each CDR major codes list's rows as printed
#   OUT/raw/dapir-top-100/<edition>.csv each DAPIR workbook's rows as printed
# <edition> is the manifest's key and edition number, such as 2025-26.1. Only this raw step reads
# the archive; `clean` and `normalize` read raw/ and clean/ alone.
# Usage: scripts/regen-sources.sh ARCHIVE OUT, where ARCHIVE is a madgrades-pdf-archive checkout.
# Each courses.pdf and undergrad.pdf is downloaded into ARCHIVE once and checked against its
# files.tsv sha256.
set -euo pipefail

archive=$(cd "$1" && pwd)
mkdir -p "$2"
out=$(cd "$2" && pwd)
cd "$(dirname "$0")/.."  # compose.yaml
assets=https://github.com/Madgrades/madgrades-pdf-archive/releases/download/archive-assets
stage="$out/stage"
rm -rf "$stage" "$out/raw/guide-catalog" "$out/raw/guide-programs" "$out/raw/cdr-major-codes" \
  "$out/raw/dapir-top-100"
mkdir -p "$stage/guide-catalog" "$stage/guide-programs" "$stage/cdr-major-codes" \
  "$stage/dapir-top-100" "$out/raw"

# Each manifest row's key (ay:2025-26), edition number and path, as <year>.<n> and the path.
editions() {
  awk -F '\t' 'NR > 1 { sub(/^ay:/, "", $3); print $3 "." $4, $5 }' "$archive/manifest/$1.tsv"
}

# Fetches a release asset named in a folder's files.tsv into the folder, once, and links it into
# the stage as <edition>.pdf. An edition without the file (the June 2017 courses-only build) is
# skipped.
fetch() {
  local name=$1 path=$2 file=$3 into=$4 sha asset
  read -r sha asset < <(awk -F '\t' -v f="$file" '$1 == f { print $3, $6 }' "$archive/${path}files.tsv") || true
  [ -n "${asset:-}" ] || return 0
  local pdf="$archive/$path$file"
  if [ ! -f "$pdf" ] || ! echo "$sha  $pdf" | sha256sum --check --status; then
    curl -fsSL --retry 3 -o "$pdf" "$assets/$asset"
    echo "$sha  $pdf" | sha256sum --check --status || { echo "$pdf: sha256 mismatch" >&2; exit 1; }
  fi
  ln -f "$pdf" "$stage/$into/$name.pdf" 2>/dev/null || cp "$pdf" "$stage/$into/$name.pdf"
}

while read -r name path; do
  fetch "$name" "$path" courses.pdf guide-catalog
  fetch "$name" "$path" undergrad.pdf guide-programs
done < <(editions guide-catalog)

while read -r name path; do
  cp "$archive/$path" "$stage/cdr-major-codes/$name.pdf"
done < <(editions cdr-major-codes)

while read -r name path; do
  cp "$archive/$path" "$stage/dapir-top-100/$name.xlsx"
done < <(editions dapir-top-100)

run() {
  PDF_ARCHIVE="$archive" docker compose run --rm -u "$(id -u):$(id -g)" -v "$out:/regen" extractor "$@"
}
inside() { for f in "$stage/$1"/*; do echo "/regen/stage/$1/$(basename "$f")"; done; }
mapfile -t pdfs < <(inside guide-catalog)
mapfile -t workbooks < <(inside dapir-top-100)
mapfile -t undergrad < <(inside guide-programs)
mapfile -t lists < <(inside cdr-major-codes)
run catalog -o /regen/raw/guide-catalog "${pdfs[@]}"
run programs -o /regen/raw/guide-programs "${undergrad[@]}"
run cdr-major-codes -o /regen/raw/cdr-major-codes "${lists[@]}"
run dapir-top100 -o /regen/raw/dapir-top-100 "${workbooks[@]}"
rm -rf "$stage"
