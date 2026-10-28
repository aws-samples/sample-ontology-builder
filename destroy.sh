#!/usr/bin/env bash
#
# Knoria: delete every Knoria stack in this account, and what the stacks keep on purpose
# (run from AWS CloudShell; docs/DEPLOY-CLOUDSHELL.md).
#
# A CodeBuild project (destroy-codebuild.yml) runs scripts/cloudshell/build-destroy.sh,
# so the hour CloudFront, Neptune and the VPC functions take to go does not depend on
# this shell. It deletes the install in one region, in this order:
#   Knoria-App, Knoria-Ontop, the region's edge stack (Knoria-Edge-<region>, us-east-1);
#   the Neptune cluster, Knoria-Graph; Knoria-Data; then what they retained: the DynamoDB
#   table, the S3 buckets (every version), the S3 Vectors bucket, the Cognito user pool,
#   the Glue databases knoria_* and kcopy_*, log groups by Knoria's names, and the
#   region's worker role (text2sql-api-role-<region>) when deploy.sh created it.
# An install in another region of the account is not touched. One deployed before region
# names (Knoria-Edge, text2sql-api-role) has them deleted only when they are this region's
# (scripts/cloudshell/build-destroy.sh, step 0). Only resources of a Knoria stack, or named
# by Knoria's prefixes, are touched. CDK's bootstrap (CDKToolkit) and anything else stay.
#
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
STACK_NAME="knoria-codebuild-destroy"
TEMPLATE_FILE="$SCRIPT_DIR/destroy-codebuild.yml"
TEARDOWN_SCRIPT="$SCRIPT_DIR/scripts/cloudshell/build-destroy.sh"
REGION_FLAG=""
# shellcheck source=scripts/cloudshell/region.sh
source "$SCRIPT_DIR/scripts/cloudshell/region.sh"
ASSUME_YES=""
KEEP_DATA=""
PURGE_BUCKET=""
RUN_PREFLIGHT=""

usage() {
  cat <<EOF
Usage: ./destroy.sh [OPTIONS]

  --keep-data            Delete the app only: Knoria-App, Knoria-Ontop, the edge stack.
                           Knoria-Data, Knoria-Graph, the user pool and the Glue
                           databases stay (a later deploy.sh uses them again).
  --purge-deploy-bucket  Also empty and delete the deploy bucket deploy.sh made.
  --region REGION        The app's region, without asking. Without it, a terminal is
                           asked (a menu, the region Knoria is found in preselected);
                           with no terminal, this shell's region (AWS_REGION) is used.
  --yes                  Do not ask for confirmation.
  --preflight            Only run the read-only checks (preflight.sh), then exit.
  --help                 Show this help.
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --keep-data) KEEP_DATA=1; shift ;;
    --purge-deploy-bucket) PURGE_BUCKET=1; shift ;;
    --region) REGION_FLAG="${2:?}"; shift 2 ;;
    --yes) ASSUME_YES=1; shift ;;
    --preflight) RUN_PREFLIGHT=1; shift ;;
    --help | -h) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage >&2; exit 1 ;;
  esac
done

ACCOUNT_ID=$(aws sts get-caller-identity --region "$EDGE_REGION" --query Account --output text)

FOUND=()
if [[ -z "$REGION_FLAG" && -t 0 ]]; then
  echo "Looking for Knoria stacks in ${#KNORIA_REGIONS[@]} regions ..."
  mapfile -t FOUND < <(knoria_regions | sort)
fi
resolve_region "$REGION_FLAG" "${FOUND[@]}"
require_region_enabled
echo "Account: $ACCOUNT_ID  Region: $REGION ($REGION_FROM)"

if [[ -n "$RUN_PREFLIGHT" ]]; then
  echo ""
  exec bash "$SCRIPT_DIR/preflight.sh" --region "$REGION" --no-model-calls
fi
[[ -f "$TEARDOWN_SCRIPT" ]] || { echo "missing $TEARDOWN_SCRIPT" >&2; exit 1; }

install_names
echo ""
echo "Knoria stacks here:"
for pair in "Knoria-App $REGION" "Knoria-Ontop $REGION" "$EDGE_STACK $EDGE_REGION" \
  "Knoria-Graph $REGION" "Knoria-Data $REGION"; do
  read -r stack region <<<"$pair"
  status=$(stack_status "$stack" "$region" || echo unreadable)
  echo "  $stack ($region): ${status/#NONE/not there}"
