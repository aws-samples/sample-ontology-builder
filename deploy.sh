#!/usr/bin/env bash
#
# Knoria: deploy every stack into this AWS account, from AWS CloudShell
# (docs/operations/deployment.md). Made for a first deploy into a new, empty account;
# run again, it updates what is there.
#
# Flow:
#   1. Archive this checkout's commit, or take the source named by --source, and upload
#      the zip to a deploy bucket in this account, where CodeBuild reads it.
#   2. Write the deploy settings (KNORIA_* values; the defaults below) beside it.
#   3. Create a CodeBuild project (CloudFormation, deploy-codebuild.yml) that runs
#      scripts/cloudshell/build-deploy.sh: model smoke, web build, CDK bootstrap, the
#      worker role, cdk deploy --all.
#
#   4. Follow the build, then delete the CodeBuild stack, whatever happened (EXIT trap).
#   5. Print the app's URL. The build creates the first sign-in (--admin-email) and
#      Cognito mails its invitation, so a shell that ended still gets one.
#
# One account may hold several installs, even in one region: each has an install ID
# (asked after the region, --install-id; default the region's short code, apne2), and
# every name it takes carries it (Knoria-<id>-App, Knoria-<id>-Worker, ...;
# scripts/cloudshell/install.sh, packages/infra/stacks/install-names.ts). An ID already
# deployed in the region is updated, after asking; one whose account-wide names (worker
# role, edge stack) are another region's install is refused.
#
# The laptop path (`mise run release:deploy`, `mise run deploy-app`) is not this one: its
# gates read the CI pipeline, the deployed-app tag and the running release, none of which a
# new account has. This path says what it skips instead (KNORIA_CI_SKIP, the approval).
#
if (( BASH_VERSINFO[0] < 4 )); then
  echo "deploy.sh requires Bash 4+ (found $BASH_VERSION). Run it in CloudShell or with Bash 4+." >&2
  exit 2
fi
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
TEMPLATE_FILE="$SCRIPT_DIR/deploy-codebuild.yml"

SOURCE=""
ADMIN_EMAIL=""
ADMIN_USERNAME=""
ENV_FILE=""
ALARM_EMAIL=""
MCP_ALLOWED_ORIGINS=""
WITH_ONTOP=""
# The search index: S3 Vectors, LanceDB on S3 Express One Zone or OpenSearch Serverless;
# asked (s3vectors preselected, or a deployed install's own), or --search-backend.
SEARCH_BACKEND=""
SEARCH_BACKEND_FLAG=""
CI_SKIP="CloudShell install: no CI pipeline for this source"
SKIP_MODEL_SMOKE=""
RUN_PREFLIGHT=""
SHOW_INFO=""
FOLLOW=""
ASSUME_YES=""
REGION_FLAG=""
INSTALL_ID_FLAG=""
# shellcheck source=scripts/cloudshell/region.sh
source "$SCRIPT_DIR/scripts/cloudshell/region.sh"

