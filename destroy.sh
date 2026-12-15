#!/usr/bin/env bash
#
# Knoria: delete one install of Knoria in this account, and what its stacks keep on
# purpose (run from AWS CloudShell; docs/operations/deployment.md).
#
# The region is asked (the ones Knoria is in preselected), then the install: a menu of the
# install IDs found there, or --install-id. A CodeBuild project (destroy-codebuild.yml)
# runs scripts/cloudshell/build-destroy.sh, so the hour CloudFront, Neptune and the VPC
# functions take to go does not depend on this shell. It deletes, in this order:
#   Knoria-<id>-App, -Ontop, -Edge (us-east-1); the Neptune cluster, -Graph; -Data; then
#   what they retained: the DynamoDB table, the S3 buckets (every version), the S3 Vectors
#   bucket, the Cognito user pool, the Glue databases knoria<id>_* and kcopy<id>_*, log
#   groups by the install's names, and its worker role (Knoria-<id>-Worker) when deploy.sh
#   created it.
# Only that install's stacks (tagged knoria:install=<id>) and names are touched: another
# install in the account or region, the install without an ID (the laptop release path's
# Knoria-App), CDK's bootstrap (CDKToolkit) and anything else stay.
#
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
TEMPLATE_FILE="$SCRIPT_DIR/destroy-codebuild.yml"
TEARDOWN_SCRIPT="$SCRIPT_DIR/scripts/cloudshell/build-destroy.sh"
INSTALL_SCRIPT="$SCRIPT_DIR/scripts/cloudshell/install.sh"
REGION_FLAG=""
INSTALL_ID_FLAG=""
# shellcheck source=scripts/cloudshell/region.sh
source "$SCRIPT_DIR/scripts/cloudshell/region.sh"
ASSUME_YES=""
KEEP_DATA=""
PURGE_BUCKET=""
RUN_PREFLIGHT=""

usage() {
  cat <<EOF
Usage: ./destroy.sh [OPTIONS]

  --keep-data            Delete the app only: Knoria-<id>-App, -Ontop, -Edge. The
                           install's -Data, -Graph, user pool, Glue databases and
                           worker role (customer roles trust it) stay: a later
                           deploy.sh with the same ID uses them again.
  --purge-deploy-bucket  Also delete the install's files in the region's deploy bucket,
                           and the bucket when no other install's are left in it.
  --region REGION        The app's region, without asking. Without it, a terminal is
                           asked (a menu, the region Knoria is found in preselected);
                           with no terminal, this shell's region (AWS_REGION) is used.
  --install-id ID        The install to delete, without asking. Without it: the one
                           install in the region, else a menu of those found there.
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
    --install-id) INSTALL_ID_FLAG="${2:?}"; shift 2 ;;
    --yes) ASSUME_YES=1; shift ;;
    --preflight) RUN_PREFLIGHT=1; shift ;;
    --help | -h) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage >&2; exit 1 ;;
  esac
done

ACCOUNT_ID=$(aws sts get-caller-identity --region "$EDGE_REGION" --query Account --output text) || {
  echo "sts:GetCallerIdentity failed: are this shell's credentials set?" >&2; exit 1; }

FOUND=()
if [[ -z "$REGION_FLAG" && -t 0 ]]; then
  echo "Looking for Knoria installs in ${#KNORIA_REGIONS[@]} regions ..."
  mapfile -t FOUND < <(install_regions | sort)
fi
resolve_region "$REGION_FLAG" "${FOUND[@]}"
require_region_enabled
echo "Account: $ACCOUNT_ID  Region: $REGION ($REGION_FROM)"

if [[ -n "$RUN_PREFLIGHT" ]]; then
  echo ""
  exec bash "$SCRIPT_DIR/preflight.sh" --region "$REGION" --no-model-calls \
    ${INSTALL_ID_FLAG:+--install-id "$INSTALL_ID_FLAG"}
