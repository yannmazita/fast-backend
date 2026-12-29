import json
import os
import subprocess
import sys

import pytest

from tests.env import BACKEND_DIR

LOCAL_VALUE = "local-variable-value"

# Runs in a fresh process: logging configuration is global, and pytest replaces
# stdout and the root log handlers.
PROBE = """
import sys

import structlog

from src.common.logging import configure_logging

configure_logging("INFO")
logger = structlog.get_logger("test")


def fail(password):
    raise ValueError("boom")


try:
    fail(sys.argv[1])
except ValueError as exc:
    {statement}
"""


def log_entry(statement: str) -> dict:
    """Runs a log call inside an except block and returns its only output line."""
    result = subprocess.run(
        [sys.executable, "-c", PROBE.format(statement=statement), LOCAL_VALUE],
        check=False,
        env={"PATH": os.environ.get("PATH", ""), "PYTHONPATH": str(BACKEND_DIR)},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""

    lines = result.stdout.splitlines()
    assert len(lines) == 1, result.stdout
    return json.loads(lines[0])


@pytest.mark.parametrize(
    "statement",
    [
        'logger.error("failed", exc_info=exc)',
        'logger.error("failed", exc_info=True)',
        'logger.exception("failed")',
        'logger.exception("failed", stack_info=True)',
    ],
)
def test_traceback_is_part_of_the_json_entry(statement):
    entry = log_entry(statement)

    assert entry["event"] == "failed"
    assert entry["level"] == "error"
    assert entry["exception"].startswith("Traceback (most recent call last):")
    assert "in fail" in entry["exception"]
    assert entry["exception"].endswith("ValueError: boom")
    assert "exc_info" not in entry
    # Local variables can hold passwords and tokens.
    assert LOCAL_VALUE not in json.dumps(entry)


def test_entry_without_exception_has_no_exception_field():
    entry = log_entry('logger.warning("100% fine", exc_info=False, key="value")')

    assert entry["event"] == "100% fine"
    assert entry["key"] == "value"
    assert "exception" not in entry
    assert "exc_info" not in entry
