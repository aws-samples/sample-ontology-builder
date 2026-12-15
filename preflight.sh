#!/usr/bin/env bash
#
# Knoria pre-deploy check, read-only (run from AWS CloudShell, or by `deploy.sh --preflight`).
# Nothing is created or changed. It checks what a first deploy into this account needs:
#
#   0. The region is enabled for this account and offers every service the stacks use
#      there (scripts/cloudshell/region.sh KNORIA_REGION_SERVICES, from AWS's public
#      parameters), and Neptune Serverless at graph-stack.ts' engine version.
#   1. The caller may run deploy.sh / destroy.sh: iam:SimulatePrincipalPolicy over the
#      actions they take themselves (docs/operations/iam/deploy-user-policy.json).
#   2. No organization policy (SCP) denies what the CodeBuild role does
#      (docs/operations/iam/codebuild-policy.json): the same simulation, read for the
#      Organizations decision only (the caller need not hold these itself).
#   3. Bedrock answers this account: the Claude inference profiles the app uses, active
#      in the region and each asked one short synthetic message, and the Nova embeddings
#      model in us-east-1 (the one region it is offered in).
#   4. Quotas: CodeBuild ARM builds (Large for deploy, Small for destroy) and Lambda
#      concurrency above what the stacks reserve.
#   5. CDK bootstrap in the app's region and us-east-1; the install ID: the names it
#      takes (install.sh install_names), whether it is already deployed here (an update),
#      the install of another region's (a failure: its worker role and edge stack are the
#      account's once), or names a first deploy would collide with (left by an earlier
#      install of this ID whose stacks are gone); and the other installs in the region
#      (told, not a failure: each has names of its own).
#
# Exit 0: all passed. Exit 2: something failed (listed). Exit 1: the check could not run.
#
# Usage: preflight.sh [--region REGION] [--install-id ID] [--with-ontop] [--no-model-calls]
#   The region and install ID as deploy.sh resolves them: the flag, else asked on a
#   terminal (this shell's region, and its short code as the ID, preselected), else
#   this shell's AWS_REGION and its short code.
#
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=scripts/cloudshell/region.sh
source "$SCRIPT_DIR/scripts/cloudshell/region.sh"
REGION_FLAG=""
INSTALL_ID_FLAG=""
MODEL_CALLS=yes
WITH_ONTOP=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --region) REGION_FLAG="${2:?}"; shift 2 ;;
    --install-id) INSTALL_ID_FLAG="${2:?}"; shift 2 ;;
    --with-ontop) WITH_ONTOP=1; shift ;;
    --no-model-calls) MODEL_CALLS=""; shift ;;
    *) echo "preflight: unknown option $1" >&2; exit 1 ;;
  esac
done
resolve_region "$REGION_FLAG"
resolve_install_id "$INSTALL_ID_FLAG"
# The models packages/infra/main.ts deploys (llmModelId, questionModels) and the document
# embeddings model (app-stack.ts, us-east-1).
CLAUDE_PROFILES=(
  global.anthropic.claude-sonnet-5-5
  global.anthropic.claude-opus-5-5
  global.anthropic.claude-haiku-5-5
)
EMBEDDINGS_MODEL=amazon.nova-2-multimodal-embeddings-v1:0
FAILED=()

ok() { printf '  [ok]   %s\n' "$*"; }
bad() { printf '  [FAIL] %s\n' "$*"; FAILED+=("$*"); }
note() { printf '  [info] %s\n' "$*"; }

# Asked of us-east-1, so a region not enabled for this account is reported (0.), not this.
CALLER_ARN=$(aws sts get-caller-identity --region "$EDGE_REGION" --query Arn --output text 2>/dev/null) || {
  echo "preflight: sts:GetCallerIdentity failed. Are credentials configured?" >&2
  exit 1
}
ACCOUNT_ID=$(echo "$CALLER_ARN" | cut -d: -f5)
# Simulation takes a user or role ARN; an assumed-role session names its role (with its path).
PRINCIPAL_ARN="$CALLER_ARN"
if [[ "$CALLER_ARN" == *":assumed-role/"* ]]; then
  ROLE_NAME=$(echo "$CALLER_ARN" | sed -E 's#.*:assumed-role/([^/]+)/.*#\1#')
  PRINCIPAL_ARN=$(aws iam get-role --role-name "$ROLE_NAME" --query Role.Arn --output text 2>/dev/null ||
    echo "arn:aws:iam::${ACCOUNT_ID}:role/${ROLE_NAME}")