fi
for f in "$TEARDOWN_SCRIPT" "$INSTALL_SCRIPT"; do [[ -f "$f" ]] || { echo "missing $f" >&2; exit 1; }; done

choose_install "$INSTALL_ID_FLAG"
STACK_NAME=$DESTROY_PROJECT
echo ""
echo "Install $INSTALL_ID's stacks:"
for pair in "$APP_STACK $REGION" "$ONTOP_STACK $REGION" "$EDGE_STACK $EDGE_REGION" \
  "$GRAPH_STACK $REGION" "$DATA_STACK $REGION"; do
  read -r stack region <<<"$pair"
  status=$(stack_status "$stack" "$region" || echo unreadable)
  echo "  $stack ($region): ${status/#NONE/not there}"
done
others=$(installs_in "$REGION" | grep -vx "$INSTALL_ID" | tr '\n' ' ' || true)
[[ -n "${others// /}" ]] && echo "Other installs in $REGION, not touched: $others"
[[ "$(stack_status Knoria-App "$REGION" 2>/dev/null || true)" != NONE ]] &&
  echo "The install without an ID (Knoria-App, the laptop release path's) is here too: not touched."
echo ""
if [[ -n "$KEEP_DATA" ]]; then
  echo "This deletes install $INSTALL_ID's app in $ACCOUNT_ID, region $REGION; its data"
  echo "($DATA_STACK, $GRAPH_STACK, the user pool, the Glue databases) stays."
else
  echo "This DELETES install $INSTALL_ID in $ACCOUNT_ID, region $REGION, with all its data: every"
  echo "project, document, upload, copied warehouse, knowledge graph and sign-in. No backup is"
  echo "kept (the table's point-in-time recovery and Neptune's backups go with them)."
fi
if [[ -z "$ASSUME_YES" ]]; then
  read -r -p "Type the install ID ($INSTALL_ID) to delete it: " confirm
  [[ "$confirm" == "$INSTALL_ID" ]] || { echo "Cancelled."; exit 0; }
fi

# --------------------------------------------------------------------------
# The teardown script, uploaded to the deploy bucket
# --------------------------------------------------------------------------
DEPLOY_BUCKET="knoria-deploy-src-${ACCOUNT_ID}-${REGION}"
SCRIPT_PREFIX="$INSTALL_ID/destroy/$(date -u +%Y%m%d-%H%M%S)"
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
aws s3 cp --quiet "$TEARDOWN_SCRIPT" "s3://$DEPLOY_BUCKET/$SCRIPT_PREFIX/build-destroy.sh"
aws s3 cp --quiet "$INSTALL_SCRIPT" "s3://$DEPLOY_BUCKET/$SCRIPT_PREFIX/install.sh"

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
  --parameter-overrides "SourceBucket=$DEPLOY_BUCKET" "ScriptPrefix=$SCRIPT_PREFIX" \
  "InstallId=$INSTALL_ID" "KeepData=$KEEP_DATA"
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
  # The bucket is the region's, shared by its installs: this one's files go; the bucket
  # only when no other install's are left in it.
  echo "Deleting install $INSTALL_ID's files in the deploy bucket $DEPLOY_BUCKET ..."
  aws s3 rm --quiet --recursive "s3://$DEPLOY_BUCKET/$INSTALL_ID/"
  if [[ "$(aws s3api list-objects-v2 --bucket "$DEPLOY_BUCKET" --max-keys 1 \
    --query KeyCount --output text 2>/dev/null)" == 0 ]]; then
    aws s3api delete-bucket --bucket "$DEPLOY_BUCKET" --region "$REGION"
    echo "  the bucket held nothing else: deleted"
  else
    echo "  the bucket holds other installs' files: it stays"
  fi
else
  echo "The deploy bucket $DEPLOY_BUCKET stays (--purge-deploy-bucket deletes this install's files)."
fi
echo "Done."
