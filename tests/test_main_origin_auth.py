import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.env import BACKEND_DIR, BASE_ENV

SECRET = "s3cr3t-origin-auth"

# Runs in a fresh process so the application module is imported with a
# controlled environment, exactly as at server start.
PROBE = """
import json

import uvicorn
from fastapi.testclient import TestClient

from src.main import api, start_server

captured = {}
uvicorn.run = lambda *args, **kwargs: captured.update(kwargs)
start_server()

client = TestClient(api)
auth = {"x-origin-auth": SECRET}
preflight = {
    "origin": "http://localhost:5173",
    "access-control-request-method": "POST",
}

docs = client.get("/docs", headers=auth)
openapi = client.get("/openapi.json", headers=auth)
allowed_preflight = client.options(
    "/auth/guest-login", headers={**preflight, **auth}
)

print(json.dumps({
    "proxy_headers": captured.get("proxy_headers"),
    "no_header_docs": client.get("/docs").status_code,
    "no_header_unknown": client.get("/does-not-exist").status_code,
    "no_header_body": client.get("/docs").text,
    "no_header_preflight": client.options(
        "/auth/guest-login", headers=preflight
    ).status_code,
    "allowed_preflight": allowed_preflight.status_code,
    "allowed_preflight_origin": allowed_preflight.headers.get(
        "access-control-allow-origin"
    ),
    "docs_status": docs.status_code,
    "docs_html": docs.text,
    "openapi_status": openapi.status_code,
    "openapi": openapi.json(),
}))
"""


def run_probe(tmp_path: Path, root_path: str) -> dict:
    env = {
        "PATH": os.environ.get("PATH", ""),
        "PYTHONPATH": str(BACKEND_DIR),
        **BASE_ENV,
        "ORIGIN_AUTH": SECRET,
        "ROOT_PATH": root_path,
    }
    result = subprocess.run(
        [sys.executable, "-c", f"SECRET = {SECRET!r}\n{PROBE}"],
        check=False,
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


@pytest.fixture(scope="module")
def probe_root(tmp_path_factory):
    return run_probe(tmp_path_factory.mktemp("root"), root_path="")


@pytest.fixture(scope="module")
def probe_api_prefix(tmp_path_factory):
    return run_probe(tmp_path_factory.mktemp("api"), root_path="/api")


def test_uvicorn_proxy_headers_are_disabled(probe_root):
    assert probe_root["proxy_headers"] is False


def test_every_path_requires_origin_auth(probe_root):
    assert probe_root["no_header_docs"] == 403
    assert probe_root["no_header_unknown"] == 403
    assert json.loads(probe_root["no_header_body"]) == {"detail": "Forbidden"}


def test_gate_runs_before_cors(probe_root):
    assert probe_root["no_header_preflight"] == 403
    assert probe_root["allowed_preflight"] == 200
    assert probe_root["allowed_preflight_origin"] == "http://localhost:5173"


def test_docs_served_at_root_without_servers(probe_root):
    assert probe_root["docs_status"] == 200
    assert "'/openapi.json'" in probe_root["docs_html"]
    assert probe_root["openapi_status"] == 200
    assert "servers" not in probe_root["openapi"]


def test_docs_behind_stripped_prefix_use_root_path(probe_api_prefix):
    assert probe_api_prefix["docs_status"] == 200
    assert "'/api/openapi.json'" in probe_api_prefix["docs_html"]
    assert probe_api_prefix["openapi_status"] == 200
    assert probe_api_prefix["openapi"]["servers"] == [{"url": "/api"}]
    assert "/auth/guest-login" in probe_api_prefix["openapi"]["paths"]


def test_token_url_is_relative_to_server(probe_api_prefix):
    schemes = probe_api_prefix["openapi"]["components"]["securitySchemes"]
    token_urls = [
        flow["tokenUrl"]
        for scheme in schemes.values()
        for flow in scheme.get("flows", {}).values()
        if "tokenUrl" in flow
    ]

    assert token_urls == ["auth/login"]