usage() {
  cat <<EOF
Usage: ./deploy.sh [OPTIONS]

  Requires Bash 4+; macOS's default Bash 3.2 is not supported.

  --source LOCATION         Defaults to the checked-out commit (HEAD) containing deploy.sh.
                            To deploy another source, pass a Git URL with a branch or tag, e.g.
                              https://github.com/aws-samples/sample-ontology-builder.git#main
                            Also accepts a git archive zip at ./knoria.zip or s3://bucket/key.zip.
  --admin-email EMAIL       The first sign-in (skipped when it exists): the build creates
                              it once the stacks are up and Cognito mails it the app's
                              address and its temporary password $TEMP_PASSWORD,
                              changed at the first sign-in. Without it, a terminal is asked (a new install
                              needs one; an update may skip it).
  --admin-username NAME     Its username (default: the email's local part).
  --env-file FILE           KNORIA_NAME=value lines over the defaults (see below).
  --alarm-email EMAIL       Where alarms are emailed (default: --admin-email).
  --mcp-allowed-origins L   MCP browser origins, comma-separated (default: none).
  --with-ontop              Deploy Knoria-Ontop too (about \$100 a month more).
  --search-backend NAME     The search index, without asking: s3vectors (an S3
                              vector bucket, managed, paid by use), lancedb (S3
                              Express One Zone, no cost while idle) or opensearch
                              (OpenSearch Serverless; about \$0.59 an hour while
                              awake, 2 OCU). Without it, a terminal is asked
                              (s3vectors preselected, or the install's own when it is
                              deployed); with no terminal, that preselected one is used.
  --skip-model-smoke WHY    Do not run scripts/model_smoke.py before deploying.
  --ci-skip-reason WHY      The reason written for not awaiting a CI pipeline
                              (default: "$CI_SKIP").
  --region REGION           The app's region, without asking. Without it, a terminal is
                              asked (a menu, this shell's region preselected); with no
                              terminal, this shell's region (AWS_REGION) is used.
  --install-id ID           The install's ID, without asking: lowercase letters and
                              digits, a letter first, 2 to 12 (default: the region's
                              short code, e.g. apne2). Several installs may share an
                              account or a region; each name the install takes carries it.
  --preflight               Only run the read-only checks (preflight.sh), then exit.
  --info                    Print the deployed app's URL and sign-in, then exit.
  --follow                  Follow the build an earlier deploy.sh started (its shell
                              ended, e.g. CloudShell's idle timeout), then finish as it
                              would have: delete the CodeBuild stack, create the sign-in.
  --yes                     Do not ask for confirmation.
  --help                    Show this help.

Defaults written to the settings (a new account has no older release to stay readable
for, so the switches the existing deployment turned on one release at a time start on):
$(default_settings | sed 's/^/  /')
EOF
}

default_settings() {
  cat <<EOF
KNORIA_SPLIT_QUESTIONS=1
KNORIA_STOP_QUESTIONS=1
KNORIA_ANSWER_STREAM=1
KNORIA_REALTIME=1
KNORIA_FILE_UPLOADS=1
KNORIA_SOURCE_CONTEXT=1
KNORIA_AGENT_CHAT=1
KNORIA_SOURCE_MANIFEST_WRITES=1
KNORIA_MEMBERSHIP_WRITES=1
KNORIA_MEANING_WRITES=1
KNORIA_JOIN_WRITES=1
EOF
}

die() { echo "deploy: $*" >&2; exit 1; }

while [[ $# -gt 0 ]]; do
  case "$1" in
    --source) SOURCE="${2:?}"; shift 2 ;;
    --admin-email) ADMIN_EMAIL="${2:?}"; shift 2 ;;
    --admin-username) ADMIN_USERNAME="${2:?}"; shift 2 ;;
    --env-file) ENV_FILE="${2:?}"; shift 2 ;;
    --alarm-email) ALARM_EMAIL="${2:?}"; shift 2 ;;
    --mcp-allowed-origins) MCP_ALLOWED_ORIGINS="${2?}"; shift 2 ;;
    --with-ontop) WITH_ONTOP=1; shift ;;
    --search-backend) SEARCH_BACKEND_FLAG="${2:?}"; shift 2 ;;
    --skip-model-smoke) SKIP_MODEL_SMOKE="${2:?give the reason}"; shift 2 ;;
    --ci-skip-reason) CI_SKIP="${2:?give the reason}"; shift 2 ;;
    --region) REGION_FLAG="${2:?}"; shift 2 ;;
    --install-id) INSTALL_ID_FLAG="${2:?}"; shift 2 ;;
    --preflight) RUN_PREFLIGHT=1; shift ;;
    --info) SHOW_INFO=1; shift ;;
    --follow) FOLLOW=1; shift ;;
    --yes) ASSUME_YES=1; shift ;;
    --help | -h) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage >&2; exit 1 ;;
  esac
done
resolve_region "$REGION_FLAG"
require_region_enabled

app_output() {  # output key of the install's app stack, or empty
  local value
  value=$(aws cloudformation describe-stacks --stack-name "$APP_STACK" --region "$REGION" \
    --query "Stacks[0].Outputs[?OutputKey=='$1'].OutputValue | [0]" --output text 2>/dev/null || true)
  [[ "$value" == None ]] && value=""
  echo "$value"
}

worker_role_arn() {  # the install's worker role ARN, or empty
  aws iam get-role --role-name "$WORKER_ROLE" --query Role.Arn --output text 2>/dev/null || true
}

if [[ -n "$SHOW_INFO" ]]; then
  choose_install "$INSTALL_ID_FLAG"
  url=$(app_output AppUrl)
  if [[ -z "$url" ]]; then echo "Install $INSTALL_ID ($APP_STACK) is not deployed in $REGION."; exit 0; fi
  echo "Install ID:    $INSTALL_ID"
  echo "Region:        $REGION"
  echo "App URL:       $url"
  echo "Worker role:   $(worker_role_arn) (customer roles trust it)"
  echo "User pool:     $(app_output UserPoolId)"
  mcp=$(app_output McpUrl)
  if [[ -n "$mcp" ]]; then
    echo "MCP URL:       $mcp"
    echo "MCP client ID: $(app_output McpClientId)"
  else
    echo "Remote MCP:    off (KNORIA_REMOTE_MCP=0; docs/engineering/mcp.md)"
  fi
  exit 0
