# Backlog

Known issues. Each entry states the evidence it is based on, so it can be re-checked
before work starts. Move entries to **Done** (with the commit) when they are resolved.

## Open

### 3. Locked packages are older than they need to be

- **Area:** `uv.lock`
- **Found:** 2026-12-29, for 0.2.0.
- **Problem:** the release only added packages. Others, such as FastAPI 0.136 and
  Starlette 0.48, were left at their locked versions.
- **To do:** update them in a separate change, and run the tests.

### 2. The API documentation does not match the API

- **Area:** `docs/api-specifications.md`
- **Found:** 2026-12-29, for 0.2.0.
- **Problem:** paths lack their `/auth` and `/users` prefixes, the document mentions
  an access token cookie although only the refresh token is set as a cookie, and
  disabling an account is said to clear `is_active`.
- **To do:** compare each entry with `/openapi.json`, or replace the document by it.

### 1. The server reloads by default

- **Area:** `src/main.py`, `start_server`
- **Found:** 2026-12-29, for 0.2.0.
- **Problem:** `UVICORN_LOG_LEVEL` defaults to `debug`, which turns on reloading, also
  in production. Deployments must set it to `info`.
- **To do:** reload in development only.

## Done
