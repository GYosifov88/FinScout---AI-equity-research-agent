"""Runs the JavaScript tests of the n8n helpers, so `pytest` covers them too."""

import shutil
import subprocess
from pathlib import Path

import pytest

N8N = Path(__file__).parents[1] / "n8n"
NODE = shutil.which("node")

pytestmark = pytest.mark.skipif(NODE is None, reason="Node.js is not installed")


def test_the_javascript_tests_pass():
    files = sorted(str(p.relative_to(N8N)) for p in (N8N / "test").glob("*.test.js"))
    result = subprocess.run(
        [NODE, "--test", *files], cwd=N8N, capture_output=True, text=True, encoding="utf-8"
    )
    assert result.returncode == 0, result.stdout + result.stderr