done
if [[ -n "$REGIONAL_NAMES" && "$(stack_status "$LEGACY_EDGE_STACK" "$EDGE_REGION" || true)" != NONE ]]; then
  echo "  ($LEGACY_EDGE_STACK in $EDGE_REGION is an install's made before region names: deleted"
  echo "   only if it serves $REGION)"
fi
others=$(printf '%s\n' "${FOUND[@]}" | grep -vx "$REGION" | tr '\n' ' ' || true)
[[ -n "${others// /}" ]] && echo "Knoria in other regions, not touched: $others"
echo ""
if [[ -n "$KEEP_DATA" ]]; then
  echo "This deletes the Knoria app in $ACCOUNT_ID, region $REGION; its data (Knoria-Data,"
  echo "Knoria-Graph, the user pool, the Glue databases) stays."
else
  echo "This DELETES Knoria in $ACCOUNT_ID, region $REGION, with all its data: every project,"
  echo "document, upload, copied warehouse, knowledge graph and sign-in. No backup is kept"
  echo "(the table's point-in-time recovery and Neptune's backups go with them)."
fi
if [[ -z "$ASSUME_YES" ]]; then
  read -r -p "Type the account ID ($ACCOUNT_ID) to delete Knoria in $REGION: " confirm
  [[ "$confirm" == "$ACCOUNT_ID" ]] || { echo "Cancelled."; exit 0; }
fi

# --------------------------------------------------------------------------
# The teardown script, uploaded to the deploy bucket
# --------------------------------------------------------------------------
DEPLOY_BUCKET="knoria-deploy-src-${ACCOUNT_ID}-${REGION}"
SCRIPT_KEY="destroy/$(date -u +%Y%m%d-%H%M%S)/build-destroy.sh"
if ! aws s3api head-bucket --bucket "$DEPLOY_BUCKET" 2>/dev/null; then
  # S3 refuses a LocationConstraint of us-east-1 (its default).
  if [[ "$REGION" == us-east-1 ]]; then
    aws s3api create-bucket --bucket "$DEPLOY_BUCKET" --region "$REGION" >/dev/null
  else
    aws s3api create-bucket --bucket "$DEPLOY_BUCKET" --region "$REGION" \
      --create-bucket-configuration "LocationConstraint=$REGION" >/dev/null
  fi
  aws s3api put-public-access-block --bucket "$DEPLOY_BUCKET" --public-access-block-configuration \
    "BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true"
fi
aws s3 cp --quiet "$TEARDOWN_SCRIPT" "s3://$DEPLOY_BUCKET/$SCRIPT_KEY"

# Set once the destroy stack exists: the EXIT trap deletes it however this ends. A build
# still running is stopped first on Ctrl-C; when the shell itself ended (a hangup), it
# is left to finish, and running destroy.sh again later removes the stack.
CODEBUILD_STACK_TO_CLEAN=""
BUILD_ID=""
HUNG_UP=""
build_status() {
  aws codebuild batch-get-builds --ids "$1" --region "$REGION" \
    --query 'builds[0].buildStatus' --output text 2>/dev/null || true
}
cleanup() {
  [[ -n "$CODEBUILD_STACK_TO_CLEAN" ]] || return 0
  if [[ -n "$BUILD_ID" && "$(build_status "$BUILD_ID")" == IN_PROGRESS ]]; then
    if [[ -n "$HUNG_UP" ]]; then
      echo "The shell ended; teardown build $BUILD_ID keeps running." >&2
      return 0
    fi
    echo "Stopping teardown build $BUILD_ID ..." >&2
    aws codebuild stop-build --id "$BUILD_ID" --region "$REGION" >/dev/null 2>&1 || true
    for _ in $(seq 1 24); do
      [[ "$(build_status "$BUILD_ID")" != IN_PROGRESS ]] && break
      sleep 5
    done
  fi
  echo "Deleting the destroy stack $CODEBUILD_STACK_TO_CLEAN ..." >&2
  aws cloudformation delete-stack --stack-name "$CODEBUILD_STACK_TO_CLEAN" --region "$REGION" 2>/dev/null || true
}
trap cleanup EXIT
trap 'exit 130' INT TERM
trap 'HUNG_UP=1; exit 129' HUP

