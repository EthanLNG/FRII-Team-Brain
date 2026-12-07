#!/usr/bin/env bash
# Turn on GitHub push notices for your Team Brain content repository so website pages
# sync instantly without waiting on GitHub polling.
#
# Creates a random shared secret in Google Secret Manager (if missing), grants access to
# your Cloud Run service account, mounts GITHUB_WEBHOOK_SECRET on Cloud Run, and creates
# the GitHub push webhook on GITHUB_REPO.
#
# The secret is never printed and never appears on a command line. Safe to run again.
set -euo pipefail

usage() {
  cat <<'EOF'
Usage:
  GCP_PROJECT=<project-id> \
  GCP_REGION=<region> \
  SERVICE_NAME=<cloud-run-service> \
  SERVICE_ACCOUNT=<sa-email> \
  GITHUB_REPO=<owner/content-repo> \
  BASE_URL=<https://your-service-url> \
  [GCLOUD_CONFIG=<named-gcloud-config>] \
  [SECRET_NAME=brain-github-webhook-secret] \
  ./scripts/setup-push-notices.sh

Required environment variables:
  GCP_PROJECT      Google Cloud project ID (e.g. acme-brain-1234)
  GCP_REGION       Cloud Run region (e.g. us-central1, europe-west1)
  SERVICE_NAME     Cloud Run service name (e.g. team-brain)
  SERVICE_ACCOUNT  Cloud Run runtime service account email
                   (e.g. team-brain-run@acme-brain-1234.iam.gserviceaccount.com)
  GITHUB_REPO      Private brain content repository in owner/repo format
                   (e.g. acme-org/acme-brain)
  BASE_URL         Public HTTPS URL of your Cloud Run service (no trailing slash)

Optional environment variables:
  GCLOUD_CONFIG    Named gcloud configuration to activate (sets CLOUDSDK_ACTIVE_CONFIG_NAME)
  SECRET_NAME      Secret Manager secret name (default: brain-github-webhook-secret)
EOF
}

if [ "${1:-}" = "-h" ] || [ "${1:-}" = "--help" ]; then
  usage
  exit 0
fi

missing=0
for var in GCP_PROJECT GCP_REGION SERVICE_NAME SERVICE_ACCOUNT GITHUB_REPO BASE_URL; do
  if [ -z "${!var:-}" ]; then
    echo "Error: missing required environment variable: $var" >&2
    missing=1
  fi
done
if [ "$missing" -ne 0 ]; then
  echo "" >&2
  usage >&2
  exit 1
fi

for cmd in gcloud gh python3; do
  if ! command -v "$cmd" >/dev/null 2>&1; then
    echo "Error: required tool not found in PATH: $cmd" >&2
    exit 1
  fi
done

if [ -n "${GCLOUD_CONFIG:-}" ]; then
  export CLOUDSDK_ACTIVE_CONFIG_NAME="$GCLOUD_CONFIG"
fi

SECRET_NAME="${SECRET_NAME:-brain-github-webhook-secret}"
CLEAN_BASE_URL="${BASE_URL%/}"
HOOK_URL="${CLEAN_BASE_URL}/github/push"
SA_EMAIL="${SERVICE_ACCOUNT#serviceAccount:}"
MEMBER="serviceAccount:${SA_EMAIL}"

if ! gcloud secrets describe "$SECRET_NAME" --project="$GCP_PROJECT" >/dev/null 2>&1; then
  echo "Creating secret $SECRET_NAME in Secret Manager..."
  python3 -c "import secrets, sys; sys.stdout.write(secrets.token_hex(32))" \
    | gcloud secrets create "$SECRET_NAME" \
        --project="$GCP_PROJECT" \
        --replication-policy=automatic \
        --data-file=-
fi

gcloud secrets add-iam-policy-binding "$SECRET_NAME" \
  --project="$GCP_PROJECT" \
  --member="$MEMBER" \
  --role=roles/secretmanager.secretAccessor \
  --quiet >/dev/null

echo "Mounting $SECRET_NAME on Cloud Run service $SERVICE_NAME (about a minute)..."
gcloud run services update "$SERVICE_NAME" \
  --project="$GCP_PROJECT" \
  --region="$GCP_REGION" \
  --quiet \
  --update-secrets="GITHUB_WEBHOOK_SECRET=${SECRET_NAME}:latest"

if gh api "repos/${GITHUB_REPO}/hooks" --jq '.[].config.url' | grep -qx "$HOOK_URL"; then
  echo "Webhook already exists on ${GITHUB_REPO} for ${HOOK_URL}."
else
  gcloud secrets versions access latest --project="$GCP_PROJECT" --secret="$SECRET_NAME" \
    | python3 -c '
import json, sys
print(json.dumps({
    "name": "web",
    "active": True,
    "events": ["push"],
    "config": {
        "url": sys.argv[1],
        "content_type": "json",
        "insecure_ssl": "0",
        "secret": sys.stdin.read().strip(),
    },
}))
' "$HOOK_URL" \
    | gh api "repos/${GITHUB_REPO}/hooks" --method POST --input - \
        --jq '"Added webhook \(.id), sending pushes to \(.config.url)"'
fi

echo "Done. Pushes to ${GITHUB_REPO} now sync instantly to ${CLEAN_BASE_URL}."
