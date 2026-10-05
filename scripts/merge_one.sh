#!/bin/bash
# Merge one reviewed branch into main and push it: CI on the company GitLab (origin) runs the
# full suite on the pushed commit and is the gate of record (BRIEF §8.3; GitHub is a push mirror
# with no CI since 2026-10-05); here only what is fast and local runs:
# lint (ruff, mypy, the plan types, the web's), rollback-check against the deployed release, and
# the commit hooks (the staged change's ruff and tests). Kept in the repository so a reboot
# that wipes /tmp does not take it.
#   scripts/merge_one.sh REF [ACCEPTED_SHA]   (on main, in the main worktree)
set -euo pipefail
ref=$1
accepted=${2:-}
cd "$(git rev-parse --show-toplevel)"

fail() { echo "merge-one: $*" >&2; exit 1; }
[ ! -e /tmp/knoria-freeze ] || fail "frozen (/tmp/knoria-freeze)"
[ "$(git branch --show-current)" = main ] || fail "run it on main"
[ -z "$(git status --porcelain --untracked-files=no)" ] || fail "main has tracked changes"
git fetch -q origin
[ "$(git rev-parse main)" = "$(git rev-parse origin/main)" ] || fail "main and origin/main differ"

sha=$(git rev-parse "$ref^{commit}")
if [ -n "$accepted" ] && [ "${sha#"$accepted"}" = "$sha" ]; then
  fail "$ref is $sha, not the accepted $accepted"
fi

# A red main is fixed forward before anything else lands on it.
ci=$(uv run python scripts/ci_status.py last) || fail "no finished pipeline on main ($ci)"
[ "${ci%% *}" = success ] || fail "main's last finished pipeline is ${ci}: fix it forward first"

# The branch's commits pass the hooks, whatever made them: refused before the merge.
uv run python scripts/precommit.py --range "HEAD..$sha" || fail "a commit of $ref fails the hooks"

# An accepted unit waiting its turn is not made to conflict by this merge (merge_queue.sh).
scripts/merge_queue.sh "$sha" || fail "it would make an accepted unit conflict: merge that first, or its author re-merges"

before=$(git rev-parse HEAD)
abort() { [ -f "$(git rev-parse --git-dir)/MERGE_HEAD" ] && git merge --abort; }
trap 'abort' ERR
git merge --no-ff --no-commit "$ref" || fail "conflicts: the branch's author merges main in"

changed=$(git diff --cached --name-only)
if grep -qx 'uv.lock' <<<"$changed"; then uv sync -q; fi
if grep -qx 'pnpm-lock.yaml' <<<"$changed"; then pnpm install --frozen-lockfile --silent; fi
mise run lint
mise run rollback-check
git commit --no-edit
trap - ERR

[ "$(git rev-parse HEAD^1)" = "$before" ] || fail "main moved during the merge"
git push origin main
queue=${KNORIA_MERGE_QUEUE:-$(git rev-parse --git-common-dir)/knoria/merge-queue}
if [ -f "$queue" ]; then grep -v "^${sha:0:8}" "$queue" >"$queue.tmp" || true; mv "$queue.tmp" "$queue"; fi
echo "merge-one: $(git rev-parse --short HEAD) pushed; CI runs the full suite on it"