fi

echo "Resolving the AWS account ..."
ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text) ||
  die "sts:GetCallerIdentity failed: are this shell's credentials set?"
echo "  Account: $ACCOUNT_ID"
echo "  Region:  $REGION ($REGION_FROM)"

if [[ -n "$FOLLOW" ]]; then
  choose_install "$INSTALL_ID_FLAG"
else
  # The ID: asked (or --install-id), then what is there under it. An ID of this region's
  # is updated; one whose account-wide names are another region's install is not taken.
  while true; do
    resolve_install_id "$INSTALL_ID_FLAG"
    state=$(install_state) || die "could not read which installs are in $REGION (above)"
    case "$state" in
      new) echo "  Install: $INSTALL_ID (new)"; break ;;
      elsewhere:*)
        echo "  Install ID $INSTALL_ID is the install in ${state#elsewhere:}'s: its worker role" >&2
        echo "  ($WORKER_ROLE) and edge stack ($EDGE_STACK) are the account's once." >&2
        [[ -z "$INSTALL_ID_FLAG" && -t 0 ]] || die "choose another --install-id"
        ;;
      here)
        echo "  Install $INSTALL_ID is already in $REGION: deploying it again updates it."
        [[ -n "$ASSUME_YES" || ! -t 0 ]] && break
        echo "    1) update this install   2) choose another ID   3) abort"
        read -r -p "  [1/2/3]: " answer || exit 1
        case "$answer" in
          1) break ;;
          2) INSTALL_ID_FLAG="" ;;
          *) echo "Not deployed."; exit 0 ;;
        esac
        ;;
    esac
  done
fi
STACK_NAME=$DEPLOY_PROJECT

if [[ -n "$RUN_PREFLIGHT" ]]; then
  echo ""
  exec bash "$SCRIPT_DIR/preflight.sh" --region "$REGION" --install-id "$INSTALL_ID" \
    ${WITH_ONTOP:+--with-ontop}
fi

installed_search() {  # the deployed install's search index (its Data stack's), or empty
  local types
  types=$(aws cloudformation describe-stack-resources --stack-name "$DATA_STACK" --region "$REGION" \
    --query 'StackResources[].ResourceType' --output text 2>/dev/null) || return 0
  # Both while App moves from the collection to LanceDB: the directory bucket is the one kept.
  case " $types " in
    *AWS::S3Vectors::VectorBucket*) echo s3vectors ;;
    *AWS::S3Express::DirectoryBucket*) echo lancedb ;;
    *AWS::OpenSearchServerless::Collection*) echo opensearch ;;
  esac
}

deployed_search_bucket() {  # the directory bucket the install's Data stack made, or empty
  local name
  name=$(aws cloudformation describe-stack-resources --stack-name "$DATA_STACK" --region "$REGION" \
    --query "StackResources[?ResourceType=='AWS::S3Express::DirectoryBucket' && contains(['CREATE_COMPLETE','UPDATE_COMPLETE','UPDATE_IN_PROGRESS','UPDATE_FAILED','IMPORT_COMPLETE'], ResourceStatus)].PhysicalResourceId | [0]" \
    --output text 2>/dev/null || true)
  [[ "$name" == None ]] && name=""
  echo "$name"
}

