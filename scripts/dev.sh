#!/usr/bin/env bash
# Run Team Brain (website + MCP server) locally in dev mode (no sign-in) against a local bare git repo.
# If DEMO_DIR/brain.git does not exist yet, this script seeds it automatically from starter-brain/.
# Your real brain repository on GitHub is never touched.
set -euo pipefail

cd "$(dirname "$0")/.."

DEMO="${DEMO_DIR:-/tmp/team-brain-demo}"
BARE_REPO="$DEMO/brain.git"
CLONE_DIR="$DEMO/clone"
PORT="${PORT:-8765}"

if [ ! -d "$BARE_REPO" ]; then
  if [ ! -d "starter-brain" ]; then
    echo "Error: starter-brain/ folder not found and $BARE_REPO does not exist." >&2
    exit 1
  fi
  echo "Seeding local demo brain at $BARE_REPO from starter-brain/..."
  mkdir -p "$DEMO"
  git init --bare -b main "$BARE_REPO" >/dev/null
  SEED_TMP="$(mktemp -d)"
  trap 'rm -rf "$SEED_TMP"' EXIT
  git init -b main "$SEED_TMP" >/dev/null
  cp -R starter-brain/. "$SEED_TMP/"
  git -C "$SEED_TMP" add -A
  git -C "$SEED_TMP" -c user.name="Admin User" -c user.email="admin@example.com" \
    commit -q -m "Seed starter Team Brain"
  git -C "$SEED_TMP" remote add origin "$BARE_REPO"
  git -C "$SEED_TMP" push -q -u origin main
  rm -rf "$SEED_TMP"
  trap - EXIT
fi

export BRAIN_DEV_MODE=1
export BASE_URL="${BASE_URL:-http://localhost:${PORT}}"
export REPO_URL="$BARE_REPO"
export REPO_DIR="$CLONE_DIR"
export BRAIN_DEV_USER="${BRAIN_DEV_USER:-admin}"

# Set TEAM_JSON before running to test multiple people; switch accounts at /dev-login?as=<slug>.
if [ -z "${TEAM_JSON:-}" ]; then
  TEAM_JSON='[{"name": "Admin User", "email": "admin@example.com", "slug": "admin", "admin": true}]'
fi
export TEAM_JSON

echo "Starting Team Brain in dev mode: http://localhost:${PORT}/dev-login"
exec uv run uvicorn app.main:app --port "$PORT"
