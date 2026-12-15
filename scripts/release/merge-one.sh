#!/bin/bash
# Merge one reviewed commit through the hooks and local gates; CI on main runs the suite.
#   mise run release:merge <commit> <branch-name>
set -euo pipefail
[ "$#" -eq 2 ] || { echo "usage: release:merge <commit> <branch-name>"; exit 9; }
root=$(git rev-parse --show-toplevel)
cd "$root"
for freeze in "$root/docs/local/ops/freeze" /tmp/knoria-freeze; do
  [ ! -e "$freeze" ] || { echo "FROZEN: $(cat "$freeze")"; exit 9; }
done
[ "$(git branch --show-current)" = main ] || { echo "not on main"; exit 9; }
[ -z "$(git status --porcelain --untracked-files=no)" ] || { echo "main tree dirty"; exit 9; }
git fetch -q origin main
[ "$(git rev-parse HEAD)" = "$(git rev-parse origin/main)" ] || {
  echo "main and origin/main differ: settle that first"; exit 9; }
sha=$(git rev-parse "$1^{commit}")
branch=$2
# Branch names can contain slashes; they are messages, never shell code or log paths.
logs=$(mktemp -d "${TMPDIR:-/tmp}/knoria-merge.XXXXXX")
echo "logs: $logs"
last=$(mise exec -- uv run -q python scripts/ci_status.py last) || {
  echo "CI STATUS NOT READ (scripts/ci_status.py last): not merging"; exit 4; }
case "$last" in
  success\ *) ;;
  *) red=${last##* }
     if git merge-base --is-ancestor 3cb63edd "$red" 2>/dev/null; then
       echo "CI RED ON MAIN ($last): fix forward first (no override past the CI fix)"; exit 4
     elif [ -n "${KNORIA_CI_RED_OK:-}" ]; then
       echo "CI red on main ($last, before the CI fix), allowed: $KNORIA_CI_RED_OK"
     else echo "CI RED ON MAIN ($last): fix forward first"; exit 4; fi ;;
esac
mise exec -- uv run python scripts/precommit.py --range "HEAD..$sha" >"$logs/range.log" 2>&1 || {
  echo "HOOK BYPASS in $branch:"; head -5 "$logs/range.log"; exit 2; }
# The shared queue checker also resolves abbreviated ids and refuses unknown queued commits.
queue_status=0
scripts/merge_queue.sh "$sha" >"$logs/queue.log" 2>&1 || queue_status=$?
if [ "$queue_status" -ne 0 ]; then
  cat "$logs/queue.log"
  [ "$queue_status" -eq 6 ] && [ -n "${KNORIA_QUEUE_OK:-}" ] || exit "$queue_status"
  echo "QUEUE BREAK allowed: $KNORIA_QUEUE_OK"
fi
if ! git merge --no-ff --no-commit "$sha" >"$logs/merge.log" 2>&1; then
  conflicts=$(git diff --name-only --diff-filter=U)
  [ -n "$conflicts" ] || { cat "$logs/merge.log"; exit 2; }
  while IFS= read -r file; do
    case "$file" in
      docs/operations/security-changes.md)
        mise exec -- uv run python scripts/release/append_union.py "$file" || {
          git merge --abort; exit 2; } ;;
      *) echo "MERGE FAILED $branch: $file"; git merge --abort; exit 2 ;;
    esac
    git add "$file"
  done <<<"$conflicts"
  echo "known conflicts resolved (both sides kept)"
fi
git rev-parse -q --verify MERGE_HEAD >/dev/null || { echo "NOTHING MERGED $branch"; exit 2; }
git commit -q -m "Merge branch '$branch'" >"$logs/commit.log" 2>&1 || {
  echo "COMMIT FAILED $branch (hook)"; head -5 "$logs/commit.log"
  git merge --abort; exit 2; }
head=$(git rev-parse HEAD)
echo "merged $branch as ${head:0:8}"
if ! git diff --quiet HEAD^1 HEAD -- pnpm-lock.yaml; then
  mise exec -- pnpm install --frozen-lockfile >"$logs/pnpm.log" 2>&1 || {
    echo "PNPM INSTALL FAILED"; exit 1; }
fi
if ! git diff --quiet HEAD^1 HEAD -- uv.lock; then
  mise exec -- uv sync --frozen -q >"$logs/uv.log" 2>&1 || {
    echo "UV SYNC FAILED"; exit 1; }
fi
# Lint runs mypy among its steps (mise.toml [tasks.lint]); a failure names the step that
# failed, the last one mise printed, and the end of its output.
mise run lint >"$logs/lint.log" 2>&1 || {
  step=$(grep -E '^\[lint\] \$ ' "$logs/lint.log" | tail -1 | sed -E 's/^\[lint\] \$ //') || true
  echo "LINT FAILED at: ${step:-an unnamed step} ($logs/lint.log)"; tail -15 "$logs/lint.log"; exit 1; }
mise exec -- uv run python scripts/rollback_check.py >"$logs/rollback.log" 2>&1 || {
  echo "ROLLBACK-CHECK FAILED"; tail -4 "$logs/rollback.log"; exit 1; }
grep -E ' read$' "$logs/rollback.log" | tail -1 || true
[ "$(git rev-parse HEAD)" = "$head" ] || { echo "MAIN MOVED during the gates"; exit 3; }
echo "GREEN $branch ${head:0:8} (local: hooks, lint with mypy, rollback-check; CI runs the suite)"
git push -q origin main >"$logs/push.log" 2>&1 || {
  echo "PUSH FAILED $branch"; tail -3 "$logs/push.log"; exit 5; }
echo "pushed main ${head:0:8}"
queue=${KNORIA_MERGE_QUEUE:-$(git rev-parse --git-common-dir)/knoria/merge-queue}
if [ -f "$queue" ]; then
  # Match resolved commits, not a branch name or a regexp supplied on the command line.
  while IFS= read -r line || [ -n "$line" ]; do
    read -r unit _ <<<"$line"
    case "$unit" in ''|\#*) printf '%s\n' "$line"; continue ;; esac
    queued=$(git rev-parse -q --verify "$unit^{commit}") || queued=''
    [ "$queued" = "$sha" ] || printf '%s\n' "$line"
  done <"$queue" >"$queue.tmp"
  mv "$queue.tmp" "$queue"
fi
