"""server.json (the MCP Registry listing) must agree with the package and the Docker image."""

import json
import re
import tomllib
from pathlib import Path

from airframes_mcp import __version__

ROOT = Path(__file__).parent.parent
SERVER = json.loads((ROOT / "server.json").read_text())


def test_versions_match():
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text())
    assert pyproject["project"]["version"] == __version__
    assert SERVER["version"] == __version__
    assert [p["identifier"] for p in SERVER["packages"]] == [
        f"ghcr.io/ianwestergithub/airframes-mcp:{__version__}"
    ]


def test_image_label_matches_server_name():
    # The registry checks this label (case-sensitively) to prove we own the image.
    dockerfile = (ROOT / "Dockerfile").read_text()
    label = re.search(r'io\.modelcontextprotocol\.server\.name="([^"]+)"', dockerfile)
    assert label and label.group(1) == SERVER["name"]


def test_description_fits_registry_limit():
    assert len(SERVER["description"]) <= 100
