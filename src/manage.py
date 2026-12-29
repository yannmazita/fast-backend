# src/manage.py
import asyncio
import os
import sys
from typing import Annotated

import structlog
import typer

# Add the project root to the Python path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.common.database import sessionmanager  # noqa: E402
from src.common.logging import configure_logging  # noqa: E402
from src.common.utils.settings import settings  # noqa: E402
from src.features.users.services.cleanup import UserCleanupService  # noqa: E402

logger = structlog.get_logger(__name__)

app = typer.Typer()


@app.callback()
def main():
    """
    Maintenance commands.
    """


async def cleanup_main(dry_run: bool):
    try:
        async with sessionmanager.session() as session:
            await UserCleanupService(session).run(dry_run=dry_run)
    finally:
        await sessionmanager.close()


@app.command()
def cleanup_users(
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Only count what would be deleted.")
    ] = False,
):
    """
    Deletes inactive guests, long-disabled accounts and expired sessions.
    """
    configure_logging(settings.fastapi_log_level.upper())
    asyncio.run(cleanup_main(dry_run))


if __name__ == "__main__":
    app()
