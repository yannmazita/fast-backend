# src.features.users.utils.export_schemas
from datetime import datetime

from src.core.schemas import Base as CoreBaseSchema
from src.features.auth.schemas import OAuthAccountRead
from src.features.users.schemas import BanBase, UserRead


class ProfileExport(UserRead):
    ip_address: str | None


class BanExport(BanBase):
    """Leaves out the moderators' IDs, which are not the user's data."""

    banned_at: datetime
    is_currently_active: bool
    deactivated_at: datetime | None


class SessionExport(CoreBaseSchema):
    created_at: datetime
    expires_at: datetime
    revoked_at: datetime | None


class UserDataExport(CoreBaseSchema):
    exported_at: datetime
    profile: ProfileExport
    oauth_accounts: list[OAuthAccountRead]
    sessions: list[SessionExport]
    ban_history: list[BanExport]
