#!/usr/bin/env bash
# Deletes one install of Knoria (KNORIA_INSTALL_ID) in this region: its stacks and what
# they keep on purpose, inside the CodeBuild project destroy.sh creates
# (destroy-codebuild.yml). Needs no source tree: destroy.sh uploads this file and
# install.sh beside it.
#
#   KNORIA_INSTALL_ID=acme KNORIA_KEEP_DATA=1 bash build-destroy.sh   # the app only
#
# The stacks are deleted as cdk destroy would (the reverse of their dependencies), by
# CloudFormation directly: no synth, so no source, web build or deploy-time settings.
# What CloudFormation keeps (DeletionPolicy Retain, deletion protection) is found from
# the stacks' own resources, or after a stack is gone by its aws:cloudformation:stack-name
# tag, and deleted then. Nothing is matched but the install's own stacks (each tagged
# knoria:install=<id>), its name prefixes (install.sh install_names) and the tags deploy
# put on its worker role. Another install in the account or region, the install without an
# ID (the laptop release path's: Knoria-App, text2sql-api-role) and CDKToolkit are never
# touched.
set -euo pipefail

: "${AWS_REGION:?AWS_REGION is set by CodeBuild}"
: "${KNORIA_INSTALL_ID:?KNORIA_INSTALL_ID names the install to delete (destroy.sh sets it)}"
REGION=$AWS_REGION
KEEP_DATA=${KNORIA_KEEP_DATA:-}
# shellcheck source=scripts/cloudshell/install.sh
source "$(dirname "$0")/install.sh"
problem=$(install_id_problem "$KNORIA_INSTALL_ID")
[[ -z "$problem" ]] || { echo "KNORIA_INSTALL_ID: $problem" >&2; exit 1; }
install_names "$KNORIA_INSTALL_ID"
# This build's own log group stays until destroy.sh deletes it after the build.
OWN_LOG_GROUP="/aws/codebuild/${CODEBUILD_BUILD_ID%%:*}"
FAILED=0

say() { printf '\n== %s (%s)\n' "$*" "$(date -u +%H:%M:%SZ)"; }
warn() { echo "  ! $*" >&2; FAILED=1; }

# The AWS CLI in the image may predate S3 Vectors; the current one is installed if so.
if ! aws s3vectors help >/dev/null 2>&1; then
  say "installing the current AWS CLI (S3 Vectors)"
  curl -fsSL "https://awscli.amazonaws.com/awscli-exe-linux-$(uname -m).zip" -o /tmp/awscli.zip
  unzip -q /tmp/awscli.zip -d /tmp/awscli
  /tmp/awscli/aws/install --install-dir /tmp/aws-cli --bin-dir /tmp/aws-bin >/dev/null
  export PATH="/tmp/aws-bin:$PATH"
fi
aws --version

stack_status() {  # stack region -> status, or NONE
  aws cloudformation describe-stacks --stack-name "$1" --region "$2" \
    --query 'Stacks[0].StackStatus' --output text 2>/dev/null || echo NONE
}

resources_of() {  # stack region type -> physical ids, one a line
  aws cloudformation list-stack-resources --stack-name "$1" --region "$2" \
    --query "StackResourceSummaries[?ResourceType=='$3' && PhysicalResourceId!=null].PhysicalResourceId" \
    --output text 2>/dev/null | tr '\t' '\n' | sed '/^$/d;/^None$/d'
}

tagged_with_stack() {  # stack region resource-type-filter -> ARNs a deleted stack left
  aws resourcegroupstaggingapi get-resources --region "$2" \
    --tag-filters "Key=aws:cloudformation:stack-name,Values=$1" \
    --resource-type-filters "$3" \
    --query 'ResourceTagMappingList[].ResourceARN' --output text 2>/dev/null |
    tr '\t' '\n' | sed '/^$/d;/^None$/d'
}

