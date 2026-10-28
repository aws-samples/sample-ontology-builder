#!/usr/bin/env bash
# Deletes every Knoria stack and what the stacks keep on purpose, inside the CodeBuild
# project destroy.sh creates (destroy-codebuild.yml). Needs no source tree: destroy.sh
# uploads this one file.
#
#   KNORIA_KEEP_DATA=1 bash build-destroy.sh   # the app only; Data and Graph stay
#
# The stacks are deleted as cdk destroy would (the reverse of their dependencies), by
# CloudFormation directly: no synth, so no source, web build or deploy-time settings.
# What CloudFormation keeps (DeletionPolicy Retain, deletion protection) is found from
# the stacks' own resources, or after a stack is gone by its aws:cloudformation:stack-name
# tag, and deleted then. Nothing is matched by anything but a Knoria stack, a Knoria name
# prefix, or the tag deploy put on the worker role. CDKToolkit is never touched.
set -euo pipefail

: "${AWS_REGION:?AWS_REGION is set by CodeBuild}"
REGION=$AWS_REGION
EDGE_REGION=us-east-1
KEEP_DATA=${KNORIA_KEEP_DATA:-}
WORKER_ROLE=text2sql-api-role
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

# --------------------------------------------------------------------------
# 1. The app and what serves it
# --------------------------------------------------------------------------
mapfile -t user_pools < <(resources_of Knoria-App "$REGION" AWS::Cognito::UserPool)
delete_stack Knoria-App "$REGION" || true
delete_stack Knoria-Ontop "$REGION" || true
# The web ACL is the app's; it is deleted once CloudFront no longer uses it.
if [[ "$(stack_status Knoria-App "$REGION")" == NONE ]]; then
  delete_stack Knoria-Edge "$EDGE_REGION" || true
else
  warn "Knoria-Edge kept: Knoria-App is still there and reads its web ACL"
fi

# --------------------------------------------------------------------------
# 2. The data, unless kept
# --------------------------------------------------------------------------
if [[ -n "$KEEP_DATA" ]]; then
  say "KNORIA_KEEP_DATA: Knoria-Data, Knoria-Graph, the user pool and the Glue databases kept"
elif [[ "$(stack_status Knoria-App "$REGION")" != NONE || "$(stack_status Knoria-Ontop "$REGION")" != NONE ]]; then
  # Their functions use the graph's network and the data stack's exports: nothing of the
  # data goes while they are there.
  warn "Knoria-Data and Knoria-Graph kept: Knoria-App or Knoria-Ontop is still there"
