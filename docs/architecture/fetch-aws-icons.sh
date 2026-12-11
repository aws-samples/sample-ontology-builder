#!/usr/bin/env bash
# Download the official AWS Architecture Icons package and copy one SVG per glyph
# into <out-dir>/<glyph>.svg, which gen-drawio.mjs then inlines into the .drawio
# (the way Design Inspector stores icons).
#
# usage: fetch-aws-icons.sh <out-dir> [dark|light]
#   dark  (default): general resource icons (User, Users ...) in their white variant
#   light          : the same icons in their dark variant, for a white canvas
set -euo pipefail

OUT="${1:?usage: fetch-aws-icons.sh <out-dir> [dark|light]}"
THEME="${2:-dark}"
VARIANT=$([ "$THEME" = light ] && echo Light || echo Dark)

# The package is untrusted downloaded data: unpack it in its own empty directory
# and only copy SVG files out of it.
WORK="$(mktemp -d /tmp/aws-icons.XXXXXX)"
trap 'rm -rf "$WORK"' EXIT

URL="$(curl -sL -A 'Mozilla/5.0' https://aws.amazon.com/architecture/icons/ \
  | grep -oE 'https://[^"'"'"' ]*Icon-package[^"'"'"' ]*\.zip' | head -1)"
[ -n "$URL" ] || { echo "icon package link not found on aws.amazon.com/architecture/icons" >&2; exit 1; }
echo "package: $URL"
curl -sL -o "$WORK/pkg.zip" "$URL"
mkdir "$WORK/x" && unzip -q "$WORK/pkg.zip" -d "$WORK/x"
mkdir -p "$OUT"

# glyph=file pattern. Service icons are the 64 px architecture icons (coloured
# tile, white glyph); resource icons are 48 px glyphs on a transparent ground.
MAP="
lambda=Arch_AWS-Lambda_64.svg
transcribe=Arch_Amazon-Transcribe_64.svg
iam=Arch_AWS-Identity-and-Access-Management_64.svg
cfn=Arch_AWS-CloudFormation_64.svg
rds=Arch_Amazon-RDS_64.svg
redshift=Arch_Amazon-Redshift_64.svg
s3express=Arch_Amazon-Simple-Storage-Service-Express-One-Zone_64.svg
s3=Arch_Amazon-Simple-Storage-Service_64.svg
s3tables=Arch_Amazon-Simple-Storage-Service_64.svg
ddb=Arch_Amazon-DynamoDB_64.svg
apigw=Arch_Amazon-API-Gateway_64.svg
cf=Arch_Amazon-CloudFront_64.svg
cognito=Arch_Amazon-Cognito_64.svg
waf=Arch_AWS-WAF_64.svg
cw=Arch_Amazon-CloudWatch_64.svg
sns=Arch_Amazon-Simple-Notification-Service_64.svg
sqs=Arch_Amazon-Simple-Queue-Service_64.svg
eventbridge=Arch_Amazon-EventBridge_64.svg
neptune=Arch_Amazon-Neptune_64.svg
fargate=Arch_AWS-Fargate_64.svg
athena=Arch_Amazon-Athena_64.svg
glue=Arch_AWS-Glue_64.svg
sfn=Arch_AWS-Step-Functions_64.svg
oss=Arch_Amazon-OpenSearch-Service_64.svg
sagemaker=Arch_Amazon-SageMaker-AI_64.svg
bedrock=Arch_Amazon-Bedrock_64.svg
agent=Arch_Amazon-Bedrock-AgentCore_64.svg
memory=Arch_Amazon-Bedrock-AgentCore_64.svg
gateway=Arch_Amazon-Bedrock-AgentCore_64.svg
browser=Arch_Amazon-Bedrock-AgentCore_64.svg
cloudmap=Arch_AWS-Cloud-Map_64.svg
codedeploy=Arch_AWS-CodeDeploy_64.svg
xray=Arch_AWS-X-Ray_64.svg
kms=Arch_AWS-Key-Management-Service_64.svg
secrets=Arch_AWS-Secrets-Manager_64.svg
scheduler=Res_Amazon-EventBridge_Scheduler_48.svg
ebbus=Res_Amazon-EventBridge_Custom-Event-Bus_48.svg
ebrule=Res_Amazon-EventBridge_Rule_48.svg
alarm=Res_Amazon-CloudWatch_Alarm_48.svg
logs=Res_Amazon-CloudWatch_Logs_48.svg
nat=Res_Amazon-VPC_NAT-Gateway_48.svg
igw=Res_Amazon-VPC_Internet-Gateway_48.svg
vpce=Res_Amazon-VPC_Endpoints_48.svg
ssm=Res_AWS-Systems-Manager_Parameter-Store_48.svg
layer=Res_AWS-Lambda_Lambda-Function_48.svg
user=Res_User_48_${VARIANT}.svg
users=Res_Users_48_${VARIANT}.svg
"
missing=0
while IFS='=' read -r glyph file; do
  [ -n "$glyph" ] || continue
  src="$(find "$WORK/x" -name "$file" -not -path '*/__MACOSX/*' | head -1)"
  if [ -n "$src" ]; then cp "$src" "$OUT/$glyph.svg"; else echo "missing: $glyph ($file)"; missing=$((missing + 1)); fi
done <<< "$MAP"
echo "$(ls "$OUT" | wc -l | tr -d ' ') icons in $OUT ($missing missing)"
