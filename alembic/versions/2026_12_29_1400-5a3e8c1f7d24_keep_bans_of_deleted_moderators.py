"""Keep bans when the moderator who issued or lifted them is deleted.

Revision ID: 5a3e8c1f7d24
Revises: 2b99d73fdfc0
Create Date: 2026-12-29 14:00:00

"""

from typing import Sequence, Union

from alembic import op

revision: str = "5a3e8c1f7d24"
down_revision: Union[str, None] = "2b99d73fdfc0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

COLUMNS = ("banned_by_id", "deactivated_by_id")


def replace_foreign_keys(ondelete: str | None) -> None:
    for column in COLUMNS:
        name = f"bans_{column}_fkey"
        op.drop_constraint(name, "bans", type_="foreignkey")
        op.create_foreign_key(
            name, "bans", "users", [column], ["id"], ondelete=ondelete
        )


def upgrade() -> None:
    replace_foreign_keys("SET NULL")


def downgrade() -> None:
    replace_foreign_keys(None)
