"""Serves the API on this machine only: `uv run python -m app.api`.

The tunnel connects from the same machine, so nothing else needs to reach the port.
"""

import uvicorn

from app.config import get_settings

HOST = "127.0.0.1"  # deliberately not configurable


def main() -> None:
    # One process: the job queue is in memory. WEB_CONCURRENCY must not raise this.
    uvicorn.run("app.api.main:app", host=HOST, port=get_settings().api_port, workers=1)


if __name__ == "__main__":
    main()
