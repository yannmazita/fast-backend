import json
import os
import subprocess
import sys

import pytest

from tests.env import BACKEND_DIR, BASE_ENV

ORIGIN_SECRET = "origin-secret-value"
SECRETS = {
    "origin": ORIGIN_SECRET,
    "token": "bearer-token-value",
    "cookie": "refresh-cookie-value",
    "query": "query-string-value",
}

# Runs in a fresh process so the application is imported and logs exactly as
# at server start.
PROBE = """
import json
import sys

from fastapi.testclient import TestClient

from src.common.logging import configure_logging
from src.main import api

secrets = json.loads(sys.argv[1])
configure_logging("WARNING")


@api.get("/boom")
async def boom():
    raise RuntimeError("boom")


response = TestClient(api, raise_server_exceptions=False).get(
    "/boom",
    params={"code": secrets["query"]},
    headers={
        "x-origin-auth": secrets["origin"],
        "authorization": "Bearer " + secrets["token"],
        "cookie": "refresh_token=" + secrets["cookie"],
        "user-agent": "test-agent",
    },
)
print(json.dumps({"status": response.status_code, "body": response.json()}))
"""


def run(code: str, *args: str, **env: str) -> str:
    result = subprocess.run(
        [sys.executable, "-c", code, *args],
        check=False,
        env={
            "PATH": os.environ.get("PATH", ""),
            "PYTHONPATH": str(BACKEND_DIR),
            **BASE_ENV,
            "ORIGIN_AUTH": ORIGIN_SECRET,
            "FASTAPI_LOG_LEVEL": "warning",
            **env,
        },
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


@pytest.fixture(scope="module")
def probe() -> tuple[dict, dict, str]:
    output = run(PROBE, json.dumps(SECRETS))
    lines = output.strip().splitlines()
    entries = [
        json.loads(line) for line in lines if "An unhandled exception occurred" in line
    ]
    assert len(entries) == 1, output
    return entries[0], json.loads(lines[-1]), output


def test_unhandled_exception_is_logged_with_context(probe):
    entry, response, _ = probe

    assert entry["method"] == "GET"
    assert entry["path"] == "/boom"
    assert entry["user_agent"] == "test-agent"
    assert entry["exception"].endswith("RuntimeError: boom")
    assert response == {
        "status": 500,
        "body": {"detail": "An unexpected internal server error occurred."},
    }


@pytest.mark.parametrize("name", SECRETS)
def test_unhandled_exception_does_not_log_credentials(probe, name):
    _, _, output = probe

    assert SECRETS[name] not in output


@pytest.mark.parametrize(
    "env",
    [
        {"ENVIRONMENT": "production"},
        {
            "POSTGRES_CONNECTION_MODE": "cloud_sql_connector",
            "CLOUD_SQL_INSTANCE_CONNECTION_NAME": "project:region:instance",
        },
    ],
)
def test_database_errors_do_not_contain_query_parameters(env):
    output = run(
        "from src.common.database import sessionmanager\n"
        "print(sessionmanager._engine.sync_engine.hide_parameters)",
        **env,
    )

    assert output.strip().splitlines()[-1] == "True"
