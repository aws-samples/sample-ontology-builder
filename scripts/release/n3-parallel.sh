#!/bin/bash
# N=3 for two suites on one project and a third alongside, warming the shared cache first.
#   mise run release:postcheck <name> <version>
set -euo pipefail
[ "$#" -eq 2 ] || { echo "usage: release:postcheck <name> <version>"; exit 9; }
name=$1
version=$2
case "$name" in ''|.|..|*[!a-zA-Z0-9_.-]*) echo 'name must be a single file name'; exit 9 ;; esac
case "$version" in ''|*[!0-9]*) echo 'version must be an integer'; exit 9 ;; esac
root=$(git rev-parse --show-toplevel)
config=$root/docs/local/ops/n3.env
# The config belongs to the calling tree; its relative gold paths belong to the eval tree.
# shellcheck source=/dev/null
[ ! -f "$config" ] || source "$config"
: "${KNORIA_N3_PROJECT:?set KNORIA_N3_PROJECT in docs/local/ops/n3.env}"
: "${KNORIA_N3_GOLD:?set KNORIA_N3_GOLD in docs/local/ops/n3.env}"
: "${KNORIA_N3_CUSTOMER_GOLD:?set KNORIA_N3_CUSTOMER_GOLD in docs/local/ops/n3.env}"
: "${KNORIA_N3_PARALLEL_PROJECT:?set KNORIA_N3_PARALLEL_PROJECT in docs/local/ops/n3.env}"
: "${KNORIA_N3_PARALLEL_GOLD:?set KNORIA_N3_PARALLEL_GOLD in docs/local/ops/n3.env}"
: "${KNORIA_N3_PARALLEL_VERSION:?set KNORIA_N3_PARALLEL_VERSION in docs/local/ops/n3.env}"
cd "${KNORIA_EVAL_TREE:-$root/../knoria-evals}"
export MISE_TRUSTED_CONFIG_PATHS=$PWD/mise.toml
primary_stem=${KNORIA_N3_PRIMARY_STEM:-primary}
parallel_stem=${KNORIA_N3_PARALLEL_STEM:-parallel}
customer_stem=${KNORIA_N3_CUSTOMER_STEM:-customer}
for stem in "$primary_stem" "$parallel_stem" "$customer_stem"; do
  case "$stem" in ''|.|..|*[!a-zA-Z0-9_.-]*) echo 'report stem must be a single file name'; exit 9 ;; esac
done
out_dir=docs/local/eval/$name
mkdir -p "$out_dir"
one() { # <project> <gold> <version> <out-stem>
  local out=$out_dir/$4.json log=$out_dir/$4.log try
  for try in 1 2; do
    # A previous release or failed attempt's report must not count as this attempt's success.
    rm -f "$out"
    if mise exec -- uv run python scripts/release/ops_deployed.py evaluate "$1" "$2" --version "$3" --out "$out" >"$log" 2>&1 && [ -s "$out" ]; then
      echo "$4: $(grep -E 'v2 QuerySpec' "$log" | tail -1 | cut -d'(' -f1) | throttles=$(grep -ciE 'Throttl|TooManyRequests|QUEUED.*reject' "$log" || true)"
      return 0
    fi
    echo "$4 try $try failed: $(grep -m1 -E 'Error|Timeout' "$log" | cut -c1-100 || true)"
  done
  echo "$4 FAILED"
  return 1
}
# Preserve the warm-up and parallel schedule; collect every child's exit status.
(
  failed=0
  for i in 1 2 3; do
    one "$KNORIA_N3_PARALLEL_PROJECT" "$KNORIA_N3_PARALLEL_GOLD" "$KNORIA_N3_PARALLEL_VERSION" "$parallel_stem-$i" || failed=1
  done
  exit "$failed"
) &
pids=("$!")
failed=0
one "$KNORIA_N3_PROJECT" "$KNORIA_N3_GOLD" "$version" "$primary_stem-1" || failed=1
for i in 2 3; do
  one "$KNORIA_N3_PROJECT" "$KNORIA_N3_GOLD" "$version" "$primary_stem-$i" &
  pids+=("$!")
done
for i in 1 2 3; do
  one "$KNORIA_N3_PROJECT" "$KNORIA_N3_CUSTOMER_GOLD" "$version" "$customer_stem-$i" &
  pids+=("$!")
done
for pid in "${pids[@]}"; do wait "$pid" || failed=1; done
[ "$failed" -eq 0 ] || { echo 'POSTCHECK FAILED'; exit 1; }
echo "DONE $(date -u +%T)"
