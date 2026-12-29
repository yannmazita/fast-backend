"""Startup and shutdown of the application."""

import os
import subprocess
import sys

from tests.env import BACKEND_DIR, BASE_ENV

PROBE = """
import asyncio

from src import main


async def failing_bootstrap():
    raise RuntimeError("no database")


async def close():
    print("closed")


main.create_superuser = failing_bootstrap
main.sessionmanager.close = close


async def start():
    async with main.lifespan(main.api):
        print("serving")


try:
    asyncio.run(start())
except RuntimeError as error:
    print("refused:", error)
"""


def test_a_failed_bootstrap_stops_the_start_and_closes_the_database(tmp_path):
    result = subprocess.run(
        [sys.executable, "-c", PROBE],
        check=False,
        cwd=tmp_path,
        env={
            "PATH": os.environ.get("PATH", ""),
            "PYTHONPATH": str(BACKEND_DIR),
            **BASE_ENV,
        },
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    assert "serving" not in lines
    assert "closed" in lines
    assert lines[-1] == "refused: no database"
