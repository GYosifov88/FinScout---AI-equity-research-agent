"""SQLite cache for source responses and filings.

Separate file from the runs/checkpoint database, so large blobs do not contend with it.
Calls are blocking: use them through `asyncio.to_thread`.
"""

import gzip
import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS http_cache (
    url TEXT PRIMARY KEY,
    body BLOB NOT NULL,
    fetched_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS filings (
    accession TEXT PRIMARY KEY,
    meta TEXT NOT NULL,
    content BLOB NOT NULL,
    parsed TEXT NOT NULL,
    parser_version INTEGER NOT NULL,
    fetched_at REAL NOT NULL
);
"""


@dataclass
class CachedFiling:
    meta: str  # JSON owned by the caller
    content: bytes  # original document, kept so parsing can improve without a new download
    parsed: str  # JSON derived from content
    parser_version: int


class SourceCache:
    def __init__(self, path: Path):
        self._path = path

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self._path, timeout=30)
        try:
            conn.executescript(SCHEMA)
            with conn:  # commits or rolls back
                yield conn
        finally:
            conn.close()

    def get_response(self, url: str, max_age_s: float, now: float | None = None) -> bytes | None:
        now = time.time() if now is None else now
        with self._connect() as conn:
            row = conn.execute(
                "SELECT body, fetched_at FROM http_cache WHERE url = ?", (url,)
            ).fetchone()
        if row is None or now - row[1] > max_age_s:
            return None
        return gzip.decompress(row[0])

    def put_response(self, url: str, body: bytes, now: float | None = None) -> None:
        now = time.time() if now is None else now
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO http_cache VALUES (?, ?, ?)",
                (url, gzip.compress(body), now),
            )

    def get_filing(self, accession: str) -> CachedFiling | None:
        """Filings never expire: an accession number always names the same document."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT meta, content, parsed, parser_version FROM filings WHERE accession = ?",
                (accession,),
            ).fetchone()
        if row is None:
            return None
        return CachedFiling(row[0], gzip.decompress(row[1]), row[2], row[3])

    def put_filing(self, accession: str, filing: CachedFiling) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO filings VALUES (?, ?, ?, ?, ?, ?)",
                (
                    accession,
                    filing.meta,
                    gzip.compress(filing.content),
                    filing.parsed,
                    filing.parser_version,
                    time.time(),
                ),
            )