fi

echo "Knoria preflight"
echo "  Caller:    $CALLER_ARN"
echo "  Simulated: $PRINCIPAL_ARN"
echo "  Region:    $REGION ($REGION_FROM; and $EDGE_REGION for the CloudFront web ACL)"
echo "  Install:   $INSTALL_ID"

# --------------------------------------------------------------------------
# 0. The region
# --------------------------------------------------------------------------
echo ""
echo "0. The region $REGION"
optin=$(region_opt_in "$REGION")
case "$optin" in
  opt-in-not-required | opted-in) ok "$REGION is enabled for this account ($optin)" ;;
  not-opted-in | *InvalidParameterValue*)
    # Every check after asks the region itself, which would only time out.
    if [[ "$optin" == not-opted-in ]]; then
      bad "$REGION is not enabled for this account: enable it (Account settings, AWS Regions)"
    else
      bad "$REGION is not an AWS region"
    fi
    echo ""
    echo "Preflight stopped: ${FAILED[0]}"
    exit 2 ;;
  *) note "could not read whether $REGION is enabled (${optin:0:160})" ;;
esac
# AWS's public parameters list each region's services; a region lacking one fails here
# rather than an hour into the deploy.
services=()
for svc in "${KNORIA_REGION_SERVICES[@]}" ${WITH_ONTOP:+"${KNORIA_ONTOP_SERVICES[@]}"}; do
  services+=("$svc")
