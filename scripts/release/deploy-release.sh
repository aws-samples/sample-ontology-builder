#!/bin/bash
# Deploy a commit with green CI on main from a clean, separate tree, under the deploy lock.
#   mise run release:deploy <commit>
set -euo pipefail
[ "$#" -eq 1 ] || { echo "usage: release:deploy <commit>"; exit 9; }
root=$(git rev-parse --show-toplevel)
cd "$root"
sha=$(git rev-parse "$1^{commit}")
record=$(git rev-parse "${KNORIA_CI_OF_RECORD:-$sha}^{commit}")
if [ "$record" != "$sha" ]; then
  git fetch -q origin main
  git merge-base --is-ancestor "$record" origin/main || {
    echo "CI OF RECORD ${record:0:8} is not on main"; exit 2; }
  # A descendant with one parent is not main's merge of the side commit.
  read -r -a parents <<<"$(git rev-list --parents -n1 "$record")"
  [ "${#parents[@]}" -ge 3 ] && printf '%s\n' "${parents[@]:1}" | grep -qx "$sha" || {
    echo "CI OF RECORD ${record:0:8} does not merge ${sha:0:8}"; exit 2; }
fi
# KNORIA_CI_SKIP="<the user's words>": deployed before its CI ends, on the user's say
# (2026-10-07); every other gate holds, and the CI result is read after.
if [ -n "${KNORIA_CI_SKIP:-}" ]; then
  echo "CI NOT AWAITED for ${record:0:8}: $KNORIA_CI_SKIP"
else
  mise exec -- uv run -q python scripts/ci_status.py green "$record" || {
    echo "NO GREEN CI PIPELINE for ${record:0:8}: not deploying"; exit 2; }
  echo "CI green for ${record:0:8} (GitLab; deploying ${sha:0:8})"
fi
# Defaults stay beside the calling checkout; paths can be set for another layout.
deploy_tree=${KNORIA_DEPLOY_TREE:-$root/../knoria-deploy}
logs=$(mktemp -d "${TMPDIR:-/tmp}/knoria-deploy.XXXXXX")
echo "logs: $logs"
cd "$deploy_tree"
export MISE_TRUSTED_CONFIG_PATHS=$PWD/mise.toml
# Pass values as arguments: a ref or a path never becomes code in the locked shell.
# The lock covers the checkout as well as the deploy, so two releases cannot swap its tree.
lockf -k /tmp/knoria-deploy.lock bash -euo pipefail -s -- "$root" "$sha" "$logs" <<'DEPLOY'
root=$1
sha=$2
logs=$3
[ -z "$(git status --porcelain --untracked-files=normal)" ] || { echo "deploy tree dirty"; exit 9; }
if [ -f packages/infra/cdk.context.json ]; then
  cp packages/infra/cdk.context.json "$logs/cdk.context.json"
fi
git fetch -q "$root" "$sha"
git checkout -q --detach "$sha"
if [ ! -f packages/infra/cdk.context.json ] && [ -f "$logs/cdk.context.json" ]; then
  cp "$logs/cdk.context.json" packages/infra/cdk.context.json
fi
grep -q '^KNORIA_SPLIT_QUESTIONS=1$' local.env || { echo "local.env lost the split line"; exit 9; }
mise exec -- bash -euo pipefail -s -- "$sha" "$logs" <<'APP'
sha=$1
logs=$2
test "$(git rev-parse HEAD)" = "$sha"
uv sync -q --frozen
pnpm install --frozen-lockfile >"$logs/install.log" 2>&1
pnpm --filter @knoria/web build >"$logs/web.log" 2>&1
# The diff names the prompt set deploy-app will store and pin (scripts/ops/prompts.py).
prompt_set=$(uv run -q python -c 'from core.prompts import bundled_id; print(bundled_id())')
(cd packages/infra && KNORIA_PROMPT_SET=$prompt_set KNORIA_COMMIT=$sha pnpm exec cdk diff Knoria-App --exclusively >"$logs/cdkdiff.log" 2>&1)
if grep -q 'IAM Statement Changes\|IAM Policy Changes' "$logs/cdkdiff.log" && [ "${KNORIA_APPROVAL:-}" != never ]; then
  echo 'IAM CHANGE in the diff: write its security-diff row, then KNORIA_APPROVAL=never'; exit 3
fi
# A function that answers questions keeps the split flag it runs with: its value changed,
# added or removed is refused. One that also drops its question engine (KNORIA_SPEC_ENGINE)
# no longer answers (2026-10-10: the MCP function handing its questions to a worker of its
# own), and its flag goes with it.
if awk '/^\[.\] /{if (s && !e) f=1; s=0; e=0}
         /\.KNORIA_SPLIT_QUESTIONS/{s=1}
         /Removed: \.KNORIA_SPEC_ENGINE/{e=1}
         END{if (s && !e) f=1; exit !f}' "$logs/cdkdiff.log"; then
  echo 'SPLIT FLAG WOULD CHANGE: not deploying'; exit 4
fi
if awk '/^\[.\] /{c=($2 ~ /^AWS::Cognito::/)} c && (/^\[-\]/ || /replace/){print; f=1} END{exit !f}' "$logs/cdkdiff.log"; then
  echo 'COGNITO REPLACEMENT OR REMOVAL in the diff: not deploying, ask the user'; exit 5
fi
if grep -q '^\[.\] AWS::Cognito::' "$logs/cdkdiff.log" && [ -z "${KNORIA_COGNITO_READ:-}" ]; then
  echo 'COGNITO CHANGE in the diff: read it, then KNORIA_COGNITO_READ=<what you read>'
  grep -A8 '^\[.\] AWS::Cognito::' "$logs/cdkdiff.log"; exit 5
fi
grep -E '^\[.\] (AWS|Custom)::' "$logs/cdkdiff.log" || true
echo "== deploy-app $(date -u +%T)"
mise run deploy-app
echo "== done $(date -u +%T)"
APP
DEPLOY