else
  # Neptune is retained, and its subnets and security group are the Graph stack's: the
  # cluster goes first, or the stack cannot delete them.
  mapfile -t clusters < <(resources_of Knoria-Graph "$REGION" AWS::Neptune::DBCluster)
  if [[ ${#clusters[@]} -eq 0 ]]; then
    mapfile -t clusters < <(tagged_with_stack Knoria-Graph "$REGION" rds:cluster | sed 's/.*:cluster://')
  fi
  for cluster in "${clusters[@]}"; do
    delete_neptune_cluster "$cluster" || warn "Neptune cluster $cluster"
  done
  delete_stack Knoria-Graph "$REGION" || true

  mapfile -t tables < <(resources_of Knoria-Data "$REGION" AWS::DynamoDB::GlobalTable)
  mapfile -t buckets < <(resources_of Knoria-Data "$REGION" AWS::S3::Bucket)
  mapfile -t vector_buckets < <(resources_of Knoria-Data "$REGION" AWS::S3Vectors::VectorBucket)
  delete_stack Knoria-Data "$REGION" || true
  # A stack deleted by an earlier run: what it left is found by its stack tag.
  mapfile -t -O "${#tables[@]}" tables < <(tagged_with_stack Knoria-Data "$REGION" dynamodb:table | while read -r a; do name_of_arn "$a"; done)
  mapfile -t -O "${#buckets[@]}" buckets < <(tagged_with_stack Knoria-Data "$REGION" s3 | sed 's/^arn:aws[a-z-]*:s3:::\(.*\)$/\1/')
  mapfile -t -O "${#user_pools[@]}" user_pools < <(tagged_with_stack Knoria-App "$REGION" cognito-idp:userpool | while read -r a; do name_of_arn "$a"; done)

  say "what the stacks retained"
  for table in $(printf '%s\n' "${tables[@]}" | sort -u); do delete_table "$table" || warn "table $table"; done
  for bucket in $(printf '%s\n' "${buckets[@]}" | sort -u); do
    empty_and_delete_bucket "$bucket" || warn "bucket $bucket"
  done
  for vb in $(printf '%s\n' "${vector_buckets[@]}" | sort -u); do
    delete_vector_bucket "$vb" || warn "vector bucket $vb"
  done
  # The vector bucket's name is the stack's (knoria-data-…) when no record of it is left.
  for vb in $(aws s3vectors list-vector-buckets --region "$REGION" \
    --query "vectorBuckets[?starts_with(vectorBucketName, 'knoria-data-')].vectorBucketArn" \
    --output text 2>/dev/null); do
    [[ "$vb" == None ]] || delete_vector_bucket "$vb" || warn "vector bucket $vb"
  done
  for pool in $(printf '%s\n' "${user_pools[@]}" | sort -u); do
    delete_user_pool "$pool" || warn "user pool $pool"
  done

  # The app's Glue databases (CSV sources knoria_*, warehouse copies kcopy_*), made at run
  # time, not by a stack.
  say "Glue databases knoria_* and kcopy_*"
  for db in $(aws glue get-databases --region "$REGION" \
    --query "DatabaseList[?starts_with(Name, 'knoria_') || starts_with(Name, 'kcopy_')].Name" \
    --output text); do
    [[ "$db" == None ]] && continue
    if aws glue delete-database --name "$db" --region "$REGION"; then echo "deleted $db"; else warn "glue $db"; fi
  done
fi

# --------------------------------------------------------------------------
# 3. Logs, repositories and the worker role, by Knoria's names
# --------------------------------------------------------------------------
say "log groups"
sweep_logs() {  # region prefix...
  local region=$1 prefix group
  shift
  for prefix in "$@"; do
    for group in $(aws logs describe-log-groups --region "$region" --log-group-name-prefix "$prefix" \
      --query 'logGroups[].logGroupName' --output text); do
      [[ "$group" == None || "$group" == "$OWN_LOG_GROUP" ]] && continue
      if aws logs delete-log-group --log-group-name "$group" --region "$region"; then
        echo "deleted $group ($region)"
      else
        warn "log group $group"
      fi
    done
  done
}
sweep_logs "$REGION" Knoria- /aws/lambda/Knoria- /aws/vendedlogs/states/Knoria- \
  /aws/states/Knoria- /aws/bedrock-agentcore/runtimes/knoria_ /aws/codebuild/knoria-codebuild- \
  /aws/apigateway/Knoria- /ecs/Knoria-
sweep_logs "$EDGE_REGION" Knoria- /aws/lambda/Knoria-

say "ECR repositories knoria*"
# CDK puts every image in the bootstrap repository (CDKToolkit's), which stays.
for repo in $(aws ecr describe-repositories --region "$REGION" \
  --query "repositories[?starts_with(repositoryName, 'knoria')].repositoryName" --output text); do
  [[ "$repo" == None ]] && continue
  if aws ecr delete-repository --repository-name "$repo" --force --region "$REGION" >/dev/null; then
    echo "deleted $repo"
  else
    warn "ecr $repo"
  fi
done

say "worker role $WORKER_ROLE"
if ! aws iam get-role --role-name "$WORKER_ROLE" >/dev/null 2>&1; then
  echo "not there"
elif [[ "$(stack_status Knoria-App "$REGION")" != NONE ]]; then
  warn "kept: Knoria-App still uses it"
elif [[ "$(aws iam list-role-tags --role-name "$WORKER_ROLE" \
  --query "Tags[?Key=='knoria:created-by'].Value | [0]" --output text)" != cloudshell-deploy ]]; then
  echo "kept: not created by deploy.sh (no knoria:created-by tag); customer roles may trust it"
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
say "Knoria stacks left"
for pair in "Knoria-App $REGION" "Knoria-Ontop $REGION" "Knoria-Edge $EDGE_REGION" \
  "Knoria-Graph $REGION" "Knoria-Data $REGION"; do
  read -r stack region <<<"$pair"
  echo "  $stack ($region): $(stack_status "$stack" "$region")"
done
if [[ "$FAILED" -ne 0 ]]; then
  echo "destroy: some resources were not deleted (above); run destroy.sh again" >&2
  exit 1
fi
echo "destroy: done"
