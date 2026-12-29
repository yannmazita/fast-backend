#!/usr/bin/env bash
# Starts the API. Migrations run separately, before a release: scripts/migrate.sh
set -euo pipefail

echo "[STARTUP] Starting the API."

# exec: the server receives signals from the container runtime directly.
exec python -m src.main
