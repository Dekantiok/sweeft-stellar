#!/usr/bin/env bash
# Sweeft one-command demo: venv + deps + migrate (SQLite) + sync + serve.
#
#   ./scripts/demo.sh        -> http://127.0.0.1:8000
#
# Uses the deployed Stellar testnet contract by default (public ids in
# integrations/stellar/client.py); override with STELLAR_* /
# SWEEFT_STELLAR_* env vars. No secrets required. PostgreSQL is NOT needed.
set -euo pipefail

cd "$(dirname "$0")/.."
export DJANGO_SETTINGS_MODULE=config.settings.demo
export STELLAR_NETWORK="${STELLAR_NETWORK:-testnet}"

if [ ! -d .venv ]; then
  echo "Creating virtualenv…"
  python3 -m venv .venv
fi
echo "Installing requirements…"
.venv/bin/pip install -q -r requirements.txt

echo "Migrating (SQLite)…"
.venv/bin/python manage.py migrate --noinput

echo "Syncing Soroban events (best effort; the UI also reads live)…"
.venv/bin/python manage.py sync_stellar || echo "Warning: initial sync failed (offline?); continuing with live reads."

PORT="${PORT:-8000}"
echo
echo "Sweeft demo running at http://127.0.0.1:${PORT}"
echo "Connect Freighter (set to Stellar Testnet) to trade."
exec .venv/bin/python manage.py runserver "127.0.0.1:${PORT}"
