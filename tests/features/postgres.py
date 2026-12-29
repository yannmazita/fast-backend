"""A throwaway PostgreSQL server for tests that need real locks and JSONB."""

import os
import shutil
import socket
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path


def find_initdb() -> Path | None:
    """Find initdb on PATH or where Debian and Ubuntu install it."""
    if found := shutil.which("initdb"):
        return Path(found)
    installed = Path("/usr/lib/postgresql").glob("*/bin/initdb")
    return max(installed, key=lambda path: int(path.parts[-3]), default=None)


@contextmanager
def postgres_server(initdb: Path, directory: Path) -> Iterator[str]:
    """Run a server on a free local port and yield its SQLAlchemy URL."""
    data = directory / "data"
    pg_ctl = initdb.with_name("pg_ctl")
    env = {**os.environ, "LC_ALL": "C"}
    subprocess.run(
        [initdb, "-D", data, "-U", "postgres", "-A", "trust", "-E", "UTF8", "-N"],
        check=True,
        capture_output=True,
        env=env,
    )
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    options = f"-p {port} -c listen_addresses=127.0.0.1 -c unix_socket_directories=''"
    subprocess.run(
        [pg_ctl, "-D", data, "-l", directory / "log", "-o", options, "-w", "start"],
        check=True,
        stdout=subprocess.DEVNULL,
        env=env,
    )
    try:
        yield f"postgresql+asyncpg://postgres@127.0.0.1:{port}/postgres"
    finally:
        subprocess.run(
            [pg_ctl, "-D", data, "-m", "immediate", "stop"],
            check=False,
            stdout=subprocess.DEVNULL,
        )
