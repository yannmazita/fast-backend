# src.features.users.services.own_data
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Annotated, Any
from uuid import UUID

import structlog
from fastapi import Depends
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.exceptions import PermissionDenied
from src.features.auth.models import OAuthAccount, RefreshToken
from src.features.auth.schemas import OAuthAccountRead
from src.features.auth.utils.scopes import UserRoles
from src.features.users.models import Ban, User
from src.features.users.repository import BanRepository, UserRepository
from src.features.users.utils.export_schemas import (
    BanExport,
    ProfileExport,
    SessionExport,
    UserDataExport,
)

logger = structlog.get_logger(__name__)


class OwnDataService:
    """Lets users take their data with them and delete their account.

    A feature that stores data about users must be added to the export, and
    decide what happens to its data when the account is deleted.
    """

    def __init__(
        self,
        user_repository: Annotated[UserRepository, Depends()],
        ban_repository: Annotated[BanRepository, Depends()],
    ) -> None:
        self.user_repository = user_repository
        self.ban_repository = ban_repository

    async def export(self, session: AsyncSession, user: User) -> UserDataExport:
        """Collects everything stored about a user."""

        async def rows(model: Any, owner: Any, order: Any) -> Sequence[Any]:
            query = select(model).where(owner == user.id).order_by(order)
            return (await session.execute(query)).scalars().all()

        accounts = await rows(
            OAuthAccount, OAuthAccount.user_id, OAuthAccount.created_at
        )
        sessions = await rows(
            RefreshToken, RefreshToken.user_id, RefreshToken.created_at
        )
        bans = await rows(Ban, Ban.user_id, Ban.banned_at)

        export = UserDataExport(
            exported_at=datetime.now(UTC),
            profile=ProfileExport.model_validate(user),
            oauth_accounts=[OAuthAccountRead.model_validate(a) for a in accounts],
            sessions=[SessionExport.model_validate(s) for s in sessions],
            ban_history=[BanExport.model_validate(b) for b in bans],
        )
        logger.info("Exported user data", user_id=str(user.id))
        return export

    async def delete_account(self, session: AsyncSession, user_id: UUID) -> None:
        """Deletes a user's account, with its logins, sessions and bans.

        Raises:
            ResourceNotFound: The account does not exist.
            PermissionDenied: The account is blocked, or an administrator's.
        """
        # The lock makes a ban issued at the same moment wait.
        user = await self.user_repository.get_by_attribute(
            session, user_id, "id", with_for_update=True
        )
        await self._check_may_delete(session, user)

        await session.execute(delete(User).where(User.id == user_id))
        await session.commit()
        logger.info("Account deleted", user_id=str(user_id))

    async def _check_may_delete(self, session: AsyncSession, user: User) -> None:
        # Deleting the account would delete the ban as well, and the user could
        # sign up again.
        if not user.is_active or await self.ban_repository.get_active_ban_by_user_id(
            session, user.id
        ):
            raise PermissionDenied("Blocked accounts cannot be deleted here.")
        if UserRoles.ADMINISTRATOR.value in user.roles.split():
            raise PermissionDenied("Administrator accounts cannot be deleted here.")
