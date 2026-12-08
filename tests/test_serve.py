from app.api import __main__ as serve


def test_the_server_binds_to_this_machine_only(monkeypatch):
    monkeypatch.setenv("API_PORT", "8123")  # whatever .env says
    calls = []
    monkeypatch.setattr(serve.uvicorn, "run", lambda app, **options: calls.append(options))

    serve.main()

    assert calls == [{"host": "127.0.0.1", "port": 8123, "workers": 1}]
