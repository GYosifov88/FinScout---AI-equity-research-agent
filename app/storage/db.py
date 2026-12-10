"""The `runs` table: one row per research job, from queued to its result."""

import asyncio
import json
import uuid
from pathlib import Path
from typing import Any

import aiosqlite

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    ticker TEXT NOT NULL,
    status TEXT NOT NULL,
    report TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
)
"""

# Added after S0, so a database from then gets them with ALTER TABLE.
ADDED_COLUMNS = {
    "as_of_date": "TEXT",
    "started_at": "TEXT",
    "finished_at": "TEXT",
    "sources": "TEXT",  # JSON list
    "errors": "TEXT",  # JSON list
    "usage": "TEXT",  # JSON list, tokens per model call
    "summary": "TEXT",  # JSON object, or NULL when there is no report
    "thesis": "TEXT",  # JSON object, likewise
}
JSON_COLUMNS = ("sources", "errors", "usage")  # lists, empty until the run finishes
OBJECT_COLUMNS = ("summary", "thesis")

UNFINISHED = ("queued", "running")
INTERRUPTED = "interrupted: the service stopped before the run finished"


async def open_db(path: Path) -> aiosqlite.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = await aiosqlite.connect(path)
    await conn.execute(SCHEMA)
    async with conn.execute("PRAGMA table_info(runs)") as cursor:
        present = {row[1] for row in await cursor.fetchall()}
    for name, kind in ADDED_COLUMNS.items():
        if name not in present:
            await conn.execute(f"ALTER TABLE runs ADD COLUMN {name} {kind}")
    await conn.commit()
    return conn


class RunStore:
    def __init__(self, conn: aiosqlite.Connection):
        self._conn = conn
        self._claim = asyncio.Lock()

    async def claim(
        self, ticker: str, as_of_date: str, force: bool = False
    ) -> tuple[str, str, bool]:
        """The run that answers a request for `ticker`: (run_id, status, reused).

        A run still queued or running is joined. A finished report from the same day is
        reused. A failed run is not, so asking again retries. `force` skips the finished report
        only: a run in progress is still joined, so one ticker is never billed twice at once.
        """
        async with self._claim:  # two requests at once must not both create a run
            if found := await self._reusable(ticker, None if force else as_of_date):
                return *found, True
            run_id = uuid.uuid4().hex
            await self._write(
                "INSERT INTO runs (run_id, ticker, status, as_of_date) VALUES (?, ?, ?, ?)",
                (run_id, ticker, "queued", as_of_date),
            )
            return run_id, "queued", False

    async def _reusable(self, ticker: str, report_date: str | None) -> tuple[str, str] | None:
        """An unfinished run, or a report of `report_date`. No date matches no report."""
        async with self._conn.execute(
            "SELECT run_id, status FROM runs WHERE ticker = ? AND ("
            " status IN ('queued', 'running') OR"
            " (status IN ('completed', 'completed_with_warnings') AND as_of_date = ?))"
            " ORDER BY created_at DESC, rowid DESC LIMIT 1",
            (ticker, report_date),
        ) as cursor:
            row = await cursor.fetchone()
        return (row[0], row[1]) if row else None

    async def get(self, run_id: str) -> dict[str, Any] | None:
        async with self._conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)) as cursor:
            row = await cursor.fetchone()
            if row is None:
                return None
            run = dict(zip((c[0] for c in cursor.description), row, strict=True))
        for name in JSON_COLUMNS:
            run[name] = json.loads(run[name] or "[]")
        for name in OBJECT_COLUMNS:
            run[name] = json.loads(run[name]) if run[name] else None
        return run

    async def start(self, run_id: str, as_of_date: str) -> None:
        """`as_of_date` is set again: a run can wait in the queue past midnight."""
        await self._write(
            "UPDATE runs SET status = 'running', as_of_date = ?, started_at = CURRENT_TIMESTAMP"
            " WHERE run_id = ?",
            (as_of_date, run_id),
        )

    async def finish(
        self,
        run_id: str,
        status: str,
        report: str | None = None,
        sources: list[str] | None = None,
        errors: list[str] | None = None,
        usage: list[dict[str, Any]] | None = None,
        summary: dict[str, Any] | None = None,
        thesis: dict[str, Any] | None = None,
    ) -> None:
        await self._write(
            "UPDATE runs SET status = ?, report = ?, sources = ?, errors = ?, usage = ?,"
            " summary = ?, thesis = ?, finished_at = CURRENT_TIMESTAMP WHERE run_id = ?",
            (
                status,
                report,
                json.dumps(sources or []),
                json.dumps(errors or []),
                json.dumps(usage or []),
                json.dumps(summary) if summary else None,
                json.dumps(thesis) if thesis else None,
                run_id,
            ),
        )

    async def fail_unfinished(self) -> int:
        """For startup: the queue is in memory, so nothing left unfinished will ever run."""
        return await self._write(
            "UPDATE runs SET status = 'failed', errors = ?, finished_at = CURRENT_TIMESTAMP"
            " WHERE status IN (?, ?)",
            (json.dumps([INTERRUPTED]), *UNFINISHED),
        )

    async def _write(self, sql: str, parameters: tuple) -> int:
        async with self._conn.execute(sql, parameters) as cursor:
            changed = cursor.rowcount
        await self._conn.commit()
        return changed
