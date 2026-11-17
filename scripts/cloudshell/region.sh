# shellcheck shell=bash disable=SC2034  # a sourced library: its callers read what it sets
# The app's region for deploy.sh, destroy.sh and preflight.sh (sourced, not run).
#
#   resolve_region "$REGION_FLAG" [FOUND_REGION...]
#
# --region wins, and skips the question (non-interactive use). Otherwise, on a terminal,
# the person is asked: a numbered menu of KNORIA_REGIONS, the preselected default (Enter)
# being a FOUND_REGION (destroy.sh: where Knoria stacks are) or else this shell's region
# (CloudShell sets AWS_REGION and AWS_DEFAULT_REGION to the console's region). Without a
# terminal, this shell's region is used, and with none the script stops. Sets REGION and
# REGION_FROM, and exports AWS_REGION / AWS_DEFAULT_REGION as REGION for every aws call.
#
# Only the CloudFront web ACL (the edge stack) and the document embeddings model (Nova 2
# multimodal embeddings, offered in us-east-1 only) are in us-east-1, whatever the app's
# region is.
#
#   resolve_install_id "$INSTALL_ID_FLAG"   deploy.sh, preflight.sh: the install to make or update
#   choose_install "$INSTALL_ID_FLAG"       destroy.sh, deploy.sh --info/--follow: one that is there
#
# After resolve_region. Both set INSTALL_ID and the install's names (install.sh).

# shellcheck source=scripts/cloudshell/install.sh
source "$(dirname "${BASH_SOURCE[0]}")/install.sh"

# The services the stacks and the deploy use in the app's region, as AWS's public
# parameters name them (/aws/service/global-infrastructure/services/<name>/regions).
# preflight.sh checks the chosen region against this list; KNORIA_REGIONS is where they
# all were, with the Claude inference profiles active and Neptune Serverless (graph-stack.ts'
# engine version) orderable, read on 2026-10-28. Opt-in regions where the services exist
# (ap-south-2, eu-south-2) are left out: their profiles could not be read from an account
# that has not opted in. Any other region can be typed; preflight.sh checks it.
KNORIA_REGION_SERVICES=(
  cloudformation codebuild ssm s3 opensearchserverless dynamodb lambda sqs sns stepfunctions events
  logs cloudwatch secretsmanager kms ecr ec2 neptune athena glue apigateway cognito-idp
  bedrock bedrock-runtime bedrock-agentcore cloudfront
)
KNORIA_ONTOP_SERVICES=(ecs servicediscovery)
KNORIA_REGIONS=(
  ap-northeast-2 ap-northeast-1 ap-south-1 ap-southeast-1 ap-southeast-2
  us-east-1 us-east-2 us-west-2 ca-central-1 sa-east-1
  eu-central-1 eu-west-1 eu-west-2 eu-west-3 eu-north-1
)

# An Availability Zone ID of the region where an S3 Express One Zone directory bucket can
# be made: each of the region's zones is tried with a bucket made and deleted at once (no
# list of them is published to read); none: the install names one (KNORIA_SEARCH_AZ_ID) or
# searches with OpenSearch.
express_zone() {  # region -> az id
  local region=$1 zone probe
  for zone in $(aws ec2 describe-availability-zones --region "$region" \
    --filters Name=zone-type,Values=availability-zone --query 'AvailabilityZones[].ZoneId' \
    --output text); do
    probe="knoria-probe-$RANDOM$RANDOM--$zone--x-s3"
    if aws s3api create-bucket --bucket "$probe" --region "$region" \
      --create-bucket-configuration "Location={Type=AvailabilityZone,Name=$zone},Bucket={DataRedundancy=SingleAvailabilityZone,Type=Directory}" \
      >/dev/null 2>&1; then
      aws s3api delete-bucket --bucket "$probe" --region "$region" >/dev/null 2>&1 || true
      echo "$zone"
      return 0
    fi
  done
  return 1
}

valid_region() { [[ "$1" =~ ^[a-z]{2}(-[a-z]+)+-[0-9]+$ ]]; }

