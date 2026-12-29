# fast-backend

Boilerplate for a production-grade FastAPI backend. [ApexGuessr](https://apexguessr.com) for example uses this.

See the more comprehensive [docs](https://github.com/yannmazita/fast-backend/tree/main/docs) directory for more information.

## Features

- FastAPI backend on Python 3.14
- **Database** :
    - PostgreSQL with SQLAlchemy 2.0
    - Alembic database migrations
    - Asynchronous support from the database (asyncpg) to the endpoints
- **Authentication and Authorization** :
    - JWT tokens (access and refresh) stored in HttpOnly cookies
    - Google OAuth 2.0 integration
    - Apple OAuth 2.0 integration (not tested due to Apple requirements)
    - One guest account per browser, with a limit per network
    - Origin authentication behind an edge proxy such as Cloudflare
- **Privacy** :
    - Data export and account deletion for users
    - Cleanup command for inactive guests, disabled accounts and expired sessions
    - Uploaded images are stored without hidden details such as their location
- **Google Cloud** (optional) :
    - Cloud SQL with IAM authentication
    - Signed upload and download URLs for Cloud Storage
- Straight-forward configuration in src.common.utils.settings and in non-commited .env file
- Dockerized development database for easy setup.

## Todo

- Internal email verification for internal accounts (would require external mail service)

## Getting Started

### Prerequisites
1.  **Python 3.14**
2.  **uv:** Install [uv](https://docs.astral.sh/uv/getting-started/installation/).
3.  **Docker**

### Setup



1. Start Postgres container:

<details>
    <summary>Basic commands</summary>

Start development database

```bash
./scripts/run-dev-db.sh [--options]
```

You can specify Docker options like `--build`.
Services can also be started individually with :

```bash
docker compose up [--options] <docker-service>
```

Example, start database in detached mode then run an interactive shell inside

```bash
docker compose up --detach postgres-dev
docker compose exec postgres-dev bash
```

List containers, remove database container, remove volume
```bash
docker ps --all --format '{{.Names}}'
docker rm fast-backend-postgres-dev-1
docker volume rm fast-backend_pgdata-dev
```

Exec bash in container:
```bash
docker compose exec <docker_compose_name> bash   

```
or

```bash
docker ps
docker exec -it <container_id> bash
```

Currently, only the database is dockerized.
</details>

2. Configure the environment:

```bash
cp .env.example .env
```

3. Install the packages and create the database tables. Repeat this after pulling
   changes, because the server does not apply migrations when it starts:

```bash
uv sync
uv run alembic upgrade head
```

4. Start the server:

```bash
uv run python -m src.main
```

Do not start it with `fastapi run` or the `uvicorn` command: those trust
`X-Forwarded-*` headers from anyone.

Auto-generated OpenAPI documentation: `http://localhost:8080/docs`.

## Tests

```bash
uv run pytest
uv run ruff check src alembic tests
uv run ruff format --check src alembic tests
```

The database tests start their own PostgreSQL and need `initdb`
(`brew install postgresql@18`). Without it they are skipped, except in CI, where
they fail.

## Deployment

The repository does not deploy anything by itself; `.github/workflows/ci.yml` only
tests and lints. For each release:

1. Build the image from the `Dockerfile`.
2. Run `./scripts/migrate.sh` in that image, once.
3. Start the image. It runs `./scripts/startup.sh`.

If step 3 fails, the previous version keeps running on the migrated database, so
migrations must be backward-compatible.

`docker-compose.prod.yaml` does this on a single machine, with its settings in
`.env.prod`:

```bash
docker compose -f docker-compose.prod.yaml up --build --detach
```

Staging and production need `ORIGIN_AUTH`. Every request must then carry it in the
`x-origin-auth` header, which the proxy in front of the API adds. See
[security-and-authorization.md](docs/security-and-authorization.md#-origin-authentication).

### Google Cloud

- **Cloud SQL:** with `POSTGRES_CONNECTION_MODE=cloud_sql_connector` the API and
  Alembic use IAM authentication instead of a password. This needs
  `CLOUD_SQL_INSTANCE_CONNECTION_NAME`.
- **Separate roles:** if the migrations run as another database role than the API,
  set `POSTGRES_RUNTIME_USER` to the API's role for the migrations. Set it before
  the first migration: the privileges are granted by a migration that runs once.
- **Uploads:** the bucket needs a lifecycle rule that deletes objects under `tmp/`,
  and the API's service account needs the Service Account Token Creator role on
  itself to sign URLs.

## Account cleanup

```bash
uv run python -m src.manage cleanup-users --dry-run  # only count
uv run python -m src.manage cleanup-users
```

Deletes guests without a login or session renewal for 30 days
(`GUEST_ACCOUNT_CLEANUP_DAYS`), accounts their owner disabled more than 30 days ago
(`DISABLED_ACCOUNT_CLEANUP_DAYS`) and expired sessions. Registered accounts are not
deleted for inactivity, because the application cannot warn their owners. Nothing
runs the command automatically: schedule it, for example daily.

## How to handle database changes

Don't forget to import new models in ./alembic/env.py dedicated section.

| Step | Action | Environment | Responsibility | Command |
| --- | --- | --- | --- | --- |
| 1. Code | Change a model (e.g., add a column). | Local Machine | Developer | (Code editor) |
| 2. Generate | Create the migration script. | Local Machine | Developer | alembic revision --autogenerate -m "Add column X" |
| 3. Review | Inspect and approve the generated script. | Local Machine | Developer | (Code editor) |
| 4. Commit | Commit both the model change and the new migration script. | Local Machine | Developer | git commit |
| 5. Push | Push the commit; CI runs the migrations on an empty and on an existing database. | Local Machine | Developer | git push |
| 6. Apply | The migration is applied before the new version starts. | Deployment | Your pipeline | ./scripts/migrate.sh |

A migration script is source code. The commit that changes a model must also contain the migration script generated for that change. They are a single, atomic unit of work.

## Contributing

Contributions are welcome! Known problems and open tasks are
[GitHub issues](https://github.com/yannmazita/fast-backend/issues); some are marked
`good first issue`. `AGENTS.md` describes the layout, the checks and the constraints.
If you use AI tools, read
[AI-assisted contributions](AGENTS.md#ai-assisted-contributions) first.

Please do not describe a security problem in a public issue. Contact the maintainer
privately instead.
