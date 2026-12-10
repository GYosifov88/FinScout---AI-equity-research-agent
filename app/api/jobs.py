"""Runs research jobs one at a time, in the order they were submitted.

The queue lives in this process, so the service must run as a single process. What was still
queued or running when it stopped is marked failed at the next start.
"""

import asyncio
import contextlib
import logging
from datetime import date

from app.storage.db import RunStore

log = logging.getLogger(__name__)


class JobRunner:
    def __init__(self, graph, store: RunStore, timeout_s: float, max_queued: int = 0):
        self._graph = graph
        self._store = store
        self._timeout_s = timeout_s  # per run, counted from its start, not its submission
        # Waiting runs, not counting the one in progress. 0: no limit.
        self._queue: asyncio.Queue[tuple[str, str]] = asyncio.Queue(maxsize=max_queued)
        self._worker: asyncio.Task | None = None

    def start(self) -> None:
        self._worker = asyncio.create_task(self._work())

    async def stop(self) -> None:
        """Abandons the current run and the queue."""
        if self._worker:
            self._worker.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._worker

    def has_room(self) -> bool:
        return not self._queue.full()

    def submit(self, run_id: str, ticker: str) -> None:
        """Raises `asyncio.QueueFull` when there is no room: ask `has_room` first."""
        self._queue.put_nowait((run_id, ticker))

    async def _work(self) -> None:
        # A single worker is the concurrency limit.
        while True:
            run_id, ticker = await self._queue.get()
            try:
                await self._execute(run_id, ticker)
            except Exception as e:  # e.g. the database; the worker must survive
                log.exception("run %s (%s) was lost", run_id, ticker)
                with contextlib.suppress(Exception):
                    await self._fail(run_id, f"run failed: {type(e).__name__}")
            finally:
                self._queue.task_done()

    async def _execute(self, run_id: str, ticker: str) -> None:
        today = date.today().isoformat()
        await self._store.start(run_id, today)
        deadline = asyncio.timeout(self._timeout_s)
        try:
            async with deadline:
                out = await self._graph.ainvoke(
                    {"ticker": ticker, "as_of_date": today},
                    {"configurable": {"thread_id": run_id}},
                )
        except Exception as e:
            if deadline.expired():
                log.warning("run %s (%s) timed out", run_id, ticker)
                await self._fail(run_id, f"run timed out after {self._timeout_s:g}s")
            else:
                # The client gets the type only; the details are in the log.
                log.exception("run %s (%s) failed", run_id, ticker)
                await self._fail(run_id, f"run failed: {type(e).__name__}")
            return
        await self._store.finish(
            run_id,
            out["status"],
            out.get("final_report"),
            out.get("sources"),
            out.get("errors"),
            out.get("usage"),
            out.get("summary"),
            out.get("thesis"),
        )

    async def _fail(self, run_id: str, reason: str) -> None:
        await self._store.finish(run_id, "failed", errors=[reason])