choose_search() {  # flag-value -> SEARCH_BACKEND: --search-backend, else asked (a terminal), else the default
  local flag=$1 current default answer
  if [[ -n "$flag" ]]; then
    [[ "$flag" == s3vectors || "$flag" == lancedb || "$flag" == opensearch ]] ||
      die "--search-backend is s3vectors, lancedb or opensearch"
    SEARCH_BACKEND=$flag
    return 0
  fi
  current=$(installed_search)
  default=${current:-s3vectors}
  if [[ ! -t 0 ]]; then
    SEARCH_BACKEND=$default
    echo "  Search: $default (--search-backend names the other)"
    return 0
  fi
  echo ""
  echo "Which search index? It holds the knowledge and document search of every project."
  printf '  %s 1) s3vectors   S3 Vectors: managed, paid by use, nothing to run%s\n' \
    "$([[ "$default" == s3vectors ]] && echo '*' || echo ' ')" "$([[ "$current" == s3vectors ]] && echo " ($INSTALL_ID's now)")"
  printf '  %s 2) lancedb     LanceDB on S3 Express One Zone: no cost while idle%s\n' \
    "$([[ "$default" == lancedb ]] && echo '*' || echo ' ')" "$([[ "$current" == lancedb ]] && echo " ($INSTALL_ID's now)")"
  printf '  %s 3) opensearch  OpenSearch Serverless: about $0.59 an hour while awake (2 OCU)%s\n' \
    "$([[ "$default" == opensearch ]] && echo '*' || echo ' ')" "$([[ "$current" == opensearch ]] && echo " ($INSTALL_ID's now)")"
  while true; do
    read -r -p "Search [Enter: $default]: " answer || exit 1
    answer=${answer//[[:space:]]/}
    case "${answer:-$default}" in
      1 | s3vectors) SEARCH_BACKEND=s3vectors; break ;;
      2 | lancedb) SEARCH_BACKEND=lancedb; break ;;
      3 | opensearch) SEARCH_BACKEND=opensearch; break ;;
      *) echo "  1, 2, 3, s3vectors, lancedb or opensearch." ;;
    esac
  done
  if [[ -n "$current" && "$SEARCH_BACKEND" != "$current" ]]; then
    echo "  $INSTALL_ID searches with $current now: this deploy changes its search index."
  fi
}

