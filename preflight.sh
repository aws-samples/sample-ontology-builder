#!/usr/bin/env bash
#
# Knoria pre-deploy check, read-only (run from AWS CloudShell, or by `deploy.sh --preflight`).
# Nothing is created or changed. It checks what a first deploy into this account needs:
#
#   1. The caller may run deploy.sh / destroy.sh: iam:SimulatePrincipalPolicy over the
#      actions they take themselves (docs/deployment/iam/deploy-user-policy.json).
#   2. No organization policy (SCP) denies what the CodeBuild role does
#      (docs/deployment/iam/codebuild-policy.json): the same simulation, read for the
#      Organizations decision only (the caller need not hold these itself).
#   3. Bedrock answers this account: the Claude inference profiles the app uses, each
#      asked one short synthetic message, and the Nova embeddings model in us-east-1.
#   4. Quotas: CodeBuild ARM builds (Large for deploy, Small for destroy) and Lambda
#      concurrency above what the stacks reserve.
#   5. CDK bootstrap in the app's region and us-east-1, and names a first deploy would
#      collide with (left by an earlier install whose stacks are gone).
#
# Exit 0: all passed. Exit 2: something failed (listed). Exit 1: the check could not run.
#
# Usage: preflight.sh [REGION] [--no-model-calls]
#
set -uo pipefail

REGION="${AWS_REGION:-${AWS_DEFAULT_REGION:-ap-northeast-2}}"
MODEL_CALLS=yes
for arg in "$@"; do
  case "$arg" in
    --no-model-calls) MODEL_CALLS="" ;;
    -*) echo "preflight: unknown option $arg" >&2; exit 1 ;;
    *) REGION="$arg" ;;
  esac
done
EDGE_REGION=us-east-1
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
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

CALLER_ARN=$(aws sts get-caller-identity --query Arn --output text 2>/dev/null) || {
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
echo "  Region:    $REGION (and $EDGE_REGION for the CloudFront web ACL)"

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
# The names deploy.sh and destroy.sh use (and docs/deployment/iam/deploy-user-policy.json scopes).
BUILD_STACK="knoria-codebuild-deploy"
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
simulate_on "arn:aws:s3:::knoria-deploy-src-$ACCOUNT_ID-$REGION/source.zip" s3:PutObject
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

app=$(aws cloudformation describe-stacks --stack-name Knoria-App --region "$REGION" \
  --query 'Stacks[0].StackStatus' --output text 2>/dev/null || echo NONE)
if [[ "$app" != NONE ]]; then
  note "Knoria-App is already deployed ($app): deploy.sh updates it"
else
  # Fixed names in app-stack.ts: an earlier install left them if they exist with no stack.
  leftover=0
  for wg in knoria knoria-copy; do
    if aws athena get-work-group --work-group "$wg" --region "$REGION" >/dev/null 2>&1; then
      bad "Athena workgroup $wg exists without Knoria-App: delete it or run destroy.sh first"
      leftover=1
    fi
  done
  domain="knoria-login-$ACCOUNT_ID"
  pool=$(aws cognito-idp describe-user-pool-domain --domain "$domain" --region "$REGION" \
    --query DomainDescription.UserPoolId --output text 2>/dev/null || true)
  if [[ -n "$pool" && "$pool" != None ]]; then
    bad "Cognito domain $domain is held by $pool without Knoria-App: run destroy.sh first"
    leftover=1
  fi
  [[ "$leftover" -eq 0 ]] && ok "no leftover Athena workgroup or Cognito domain"
fi
if aws iam get-role --role-name text2sql-api-role >/dev/null 2>&1; then
  note "worker role text2sql-api-role exists: the deploy keeps it and adds its policies"
else
  note "worker role text2sql-api-role absent: the deploy build creates it"
fi

echo ""
if [[ ${#FAILED[@]} -eq 0 ]]; then
  echo "Preflight passed."
  exit 0
fi
echo "Preflight found ${#FAILED[@]} problem(s):"
printf '  - %s\n' "${FAILED[@]}"
echo ""
echo "Fix these before deploying (docs/DEPLOY-CLOUDSHELL.md). A deny can also come from"
echo "a permissions boundary or an organization policy."
exit 2
