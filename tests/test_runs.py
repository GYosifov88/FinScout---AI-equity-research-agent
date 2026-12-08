import aiosqlite
import pytest

from app.storage.db import INTERRUPTED, SCHEMA, RunStore, open_db


@pytest.fixture
async def store(tmp_path):
    conn = await open_db(tmp_path / "runs.sqlite")
    yield RunStore(conn)
    await conn.close()


async def test_a_run_goes_from_queued_to_its_result(store):
    run_id, status, reused = await store.claim("AAPL", "2026-12-08")
    assert (status, reused) == ("queued", False)
    await store.start(run_id, "2026-12-08")
    assert (await store.get(run_id))["status"] == "running"

    await store.finish(run_id, "completed", "# report", ["https://a"], ["a gap"], [{"node": "x"}])

    run = await store.get(run_id)
    assert (run["status"], run["report"]) == ("completed", "# report")
    assert (run["sources"], run["errors"], run["usage"]) == (
        ["https://a"],
        ["a gap"],
        [{"node": "x"}],
    )
    assert run["started_at"] and run["finished_at"]


async def test_unknown_run(store):
    assert await store.get("nope") is None


@pytest.mark.parametrize("status", ["queued", "running", "completed", "completed_with_warnings"])
async def test_the_same_day_reuses_a_run(store, status):
    run_id, _, _ = await store.claim("AAPL", "2026-12-08")
    if status != "queued":
        await store.start(run_id, "2026-12-08")
    if status.startswith("completed"):
        await store.finish(run_id, status, "# report")

    assert await store.claim("AAPL", "2026-12-08") == (run_id, status, True)
    assert (await store.claim("MSFT", "2026-12-08"))[2] is False


async def test_a_failed_run_is_retried(store):
    run_id, _, _ = await store.claim("AAPL", "2026-12-08")
    await store.finish(run_id, "failed", errors=["boom"])

    again, _, reused = await store.claim("AAPL", "2026-12-08")

    assert again != run_id and not reused


async def test_yesterdays_report_is_not_reused_but_an_unfinished_run_is_joined(store):
    done, _, _ = await store.claim("AAPL", "2026-12-07")
    await store.finish(done, "completed", "# report")
    waiting, _, _ = await store.claim("MSFT", "2026-12-07")

    assert (await store.claim("AAPL", "2026-12-08"))[2] is False
    assert await store.claim("MSFT", "2026-12-08") == (waiting, "queued", True)


async def test_unfinished_runs_are_marked_failed(store):
    queued, _, _ = await store.claim("AAPL", "2026-12-08")
    running, _, _ = await store.claim("MSFT", "2026-12-08")
    await store.start(running, "2026-12-08")
    done, _, _ = await store.claim("KO", "2026-12-08")
    await store.finish(done, "completed", "# report")

    assert await store.fail_unfinished() == 2

    for run_id in (queued, running):
        run = await store.get(run_id)
        assert (run["status"], run["errors"]) == ("failed", [INTERRUPTED])
        assert run["finished_at"]
    assert (await store.get(done))["status"] == "completed"


async def test_an_s0_database_is_upgraded_in_place(tmp_path):
    path = tmp_path / "old.sqlite"
    async with aiosqlite.connect(path) as conn:
        await conn.execute(SCHEMA)
        await conn.execute(
            "INSERT INTO runs (run_id, ticker, status, report) VALUES ('old', 'AAPL',"
            " 'completed', '# old')"
        )
        await conn.commit()

    conn = await open_db(path)
    store = RunStore(conn)
    old = await store.get("old")
    _, _, reused = await store.claim("AAPL", "2026-12-08")
    await conn.close()

    assert (old["report"], old["sources"], old["errors"]) == ("# old", [], [])
    assert not reused  # it has no date, so it cannot be today's
