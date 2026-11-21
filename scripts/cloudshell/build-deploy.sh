#!/usr/bin/env bash
# Deploys every Knoria stack from a source tree, inside the CodeBuild project that
# deploy.sh creates (deploy-codebuild.yml). Not run on a laptop: the laptop path is
# `mise run deploy-app` (mise.toml), whose gates read the CI pipeline and the deployed release.
#
#   bash scripts/cloudshell/build-deploy.sh <source.zip> <settings.env>
#
# What it does, in order:
#   1. Installs the toolchain mise.toml names (node major, uv version) and the pnpm
#      package.json pins, each download checked by its published SHA-256.
#   2. Reads the settings deploy.sh uploaded (KNORIA_* names only) into the environment.
#   3. Says the CI gate is not awaited (KNORIA_CI_SKIP, a reason required).
#   4. Runs the model smoke check (scripts/model_smoke.py) unless KNORIA_SKIP_MODEL_SMOKE.
#   5. Builds the web app, bootstraps CDK in this region and us-east-1 when absent.
#   6. Creates the worker role the app imports by name when absent (Knoria-<id>-Worker).
#   7. cdk deploy --all: Knoria-<id>-Edge (us-east-1), -Data, -Graph, [-Ontop], -App in
#      their dependency order, approving every change (no terminal, no older release).
#   8. Creates the first sign-in deploy.sh was given (KNORIA_ADMIN_EMAIL), unless it exists:
#      Cognito mails it the app's address and the temporary password (install.sh), so the
#      invitation arrives even when the CloudShell session that started the build ended.
#
# Every name comes from the install ID deploy.sh wrote (KNORIA_INSTALL_ID; install.sh,
# packages/infra/stacks/install-names.ts). The worker role and the edge stack are the
# account's once: when another region's install holds them, nothing is deployed.
set -euo pipefail

ZIP=${1:?usage: build-deploy.sh <source.zip> <settings.env>}
SETTINGS=${2:?usage: build-deploy.sh <source.zip> <settings.env>}
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
cd "$ROOT"
# shellcheck source=scripts/cloudshell/install.sh
source "$ROOT/scripts/cloudshell/install.sh"

: "${AWS_REGION:?AWS_REGION is set by CodeBuild}"
ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
TOOLS=/opt/knoria-tools
mkdir -p "$TOOLS/bin"
export PATH="$TOOLS/bin:$PATH"

say() { printf '\n== %s (%s)\n' "$*" "$(date -u +%H:%M:%SZ)"; }

# --------------------------------------------------------------------------
# 1. Toolchain, at the versions the repository names
# --------------------------------------------------------------------------
mise_tool() {  # the quoted value of `<name> = "..."` in mise.toml's [tools]
  sed -n "/^\[tools\]/,/^\[/{s/^$1 *= *\"\([^\"]*\)\".*/\1/p;}" mise.toml | head -n 1
}
case "$(uname -m)" in
  aarch64 | arm64) NODE_ARCH=arm64 UV_ARCH=aarch64 ;;
  x86_64) NODE_ARCH=x64 UV_ARCH=x86_64 ;;
  *) echo "unsupported build host $(uname -m)" >&2; exit 1 ;;
esac

say "toolchain"
NODE_MAJOR=$(mise_tool node)
UV_VERSION=$(mise_tool uv)
PNPM_VERSION=$(python3 -c 'import json; print(json.load(open("package.json"))["packageManager"].split("@", 1)[1])')
[[ -n "$NODE_MAJOR" && -n "$UV_VERSION" && -n "$PNPM_VERSION" ]] || {
  echo "could not read node/uv from mise.toml or pnpm from package.json" >&2; exit 1; }

