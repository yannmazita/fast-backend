# src/main.py
from contextlib import asynccontextmanager

import structlog
import uvicorn
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from src.common.database import sessionmanager
from src.common.logging import configure_logging
from src.common.origin_auth import OriginAuthMiddleware
from src.common.utils.settings import settings
from src.core.exceptions import (
    AppException,
    BadRequestError,
    DuplicateResource,
    InvalidCredentials,
    PermissionDenied,
    ResourceNotFound,
    TooManyRequests,
    UserBannedError,
    UserDisabledError,
)
from src.features.auth import router as auth_routes
from src.features.users import router as user_routes
from src.features.users.utils.management import create_superuser

logger = structlog.get_logger(__name__)


# --- Exception Handlers ---
async def app_exception_handler(request: Request, exc: Exception):
    """
    Handles application-specific exceptions, returning a standardized JSON response.
    """

    # exc type has to be wide because of typing limitations, checking for
    # AppException is done here
    if not isinstance(exc, AppException):
        raise exc

    error_code = None
    if isinstance(exc, InvalidCredentials):
        error_code = "INVALID_CREDENTIALS"
    elif isinstance(exc, PermissionDenied):
        error_code = "PERMISSION_DENIED"
    elif isinstance(exc, UserBannedError):
        error_code = "USER_BANNED"
    elif isinstance(exc, UserDisabledError):
        error_code = "USER_DISABLED"
    elif isinstance(exc, ResourceNotFound):
        error_code = "RESOURCE_NOT_FOUND"
    elif isinstance(exc, DuplicateResource):
        error_code = "DUPLICATE_RESOURCE"
    elif isinstance(exc, BadRequestError):
        error_code = "BAD_REQUEST"
    elif isinstance(exc, TooManyRequests):
        error_code = "TOO_MANY_REQUESTS"

    content = {"detail": exc.detail}
    if error_code:
        content["error_code"] = error_code

    return JSONResponse(
        status_code=exc.status_code,
        content=content,
    )


async def http_exception_handler(request: Request, exc: Exception):
    """
    Centralized exception handler for the application.
    It logs the exception and returns a standardized JSON response.
    """
    logger.error(
        "An unhandled exception occurred",
        exc_info=exc,
        method=request.method,
        # Never log all headers or the full URL: this handler runs outside
        # OriginAuthMiddleware, so the headers still contain x-origin-auth
        # besides tokens and cookies, and the query can hold OAuth codes.
        path=request.url.path,
        user_agent=request.headers.get("user-agent"),
    )

    # Default status code and detail
    status_code = 500
    detail = "An unexpected internal server error occurred."
    error_code = None

    if isinstance(exc, SQLAlchemyError):
        detail = "An internal database error occurred."

    content = {"detail": detail}
    if error_code:
        content["error_code"] = error_code

    return JSONResponse(
        status_code=status_code,
        content=content,
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging(settings.fastapi_log_level.upper())
    logger.info("Application startup...")

    try:
        logger.info("Attempting to create/verify superuser...")
        await create_superuser()
        logger.info("Superuser creation/verification step completed.")
        yield
    except Exception:
        logger.exception("Critical error in the application lifespan.")
        raise
    finally:
        logger.info("Application shutdown...")
        await sessionmanager.close()
        logger.info("Database connection pool closed.")


api = FastAPI(
    title=settings.product_name,
    version="0.2.0",
    lifespan=lifespan,
    root_path=settings.root_path,
)

api.add_middleware(
    CORSMiddleware,
    allow_origins=settings.origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
# Added last so it runs first: every request, including CORS preflights, must
# carry a valid x-origin-auth header before anything else handles it. Settings
# allow a missing secret in development only.
if settings.origin_auth is not None:
    api.add_middleware(
        OriginAuthMiddleware,
        secret=settings.origin_auth.get_secret_value(),
        trusted_hops=settings.forwarded_trusted_hops,
        previous_secret=(
            settings.origin_auth_previous.get_secret_value()
            if settings.origin_auth_previous
            else None
        ),
    )

# Register Exception Handlers
api.add_exception_handler(Exception, http_exception_handler)
api.add_exception_handler(AppException, app_exception_handler)


api.include_router(auth_routes.router)
api.include_router(user_routes.router)


def start_server():
    uvicorn.run(
        "src.main:api",
        host=settings.uvicorn_host,
        port=int(settings.port),
        log_config=None,
        reload=settings.uvicorn_log_level == "debug",
        # X-Forwarded-* are applied by OriginAuthMiddleware, only after the
        # origin secret has been verified, and ignored without a secret.
        proxy_headers=False,
    )


if __name__ == "__main__":
    start_server()