# An earlier run whose shell ended may still be tearing down: it is not run twice.
if aws cloudformation describe-stacks --stack-name "$STACK_NAME" --region "$REGION" >/dev/null 2>&1; then
  earlier=$(aws codebuild list-builds-for-project --project-name "$STACK_NAME" --region "$REGION" \
    --query 'ids[0]' --output text 2>/dev/null || true)
  if [[ -n "$earlier" && "$earlier" != None && "$(build_status "$earlier")" == IN_PROGRESS ]]; then
    echo "teardown build $earlier is still running; wait for it, then run destroy.sh again" >&2
    exit 1
  fi
fi

echo ""
echo "Creating the destroy stack $STACK_NAME ..."
CODEBUILD_STACK_TO_CLEAN="$STACK_NAME"
aws cloudformation deploy --stack-name "$STACK_NAME" --template-file "$TEMPLATE_FILE" \
  --capabilities CAPABILITY_IAM --region "$REGION" --no-fail-on-empty-changeset \
  --parameter-overrides "SourceBucket=$DEPLOY_BUCKET" "ScriptKey=$SCRIPT_KEY" "KeepData=$KEEP_DATA"
PROJECT_NAME=$(aws cloudformation describe-stacks --stack-name "$STACK_NAME" --region "$REGION" \
  --query "Stacks[0].Outputs[?OutputKey=='ProjectName'].OutputValue | [0]" --output text)
LOG_GROUP="/aws/codebuild/$PROJECT_NAME"

BUILD_ID=$(aws codebuild start-build --project-name "$PROJECT_NAME" --region "$REGION" \
  --query 'build.id' --output text)
echo "  Build:   $BUILD_ID"
echo "  Console: https://$REGION.console.aws.amazon.com/codesuite/codebuild/projects/$PROJECT_NAME/build/$BUILD_ID"
echo "  Logs:    aws logs tail $LOG_GROUP --follow --region $REGION"
echo ""
echo "Waiting for the teardown (about 30-60 minutes) ..."

LAST_PHASE=""
STATUS=""
MISSED=0
while true; do
  if ! read -r STATUS PHASE < <(aws codebuild batch-get-builds --ids "$BUILD_ID" --region "$REGION" \
    --query 'builds[0].[buildStatus,currentPhase]' --output text 2>/dev/null) || [[ -z "$STATUS" ]]; then
    MISSED=$((MISSED + 1))
    [[ $MISSED -lt 30 ]] || { echo "the build's status could not be read for 10 minutes" >&2; exit 1; }
    sleep 20
    continue
  fi
  MISSED=0
  if [[ "$PHASE" != "$LAST_PHASE" ]]; then
    echo "  $(date -u +%H:%M:%SZ) phase $PHASE"
    LAST_PHASE="$PHASE"
  fi
  [[ "$STATUS" == IN_PROGRESS ]] || break
  sleep 20
done

echo ""
aws logs tail "$LOG_GROUP" --since 4h --region "$REGION" 2>/dev/null | tail -n 40 || true
if [[ "$STATUS" != SUCCEEDED ]]; then
  echo "" >&2
  echo "Teardown $STATUS (above). Run destroy.sh again: what is already gone is skipped." >&2
  exit 1
fi

echo ""
echo "Teardown SUCCEEDED. Deleting the destroy stack $STACK_NAME and its log group ..."
BUILD_ID=""
aws cloudformation delete-stack --stack-name "$STACK_NAME" --region "$REGION"
aws cloudformation wait stack-delete-complete --stack-name "$STACK_NAME" --region "$REGION" 2>/dev/null || true
CODEBUILD_STACK_TO_CLEAN=""
aws logs delete-log-group --log-group-name "$LOG_GROUP" --region "$REGION" 2>/dev/null || true

if [[ -n "$PURGE_BUCKET" ]]; then
  echo "Emptying and deleting the deploy bucket $DEPLOY_BUCKET ..."
  aws s3 rm --quiet --recursive "s3://$DEPLOY_BUCKET"
  aws s3api delete-bucket --bucket "$DEPLOY_BUCKET" --region "$REGION"
else
  echo "The deploy bucket $DEPLOY_BUCKET stays (--purge-deploy-bucket deletes it)."
fi
echo "Done."