delete_stack() {  # stack region
  local stack=$1 region=$2 status
  status=$(stack_status "$stack" "$region")
  case "$status" in
    NONE) echo "$stack ($region): not there"; return 0 ;;
    *_IN_PROGRESS)
      if [[ "$status" != DELETE_IN_PROGRESS ]]; then
        warn "$stack is $status: run destroy again once it has settled"
        return 1
      fi
      ;;
  esac
  say "deleting $stack ($region, was $status)"
  aws cloudformation delete-stack --stack-name "$stack" --region "$region"
  if ! aws cloudformation wait stack-delete-complete --stack-name "$stack" --region "$region"; then
    warn "$stack did not delete; its failed resources:"
    aws cloudformation describe-stack-events --stack-name "$stack" --region "$region" \
      --query "StackEvents[?ResourceStatus=='DELETE_FAILED'].[LogicalResourceId,ResourceStatusReason]" \
      --output text | head -n 20 >&2 || true
    return 1
  fi
  echo "$stack deleted"
}

# --------------------------------------------------------------------------
# Retained resources, each deleted with what protects it switched off first
# --------------------------------------------------------------------------
delete_neptune_cluster() {  # cluster identifier
  local cluster=$1 members member
  if ! aws neptune describe-db-clusters --db-cluster-identifier "$cluster" --region "$REGION" >/dev/null 2>&1; then
    echo "Neptune cluster $cluster: already gone"; return 0
  fi
  say "deleting Neptune cluster $cluster (deletion protection off, no final snapshot)"
  aws neptune modify-db-cluster --db-cluster-identifier "$cluster" --no-deletion-protection \
    --apply-immediately --region "$REGION" >/dev/null || return 1
  members=$(aws neptune describe-db-clusters --db-cluster-identifier "$cluster" --region "$REGION" \
    --query 'DBClusters[0].DBClusterMembers[].DBInstanceIdentifier' --output text)
  for member in $members; do
    [[ "$member" == None ]] && continue
    aws neptune delete-db-instance --db-instance-identifier "$member" --region "$REGION" >/dev/null || true
  done
  for member in $members; do
    [[ "$member" == None ]] && continue
    aws neptune wait db-instance-deleted --db-instance-identifier "$member" --region "$REGION" ||
      warn "Neptune instance $member is still being deleted"
  done
  aws neptune delete-db-cluster --db-cluster-identifier "$cluster" --skip-final-snapshot \
    --region "$REGION" >/dev/null || return 1
  for _ in $(seq 1 90); do
    aws neptune describe-db-clusters --db-cluster-identifier "$cluster" --region "$REGION" \
      >/dev/null 2>&1 || { echo "Neptune cluster $cluster deleted"; return 0; }
    sleep 20
  done
  warn "Neptune cluster $cluster still deleting after 30 minutes"
}

delete_table() {  # table name
  local table=$1
  aws dynamodb describe-table --table-name "$table" --region "$REGION" >/dev/null 2>&1 ||
    { echo "table $table: already gone"; return 0; }
  echo "deleting table $table (deletion protection off)"
  aws dynamodb update-table --table-name "$table" --no-deletion-protection-enabled \
    --region "$REGION" >/dev/null || return 1
  aws dynamodb wait table-exists --table-name "$table" --region "$REGION"
  aws dynamodb delete-table --table-name "$table" --region "$REGION" >/dev/null || return 1
  aws dynamodb wait table-not-exists --table-name "$table" --region "$REGION"
}

