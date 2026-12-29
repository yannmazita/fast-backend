# src/common/logging.py
import logging
import sys

import structlog
from structlog.typing import WrappedLogger


def _disable_stdlib_traceback(
    logger: WrappedLogger, method_name: str, rendered: str
) -> tuple[tuple[str], dict[str, bool]]:
    """Passes the rendered entry on without letting stdlib add a traceback.

    ``logging.Logger.exception`` defaults to ``exc_info=True`` and would print
    the traceback again as raw lines after the JSON entry.
    """
    return (rendered,), {"exc_info": False}


def configure_logging(log_level: str = "INFO"):
    """Configures structured, JSON-formatted logging for the application.

    This setup uses structlog to create logs that are easy to parse and
    filter in a production environment.

    Args:
        log_level: The minimum log level to output (ie "INFO", "DEBUG").
    """
    logging.basicConfig(
        level=log_level,
        stream=sys.stdout,
        format="%(message)s",
    )

    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.stdlib.add_logger_name,
            structlog.stdlib.add_log_level,
            structlog.processors.StackInfoRenderer(),
            structlog.dev.set_exc_info,
            structlog.processors.TimeStamper(fmt="iso"),
            # Renders the traceback as text in the "exception" field, which
            # Cloud Error Reporting recognizes. Not dict_tracebacks: it also
            # logs local variables, which can hold passwords and tokens.
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(),
            _disable_stdlib_traceback,
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )
