"""Chroma implementation of Retriever, on disk under DATA_DIR."""

import asyncio
import hashlib
import re
import threading
from pathlib import Path

import chromadb
from chromadb.config import Settings

from app.tools.chunking import Chunk, chunk_sections
from app.tools.embeddings import Embedder
from app.tools.filings import FilingDocument
from app.tools.retrieval import Passage, RetrievalError

WRITE_BATCH = 64  # progress is saved after each batch, so an interrupted run resumes
OVERFETCH = 3  # a 10-Q often repeats 10-K text; fetch extra to still return k after dedup


def _collection_name(model: str) -> str:
    """One collection per embedding model: their vectors are not comparable."""
    return f"filings-{re.sub(r'[^a-zA-Z0-9._-]+', '-', model)}".strip("-._")


def _chunk_id(ticker: str, accession: str, chunk: Chunk) -> str:
    """Deterministic, and changes with the text, so changed parsing is re-embedded."""
    digest = hashlib.sha256(chunk.text.encode()).hexdigest()[:12]
    return f"{ticker}:{accession}:{chunk.section}:{chunk.index:05d}:{digest}"


class ChromaRetriever:
    def __init__(self, path: Path, embedder: Embedder, timeout_s: float = 600.0):
        self._path = path
        self._embedder = embedder
        self._timeout_s = timeout_s
        self._collection = None
        # A timed-out call leaves its thread running, so guard the threads themselves.
        self._lock = threading.Lock()

    async def index(self, ticker: str, document: FilingDocument) -> int:
        return await self._run(self._index, ticker.upper(), document)

    async def search(
        self, ticker: str, accessions: list[str], questions: list[str], k: int
    ) -> list[Passage]:
        if not accessions or not questions:
            return []
        return await self._run(self._search, ticker.upper(), accessions, questions, k)

    async def _run(self, function, *args):
        def locked():
            with self._lock:
                return function(*args)

        try:
            return await asyncio.wait_for(asyncio.to_thread(locked), self._timeout_s)
        except TimeoutError as e:
            raise RetrievalError(f"retrieval timed out after {self._timeout_s:.0f}s") from e
        except Exception as e:  # model download, torch, Chroma and disk errors
            raise RetrievalError(f"{type(e).__name__}: {e}") from e

    def _open(self):
        if self._collection is None:
            self._path.mkdir(parents=True, exist_ok=True)
            client = chromadb.PersistentClient(
                path=str(self._path), settings=Settings(anonymized_telemetry=False)
            )
            self._collection = client.get_or_create_collection(
                _collection_name(self._embedder.name),
                configuration={"hnsw": {"space": "cosine"}},
                embedding_function=None,  # we pass vectors; stops Chroma fetching its own model
            )
        return self._collection

    def _index(self, ticker: str, document: FilingDocument) -> int:
        collection = self._open()
        chunks = chunk_sections(document.sections, self._embedder.count_tokens)
        wanted = {_chunk_id(ticker, document.accession, c): c for c in chunks}
        where = {"$and": [{"ticker": ticker}, {"accession": document.accession}]}
        existing = set(collection.get(where=where, include=[])["ids"])

        if stale := existing - wanted.keys():
            collection.delete(ids=sorted(stale))
        missing = [(i, c) for i, c in wanted.items() if i not in existing]
        for start in range(0, len(missing), WRITE_BATCH):
            batch = missing[start : start + WRITE_BATCH]
            texts = [chunk.text for _, chunk in batch]
            collection.upsert(
                ids=[i for i, _ in batch],
                embeddings=self._embedder.embed_passages(texts),
                documents=texts,
                metadatas=[
                    {
                        "ticker": ticker,
                        "accession": document.accession,
                        "form": document.form,
                        "filing_date": document.filing_date.isoformat(),
                        "report_date": document.report_date.isoformat(),
                        "url": document.url,
                        "section": chunk.section,
                        "section_title": chunk.section_title,
                    }
                    for _, chunk in batch
                ],
            )
        return len(missing)

    def _search(
        self, ticker: str, accessions: list[str], questions: list[str], k: int
    ) -> list[Passage]:
        result = self._open().query(
            query_embeddings=self._embedder.embed_queries(questions),
            n_results=k * OVERFETCH,
            where={"$and": [{"ticker": ticker}, {"accession": {"$in": accessions}}]},
            include=["documents", "metadatas", "distances"],
        )
        found: dict[str, Passage] = {}  # keyed by normalised text
        for question, ids, texts, metadatas, distances in zip(
            questions,
            result["ids"],
            result["documents"],
            result["metadatas"],
            result["distances"],
            strict=True,
        ):
            hits = [
                Passage(id=i, text=text, score=1 - distance, questions=[question], **metadata)
                for i, text, metadata, distance in zip(
                    ids, texts, metadatas, distances, strict=True
                )
            ]
            # Of identical text in two filings, prefer the newer one.
            hits.sort(key=lambda p: (round(p.score, 4), p.report_date), reverse=True)
            taken: set[str] = set()
            for passage in hits:
                key = " ".join(passage.text.split()).lower()
                if key in taken:
                    continue
                taken.add(key)
                if key not in found:
                    found[key] = passage
                else:
                    kept = found[key]
                    kept.questions.append(question)
                    kept.score = max(kept.score, passage.score)
                if len(taken) == k:
                    break
        return list(found.values())