empty_and_delete_bucket() {  # bucket name; every version and delete marker first
  local bucket=$1 page=/tmp/versions.json batches=/tmp/batches
  aws s3api head-bucket --bucket "$bucket" >/dev/null 2>&1 ||
    { echo "bucket $bucket: already gone"; return 0; }
  echo "emptying and deleting bucket $bucket"
  while :; do
    aws s3api list-object-versions --bucket "$bucket" --max-items 1000 --output json >"$page" ||
      return 1
    rm -rf "$batches" && mkdir -p "$batches"
    python3 - "$page" "$batches" <<'PY'
import json, sys
text = open(sys.argv[1]).read()
page = json.loads(text) if text.strip() else {}
keys = [{"Key": o["Key"], "VersionId": o["VersionId"]}
        for o in (page.get("Versions") or []) + (page.get("DeleteMarkers") or [])]
for n in range(0, len(keys), 1000):
    with open(f"{sys.argv[2]}/{n // 1000}.json", "w") as out:
        json.dump({"Objects": keys[n:n + 1000], "Quiet": True}, out)
PY
    compgen -G "$batches/*.json" >/dev/null || break
    for batch in "$batches"/*.json; do
      aws s3api delete-objects --bucket "$bucket" --delete "file://$batch" >/dev/null || return 1
    done
  done
  aws s3api delete-bucket --bucket "$bucket" --region "$REGION"
}

empty_and_delete_directory_bucket() {  # name; its objects first (no versions in one)
  local bucket=$1 keys
  if ! aws s3api head-bucket --bucket "$bucket" --region "$REGION" >/dev/null 2>&1; then
    echo "directory bucket $bucket: already gone"; return 0
  fi
  echo "emptying and deleting directory bucket $bucket"
  while :; do
    keys=$(aws s3api list-objects-v2 --bucket "$bucket" --region "$REGION" --max-items 1000 \
      --query 'Contents[].{Key: Key}' --output json)
    [[ "$keys" == "null" || "$keys" == "[]" ]] && break
    aws s3api delete-objects --bucket "$bucket" --region "$REGION" \
      --delete "{\"Objects\": $keys, \"Quiet\": true}" >/dev/null
  done
  aws s3api delete-bucket --bucket "$bucket" --region "$REGION"
}

delete_vector_bucket() {  # vector bucket ARN or name; its indexes (and vectors) first
  local bucket=$1 flag=--vector-bucket-name index
  [[ "$bucket" == arn:* ]] && flag=--vector-bucket-arn
  if ! aws s3vectors get-vector-bucket "$flag" "$bucket" --region "$REGION" >/dev/null 2>&1; then
    echo "vector bucket $bucket: already gone"; return 0
  fi
  echo "deleting vector bucket $bucket and its indexes"
  for index in $(aws s3vectors list-indexes "$flag" "$bucket" --region "$REGION" \
    --query 'indexes[].indexArn' --output text); do
    [[ "$index" == None ]] && continue
    aws s3vectors delete-index --index-arn "$index" --region "$REGION"
  done
  aws s3vectors delete-vector-bucket "$flag" "$bucket" --region "$REGION"
}

delete_user_pool() {  # pool id
  local pool=$1 domain
  aws cognito-idp describe-user-pool --user-pool-id "$pool" --region "$REGION" >/dev/null 2>&1 ||
    { echo "user pool $pool: already gone"; return 0; }
  echo "deleting user pool $pool (deletion protection off) and every sign-in in it"
  domain=$(aws cognito-idp describe-user-pool --user-pool-id "$pool" --region "$REGION" \
    --query 'UserPool.Domain' --output text)
  if [[ -n "$domain" && "$domain" != None ]]; then
    aws cognito-idp delete-user-pool-domain --user-pool-id "$pool" --domain "$domain" --region "$REGION"
  fi
  # UpdateUserPool resets what it is not given; the pool is deleted right after.
  aws cognito-idp update-user-pool --user-pool-id "$pool" --deletion-protection INACTIVE \
    --region "$REGION" || return 1
  aws cognito-idp delete-user-pool --user-pool-id "$pool" --region "$REGION"
}

name_of_arn() { echo "${1##*/}"; }  # table/X, userpool/X, bucket ARNs end in their name

