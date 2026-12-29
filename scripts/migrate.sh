#!/usr/bin/env bash
# Applies the database migrations. Run it before the new version of the API
# starts, once per release.
set -euo pipefail

# Without this check, an image built without the scripts would do nothing and
# report success.
if ! compgen -G "alembic/versions/*.py" >/dev/null; then
    echo "[MIGRATE] No migration scripts in alembic/versions." >&2
    exit 1
fi

echo "[MIGRATE] Running database migrations."
exec alembic upgrade head