choose_region() {  # default found... -> REGION
  local default=$1 answer i r marks
  shift
  echo ""
  echo "Which region should Knoria be in? Every stack goes there; the CloudFront web ACL"
  echo "goes to $EDGE_REGION as well."
  for i in "${!KNORIA_REGIONS[@]}"; do
    r=${KNORIA_REGIONS[$i]}
    marks=""
    [[ " $* " == *" $r "* ]] && marks+=" (Knoria found here)"
    [[ "$r" == "${SESSION_REGION:-}" ]] && marks+=" (this shell)"
    printf '  %s %2d) %s%s\n' "$([[ "$r" == "$default" ]] && echo '*' || echo ' ')" $((i + 1)) "$r" "$marks"
  done
  if [[ -n "$default" && " ${KNORIA_REGIONS[*]} " != *" $default "* ]]; then
    echo "  Enter keeps $default (not listed: preflight.sh checks what it offers)."
  fi
  echo "  A number, or a region name not listed (preflight.sh checks it)."
  while true; do
    if [[ -n "$default" ]]; then
      read -r -p "Region [Enter: $default]: " answer || exit 1
    else
      read -r -p "Region: " answer || exit 1
    fi
    answer=${answer//[[:space:]]/}
    if [[ -z "$answer" && -n "$default" ]]; then REGION=$default; return 0; fi
    if [[ "$answer" =~ ^[0-9]+$ ]] && ((answer >= 1 && answer <= ${#KNORIA_REGIONS[@]})); then
      REGION=${KNORIA_REGIONS[$((answer - 1))]}
      return 0
    fi
    if [[ -n "$answer" ]] && valid_region "$answer"; then REGION=$answer; return 0; fi
    echo "  Not a number from 1 to ${#KNORIA_REGIONS[@]} or a region name."
  done
}

region_default() {  # found-region... -> the menu's preselected region, or empty
  local r
  for r in "$@"; do [[ "$r" == "$SESSION_REGION" ]] && { echo "$r"; return 0; }; done
  if [[ $# -gt 0 ]]; then echo "$1"; return 0; fi
  # Else this shell's region, listed or not.
  if [[ -n "$SESSION_REGION" ]] && valid_region "$SESSION_REGION"; then echo "$SESSION_REGION"; fi
}

resolve_region() {  # flag-value found-region...
  local flag=$1
  shift
  SESSION_REGION=${AWS_REGION:-${AWS_DEFAULT_REGION:-}}
  REGION="" REGION_FROM=""
  if [[ -n "$flag" ]]; then
    REGION=$flag REGION_FROM="--region"
  elif [[ -t 0 ]]; then
    choose_region "$(region_default "$@")" "$@"
    REGION_FROM="chosen"
  elif [[ -n "$SESSION_REGION" ]]; then
    REGION=$SESSION_REGION REGION_FROM="this shell's AWS_REGION"
  else
    echo "no region: give --region (no terminal to ask on, and this shell sets no AWS_REGION)" >&2
    exit 1
  fi
  if ! valid_region "$REGION"; then
    echo "not a region name: $REGION" >&2
    exit 1
  fi
  export AWS_REGION="$REGION" AWS_DEFAULT_REGION="$REGION"
}

region_opt_in() {  # region -> its opt-in status for this account, or the error read
  # Asked of us-east-1: a region this account has not opted into answers nothing itself.
  aws ec2 describe-regions --all-regions --region-names "$1" --region "$EDGE_REGION" \
    --query 'Regions[0].OptInStatus' --output text 2>&1
}

require_region_enabled() {  # stops when REGION is not one, or not enabled for this account
  local status
  status=$(region_opt_in "$REGION") || true
  case "$status" in
    not-opted-in)
      echo "$REGION is not enabled for this account: enable it (Account settings, AWS Regions) or pick another" >&2
      exit 1 ;;
    *InvalidParameterValue*) echo "$REGION is not an AWS region" >&2; exit 1 ;;
  esac
  return 0  # enabled, or unreadable (no ec2:DescribeRegions): the calls after say more
}

stack_status() {  # stack region -> its status, or NONE; stops on any other error
  local out
  if out=$(aws cloudformation describe-stacks --stack-name "$1" --region "$2" \
    --query 'Stacks[0].StackStatus' --output text 2>&1); then
    echo "$out"
  elif [[ "$out" == *"does not exist"* ]]; then
    echo NONE
  else
    # A read that failed must not pass for "no install here": the names would change.
    echo "could not read stack $1 in $2: ${out:0:200}" >&2
    return 1
  fi
}

resolve_install_id() {  # flag-value -> INSTALL_ID: --install-id, else asked (a terminal), else the default
  local flag=$1 default problem answer
  default=$(short_region "$REGION")
  if [[ -n "$flag" ]]; then
    problem=$(install_id_problem "$flag")
    [[ -z "$problem" ]] || { echo "--install-id $flag: $problem" >&2; exit 1; }
    install_names "$flag"
    return 0
  fi
  if [[ ! -t 0 ]]; then
    echo "  Install ID: $default (the region's; --install-id names another)"
    install_names "$default"
    return 0
  fi
  echo ""
  echo "Which install ID? It tells this install from others in the account (several may share"
  echo "a region); every name the install takes carries it. Lowercase letters and digits, a"
  echo "letter first, 2 to 12 characters."
  while true; do
    read -r -p "Install ID [Enter: $default]: " answer || exit 1
    answer=${answer//[[:space:]]/}
    answer=${answer:-$default}
    problem=$(install_id_problem "$answer")
    if [[ -z "$problem" ]]; then install_names "$answer"; return 0; fi
    echo "  $problem"
  done
}

install_state() {  # INSTALL_ID in REGION -> here, new, or elsewhere:<region>; 1 if unreadable
  local found home
  found=$(installs_in "$REGION") || return 1
  if grep -qx "$INSTALL_ID" <<<"$found"; then echo here; return 0; fi
  home=$(install_home "$INSTALL_ID")
  if [[ -z "$home" ]]; then echo new
  elif [[ "$home" == "$REGION" ]]; then echo here
  else echo "elsewhere:$home"
  fi
}

choose_install() {  # flag-value -> INSTALL_ID of an install in REGION: --install-id, else the one found, else asked
  local flag=$1 answer i problem listed
  local -a found
  if [[ -n "$flag" ]]; then
    problem=$(install_id_problem "$flag")
    [[ -z "$problem" ]] || { echo "--install-id $flag: $problem" >&2; exit 1; }
    install_names "$flag"
    return 0
  fi
  listed=$(installs_in "$REGION") || exit 1
  mapfile -t found <<<"$listed"
  [[ ${#found[@]} -gt 0 && -n "${found[0]}" ]] || {
    echo "no Knoria install in $REGION (another region? --region; or --install-id)" >&2; exit 1; }
  if [[ ${#found[@]} -eq 1 ]]; then
    echo "  Install: ${found[0]} (the one in $REGION)"
    install_names "${found[0]}"
    return 0
  fi
  if [[ ! -t 0 ]]; then
    echo "several installs in $REGION (${found[*]}): give --install-id" >&2
    exit 1
  fi
  echo ""
  echo "Knoria installs in $REGION:"
  for i in "${!found[@]}"; do printf '  %2d) %s\n' $((i + 1)) "${found[$i]}"; done
  while true; do
    read -r -p "Install (a number or its ID): " answer || exit 1
    answer=${answer//[[:space:]]/}
    if [[ "$answer" =~ ^[0-9]+$ ]] && ((answer >= 1 && answer <= ${#found[@]})); then
      install_names "${found[$((answer - 1))]}"
      return 0
    fi
    for i in "${found[@]}"; do [[ "$answer" == "$i" ]] && { install_names "$i"; return 0; }; done
    echo "  Not one of them."
  done
}

install_regions() {  # the listed regions holding an install (a stack of one with an ID), one a line
  local r
  for r in "${KNORIA_REGIONS[@]}"; do
    (
      if knoria_stacks "$r" 2>/dev/null | cut -f1 |
        grep -Eq '^Knoria-[a-z][a-z0-9]{1,11}-(App|Data|Graph|Ontop)$'; then
        echo "$r"
      fi
    ) &
  done
  wait
}
