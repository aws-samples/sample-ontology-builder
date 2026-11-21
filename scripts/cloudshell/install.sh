# shellcheck shell=bash disable=SC2034  # a sourced library: its callers read what it sets
# Install IDs, for deploy.sh, destroy.sh, preflight.sh (through region.sh) and the builds
# they start (build-deploy.sh, build-destroy.sh). Sourced, not run.
#
# One AWS account may hold several installs of Knoria, even in one region. Each has an
# install ID (lowercase letters and digits, a letter first, 2 to 12 characters; deploy.sh's
# default is the region's short code, apne2 for ap-northeast-2), and every name an install
# takes that another could want carries it: packages/infra/stacks/install-names.ts makes
# the stacks' names from it, install_names below the same ones for the scripts. The one
# install without an ID is the laptop release path's (`mise run release:deploy`: Knoria-App,
# text2sql-api-role, ...); nothing here deploys, destroys or names it.
#
#   install_id_problem ID     why ID is refused, or nothing
#   short_region REGION       the default ID for REGION (ap-northeast-2 -> apne2)
#   install_names ID          sets the install's names (INSTALL_ID, APP_STACK, WORKER_ROLE, ...)
#   installs_in REGION        the install IDs with a stack (or a deploy build) in REGION
#   install_home ID           the region whose install holds ID's account-wide names, or empty
#
# A stack of an install is tagged knoria:install=<id> and knoria:region=<its region>
# (install-names.ts tags); so is the worker role build-deploy.sh creates.

EDGE_REGION=us-east-1
INSTALL_ID_RE='^[a-z][a-z0-9]{1,11}$'
# As install-names.ts RESERVED_INSTALL_IDS (scripts/tests/test_cloudshell_deploy.py).
RESERVED_INSTALL_IDS=(app data graph ontop edge copy worker codebuild deploy login)
# Stack names of an install with an ID, its deploy and destroy builds' among them.
INSTALL_STACK_RE='^Knoria-([a-z][a-z0-9]{1,11})-(App|Data|Graph|Ontop|Edge)$'
INSTALL_BUILD_RE='^knoria-([a-z][a-z0-9]{1,11})-codebuild-(deploy|destroy)$'

install_id_problem() {  # id -> why it is refused, on stdout; nothing when it is fine
  local id=$1
  if [[ ! "$id" =~ $INSTALL_ID_RE ]]; then
    echo "an install ID is lowercase letters and digits, a letter first, 2 to 12 characters"
  elif [[ " ${RESERVED_INSTALL_IDS[*]} " == *" $id "* ]]; then
    echo "$id is reserved (a word Knoria's own names use); choose another"
  elif [[ "$id" =~ aws|amazon|cognito ]]; then
    echo "$id: Cognito refuses a sign-in domain holding aws, amazon or cognito"
  fi
}

# A region's short code: ap-northeast-2 apne2, us-west-2 usw2, eu-central-1 euc1.
short_region() {  # region -> its short code
  local region=$1 part code="" IFS=-
  local -a parts
  read -r -a parts <<<"$region"
  for part in "${parts[@]}"; do
    part=${part//north/n} part=${part//south/s}
    part=${part//east/e} part=${part//west/w} part=${part//central/c}
    code+=$part
  done
  echo "$code"
}

# The first sign-in's temporary password, the same for every install (the operator's choice,
# 2026-11-20): the build creates the sign-in and Cognito mails it (the pool's invitation,
# packages/infra/stacks/app-stack.ts); it is changed at the first sign-in and lapses unused
# after the pool's temporary-password validity (7 days).
# shellcheck disable=SC2034  # read by deploy.sh and build-deploy.sh, which source this
TEMP_PASSWORD="TempPass123!"

install_names() {  # id -> the install's names, as install-names.ts makes them
  INSTALL_ID=$1
  EDGE_STACK="Knoria-$1-Edge"
  DATA_STACK="Knoria-$1-Data"
  GRAPH_STACK="Knoria-$1-Graph"
  ONTOP_STACK="Knoria-$1-Ontop"
  APP_STACK="Knoria-$1-App"
  WORKER_ROLE="Knoria-$1-Worker"
  CSV_WORKGROUP="knoria-$1"
  COPY_WORKGROUP="knoria-$1-copy"
  COGNITO_DOMAIN_PREFIX="knoria-login-$1"
  CSV_DATABASE_PREFIX="knoria$1_"
  COPY_DATABASE_PREFIX="kcopy$1_"
  RUNTIME_PREFIX="knoria_$1_"
  DEPLOY_PROJECT="knoria-$1-codebuild-deploy"
  DESTROY_PROJECT="knoria-$1-codebuild-destroy"
}

knoria_stacks() {  # region -> "<stack>\t<knoria:region tag>" for its Knoria stacks; 1 if unreadable
  local out
  if ! out=$(aws cloudformation describe-stacks --region "$1" \
    --query "Stacks[?starts_with(StackName, 'Knoria-') || starts_with(StackName, 'knoria-')].[StackName, Tags[?Key=='knoria:region'].Value | [0]]" \
    --output text 2>&1); then
    echo "could not list the stacks in $1: ${out:0:200}" >&2
    return 1
  fi
  [[ -n "$out" && "$out" != None ]] && echo "$out"
  return 0
}

installs_in() {  # region -> install IDs with a stack there (its edge stack serving it counts), sorted
  local region=$1 here edges name tag
  here=$(knoria_stacks "$region") || return 1
  edges=$here
  [[ "$region" == "$EDGE_REGION" ]] || edges=$(knoria_stacks "$EDGE_REGION") || return 1
  {
    while IFS=$'\t' read -r name tag; do
      if [[ "$name" =~ $INSTALL_STACK_RE && "${BASH_REMATCH[2]}" != Edge ]] ||
        [[ "$name" =~ $INSTALL_BUILD_RE ]]; then
        echo "${BASH_REMATCH[1]}"
      fi
    done <<<"$here"
    while IFS=$'\t' read -r name tag; do
      if [[ "$name" =~ $INSTALL_STACK_RE && "${BASH_REMATCH[2]}" == Edge && "$tag" == "$region" ]]; then
        echo "${BASH_REMATCH[1]}"
      fi
    done <<<"$edges"
  } | sort -u
}

install_home() {  # id -> the region the install's worker role or edge stack is tagged with, or empty
  local id=$1 home
  home=$(aws iam list-role-tags --role-name "Knoria-$id-Worker" \
    --query "Tags[?Key=='knoria:region'].Value | [0]" --output text 2>/dev/null) || home=""
  if [[ -z "$home" || "$home" == None ]]; then
    home=$(aws cloudformation describe-stacks --stack-name "Knoria-$id-Edge" --region "$EDGE_REGION" \
      --query "Stacks[0].Tags[?Key=='knoria:region'].Value | [0]" --output text 2>/dev/null) || home=""
  fi
  [[ "$home" == None ]] && home=""
  echo "$home"
}
