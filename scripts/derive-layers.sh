#!/usr/bin/env bash
# Derives clean/ from raw/ and tables/ from clean/ into OUT, with the pinned extractor. Each step
# runs in a container that sees only the layer before it, read-only, with no network and no PDF
# archive, so neither can reach back to a PDF, a workbook or a release asset.
# Usage: scripts/derive-layers.sh RAW OUT  (writes OUT/clean and OUT/tables)
set -euo pipefail

raw=$(cd "$1" && pwd)
rm -rf "$2/clean" "$2/tables"
mkdir -p "$2/clean" "$2/tables"
out=$(cd "$2" && pwd)
image=$(grep -o 'ghcr.io/[^ ]*@sha256:[0-9a-f]*' "$(dirname "$0")/../compose.yaml")

step() {
  local input=$1 output=$2
  shift 2
  docker run --rm --network none -u "$(id -u):$(id -g)" \
    -v "$input:/in:ro" -v "$output:/out" "$image" "$@"
}
step "$raw" "$out/clean" clean --strict -o /out /in
step "$out/clean" "$out/tables" normalize -o /out /in
