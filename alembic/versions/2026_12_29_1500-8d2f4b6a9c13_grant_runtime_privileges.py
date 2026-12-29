"""Give the application's database role access to the tables.

Only needed if the application connects with another role than the migrations,
for example with Cloud SQL IAM authentication. Without POSTGRES_RUNTIME_USER
this migration does nothing.

Revision ID: 8d2f4b6a9c13
Revises: 5a3e8c1f7d24
Create Date: 2026-12-29 15:00:00

"""

from typing import Sequence, Union

from alembic import op

from src.common.utils.migration_settings import migration_settings

revision: str = "8d2f4b6a9c13"
down_revision: Union[str, None] = "5a3e8c1f7d24"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Tables created by earlier migrations. The default privileges cover later ones.
TABLES = "users, bans, oauth_accounts, refresh_tokens"

# Privileges on objects that this role creates in the schema from now on.
DEFAULT_PRIVILEGES = (
    ("SELECT, INSERT, UPDATE, DELETE", "TABLES"),
    ("USAGE, SELECT, UPDATE", "SEQUENCES"),
    ("USAGE", "TYPES"),
)


def runtime_role() -> str | None:
    role = migration_settings.postgres_runtime_user
    if not role or role == migration_settings.postgres_user:
        return None
    return op.get_context().dialect.identifier_preparer.quote(role)


def upgrade() -> None:
    role = runtime_role()
    if role is None:
        return
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {TABLES} TO {role}")
    for privileges, objects in DEFAULT_PRIVILEGES:
        op.execute(
            "ALTER DEFAULT PRIVILEGES IN SCHEMA public "
            f"GRANT {privileges} ON {objects} TO {role}"
        )


def downgrade() -> None:
    role = runtime_role()
    if role is None:
        return
    for privileges, objects in DEFAULT_PRIVILEGES:
        op.execute(
            "ALTER DEFAULT PRIVILEGES IN SCHEMA public "
            f"REVOKE {privileges} ON {objects} FROM {role}"
        )
    op.execute(f"REVOKE SELECT, INSERT, UPDATE, DELETE ON {TABLES} FROM {role}")