done
if offered=$(aws ssm get-parameters-by-path --region "$EDGE_REGION" \
  --path "/aws/service/global-infrastructure/regions/$REGION/services" \
  --query 'Parameters[].Value' --output text 2>/tmp/knoria-preflight.err); then
  offered=" $(echo "$offered" | tr '\t\n' '  ') "
  missing=()
  for svc in "${services[@]}"; do [[ "$offered" == *" $svc "* ]] || missing+=("$svc"); done
  if [[ ${#missing[@]} -eq 0 ]]; then
    ok "all ${#services[@]} services the stacks use are offered in $REGION"
  else
    bad "not offered in $REGION: ${missing[*]} (pick another region; KNORIA_REGIONS lists ones that have them)"
  fi
else
  note "could not read the services offered in $REGION (needs ssm:GetParametersByPath):"
  sed 's/^/         /' /tmp/knoria-preflight.err
fi
# Neptune Serverless at the engine version Knoria-Graph pins (not every region has each).
engine=""
if [[ -f "$SCRIPT_DIR/packages/infra/stacks/graph-stack.ts" ]]; then
  engine=$(grep -oE "engineVersion: '[0-9.]+'" "$SCRIPT_DIR/packages/infra/stacks/graph-stack.ts" |
    grep -oE '[0-9.]+' | head -n 1)
fi
if [[ -n "$engine" ]]; then
  count=$(aws neptune describe-orderable-db-instance-options --engine neptune --engine-version "$engine" \
    --db-instance-class db.serverless --region "$REGION" \
    --query 'length(OrderableDBInstanceOptions)' --output text 2>&1)
  if [[ "$count" =~ ^[0-9]+$ && "$count" -gt 0 ]]; then
    ok "Neptune Serverless $engine orderable in $REGION"
  elif [[ "$count" =~ ^[0-9]+$ ]]; then
    bad "Neptune Serverless $engine is not offered in $REGION (Knoria-Graph pins it)"
  else
    note "could not read Neptune's instance options in $REGION (${count:0:160})"
  fi
fi

# --------------------------------------------------------------------------
# 1–2. Permissions
# --------------------------------------------------------------------------
# What the CodeBuild role does: read for an organization (SCP) deny only.
BUILD_ACTIONS=(
  cloudformation:CreateStack sts:AssumeRole ssm:PutParameter iam:CreateRole iam:PassRole
  iam:CreateServiceLinkedRole lambda:CreateFunction s3:CreateBucket s3vectors:CreateIndex
  dynamodb:CreateTable sqs:CreateQueue sns:CreateTopic states:CreateStateMachine
  events:PutRule logs:CreateLogGroup cloudwatch:PutMetricAlarm secretsmanager:CreateSecret
  athena:CreateWorkGroup glue:CreateDatabase ecs:CreateCluster servicediscovery:CreatePrivateDnsNamespace
  ecr:CreateRepository ecr:GetAuthorizationToken ec2:CreateVpc ec2:CreateSecurityGroup
  ec2:CreateVpcEndpoint rds:CreateDBCluster neptune-db:connect bedrock:InvokeModel
  bedrock-agentcore:CreateAgentRuntime cloudfront:CreateDistribution wafv2:CreateWebACL
  apigateway:POST cognito-idp:CreateUserPool
)

echo ""
echo "1. The caller's own permissions (deploy.sh, destroy.sh)"
SIMULATE=yes
simulate_on() {  # resource action... ; each action on that resource, as the caller
  local resource=$1 result action decision
  shift
  [[ -z "$SIMULATE" ]] && return 0
  local extra=()
  if [[ "$1" == iam:PassRole ]]; then
    extra=(--context-entries
      "ContextKeyName=iam:PassedToService,ContextKeyValues=codebuild.amazonaws.com,ContextKeyType=string")
  fi
  if ! result=$(aws iam simulate-principal-policy --policy-source-arn "$PRINCIPAL_ARN" \
    --action-names "$@" --resource-arns "$resource" "${extra[@]}" \
    --query 'EvaluationResults[].[EvalActionName,EvalDecision]' --output text 2>/tmp/knoria-preflight.err); then
    note "could not simulate (needs iam:SimulatePrincipalPolicy):"
    sed 's/^/         /' /tmp/knoria-preflight.err
    note "this does not mean the deploy fails; the rest of the checks still run"
    SIMULATE=""
    return 0
  fi
  while IFS=$'\t' read -r action decision; do
    [[ -z "$action" ]] && continue
    if [[ "$decision" == allowed ]]; then ok "$action"; else bad "$action ($decision)"; fi
  done <<<"$result"
}
# The names deploy.sh and destroy.sh use (and docs/operations/iam/deploy-user-policy.json scopes).
BUILD_STACK=$DEPLOY_PROJECT
simulate_on "arn:aws:cloudformation:$REGION:$ACCOUNT_ID:stack/$BUILD_STACK/x" \
  cloudformation:CreateChangeSet cloudformation:ExecuteChangeSet cloudformation:DescribeStacks \
  cloudformation:DeleteStack
simulate_on "arn:aws:codebuild:$REGION:$ACCOUNT_ID:project/$BUILD_STACK" \
  codebuild:CreateProject codebuild:StartBuild codebuild:BatchGetBuilds codebuild:StopBuild
simulate_on "arn:aws:iam::$ACCOUNT_ID:role/$BUILD_STACK-CodeBuildServiceRole-x" \
  iam:CreateRole iam:PutRolePolicy iam:DeleteRolePolicy iam:DeleteRole
simulate_on "arn:aws:iam::$ACCOUNT_ID:role/$BUILD_STACK-CodeBuildServiceRole-x" iam:PassRole
simulate_on "arn:aws:s3:::knoria-deploy-src-$ACCOUNT_ID-$REGION" \
  s3:CreateBucket s3:PutBucketPublicAccessBlock s3:ListBucket
simulate_on "arn:aws:s3:::knoria-deploy-src-$ACCOUNT_ID-$REGION/$INSTALL_ID/deploy/source.zip" s3:PutObject
simulate_on "arn:aws:logs:$REGION:$ACCOUNT_ID:log-group:/aws/codebuild/$BUILD_STACK" \
  logs:FilterLogEvents logs:PutRetentionPolicy logs:DeleteLogGroup
simulate_on "arn:aws:cognito-idp:$REGION:$ACCOUNT_ID:userpool/${REGION}_x" \
  cognito-idp:AdminCreateUser cognito-idp:AdminGetUser

echo ""
echo "2. Organization policies (SCP) over what the CodeBuild role does"
if ! RESULT=$(aws iam simulate-principal-policy --policy-source-arn "$PRINCIPAL_ARN" \
  --action-names "${BUILD_ACTIONS[@]}" \
  --query 'EvaluationResults[].[EvalActionName,OrganizationsDecisionDetail.AllowedByOrganizations]' \
  --output text 2>/dev/null); then
  note "could not simulate; skipped"
else
  denied=0
  while IFS=$'\t' read -r action allowed; do
    [[ -z "$action" ]] && continue
    if [[ "$allowed" == False ]]; then bad "$action denied by an organization policy"; denied=1; fi
  done <<<"$RESULT"
  [[ $denied -eq 0 ]] && ok "no organization policy denies the ${#BUILD_ACTIONS[@]} actions checked"
fi

# --------------------------------------------------------------------------
# 3. Bedrock
# --------------------------------------------------------------------------
echo ""
echo "3. Bedrock models"
for profile in "${CLAUDE_PROFILES[@]}"; do
  status=$(aws bedrock get-inference-profile --inference-profile-identifier "$profile" \
    --region "$REGION" --query status --output text 2>&1)
  if [[ "$status" != ACTIVE ]]; then
    bad "$profile: inference profile not available in $REGION (${status:0:160})"
    continue
  fi
  if [[ -z "$MODEL_CALLS" ]]; then ok "$profile: profile active (not asked: --no-model-calls)"; continue; fi
  # One synthetic word, a few output tokens: the first call in an account also shows
  # whether Anthropic's first-use form has been submitted.
  answer=$(aws bedrock-runtime converse --model-id "$profile" --region "$REGION" \
    --messages '[{"role":"user","content":[{"text":"Reply with OK."}]}]' \
    --inference-config '{"maxTokens":8}' --query 'stopReason' --output text 2>&1)
  if [[ "$answer" == end_turn || "$answer" == max_tokens ]]; then
    ok "$profile: answered"
  else
    bad "$profile: refused (${answer:0:200})"
  fi
done
if [[ -n "$MODEL_CALLS" ]]; then
  body=$(mktemp)
  out=$(mktemp)
  printf '%s' '{"schemaVersion":"nova-multimodal-embed-v1","taskType":"SINGLE_EMBEDDING","singleEmbeddingParams":{"embeddingPurpose":"GENERIC_INDEX","embeddingDimension":1024,"text":{"truncationMode":"NONE","value":"preflight"}}}' >"$body"
  if err=$(aws bedrock-runtime invoke-model --model-id "$EMBEDDINGS_MODEL" --region "$EDGE_REGION" \
    --content-type application/json --accept application/json --body "fileb://$body" "$out" 2>&1); then
    ok "$EMBEDDINGS_MODEL ($EDGE_REGION): answered"
  else
    bad "$EMBEDDINGS_MODEL ($EDGE_REGION): refused (${err:0:200})"
  fi
  rm -f "$body" "$out"
fi

# --------------------------------------------------------------------------
# 4. Quotas
# --------------------------------------------------------------------------
echo ""
echo "4. Quotas"
quota() {  # service code region -> applied value, else the default
  aws service-quotas get-service-quota --service-code "$1" --quota-code "$2" --region "$3" \
    --query Quota.Value --output text 2>/dev/null ||
    aws service-quotas get-aws-default-service-quota --service-code "$1" --quota-code "$2" \
      --region "$3" --query Quota.Value --output text 2>/dev/null || echo unknown
}
for pair in "L-596BEAB4 ARM/Large (deploy)" "L-5ED1D25B ARM/Small (destroy)"; do
  read -r code what <<<"$pair"
  value=$(quota codebuild "$code" "$REGION")
  if [[ "$value" == unknown ]]; then
    note "CodeBuild $what concurrent builds: could not read ($code)"
  elif [[ "${value%.*}" -ge 1 ]]; then
    ok "CodeBuild $what concurrent builds: ${value%.*}"
  else
    bad "CodeBuild $what concurrent builds: ${value%.*} (request an increase of $code)"
  fi
done
note "a new account may still refuse its first build (\"Cannot have more than 0 builds in queue\"):"
note "  then ask AWS Support to raise the CodeBuild ARM/Large quota, even if it shows 1"

# The stacks reserve concurrency for their functions; Lambda keeps 100 unreserved.
reserved=0
if [[ -d "$SCRIPT_DIR/packages/infra" ]]; then
  while read -r n; do reserved=$((reserved + n)); done < <(
    grep -rhoE 'reservedConcurrentExecutions: [0-9]+' "$SCRIPT_DIR/packages/infra/stacks" \
      "$SCRIPT_DIR/packages/infra/constructs" | grep -oE '[0-9]+$')
fi
limit=$(aws lambda get-account-settings --region "$REGION" \
  --query AccountLimit.ConcurrentExecutions --output text 2>/dev/null || echo unknown)
if [[ "$limit" == unknown ]]; then
  note "Lambda concurrency: could not read"
elif [[ "$limit" -ge $((reserved + 100)) ]]; then
  ok "Lambda concurrency: $limit (the stacks reserve $reserved, 100 stay unreserved)"
else
  bad "Lambda concurrency: $limit, needs $((reserved + 100)) or more (request L-B99A9384)"
fi

# --------------------------------------------------------------------------
# 5. Bootstrap, and names a first deploy would collide with
# --------------------------------------------------------------------------
echo ""
echo "5. CDK bootstrap and existing names"
for r in "$REGION" "$EDGE_REGION"; do
  version=$(aws ssm get-parameter --name /cdk-bootstrap/hnb659fds/version --region "$r" \
    --query Parameter.Value --output text 2>/dev/null || true)
  if [[ -n "$version" && "$version" != None ]]; then
    ok "aws://$ACCOUNT_ID/$r bootstrapped (version $version); kept as it is"
  else
    note "aws://$ACCOUNT_ID/$r not bootstrapped; the deploy build bootstraps it"
  fi
done

note "install $INSTALL_ID takes: $EDGE_STACK ($EDGE_REGION), $DATA_STACK, $GRAPH_STACK, $APP_STACK,"
note "  worker role $WORKER_ROLE, Athena $CSV_WORKGROUP and $COPY_WORKGROUP, sign-in domain"
note "  $COGNITO_DOMAIN_PREFIX-$ACCOUNT_ID, Glue ${CSV_DATABASE_PREFIX}* and ${COPY_DATABASE_PREFIX}*"
if ! state=$(install_state); then
  bad "could not read the installs in $REGION (cloudformation:DescribeStacks)"
  state=unknown
fi
case "$state" in
  here) note "install $INSTALL_ID is already deployed in $REGION: deploy.sh updates it" ;;
  elsewhere:*)
    bad "install ID $INSTALL_ID is the install in ${state#elsewhere:}'s ($WORKER_ROLE, $EDGE_STACK are the account's once): choose another ID" ;;
  new)
    # Fixed names of the install's: an earlier install of this ID left them if they exist
    # with no stack.
    leftover=0
    for wg in "$CSV_WORKGROUP" "$COPY_WORKGROUP"; do
      if aws athena get-work-group --work-group "$wg" --region "$REGION" >/dev/null 2>&1; then
        bad "Athena workgroup $wg exists without $APP_STACK: delete it or run destroy.sh --install-id $INSTALL_ID"
        leftover=1
      fi
    done
    domain="$COGNITO_DOMAIN_PREFIX-$ACCOUNT_ID"
    pool=$(aws cognito-idp describe-user-pool-domain --domain "$domain" --region "$REGION" \
      --query DomainDescription.UserPoolId --output text 2>/dev/null || true)
    if [[ -n "$pool" && "$pool" != None ]]; then
      bad "Cognito domain $domain is held by $pool without $APP_STACK: run destroy.sh --install-id $INSTALL_ID"
      leftover=1
    fi
    [[ "$leftover" -eq 0 ]] && ok "install $INSTALL_ID is new here; no leftover workgroup or sign-in domain"
    ;;
esac
if aws iam get-role --role-name "$WORKER_ROLE" >/dev/null 2>&1; then
  note "worker role $WORKER_ROLE exists: the deploy keeps it and adds its policies"
else
  note "worker role $WORKER_ROLE absent: the deploy build creates it"
fi
# Other installs share nothing with this one but the account, the region's deploy bucket
# and CDK's bootstrap.
others=$(installs_in "$REGION" 2>/dev/null | grep -vx "$INSTALL_ID" | tr '\n' ' ' || true)
[[ -n "${others// /}" ]] && note "other installs in $REGION, not touched: $others"
[[ "$(stack_status Knoria-App "$REGION" 2>/dev/null || true)" != NONE ]] &&
  note "the install without an ID (Knoria-App, the laptop release path's) is here: not touched"

echo ""
if [[ ${#FAILED[@]} -eq 0 ]]; then
  echo "Preflight passed."
  exit 0
fi
echo "Preflight found ${#FAILED[@]} problem(s):"
printf '  - %s\n' "${FAILED[@]}"
echo ""
echo "Fix these before deploying (docs/operations/deployment.md). A deny can also come from"
echo "a permissions boundary or an organization policy."
exit 2
