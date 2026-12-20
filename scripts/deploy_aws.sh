#!/usr/bin/env bash
set -euo pipefail

if [[ $# -lt 2 || $# -gt 3 ]]; then
  echo "Usage: bash scripts/deploy_aws.sh AWS_PROFILE REGION [BACKEND_STACK]" >&2
  exit 2
fi

cd "$(dirname "$0")/.."
profile=$1
region=$2
backend_stack=${3:-pawshield-demo}
frontend_stack="$backend_stack-hosting"

aws_cli=(aws --profile "$profile" --region "$region")
build_dir=$(mktemp -d)
trap 'rm -rf "$build_dir"' EXIT

stack_output() {
  local value
  value=$("${aws_cli[@]}" cloudformation describe-stacks --stack-name "$1" \
    --query "Stacks[0].Outputs[?OutputKey=='$2'].OutputValue | [0]" --output text)
  if [[ ! "$value" || "$value" == None ]]; then
    printf 'Missing %s output on stack %s\n' "$2" "$1" >&2
    return 1
  fi
  printf '%s\n' "$value"
}

npm --prefix apps/web ci
npm --prefix apps/web run build

frontend_only=${PAWSHIELD_FRONTEND_ONLY:-0}
if [[ "$frontend_only" != 1 ]]; then
  sam validate --lint --template-file infrastructure/template.yaml --region "$region" --profile "$profile"
  sam build --template-file infrastructure/template.yaml --build-dir "$build_dir/backend"
  "${aws_cli[@]}" cloudformation deploy --stack-name "$frontend_stack" \
    --template-file infrastructure/frontend.yaml --no-fail-on-empty-changeset
fi
frontend_url=$(stack_output "$frontend_stack" FrontendUrl)
app_id=$(stack_output "$frontend_stack" AmplifyAppId)
branch=$(stack_output "$frontend_stack" AmplifyBranch)

if [[ "$frontend_only" == 1 ]]; then
  allowed_origin=$("${aws_cli[@]}" cloudformation describe-stacks --stack-name "$backend_stack" \
    --query "Stacks[0].Parameters[?ParameterKey=='AllowedOrigin'].ParameterValue | [0]" --output text)
  if [[ "$allowed_origin" != "$frontend_url" ]]; then
    printf 'The backend allows %s, but the frontend uses %s. Run a full deployment first.\n' "$allowed_origin" "$frontend_url" >&2
    exit 1
  fi
else
  sam deploy --template-file "$build_dir/backend/template.yaml" \
    --stack-name "$backend_stack" --region "$region" --profile "$profile" \
    --resolve-s3 --capabilities CAPABILITY_IAM \
    --parameter-overrides "AllowedOrigin=$frontend_url" --no-fail-on-empty-changeset
fi

api_url=$(stack_output "$backend_stack" ApiUrl)
client_id=$(stack_output "$backend_stack" UserPoolClientId)
login_url=$(stack_output "$backend_stack" CognitoLoginUrl)

python3 - "$api_url" "$client_id" "$login_url" > "$build_dir/config.js" <<'PY'
import json
import sys

api_url, client_id, login_url = sys.argv[1:]
config = {"apiUrl": api_url, "auth": {"clientId": client_id, "loginUrl": login_url}}
print("window.PAWSHIELD_CONFIG = " + json.dumps(config) + ";")
PY

python3 - "$build_dir" <<'ZIP'
from pathlib import Path
import sys
from zipfile import ZIP_DEFLATED, ZipFile

build = Path(sys.argv[1])
with ZipFile(build / "frontend.zip", "w", ZIP_DEFLATED) as bundle:
    export = Path("apps/web/out")
    for asset in sorted(export.rglob("*")):
        if asset.is_file() and asset != export / "config.js":
            bundle.write(asset,asset.relative_to(export).as_posix())
    bundle.write(build / "config.js", "config.js")
ZIP

deployment=$("${aws_cli[@]}" amplify create-deployment --app-id "$app_id" --branch-name "$branch" \
  --query '[jobId,zipUploadUrl]' --output text)
IFS=$'\t' read -r job_id upload_url <<< "$deployment"
curl --fail --silent --show-error --upload-file "$build_dir/frontend.zip" "$upload_url"
"${aws_cli[@]}" amplify start-deployment --app-id "$app_id" --branch-name "$branch" \
  --job-id "$job_id" >/dev/null
for (( attempt=1; attempt<=60; attempt++ )); do
  status=$("${aws_cli[@]}" amplify get-job --app-id "$app_id" --branch-name "$branch" \
    --job-id "$job_id" --query job.summary.status --output text)
  case "$status" in
    SUCCEED) break ;;
    FAILED|CANCELLED)
      printf 'Amplify job %s ended with %s\n' "$job_id" "$status" >&2
      exit 1 ;;
  esac
  sleep 5
done
if [[ "$status" != SUCCEED ]]; then
  printf 'Amplify job %s is still %s\n' "$job_id" "$status" >&2
  exit 1
fi

curl --fail --silent --show-error --retry 4 --retry-all-errors "$api_url/api/health"
curl --fail --silent --show-error --retry 4 --retry-all-errors "$frontend_url/config.js" > /dev/null
curl --fail --silent --show-error --retry 4 --retry-all-errors "$frontend_url/" > /dev/null
printf '\nFrontend: %s\nAPI: %s\n' "$frontend_url" "$api_url"