stack_tag() {  # stack region key -> the stack's tag value, or empty
  local value
  value=$(aws cloudformation describe-stacks --stack-name "$1" --region "$2" \
    --query "Stacks[0].Tags[?Key=='$3'].Value | [0]" --output text 2>/dev/null) || value=""
  [[ "$value" == None ]] && value=""
  echo "$value"
}

owned() {  # stack region -> 0 when it is gone or tagged as this install's (in this region)
  [[ "$(stack_status "$1" "$2")" == NONE ]] && return 0
  local install home
  install=$(stack_tag "$1" "$2" knoria:install)
  home=$(stack_tag "$1" "$2" knoria:region)
  [[ "$install" == "$INSTALL_ID" && "$home" == "$REGION" ]] && return 0
  warn "$1 ($2) kept: tagged knoria:install=${install:-none} knoria:region=${home:-none}, not $INSTALL_ID in $REGION"
  return 1
}

delete_owned_stack() {  # stack region: deleted only when it is this install's
  owned "$1" "$2" && delete_stack "$1" "$2"
}

say "install $INSTALL_ID in $REGION"
echo "stacks $APP_STACK, $ONTOP_STACK, $EDGE_STACK ($EDGE_REGION), $GRAPH_STACK, $DATA_STACK;"
echo "worker role $WORKER_ROLE; Glue ${CSV_DATABASE_PREFIX}*, ${COPY_DATABASE_PREFIX}*"

# --------------------------------------------------------------------------
# 1. The app and what serves it
# --------------------------------------------------------------------------
mapfile -t user_pools < <(resources_of "$APP_STACK" "$REGION" AWS::Cognito::UserPool)
delete_owned_stack "$APP_STACK" "$REGION" || true
delete_owned_stack "$ONTOP_STACK" "$REGION" || true
# The web ACL is the app's; it is deleted once CloudFront no longer uses it.
if [[ "$(stack_status "$APP_STACK" "$REGION")" == NONE ]]; then
  delete_owned_stack "$EDGE_STACK" "$EDGE_REGION" || true
else
  warn "$EDGE_STACK kept: $APP_STACK is still there and reads its web ACL"
fi

# --------------------------------------------------------------------------
# 2. The data, unless kept
# --------------------------------------------------------------------------
if [[ -n "$KEEP_DATA" ]]; then
  say "KNORIA_KEEP_DATA: $DATA_STACK, $GRAPH_STACK, the user pool and the Glue databases kept"
elif [[ "$(stack_status "$APP_STACK" "$REGION")" != NONE || "$(stack_status "$ONTOP_STACK" "$REGION")" != NONE ]]; then
  # Their functions use the graph's network and the data stack's exports: nothing of the
  # data goes while they are there.
  warn "$DATA_STACK and $GRAPH_STACK kept: $APP_STACK or $ONTOP_STACK is still there"
elif ! owned "$GRAPH_STACK" "$REGION" || ! owned "$DATA_STACK" "$REGION"; then
  warn "the data is kept: a data stack is not this install's (above)"