ask_admin_email() {  # -> ADMIN_EMAIL: asked at a terminal; a new install needs one
  local answer
  [[ -n "$ADMIN_EMAIL" ]] && return 0
  if [[ ! -t 0 ]]; then
    [[ "${state:-}" == new ]] && die "a new install needs its first sign-in: give --admin-email"
    return 0
  fi
  echo ""
  echo "The first sign-in's email (an administrator; its username is the part before @)."
  echo "The build mails it the app's address and the temporary password $TEMP_PASSWORD,"
  echo "changed at the first sign-in."
  while true; do
    if [[ "${state:-}" == new ]]; then
      read -r -p "Admin email: " answer || exit 1
    else
      read -r -p "Admin email [Enter: none, the install's sign-ins stay as they are]: " answer || exit 1
    fi
    answer=${answer//[[:space:]]/}
    [[ -z "$answer" && "${state:-}" != new ]] && return 0
    if [[ "$answer" == *@*.* ]]; then ADMIN_EMAIL=$answer; return 0; fi
    echo "  Not an email address."
  done
}


# --------------------------------------------------------------------------
# A build already running here is not started twice
# --------------------------------------------------------------------------
latest_build() {  # the newest build of the CodeBuild project, or empty
  local id
  id=$(aws codebuild list-builds-for-project --project-name "$STACK_NAME" --region "$REGION" \
    --query 'ids[0]' --output text 2>/dev/null || true)
  [[ "$id" == None ]] && id=""
  echo "$id"
}
build_status() {
  aws codebuild batch-get-builds --ids "$1" --region "$REGION" \
    --query 'builds[0].buildStatus' --output text 2>/dev/null || true
}
STACK_EXISTS=""
aws cloudformation describe-stacks --stack-name "$STACK_NAME" --region "$REGION" >/dev/null 2>&1 &&
  STACK_EXISTS=1
if [[ -z "$FOLLOW" && -n "$STACK_EXISTS" ]]; then
  running=$(latest_build)
  if [[ -n "$running" && "$(build_status "$running")" == IN_PROGRESS ]]; then
    die "build $running is still running (an earlier deploy.sh whose shell ended): ./deploy.sh --follow --region $REGION --install-id $INSTALL_ID"
  fi
fi
if [[ -n "$FOLLOW" ]]; then
  [[ -n "$STACK_EXISTS" ]] || die "no $STACK_NAME stack in $REGION: nothing to follow (another region? --region)"
  [[ -n "$(latest_build)" ]] || die "$STACK_NAME has no build to follow"
fi

# Asked once nothing refuses the deploy any more (a build running, above).
[[ -n "$FOLLOW" ]] || choose_search "$SEARCH_BACKEND_FLAG"
# --follow finishes a build whose settings already name (or not) its first sign-in.
[[ -n "$FOLLOW" ]] || ask_admin_email

if [[ -n "$ADMIN_EMAIL" ]]; then
  [[ "$ADMIN_EMAIL" == *@*.* ]] || die "not an email address: $ADMIN_EMAIL"
  ADMIN_USERNAME="${ADMIN_USERNAME:-${ADMIN_EMAIL%%@*}}"
  # The pool signs in by username with email as an alias: a username is not an email.
  [[ "$ADMIN_USERNAME" =~ ^[A-Za-z0-9._-]+$ ]] || die "username $ADMIN_USERNAME: letters, digits, . _ - only"
fi

WORKDIR=$(mktemp -d)
# Set once the CodeBuild stack exists, BUILD_ID once its build started. The EXIT trap
# then deletes the stack, so it never lingers; a build still running is stopped first
# (Ctrl-C), or, when the shell itself ended (CloudShell's idle timeout sends a hangup),
# left running with its stack for `./deploy.sh --follow`. Cleared once the stack is gone.
CODEBUILD_STACK_TO_CLEAN=""
BUILD_ID=""
HUNG_UP=""
cleanup() {
  rm -rf "$WORKDIR"
  [[ -n "$CODEBUILD_STACK_TO_CLEAN" ]] || return 0
  if [[ -n "$BUILD_ID" && "$(build_status "$BUILD_ID")" == IN_PROGRESS ]]; then
    if [[ -n "$HUNG_UP" ]]; then
      echo "The shell ended; build $BUILD_ID keeps running. Finish with ./deploy.sh --follow --region $REGION --install-id $INSTALL_ID" >&2
      return 0
    fi
    echo "Stopping build $BUILD_ID (its role goes with the stack) ..." >&2
    aws codebuild stop-build --id "$BUILD_ID" --region "$REGION" >/dev/null 2>&1 || true
    for _ in $(seq 1 24); do
      [[ "$(build_status "$BUILD_ID")" != IN_PROGRESS ]] && break
      sleep 5
    done
    echo "A stack cdk was deploying goes on (or rolls back) by itself; run deploy.sh again after." >&2
  fi
  echo "Deleting the CodeBuild stack $CODEBUILD_STACK_TO_CLEAN ..." >&2
  aws cloudformation delete-stack --stack-name "$CODEBUILD_STACK_TO_CLEAN" --region "$REGION" 2>/dev/null || true
}
trap cleanup EXIT
trap 'exit 130' INT TERM
trap 'HUNG_UP=1; exit 129' HUP

declare -A VALUES=()
COMMIT=""

checkout_commit() {
  local root commit
  root=$(git -C "$SCRIPT_DIR" rev-parse --show-toplevel 2>/dev/null) || return 1
  # An extracted copy can sit inside another repository.
  [[ "$root" -ef "$SCRIPT_DIR" ]] || return 1
  commit=$(git -C "$root" rev-parse --verify 'HEAD^{commit}' 2>/dev/null) || return 1
  git -C "$root" cat-file -e "$commit:scripts/cloudshell/build-deploy.sh" 2>/dev/null || return 1
  printf '%s\n' "$commit"
}

# Steps 1-4: everything before the build, ending with it started (BUILD_ID).
start_new_build() {
# --------------------------------------------------------------------------
# 1. Source
# --------------------------------------------------------------------------
local source_commit=""
if [[ -z "$SOURCE" ]] && ! source_commit=$(checkout_commit); then
  echo ""
  echo "Enter the Git URL to deploy, including its branch or tag, for example:"
  echo "  https://github.com/aws-samples/sample-ontology-builder.git#main"
  echo "A local git archive zip or its S3 URI also works."
  read -r -p "Source: " SOURCE || die "outside a Knoria checkout, give --source LOCATION"
  [[ -n "$SOURCE" ]] || die "no source given"
fi

ZIP_PATH="$WORKDIR/source.zip"

echo ""
echo "Taking the source ..."
case "$SOURCE" in
  '')
    echo "  using checked-out commit $source_commit from $SCRIPT_DIR"
    git -C "$SCRIPT_DIR" archive --format=zip -o "$ZIP_PATH" "$source_commit"
    # The stack that starts CodeBuild uses the template from the same commit as its source.
    TEMPLATE_FILE="$WORKDIR/deploy-codebuild.yml"
    git -C "$SCRIPT_DIR" show "$source_commit:deploy-codebuild.yml" >"$TEMPLATE_FILE"
    ;;
  s3://*)
    [[ "$SOURCE" == *.zip ]] || die "an S3 source is a .zip object"
    aws s3 cp --quiet "$SOURCE" "$ZIP_PATH"
    ;;
  http://* | https://* | *.git)
    command -v git >/dev/null || die "git is not available in this shell"
    REPO_URL="${SOURCE%%#*}"
    REF=""
    [[ "$SOURCE" == *#* ]] && REF="${SOURCE##*#}"
    echo "  cloning $REPO_URL ${REF:+(ref $REF)}"
    git clone --quiet --depth 1 ${REF:+--branch "$REF"} "$REPO_URL" "$WORKDIR/repo"
    # git archive records the commit as the zip's comment: the build stamps it (KNORIA_COMMIT).
    git -C "$WORKDIR/repo" archive --format=zip HEAD -o "$ZIP_PATH"
    ;;
  *)
    [[ -f "$SOURCE" && "$SOURCE" == *.zip ]] || die "a local source is an existing .zip file"
    cp "$SOURCE" "$ZIP_PATH"
    ;;
esac
COMMIT=$(python3 -c '
import re, sys, zipfile
c = zipfile.ZipFile(sys.argv[1]).comment.decode("ascii", "replace").strip()
print(c if re.fullmatch(r"[0-9a-f]{40}", c) else "")
' "$ZIP_PATH") || die "${SOURCE:-checkout archive} is not a zip file"
echo "  $(du -h "$ZIP_PATH" | cut -f1), commit ${COMMIT:-unknown (not made by git archive)}"

# --------------------------------------------------------------------------
# 2. Settings
# --------------------------------------------------------------------------
SETTINGS="$WORKDIR/settings.env"
ORDER=()
set_value() {  # name value
  [[ "$1" =~ ^KNORIA_[A-Z0-9_]+$ ]] || die "not a KNORIA_ name: $1"
  [[ "$2" != *$'\n'* ]] || die "$1: a value is one line"
  [[ -v "VALUES[$1]" ]] || ORDER+=("$1")
  VALUES[$1]=$2
}
while IFS='=' read -r name value; do set_value "$name" "$value"; done < <(default_settings)
if [[ -n "$ENV_FILE" ]]; then
  [[ -f "$ENV_FILE" ]] || die "no such file: $ENV_FILE"
  while IFS= read -r line || [[ -n "$line" ]]; do
    line="${line#export }"
    [[ -z "${line//[[:space:]]/}" || "$line" == \#* ]] && continue
    name="${line%%=*}"
    value="${line#*=}"
    # One pair of surrounding quotes, as local.env writes them.
    if [[ "$value" =~ ^\'(.*)\'$ || "$value" =~ ^\"(.*)\"$ ]]; then value="${BASH_REMATCH[1]}"; fi
    case "$name" in
      KNORIA_INITIAL_* | KNORIA_ADMIN_*) echo "  $name ignored: the first sign-in is --admin-email" >&2; continue ;;
      KNORIA_INSTALL_ID) echo "  $name ignored: the install ID is --install-id (or asked)" >&2; continue ;;
    esac
    set_value "$name" "$value"
  done <"$ENV_FILE"
fi
# Synthesis refuses without the MCP origin list (packages/infra/main.ts): always written.
[[ -v "VALUES[KNORIA_MCP_ALLOWED_ORIGINS]" ]] || set_value KNORIA_MCP_ALLOWED_ORIGINS "$MCP_ALLOWED_ORIGINS"
[[ -n "$WITH_ONTOP" ]] && set_value KNORIA_ONTOP 1
case "$SEARCH_BACKEND" in
  lancedb)
    if [[ ! -v "VALUES[KNORIA_SEARCH_AZ_ID]" ]]; then
      zone=$(express_zone "$REGION") || die "no S3 Express One Zone Availability Zone is known in $REGION: give KNORIA_SEARCH_AZ_ID in --env-file, or --search-backend opensearch"
      set_value KNORIA_SEARCH_AZ_ID "$zone"
    fi
    # A deployed install keeps its directory bucket's name (packages/infra/main.ts).
    if [[ ! -v "VALUES[KNORIA_SEARCH_BUCKET_NAME]" ]]; then
      bucket=$(deployed_search_bucket)
      [[ -n "$bucket" ]] && set_value KNORIA_SEARCH_BUCKET_NAME "$bucket"
    fi ;;
  s3vectors | opensearch) ;;
esac
set_value KNORIA_SEARCH_BACKEND "$SEARCH_BACKEND"
ALARM_EMAIL="${ALARM_EMAIL:-$ADMIN_EMAIL}"
[[ -n "$ALARM_EMAIL" && ! -v "VALUES[KNORIA_ALARM_EMAIL]" ]] && set_value KNORIA_ALARM_EMAIL "$ALARM_EMAIL"
set_value KNORIA_CI_SKIP "$CI_SKIP"
set_value KNORIA_INSTALL_ID "$INSTALL_ID"
# The first sign-in, created by the build once the stacks are up (build-deploy.sh).
if [[ -n "$ADMIN_EMAIL" ]]; then
  set_value KNORIA_ADMIN_EMAIL "$ADMIN_EMAIL"
  set_value KNORIA_ADMIN_USERNAME "$ADMIN_USERNAME"
fi
[[ -n "$SKIP_MODEL_SMOKE" ]] && set_value KNORIA_SKIP_MODEL_SMOKE "$SKIP_MODEL_SMOKE"
for name in "${ORDER[@]}"; do printf '%s=%s\n' "$name" "${VALUES[$name]}"; done >"$SETTINGS"

echo ""
echo "Deploying Knoria into account $ACCOUNT_ID:"
echo "  install:  $INSTALL_ID"
echo "  region:   $REGION ($REGION_FROM); the CloudFront web ACL ($EDGE_STACK) in $EDGE_REGION"
echo "  stacks:   $EDGE_STACK, $DATA_STACK, $GRAPH_STACK,${WITH_ONTOP:+ $ONTOP_STACK,} $APP_STACK"
echo "  worker:   $WORKER_ROLE (customer roles trust it by name)"
echo "  search:   $SEARCH_BACKEND${VALUES[KNORIA_SEARCH_AZ_ID]:+ (S3 Express One Zone in ${VALUES[KNORIA_SEARCH_AZ_ID]})}"
echo "  settings:"
sed 's/^/    /' "$SETTINGS"
if [[ -n "$ADMIN_EMAIL" ]]; then
  echo "  first sign-in: $ADMIN_USERNAME <$ADMIN_EMAIL>"
else
  echo "  first sign-in: none (--admin-email creates one)"
fi
echo ""
echo "cdk deploys every change without asking (--require-approval never): the roles,"
echo "policies and security groups of all the stacks are approved by answering yes here."
echo "Fixed monthly cost before use: Neptune Serverless (1 NCU floor) and the WAF, about"
echo "\$140-160${WITH_ONTOP:+, and Ontop about \$100 more} (docs/operations/deployment.md)."
if [[ -z "$ASSUME_YES" ]]; then
  read -r -p "Deploy? (y/N): " answer
  [[ "${answer:0:1}" == [yY] ]] || { echo "Not deployed."; exit 0; }
fi

# --------------------------------------------------------------------------
# 3. Deploy bucket
# --------------------------------------------------------------------------
# One a region of the account, shared by its installs: each keeps its files under its ID.
DEPLOY_BUCKET="knoria-deploy-src-${ACCOUNT_ID}-${REGION}"
STAMP=$(date -u +%Y%m%d-%H%M%S)
SOURCE_KEY="$INSTALL_ID/deploy/$STAMP/source.zip"
SETTINGS_KEY="$INSTALL_ID/deploy/$STAMP/settings.env"
if ! aws s3api head-bucket --bucket "$DEPLOY_BUCKET" 2>/dev/null; then
  echo ""
  echo "Creating the deploy bucket $DEPLOY_BUCKET"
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
echo "Uploading to s3://$DEPLOY_BUCKET/$INSTALL_ID/deploy/$STAMP/"
aws s3 cp --quiet "$ZIP_PATH" "s3://$DEPLOY_BUCKET/$SOURCE_KEY"
aws s3 cp --quiet "$SETTINGS" "s3://$DEPLOY_BUCKET/$SETTINGS_KEY"

# --------------------------------------------------------------------------
# 4. The CodeBuild stack, its build, and its deletion
# --------------------------------------------------------------------------
echo ""
echo "Creating the CodeBuild stack $STACK_NAME ..."
# Armed before the create: a create that fails half-way is deleted too.
CODEBUILD_STACK_TO_CLEAN="$STACK_NAME"
aws cloudformation deploy --stack-name "$STACK_NAME" --template-file "$TEMPLATE_FILE" \
  --capabilities CAPABILITY_IAM --region "$REGION" --no-fail-on-empty-changeset \
  --parameter-overrides "SourceBucket=$DEPLOY_BUCKET" "SourceKey=$SOURCE_KEY" "SettingsKey=$SETTINGS_KEY"
PROJECT_NAME=$(aws cloudformation describe-stacks --stack-name "$STACK_NAME" --region "$REGION" \
  --query "Stacks[0].Outputs[?OutputKey=='ProjectName'].OutputValue | [0]" --output text)
LOG_GROUP="/aws/codebuild/$PROJECT_NAME"

BUILD_ID=$(aws codebuild start-build --project-name "$PROJECT_NAME" --region "$REGION" \
  --query 'build.id' --output text)
}

if [[ -z "$FOLLOW" ]]; then
  start_new_build
else
  # The build an earlier deploy.sh started; this run finishes it as that one would have.
  CODEBUILD_STACK_TO_CLEAN="$STACK_NAME"
  PROJECT_NAME="$STACK_NAME"
  LOG_GROUP="/aws/codebuild/$PROJECT_NAME"
  BUILD_ID=$(latest_build)
  echo ""
  echo "Following the build an earlier deploy.sh started in $REGION"
fi
echo "  Build:   $BUILD_ID"
echo "  Console: https://$REGION.console.aws.amazon.com/codesuite/codebuild/projects/$PROJECT_NAME/build/$BUILD_ID"
echo "  Logs:    aws logs tail $LOG_GROUP --follow --region $REGION"
echo ""
echo "Waiting for the build (a first deploy takes about 60-90 minutes). Ctrl-C stops it and"
echo "deletes the CodeBuild stack. If CloudShell ends the session (idle 20-30 minutes), the"
echo "build goes on${ADMIN_EMAIL:+ and still mails $ADMIN_EMAIL the sign-in}; to remove its"
echo "CodeBuild stack, open CloudShell again and run"
echo "  ./deploy.sh --follow --region $REGION --install-id $INSTALL_ID"

LAST_PHASE=""
STATUS=""
MISSED=0
while true; do
  # A failed read is asked again: one API error must not stop a deploy an hour in.
  if ! read -r STATUS PHASE < <(aws codebuild batch-get-builds --ids "$BUILD_ID" --region "$REGION" \
    --query 'builds[0].[buildStatus,currentPhase]' --output text 2>/dev/null) || [[ -z "$STATUS" ]]; then
    MISSED=$((MISSED + 1))
    [[ $MISSED -lt 30 ]] || die "the build's status could not be read for 10 minutes"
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
# Kept a month: the build's log is how a failed first deploy is read.
aws logs put-retention-policy --log-group-name "$LOG_GROUP" --retention-in-days 30 \
  --region "$REGION" 2>/dev/null || true

if [[ "$STATUS" != SUCCEEDED ]]; then
  echo "" >&2
  echo "Build $STATUS. The end of its log:" >&2
  aws logs tail "$LOG_GROUP" --since 4h --region "$REGION" 2>/dev/null | tail -n 60 >&2 || true
  echo "" >&2
  echo "Whole log: aws logs tail $LOG_GROUP --since 4h --region $REGION" >&2
  exit 1
fi

echo ""
echo "Build SUCCEEDED. Deleting the CodeBuild stack $STACK_NAME ..."
BUILD_ID=""
aws cloudformation delete-stack --stack-name "$STACK_NAME" --region "$REGION"
aws cloudformation wait stack-delete-complete --stack-name "$STACK_NAME" --region "$REGION" 2>/dev/null || true
CODEBUILD_STACK_TO_CLEAN=""

# --------------------------------------------------------------------------
# 5. The app's URL; the first sign-in was created and mailed by the build
# --------------------------------------------------------------------------
URL=$(app_output AppUrl)
SIGN_IN=""
[[ -n "$ADMIN_EMAIL" ]] &&
  SIGN_IN="$ADMIN_USERNAME / $TEMP_PASSWORD (mailed to $ADMIN_EMAIL; set a new one at the first sign-in)"

echo ""
echo "==========================================================================="
echo "  Knoria deployed${COMMIT:+ (${COMMIT:0:8})}"
echo "==========================================================================="
echo "  Install: $INSTALL_ID"
echo "  Region:  $REGION (the CloudFront web ACL in $EDGE_REGION)"
echo "  Stacks:  $EDGE_STACK ($EDGE_REGION), $DATA_STACK, $GRAPH_STACK, $APP_STACK"
echo "  Worker:  $(worker_role_arn)"
echo "           a customer account's role trusts this ARN, with the project's External ID"
[[ -n "$URL" ]] && echo "  App:     $URL"
# The password is a temporary one, changed at the first sign-in (and in the mail).
[[ -n "$SIGN_IN" ]] && echo "  Sign in: $SIGN_IN"
[[ -n "${VALUES[KNORIA_ALARM_EMAIL]:-}" ]] &&
  echo "  Alarms:  confirm the SNS subscription mailed to ${VALUES[KNORIA_ALARM_EMAIL]}"
echo "  Again:   ./deploy.sh --info --region $REGION --install-id $INSTALL_ID"
echo "==========================================================================="
