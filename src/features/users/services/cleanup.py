# src/features/users/services/cleanup.py
from datetime import UTC, datetime, timedelta

import structlog
from sqlalchemy import ColumnElement, and_, delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.common.utils.settings import settings
from src.core.models import Base
from src.features.auth.models import RefreshToken
from src.features.users.models import User

logger = structlog.get_logger(__name__)


class UserCleanupService:
    """Deletes accounts and sessions that are no longer needed.

    Registered accounts are never deleted for inactivity, because the application
    cannot warn their owners.
    """

    def __init__(self, session: AsyncSession):
        self.session = session

    async def run(self, *, dry_run: bool = False) -> dict[str, int]:
        """Deletes everything that is due, in one transaction.

        Args:
            dry_run: Only count what would be deleted.

        Returns:
            The number of rows per kind. A dry run also counts the expired
            sessions of accounts that would be deleted.
        """
        counts = {}
        for kind, (model, is_due) in self._targets(datetime.now(UTC)).items():
            if dry_run:
                count = select(func.count()).select_from(model).where(is_due)
                counts[kind] = (await self.session.execute(count)).scalar_one()
            else:
                # One statement, so that an account used in the meantime is kept.
                result = await self.session.execute(
                    delete(model)
                    .where(is_due)
                    .execution_options(synchronize_session=False)
                )
                counts[kind] = result.rowcount
        await self.session.commit()

        logger.info("Cleanup finished", dry_run=dry_run, **counts)
        return counts

    @staticmethod
    def _targets(now: datetime) -> dict[str, tuple[type[Base], ColumnElement[bool]]]:
        """Returns what to delete: a table and a condition for each kind."""
        guests_inactive_since = now - timedelta(
            days=settings.guest_account_cleanup_days
        )
        disabled_since = now - timedelta(days=settings.disabled_account_cleanup_days)
        return {
            "inactive_guests": (
                User,
                and_(User.is_guest, User.updated_at < guests_inactive_since),
            ),
            "disabled_accounts": (
                User,
                and_(User.is_guest.is_(False), User.disabled_at < disabled_since),
            ),
            "expired_sessions": (RefreshToken, RefreshToken.expires_at < now),
        }
