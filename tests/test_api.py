import pytest
from fastapi.testclient import TestClient

from app.api import main
from app.tools.rag import ChromaRetriever
from tests.edgar_fakes import edgar_provider
from tests.fakes import provider
from tests.llm_fakes import analyst_llm, critic_llm, planner_llm
from tests.rag_fakes import WordHashEmbedder


@pytest.fixture
def client(monkeypatch, tmp_path):
    # No network in tests.
    monkeypatch.setattr(main, "make_market_provider", provider)
    monkeypatch.setattr(main, "make_filings_provider", lambda: edgar_provider(tmp_path))
    retriever = ChromaRetriever(tmp_path / "chroma", WordHashEmbedder())
    monkeypatch.setattr(main, "make_retriever", lambda: retriever)  # no model download
    monkeypatch.setattr(main, "make_planner_llm", planner_llm)
    monkeypatch.setattr(main, "make_analyst_llm", analyst_llm)
    monkeypatch.setattr(main, "make_revision_llm", analyst_llm)
    monkeypatch.setattr(main, "make_critic_llm", critic_llm)
    with TestClient(main.app) as c:
        yield c


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_research_returns_a_cited_report(client):
    r = client.post("/research", json={"ticker": "aapl"})
    assert r.status_code == 200
    body = r.json()
    assert body["ticker"] == "AAPL"
    assert "not financial advice" in body["report"].lower()
    assert body["status"] == "completed"
    assert "https://finance.yahoo.com/quote/AAPL" in body["sources"]
    assert any("sec.gov/Archives" in source for source in body["sources"])
    assert body["errors"] == []


@pytest.mark.parametrize("bad", ["", "TOOLONGTICKER", "AA PL", "../x"])
def test_research_rejects_bad_ticker(client, bad):
    assert client.post("/research", json={"ticker": bad}).status_code == 422
