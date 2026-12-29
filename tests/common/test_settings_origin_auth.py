import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.env import BACKEND_DIR, BASE_ENV


def import_settings(tmp_path: Path, **overrides: str) -> subprocess.CompletedProcess:
    """Imports the settings module in a fresh process, as the server does at boot.

    Runs from an empty directory so no local .env file is picked up.
    """
    env = {
        "PATH": os.environ.get("PATH", ""),
        "PYTHONPATH": str(BACKEND_DIR),
        **BASE_ENV,
        **overrides,
    }
    return subprocess.run(
        [sys.executable, "-c", "import src.common.utils.settings"],
        check=False,
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


@pytest.mark.parametrize("environment", ["staging", "production"])
def test_deployments_refuse_to_start_without_origin_auth(tmp_path, environment):
    result = import_settings(tmp_path, ENVIRONMENT=environment)

    assert result.returncode != 0
    assert "ORIGIN_AUTH is required" in result.stderr


def test_development_starts_without_origin_auth(tmp_path):
    result = import_settings(tmp_path)

    assert result.returncode == 0, result.stderr


def test_previous_origin_auth_alone_is_refused(tmp_path):
    result = import_settings(tmp_path, ORIGIN_AUTH_PREVIOUS="0ld-s3cr3t")

    assert result.returncode != 0
    assert "requires ORIGIN_AUTH" in result.stderr


@pytest.mark.parametrize("value", ["", "   "])
def test_refuses_to_start_with_blank_origin_auth(tmp_path, value):
    result = import_settings(tmp_path, ORIGIN_AUTH=value)

    assert result.returncode != 0
    assert "origin_auth" in result.stderr


@pytest.mark.parametrize("value", ["0", "-1"])
def test_refuses_to_start_with_invalid_trusted_hops(tmp_path, value):
    result = import_settings(
        tmp_path, ORIGIN_AUTH="s3cr3t", FORWARDED_TRUSTED_HOPS=value
    )

    assert result.returncode != 0
    assert "forwarded_trusted_hops" in result.stderr


@pytest.mark.parametrize("value", ["api", "/api/", "/"])
def test_refuses_to_start_with_malformed_root_path(tmp_path, value):
    result = import_settings(tmp_path, ORIGIN_AUTH="s3cr3t", ROOT_PATH=value)

    assert result.returncode != 0
    assert "root_path" in result.stderr


@pytest.mark.parametrize("root_path", ["", "/api", "/api/v1"])
def test_starts_with_valid_configuration(tmp_path, root_path):
    result = import_settings(tmp_path, ORIGIN_AUTH="s3cr3t", ROOT_PATH=root_path)

    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("value", ["", "   "])
def test_refuses_to_start_with_blank_previous_origin_auth(tmp_path, value):
    result = import_settings(tmp_path, ORIGIN_AUTH="s3cr3t", ORIGIN_AUTH_PREVIOUS=value)

    assert result.returncode != 0
    assert "origin_auth_previous" in result.stderr


def test_starts_with_previous_origin_auth(tmp_path):
    result = import_settings(
        tmp_path, ORIGIN_AUTH="s3cr3t", ORIGIN_AUTH_PREVIOUS="0ld-s3cr3t"
    )

    assert result.returncode == 0, result.stderr
