#!/bin/sh
set -e
python manage.py migrate --noinput
# Best effort: fold the latest Soroban events (pages also read live).
python manage.py sync_stellar || echo "sync_stellar failed at boot; continuing (live reads still work)"
exec "$@"
