"""SEC fixtures: JSON recorded from AAPL on 2026-12-04 (trimmed) and miniature filing documents."""

import json
from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures" / "edgar"
ANNUAL = "0000320193-26-000026"


def fixture_bytes(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def fixture_json(name: str) -> dict:
    return json.loads(fixture_bytes(name))
