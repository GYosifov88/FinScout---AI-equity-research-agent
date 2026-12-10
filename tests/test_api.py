import asyncio
import time

import pytest
from fastapi.testclient import TestClient

from app.api import main
from app.api.schemas import ResearchRequest
from app.config import get_settings
from app.storage.db import INTERRUPTED, RunStore, open_db
from app.tools.rag import ChromaRetriever
from tests.edgar_fakes import edgar_provider
from tests.fakes import provider
from tests.llm_fakes import analyst_llm, critic_llm, planner_llm
from tests.rag_fakes import WordHashEmbedder

KEY = "test-key"


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("API_KEY", KEY)
    get_settings.cache_clear()
    # No network in tests.
    monkeypatch.setattr(main, "make_market_provider", provider)
    monkeypatch.setattr(main, "make_filings_provider", lambda: edgar_provider(tmp_path))
    retriever = ChromaRetriever(tmp_path / "chroma", WordHashEmbedder())
    monkeypatch.setattr(main, "make_retriever", lambda: retriever)  # no model download
    monkeypatch.setattr(main, "make_planner_llm", planner_llm)
    monkeypatch.setattr(main, "make_analyst_llm", analyst_llm)
    monkeypatch.setattr(main, "make_revision_llm", analyst_llm)
    monkeypatch.setattr(main, "make_critic_llm", critic_llm)
    with TestClient(main.app, headers={"X-API-Key": KEY}) as c:
        yield c


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


@pytest.mark.parametrize("path", ["/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json"])
def test_the_api_docs_are_not_served(client, path):
    assert client.get(path).status_code == 404  # even with the key
    del client.headers["X-API-Key"]
    assert client.get(path).status_code == 404


def wait_for_result(client, run_id: str) -> dict:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        body = client.get(f"/research/{run_id}").json()
        if body["status"] not in ("queued", "running"):
            return body
        time.sleep(0.02)
    raise AssertionError(f"run did not finish: {body}")


def test_research_is_accepted_then_returns_a_cited_report(client):
    r = client.post("/research", json={"ticker": "aapl"})
    assert r.status_code == 202
    accepted = r.json()
    assert (accepted["ticker"], accepted["status"], accepted["reused"]) == ("AAPL", "queued", False)
    assert r.headers["location"] == f"/research/{accepted['run_id']}"

    body = wait_for_result(client, accepted["run_id"])
    assert body["ticker"] == "AAPL"
    assert "not financial advice" in body["report"].lower()
    assert body["status"] == "completed"
    assert "https://finance.yahoo.com/quote/AAPL" in body["sources"]
    assert any("sec.gov/Archives" in source for source in body["sources"])
    assert body["errors"] == []
    assert body["usage"] and body["finished_at"]
    assert body["summary"]["headline"] == "Revenue was $478.8B."
    assert "sec.gov/Archives" in body["summary"]["filing_url"]
    assert body["thesis"]["headline"] == "Revenue was $478.8B."
    assert len(body["thesis"]["sections"]) == 6


def test_a_second_request_the_same_day_reuses_the_report(client):
    first = client.post("/research", json={"ticker": "AAPL"}).json()
    wait_for_result(client, first["run_id"])

    again = client.post("/research", json={"ticker": "aapl"})

    assert again.status_code == 202
    assert again.json() == {
        "run_id": first["run_id"],
        "ticker": "AAPL",
        "status": "completed",
        "reused": True,
    }


@pytest.mark.parametrize("key", ["", "wrong", f"{KEY}x", "ключ".encode()])
def test_research_needs_the_api_key(client, key):
    del client.headers["X-API-Key"]
    headers = {"X-API-Key": key} if key else {}

    assert client.post("/research", json={"ticker": "AAPL"}, headers=headers).status_code == 401
    assert client.get("/research/0000", headers=headers).status_code == 401
    assert client.get("/health").status_code == 200


def test_the_service_does_not_start_without_an_api_key(monkeypatch):
    monkeypatch.setenv("API_KEY", "")
    get_settings.cache_clear()

    with pytest.raises(RuntimeError, match="API_KEY"), TestClient(main.app):
        pass


def test_force_starts_a_fresh_run_after_a_finished_report(client):
    first = client.post("/research", json={"ticker": "AAPL"}).json()
    wait_for_result(client, first["run_id"])

    forced = client.post("/research", json={"ticker": "AAPL", "force": True}).json()

    assert forced["run_id"] != first["run_id"]
    assert (forced["status"], forced["reused"]) == ("queued", False)
    assert wait_for_result(client, forced["run_id"])["status"] == "completed"
    # Without force, the newest report is the one reused.
    again = client.post("/research", json={"ticker": "AAPL", "force": False}).json()
    assert (again["run_id"], again["reused"]) == (forced["run_id"], True)


def test_a_new_run_past_the_daily_limit_is_429(monkeypatch, request):
    monkeypatch.setenv("MAX_RUNS_PER_DAY", "1")
    client = request.getfixturevalue("client")
    first = client.post("/research", json={"ticker": "AAPL"})

    refused = client.post("/research", json={"ticker": "MSFT"})

    assert first.status_code == 202
    assert refused.status_code == 429
    assert "daily limit of 1" in refused.json()["detail"]
    # Asking for the run that already exists still works.
    assert client.post("/research", json={"ticker": "AAPL"}).json()["reused"] is True


def test_a_forced_rerun_is_allowed_once_a_day(client):
    first = client.post("/research", json={"ticker": "AAPL"}).json()
    wait_for_result(client, first["run_id"])
    forced = client.post("/research", json={"ticker": "AAPL", "force": True}).json()
    wait_for_result(client, forced["run_id"])

    again = client.post("/research", json={"ticker": "AAPL", "force": True})

    assert again.status_code == 429
    assert "without force" in again.json()["detail"]


def test_a_new_run_with_the_queue_full_is_503(client):
    client.app.state.runner.has_room = lambda: False

    refused = client.post("/research", json={"ticker": "AAPL"})

    assert refused.status_code == 503
    assert refused.headers["retry-after"] == "300"
    del client.app.state.runner.has_room  # room again: the refused run left nothing behind
    assert client.post("/research", json={"ticker": "AAPL"}).json()["reused"] is False


def test_unknown_run_is_404(client):
    assert client.get("/research/0000").status_code == 404


def test_runs_left_unfinished_are_failed_at_startup(request):
    async def seed() -> str:
        conn = await open_db(get_settings().db_path)
        store = RunStore(conn)
        run_id, _, _ = await store.claim("AAPL", "2026-12-08")
        await store.start(run_id, "2026-12-08")
        await conn.close()
        return run_id

    run_id = asyncio.run(seed())
    client = request.getfixturevalue("client")  # starts the app after the seeding

    body = client.get(f"/research/{run_id}").json()

    assert (body["status"], body["errors"], body["report"]) == ("failed", [INTERRUPTED], None)
    assert (body["summary"], body["thesis"]) == (None, None)


@pytest.mark.parametrize("bad", ["", "TOOLONGTICKER", "AA PL", "../x", "AAPL;", "ſ", 7, None])
def test_research_rejects_bad_ticker(client, bad):
    assert client.post("/research", json={"ticker": bad}).status_code == 422


@pytest.mark.parametrize("typed", [" brk-b ", "BRK.B"])
def test_a_ticker_has_one_spelling(typed):
    assert ResearchRequest(ticker=typed).ticker == "BRK.B"
