"""The `runs` table: one row per research job, from queued to its result."""

import asyncio
import json
import uuid
from collections.abc import Callable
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
    "forced": "INTEGER NOT NULL DEFAULT 0",  # 1: started by `force` in place of a report
}
JSON_COLUMNS = ("sources", "errors", "usage")  # lists, empty until the run finishes
OBJECT_COLUMNS = ("summary", "thesis")

UNFINISHED = ("queued", "running")
INTERRUPTED = "interrupted: the service stopped before the run finished"
FORCED_PER_TICKER_PER_DAY = 1


class Refused(Exception):
    """A new run may not start now. The message is for the client."""


class LimitReached(Refused):
    """A daily limit: asking again today will not help."""


class QueueFull(Refused):
    """Too many runs are waiting: asking again later will."""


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
    def __init__(self, conn: aiosqlite.Connection, max_runs_per_day: int | None = None):
        self._conn = conn
        self._claim = asyncio.Lock()
        self._max_runs_per_day = max_runs_per_day  # None: no limit

    async def claim(
        self,
        ticker: str,
        as_of_date: str,
        force: bool = False,
        has_room: Callable[[], bool] = lambda: True,
    ) -> tuple[str, str, bool]:
        """The run that answers a request for `ticker`: (run_id, status, reused).

        A run still queued or running is joined. A finished report from the same day is
        reused. A failed run is not, so asking again retries. `force` skips the finished report
        only: a run in progress is still joined, so one ticker is never billed twice at once.

        Only a new run is limited, so joining or reusing always works. `LimitReached`: the day's
        runs are used up, or `force` already skipped this ticker's report today. `QueueFull`:
        `has_room` said no. It is asked under the lock, so the caller must queue the run before
        it next awaits.
        """
        async with self._claim:  # two requests at once must not both create a run
            if found := await self._reusable(ticker, None if force else as_of_date):
                return *found, True
            # With nothing in progress, a report today means `force` is skipping it.
            forced = force and await self._reusable(ticker, as_of_date) is not None
            if forced and await self._forced_today(ticker, as_of_date) >= (
                FORCED_PER_TICKER_PER_DAY
            ):
                raise LimitReached(
                    f"{ticker} was already rerun with force today; ask without force for its"
                    " latest report"
                )
            limit = self._max_runs_per_day
            if limit is not None and await self._runs_on(as_of_date) >= limit:
                raise LimitReached(f"the daily limit of {limit} runs is reached")
            if not has_room():
                raise QueueFull("too many runs are waiting; ask again later")
            run_id = uuid.uuid4().hex
            await self._write(
                "INSERT INTO runs (run_id, ticker, status, as_of_date, forced)"
                " VALUES (?, ?, ?, ?, ?)",
                (run_id, ticker, "queued", as_of_date, int(forced)),
            )
            return run_id, "queued", False

    async def _runs_on(self, as_of_date: str) -> int:
        """Every run of the day counts, failed ones too: a failure can still have been billed."""
        return await self._count("SELECT COUNT(*) FROM runs WHERE as_of_date = ?", (as_of_date,))

    async def _forced_today(self, ticker: str, as_of_date: str) -> int:
        return await self._count(
            "SELECT COUNT(*) FROM runs WHERE ticker = ? AND as_of_date = ? AND forced = 1",
            (ticker, as_of_date),
        )

    async def _count(self, sql: str, parameters: tuple) -> int:
        async with self._conn.execute(sql, parameters) as cursor:
            return (await cursor.fetchone())[0]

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
