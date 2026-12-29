import os
import subprocess
import sys
from pathlib import Path

from tests.env import BACKEND_DIR


def test_env_example_is_valid(tmp_path: Path):
    (tmp_path / ".env").write_text((BACKEND_DIR / ".env.example").read_text())

    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import src.common.utils.settings, src.common.utils.migration_settings",
        ],
        check=False,
        cwd=tmp_path,
        env={"PATH": os.environ.get("PATH", ""), "PYTHONPATH": str(BACKEND_DIR)},
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert result.returncode == 0, result.stderr
