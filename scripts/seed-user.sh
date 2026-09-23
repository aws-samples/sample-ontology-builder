#!/usr/bin/env bash
# Creates the initial Knoria login from local.env. Does nothing if the user exists,
# so re-running (every deploy) never resets a password the user has already changed.
set -euo pipefail

: "${KNORIA_INITIAL_USERNAME:?set KNORIA_INITIAL_USERNAME in local.env}"
: "${KNORIA_INITIAL_EMAIL:?set KNORIA_INITIAL_EMAIL in local.env}"
: "${KNORIA_INITIAL_TEMP_PASSWORD:?set KNORIA_INITIAL_TEMP_PASSWORD in local.env}"

outputs=packages/infra/cdk-outputs.json
pool=$(jq -er '."Knoria-App".UserPoolId' "$outputs") || {
  echo "No UserPoolId in $outputs. Deploy first (mise run deploy)." >&2
  exit 1
}

if aws cognito-idp admin-get-user --user-pool-id "$pool" --username "$KNORIA_INITIAL_USERNAME" \
  >/dev/null 2>&1; then
  echo "User $KNORIA_INITIAL_USERNAME already exists in $pool; left unchanged."
  exit 0
fi

# The temporary password comes from local.env, so no invitation email is sent.
aws cognito-idp admin-create-user \
  --user-pool-id "$pool" \
  --username "$KNORIA_INITIAL_USERNAME" \
  --temporary-password "$KNORIA_INITIAL_TEMP_PASSWORD" \
  --user-attributes Name=email,Value="$KNORIA_INITIAL_EMAIL" Name=email_verified,Value=true \
  --message-action SUPPRESS \
  --query 'User.[Username,UserStatus]' --output text
echo "Created $KNORIA_INITIAL_USERNAME. Sign in with the temporary password and set a new one."