NODE_VERSION=$(curl -fsSL https://nodejs.org/dist/index.json | python3 -c '
import json, sys
major = "v" + sys.argv[1] + "."
print(next(r["version"] for r in json.load(sys.stdin) if r["version"].startswith(major)))
' "$NODE_MAJOR")
node_tar="node-$NODE_VERSION-linux-$NODE_ARCH.tar.xz"
curl -fsSL "https://nodejs.org/dist/$NODE_VERSION/$node_tar" -o "/tmp/$node_tar"
curl -fsSL "https://nodejs.org/dist/$NODE_VERSION/SHASUMS256.txt" -o /tmp/node-shasums.txt
(cd /tmp && grep " $node_tar\$" node-shasums.txt | sha256sum -c -)
tar -xJf "/tmp/$node_tar" -C "$TOOLS"
ln -sf "$TOOLS/node-$NODE_VERSION-linux-$NODE_ARCH/bin/"* "$TOOLS/bin/"

uv_tar="uv-$UV_ARCH-unknown-linux-gnu.tar.gz"
curl -fsSL "https://github.com/astral-sh/uv/releases/download/$UV_VERSION/$uv_tar" -o "/tmp/$uv_tar"
curl -fsSL "https://github.com/astral-sh/uv/releases/download/$UV_VERSION/$uv_tar.sha256" -o "/tmp/$uv_tar.sha256"
(cd /tmp && sha256sum -c "$uv_tar.sha256")
tar -xzf "/tmp/$uv_tar" -C /tmp
install -m 0755 "/tmp/uv-$UV_ARCH-unknown-linux-gnu/uv" "/tmp/uv-$UV_ARCH-unknown-linux-gnu/uvx" "$TOOLS/bin/"

npm install -g --silent "pnpm@$PNPM_VERSION"
ln -sf "$(npm prefix -g)/bin/pnpm" "$TOOLS/bin/pnpm"
echo "node $(node --version), pnpm $(pnpm --version), $(uv --version), $(aws --version 2>&1)"

# --------------------------------------------------------------------------
# 2. Settings: KNORIA_* names only, one NAME=value a line, nothing evaluated
# --------------------------------------------------------------------------
say "settings"
while IFS= read -r line || [[ -n "$line" ]]; do
  [[ -z "${line//[[:space:]]/}" || "$line" == \#* ]] && continue
  name=${line%%=*}
  value=${line#*=}
  if [[ "$line" != *=* || ! "$name" =~ ^KNORIA_[A-Z0-9_]+$ ]]; then
    echo "settings: not a KNORIA_NAME=value line: ${line:0:40}" >&2; exit 1
  fi
  export "$name=$value"
  # Values are flags, URLs and an email address; printed so the log says what was deployed.
  echo "  $name=$value"
done <"$SETTINGS"

# The commit the archive was made from: `git archive` writes it as the zip's comment.
KNORIA_COMMIT=$(python3 -c '
import re, sys, zipfile
comment = zipfile.ZipFile(sys.argv[1]).comment.decode("ascii", "replace").strip()
print(comment if re.fullmatch(r"[0-9a-f]{40}", comment) else "")
' "$ZIP")
export KNORIA_COMMIT
echo "  commit: ${KNORIA_COMMIT:-unknown (the zip was not made by git archive)}"

# The install's names, as packages/infra/stacks/install-names.ts makes them. This path
# never deploys the install without an ID (the laptop release path's).
: "${KNORIA_INSTALL_ID:?KNORIA_INSTALL_ID is the install ID deploy.sh writes}"
problem=$(install_id_problem "$KNORIA_INSTALL_ID")
[[ -z "$problem" ]] || { echo "KNORIA_INSTALL_ID: $problem" >&2; exit 1; }
install_names "$KNORIA_INSTALL_ID"
# The worker role and the edge stack are the account's once: another region's install
# with this ID would be taken over (its policies, its web ACL).
home=$(install_home "$INSTALL_ID")
if [[ -n "$home" && "$home" != "$AWS_REGION" ]]; then
  echo "install $INSTALL_ID is the one in $home ($WORKER_ROLE, $EDGE_STACK): deploy another ID" >&2
  exit 1
fi
echo "  install $INSTALL_ID: $APP_STACK, $EDGE_STACK ($EDGE_REGION), worker role $WORKER_ROLE"

# --------------------------------------------------------------------------
# 3. The CI gate (scripts/release/deploy-release.sh) is not awaited here
# --------------------------------------------------------------------------
# A CloudShell install's source (a zip, a public Git URL) has no CI pipeline this build
# could read. Like deploy-release.sh, the skip needs its reason written down.
: "${KNORIA_CI_SKIP:?KNORIA_CI_SKIP must give the reason the CI gate is skipped}"
echo "CI NOT AWAITED for ${KNORIA_COMMIT:0:8}: $KNORIA_CI_SKIP"

# --------------------------------------------------------------------------
# 4. Model smoke: every request the code sends the model, sent to this account's Bedrock
# --------------------------------------------------------------------------
# scripts/model_account.py asks as a named profile; here the credentials are the
# container's, so a profile reads them through the AWS CLI (refreshed on each read).
mkdir -p "$HOME/.aws"
cat >>"$HOME/.aws/config" <<EOF

[profile knoria-codebuild]
region = $AWS_REGION
credential_process = env -u AWS_PROFILE aws configure export-credentials --format process
EOF
if [[ -n "${KNORIA_SKIP_MODEL_SMOKE:-}" ]]; then
  say "model smoke NOT RUN: $KNORIA_SKIP_MODEL_SMOKE"
else
  say "model smoke"
  uv sync --all-packages --frozen --quiet
  AWS_PROFILE=knoria-codebuild uv run --frozen python scripts/model_smoke.py
fi

# --------------------------------------------------------------------------
# 5. Web build, CDK bootstrap
# --------------------------------------------------------------------------
say "install and web build"
pnpm install --frozen-lockfile
pnpm --filter @knoria/web build

CDK="$ROOT/packages/infra/node_modules/.bin/cdk"
export PATH="${CDK%/*}:$PATH"
export CDK_DEFAULT_ACCOUNT="$ACCOUNT_ID" CDK_DEFAULT_REGION="$AWS_REGION"
# The public base images pull with a token: anonymous pulls share CodeBuild's rate limit.
aws ecr-public get-login-password --region us-east-1 |
  docker login --username AWS --password-stdin public.ecr.aws >/dev/null ||
  echo "public ECR login failed; pulling anonymously"

say "cdk bootstrap"
# The app deploys here and puts the CloudFront web ACL in us-east-1 ($EDGE_STACK). An
# environment already bootstrapped is left as it is (it may be shared with other apps);
# cdk deploy says so if its version is too old for this CDK.
for region in "$AWS_REGION" "$EDGE_REGION"; do
  version=$(aws ssm get-parameter --name /cdk-bootstrap/hnb659fds/version --region "$region" \
    --query Parameter.Value --output text 2>/dev/null || true)
  if [[ -n "$version" && "$version" != None ]]; then
    echo "aws://$ACCOUNT_ID/$region already bootstrapped (version $version)"
  else
    # Outside packages/infra: with no cdk.json there, bootstrap does not synthesize the app.
    (cd /tmp && "$CDK" bootstrap "aws://$ACCOUNT_ID/$region")
  fi
done

# --------------------------------------------------------------------------
# 6. The worker role, imported by name (packages/infra/main.ts dbAccessRoleName)
# --------------------------------------------------------------------------
# Customer accounts trust it by name, so CDK imports it rather than naming one it owns;
# the stacks add every policy it holds. Tagged as the install's (destroy.sh removes only
# the one made here, for its install).
say "worker role"
if aws iam get-role --role-name "$WORKER_ROLE" >/dev/null 2>&1; then
  echo "$WORKER_ROLE exists; kept as it is"
else
  aws iam create-role --role-name "$WORKER_ROLE" \
    --description "Knoria analysis and question workers (Lambda); trusted by customer roles by name" \
    --assume-role-policy-document '{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Service":"lambda.amazonaws.com"},"Action":"sts:AssumeRole"}]}' \
    --tags Key=knoria:created-by,Value=cloudshell-deploy "Key=knoria:install,Value=$INSTALL_ID" \
    "Key=knoria:region,Value=$AWS_REGION" --query Role.Arn --output text
  # IAM is eventually consistent: a Lambda created with a role seconds old can be refused.
  sleep 15
fi

# --------------------------------------------------------------------------
# 7. Every stack, in dependency order
# --------------------------------------------------------------------------
# --require-approval never: cdk's `broadening` asks on a terminal and CodeBuild has none,
# and scripts/deploy_approval.py's `never` needs a deployed-app tag to diff against, which
# a new account does not have. The person running deploy.sh approved the whole set there.
say "cdk deploy --all"
cd packages/infra
"$CDK" deploy --all --require-approval never --concurrency 3 --progress events \
  --outputs-file cdk-outputs.json </dev/null

url=$(python3 -c 'import json, sys; print(json.load(open("cdk-outputs.json"))[sys.argv[1]]["AppUrl"])' "$APP_STACK")
say "deployed ${KNORIA_COMMIT:0:8}: $url"

# --------------------------------------------------------------------------
# 8. The first sign-in, invited by mail
# --------------------------------------------------------------------------
if [[ -n "${KNORIA_ADMIN_EMAIL:-}" ]]; then
  say "first sign-in"
  : "${KNORIA_ADMIN_USERNAME:?deploy.sh writes the username with the email}"
  pool=$(python3 -c 'import json, sys; print(json.load(open("cdk-outputs.json"))[sys.argv[1]]["UserPoolId"])' "$APP_STACK")
  if aws cognito-idp admin-get-user --user-pool-id "$pool" --username "$KNORIA_ADMIN_USERNAME" >/dev/null 2>&1; then
    echo "  $KNORIA_ADMIN_USERNAME already exists: left as it is, no mail"
  else
    # No --message-action: Cognito mails the pool's invitation (the address, the username,
    # the temporary password), from its own sender.
    aws cognito-idp admin-create-user --user-pool-id "$pool" --username "$KNORIA_ADMIN_USERNAME" \
      --temporary-password "$TEMP_PASSWORD" --desired-delivery-mediums EMAIL \
      --user-attributes "Name=email,Value=$KNORIA_ADMIN_EMAIL" Name=email_verified,Value=true >/dev/null
    echo "  invited $KNORIA_ADMIN_USERNAME <$KNORIA_ADMIN_EMAIL>: the mail names $url"
  fi
fi
