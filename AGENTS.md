# fast-backend

Boilerplate for a FastAPI backend: accounts, authentication and uploads, without
product features. Products start from it. The repository is
public: keep names, addresses and infrastructure details of products out of it.

## Layout

- `src/core`: shared bases. `src/common`: infrastructure (database, logging, origin
  auth, settings, storage). `src/features/<name>`: vertical slices.
- `alembic/`: migrations. New models must be imported in `alembic/env.py`.
- `scripts/`: `startup.sh` starts the API, `migrate.sh` applies the migrations.
- `docs/`: architecture, API, database, security. `docs/backlog.md`: known issues
  with evidence. Add what you find but do not fix; move entries to Done with the
  commit when resolved.
- `CHANGELOG.md`: changes per version, with upgrade steps.

Python 3.14, managed with `uv`. Setup is in `README.md`.

## Verification

```bash
uv sync --frozen
uv run pytest
uv run ruff check src alembic tests
uv run ruff format --check src alembic tests
```

The database tests need `initdb` (`brew install postgresql@18`). Without it they are
skipped, not failed: a run that skipped them does not verify a change.

Workflows:

```bash
uvx --with shellcheck-py --from actionlint-py actionlint
```

## Constraints

- Outside development the API refuses to start without `ORIGIN_AUTH`, and every
  request must carry `x-origin-auth`.
- Start the backend with `python -m src.main` or `scripts/startup.sh`, not
  `fastapi run` or the `uvicorn` CLI: those trust `X-Forwarded-*` headers before the
  origin check.
- Migrations never run at startup. They must be backward-compatible: a failed deploy
  leaves the database migrated. Do not edit or reformat applied migrations.
- Uploads go to `tmp/` and are promoted by the API after validation. Never accept
  another client-supplied object name.
- A feature that stores data about users must be added to the export and deletion in
  `src/features/users/services/own_data.py`.

## Releases

The version is in `pyproject.toml` and `src/main.py`; a test keeps them and the
changelog in step. A release is a tag `v<version>` on `main` with a GitHub release.
Nothing is deployed from this repository.
