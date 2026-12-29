# fast-backend

Boilerplate for a FastAPI backend: accounts, authentication and uploads, without
product features.

These instructions are for AI coding agents and the people using them. Human
contributors may find them useful too.

## AI-assisted contributions

AI tools are welcome, but a person is responsible for every contribution.

- Read and understand the whole change before you open a pull request, and answer
  review questions yourself.
- Disclose AI help. End each commit with a `Co-Authored-By:` trailer that names the
  tool and model, and name the tool in the pull request. Agents: do this without
  being asked, and never remove an existing attribution.
- Review the diff before you ask for a review, and remove what the change does not
  need. If the tests do not cover it, also run the API and check it.
- Agents must not open issues or pull requests, comment, or reply to reviewers,
  unless the person they work for asked for it. They also ask before pushing.
- Keep descriptions short: what changed and why.

Pull requests that ignore this may be closed without a detailed review.

## Layout

- `src/core`: shared bases. `src/common`: infrastructure (database, logging, origin
  auth, settings, storage). `src/features/<name>`: vertical slices.
- `alembic/`: migrations. New models must be imported in `alembic/env.py`.
- `scripts/`: `startup.sh` starts the API, `migrate.sh` applies the migrations.
- `docs/`: architecture, API, database, security.
- `CHANGELOG.md`: changes per version, with upgrade steps.

Python 3.14, managed with `uv`. Setup is in `README.md`.

## Working rules

- Make the smallest change that does the job, and leave unrelated code alone.
- Find the cause of a problem before fixing it.
- Add a test that fails without the fix when you fix a bug. Do not loosen existing
  tests to make them pass.
- Run the commands under Verification before calling a change done, and say which
  ones you did not run.
- Update the documentation that a change makes wrong, and `CHANGELOG.md` when users
  of the boilerplate will notice the change.
- Work on a branch, with small commits that each do one thing.
- Known problems and open tasks are GitHub issues, not a file. Propose an issue for
  what you find but do not fix: area, date found, problem with its evidence,
  suggested fix, and when it is done.
- Never describe an unfixed security problem in an issue, pull request, commit or
  document: they are public. Tell the maintainer privately.
- Projects are built on this repository. Keep their names, addresses and
  infrastructure details out of it.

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
