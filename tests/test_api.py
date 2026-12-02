import pytest
from fastapi.testclient import TestClient

from app.api.main import app


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_research_stub(client):
    r = client.post("/research", json={"ticker": "aapl"})
    assert r.status_code == 200
    body = r.json()
    assert body["ticker"] == "AAPL"
    assert "not financial advice" in body["report"].lower()


@pytest.mark.parametrize("bad", ["", "TOOLONGTICKER", "AA PL", "../x"])
def test_research_rejects_bad_ticker(client, bad):
    assert client.post("/research", json={"ticker": bad}).status_code == 422
