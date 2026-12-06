#!/usr/bin/env bash
# Bootstrap: install, start Postgres, ingest last 90 days, compute metrics.
# Run after copying .env.example to .env and adding your Garmin credentials.

set -euo pipefail

cd "$(dirname "$0")/.."

if [ ! -f .env ]; then
    echo "ERROR: .env not found. Copy .env.example to .env and fill in your Garmin credentials."
    exit 1
fi

echo "==> Starting Postgres in Docker"
docker compose up -d
echo "    Waiting for Postgres to be healthy..."
until docker compose ps postgres --format json | grep -q '"Health":"healthy"'; do
    sleep 1
done
echo "    Postgres is ready."

echo "==> Installing Python dependencies"
if [ -z "${VIRTUAL_ENV:-}" ]; then
    # No venv active — create and activate one
    if ! command -v uv >/dev/null 2>&1; then
        python3 -m pip install --user uv
    fi
    uv venv --python 3.12
    source .venv/bin/activate
fi
# Either way, install into whatever venv is now active
pip install -e ".[dev]"

echo "==> Initial ingest (last 90 days of activities + 30 days of wellness)"
echo "    (You may be prompted for Garmin MFA code if you have it enabled)"
tri ingest all --days 90

echo "==> Computing derived metrics"
tri metrics rebuild

echo "==> Current status:"
tri status

echo ""
echo "✓ Bootstrap complete."
echo "  - Postgres running at localhost:5432"
echo "  - Activate venv with: source .venv/bin/activate"
echo "  - Future ingest runs: tri ingest all --days 7"
echo "  - Check status: tri status"
