import pytest

from app.config import get_settings


@pytest.fixture(autouse=True)
def tmp_data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    # A model left unfaked must fail, not bill the key in .env.
    monkeypatch.setenv("OPENAI_API_KEY", "")
    monkeypatch.setenv("API_KEY", "")  # tests that need one set their own
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()
