from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    openai_api_key: str = ""
    edgar_user_agent: str = ""
    fred_api_key: str = ""
    model_cheap: str = "gpt-6-luna"
    model_fallback: str = "gpt-5.6-luna"
    model_flagship: str = "gpt-6.1-sol"
    max_revisions: int = 2
    revision_role: Literal["cheap", "fallback", "flagship"] = "cheap"  # the critic stays flagship
    llm_timeout_s: float = 180.0  # per model call
    market_timeout_s: float = 30.0
    edgar_timeout_s: float = 180.0
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    retrieval_top_k: int = 4  # passages per research question
    rag_timeout_s: float = 600.0
    run_timeout_s: float = 900.0  # a whole research run, once it has started
    max_runs_per_day: int = 50  # new runs a day, all tickers; more are refused with 429
    max_queued_runs: int = 25  # runs waiting behind the current one; more are refused with 503
    api_key: str = ""
    api_port: int = 8000  # the host is fixed at 127.0.0.1
    data_dir: Path = Path("data")

    @property
    def db_path(self) -> Path:
        return self.data_dir / "finscout.sqlite"

    @property
    def cache_db_path(self) -> Path:
        return self.data_dir / "cache.sqlite"

    @property
    def chroma_path(self) -> Path:
        return self.data_dir / "chroma"


@lru_cache
def get_settings() -> Settings:
    return Settings()