else
  # Neptune is retained, and its subnets and security group are the Graph stack's: the
  # cluster goes first, or the stack cannot delete them.
  mapfile -t clusters < <(resources_of "$GRAPH_STACK" "$REGION" AWS::Neptune::DBCluster)
  if [[ ${#clusters[@]} -eq 0 ]]; then
    mapfile -t clusters < <(tagged_with_stack "$GRAPH_STACK" "$REGION" rds:cluster | sed 's/.*:cluster://')
  fi
  for cluster in "${clusters[@]}"; do
    delete_neptune_cluster "$cluster" || warn "Neptune cluster $cluster"
  done
  delete_stack "$GRAPH_STACK" "$REGION" || true

  mapfile -t tables < <(resources_of "$DATA_STACK" "$REGION" AWS::DynamoDB::GlobalTable)
  mapfile -t buckets < <(resources_of "$DATA_STACK" "$REGION" AWS::S3::Bucket)
  mapfile -t vector_buckets < <(resources_of "$DATA_STACK" "$REGION" AWS::S3Vectors::VectorBucket)
  mapfile -t directory_buckets < <(resources_of "$DATA_STACK" "$REGION" AWS::S3Express::DirectoryBucket)
  delete_stack "$DATA_STACK" "$REGION" || true
  # A stack deleted by an earlier run: what it left is found by its stack tag.
  mapfile -t -O "${#tables[@]}" tables < <(tagged_with_stack "$DATA_STACK" "$REGION" dynamodb:table | while read -r a; do name_of_arn "$a"; done)
  mapfile -t -O "${#buckets[@]}" buckets < <(tagged_with_stack "$DATA_STACK" "$REGION" s3 | sed 's/^arn:aws[a-z-]*:s3:::\(.*\)$/\1/')
  mapfile -t -O "${#user_pools[@]}" user_pools < <(tagged_with_stack "$APP_STACK" "$REGION" cognito-idp:userpool | while read -r a; do name_of_arn "$a"; done)

  say "what the stacks retained"
  for table in $(printf '%s\n' "${tables[@]}" | sort -u); do delete_table "$table" || warn "table $table"; done
  for bucket in $(printf '%s\n' "${buckets[@]}" | sort -u); do
    empty_and_delete_bucket "$bucket" || warn "bucket $bucket"
  done
  for vb in $(printf '%s\n' "${vector_buckets[@]}" | sort -u); do
    delete_vector_bucket "$vb" || warn "vector bucket $vb"
  done
  # The vector bucket's name is the stack's, lowercased (knoria-<id>-data-…), when no
  # record of it is left.
  vector_prefix="$(tr '[:upper:]' '[:lower:]' <<<"$DATA_STACK")-"
  for vb in $(aws s3vectors list-vector-buckets --region "$REGION" \
    --query "vectorBuckets[?starts_with(vectorBucketName, '$vector_prefix')].vectorBucketArn" \
    --output text 2>/dev/null); do
    [[ "$vb" == None ]] || delete_vector_bucket "$vb" || warn "vector bucket $vb"
  done
  # LanceDB's search tables: a directory bucket is deleted only empty.
  for db in $(printf '%s\n' "${directory_buckets[@]}" | sort -u); do
    empty_and_delete_directory_bucket "$db" || warn "directory bucket $db"
  done
  for pool in $(printf '%s\n' "${user_pools[@]}" | sort -u); do
    delete_user_pool "$pool" || warn "user pool $pool"
  done

  # The app's Glue databases (CSV and file sources', warehouse copies'), made at run time,
  # not by a stack, under the install's prefixes: no other install's begins with them.
  say "Glue databases ${CSV_DATABASE_PREFIX}* and ${COPY_DATABASE_PREFIX}*"
  for db in $(aws glue get-databases --region "$REGION" \
    --query "DatabaseList[?starts_with(Name, '$CSV_DATABASE_PREFIX') || starts_with(Name, '$COPY_DATABASE_PREFIX')].Name" \
    --output text); do
    [[ "$db" == None ]] && continue
    if aws glue delete-database --name "$db" --region "$REGION"; then echo "deleted $db"; else warn "glue $db"; fi
  done
fi

# --------------------------------------------------------------------------
# 3. Logs and the worker role, by the install's names
# --------------------------------------------------------------------------
say "log groups"
sweep_logs() {  # region skip-regex prefix...; a group the regex matches is left
  local region=$1 skip=$2 prefix group
  shift 2
  for prefix in "$@"; do
    for group in $(aws logs describe-log-groups --region "$region" --log-group-name-prefix "$prefix" \
      --query 'logGroups[].logGroupName' --output text); do
      [[ "$group" == None || "$group" == "$OWN_LOG_GROUP" ]] && continue
      [[ "$group" =~ $skip ]] && continue
      if aws logs delete-log-group --log-group-name "$group" --region "$region"; then
        echo "deleted $group ($region)"
      else
        warn "log group $group"
      fi
    done
  done
}
# The edge stack's function logs are left here while it stands (in us-east-1), and swept
# below once it is gone. /knoria/<App stack>/: the groups the App keeps on its deletion (the
# MCP audit log): left, a later install of the ID could not make them again. The prefixes end in a hyphen or underscore after the ID: another
# install's (whose ID this one begins) is not matched.
sweep_logs "$REGION" "^/aws/lambda/$EDGE_STACK-" "Knoria-$INSTALL_ID-" "/aws/lambda/Knoria-$INSTALL_ID-" \
  "/aws/vendedlogs/states/Knoria-$INSTALL_ID-" "/aws/states/Knoria-$INSTALL_ID-" \
  "/aws/bedrock-agentcore/runtimes/$RUNTIME_PREFIX" "/aws/codebuild/knoria-$INSTALL_ID-codebuild-" \
  "/aws/apigateway/Knoria-$INSTALL_ID-" "/ecs/Knoria-$INSTALL_ID-" \
  "/knoria/Knoria-$INSTALL_ID-"
if [[ "$(stack_status "$EDGE_STACK" "$EDGE_REGION")" == NONE ]]; then
  sweep_logs "$EDGE_REGION" '^$' "/aws/lambda/$EDGE_STACK-"
fi

say "worker role $WORKER_ROLE"
role_tag() { aws iam list-role-tags --role-name "$WORKER_ROLE" --query "Tags[?Key=='$1'].Value | [0]" --output text; }
if ! aws iam get-role --role-name "$WORKER_ROLE" >/dev/null 2>&1; then
  echo "not there"
elif [[ "$(stack_status "$APP_STACK" "$REGION")" != NONE ]]; then
  warn "kept: $APP_STACK still uses it"
elif [[ -n "$KEEP_DATA" ]]; then
  # Customer roles trust it: one deleted and made again under its name is no longer the
  # one they trust (IAM keeps the trusted role's unique ID), so their connections would end.
  echo "kept with the data: customer roles trust it"
elif [[ "$(role_tag knoria:created-by)" != cloudshell-deploy || "$(role_tag knoria:install)" != "$INSTALL_ID" ||
  "$(role_tag knoria:region)" != "$REGION" ]]; then
  echo "kept: not created by deploy.sh for $INSTALL_ID in $REGION (its tags); customer roles may trust it"
else
  for policy in $(aws iam list-role-policies --role-name "$WORKER_ROLE" --query 'PolicyNames[]' --output text); do
    [[ "$policy" == None ]] || aws iam delete-role-policy --role-name "$WORKER_ROLE" --policy-name "$policy"
  done
  for arn in $(aws iam list-attached-role-policies --role-name "$WORKER_ROLE" \
    --query 'AttachedPolicies[].PolicyArn' --output text); do
    [[ "$arn" == None ]] || aws iam detach-role-policy --role-name "$WORKER_ROLE" --policy-arn "$arn"
  done
  aws iam delete-role --role-name "$WORKER_ROLE" && echo "deleted $WORKER_ROLE"
fi

# --------------------------------------------------------------------------
# 4. What is left
# --------------------------------------------------------------------------
say "the install's stacks left"
for pair in "$APP_STACK $REGION" "$ONTOP_STACK $REGION" "$EDGE_STACK $EDGE_REGION" \
  "$GRAPH_STACK $REGION" "$DATA_STACK $REGION"; do
  read -r stack region <<<"$pair"
  echo "  $stack ($region): $(stack_status "$stack" "$region")"
done
if [[ "$FAILED" -ne 0 ]]; then
  echo "destroy: some resources were not deleted (above); run destroy.sh again" >&2
  exit 1
fi
echo "destroy: done"
