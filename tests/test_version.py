import re
import tomllib

from tests.env import BACKEND_DIR


def test_version_is_the_same_everywhere():
    version = tomllib.loads((BACKEND_DIR / "pyproject.toml").read_text())["project"][
        "version"
    ]
    application = re.search(
        r'version="(.+)"', (BACKEND_DIR / "src/main.py").read_text()
    )
    changelog = re.search(
        r"^## \[?([\d.]+)", (BACKEND_DIR / "CHANGELOG.md").read_text(), re.MULTILINE
    )

    assert application and application.group(1) == version
    assert changelog and changelog.group(1) == version
