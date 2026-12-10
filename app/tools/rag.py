"""Chroma implementation of Retriever, on disk under DATA_DIR."""

import asyncio
import hashlib
import logging
import math
import re
import threading
from pathlib import Path

import chromadb
from chromadb.config import Settings

from app.errors import public_reason
from app.tools.chunking import Chunk, chunk_sections
from app.tools.embeddings import Embedder
from app.tools.filings import FilingDocument
from app.tools.retrieval import Passage, Query, RetrievalError

log = logging.getLogger(__name__)

WRITE_BATCH = 64  # progress is saved after each batch, so an interrupted run resumes
OVERFETCH = 3  # a 10-Q often repeats 10-K text; fetch extra to still return k after dedup
SHINGLE_WORDS = 5
DUPLICATE_OVERLAP = 0.7  # share of the shorter passage's word runs found in the other
STRAY_FIGURES = 2  # page numbers and the like; more differing figures means different facts


def _collection_name(model: str) -> str:
    """One collection per embedding model: their vectors are not comparable."""
    return f"filings-{re.sub(r'[^a-zA-Z0-9._-]+', '-', model)}".strip("-._")


def _chunk_id(ticker: str, accession: str, chunk: Chunk) -> str:
    """Deterministic, and changes with the text, so changed parsing is re-embedded."""
    digest = hashlib.sha256(chunk.text.encode()).hexdigest()[:12]
    return f"{ticker}:{accession}:{chunk.section}:{chunk.index:05d}:{digest}"


def _shingles(text: str) -> set[tuple[str, ...]]:
    words = text.lower().split()
    last = max(len(words) - SHINGLE_WORDS, 0)
    return {tuple(words[i : i + SHINGLE_WORDS]) for i in range(last + 1)}


def _figures(text: str) -> set[str]:
    return set(re.findall(r"\d+(?:[.,]\d+)*", text))


def _same_text(a: str, b: str) -> bool:
    """True for repeats with small edits or shifted chunk boundaries.

    Never for passages reporting different figures, such as the same wording for two periods.
    """
    if len(_figures(a) ^ _figures(b)) > STRAY_FIGURES:
        return False
    first, second = _shingles(a), _shingles(b)
    return len(first & second) >= DUPLICATE_OVERLAP * min(len(first), len(second))


def _merge(selected: list[Passage], hit: Passage, limit: int | None = None) -> None:
    """Adds `hit`, or folds it into the passage it repeats, keeping the newer filing's wording."""
    for i, kept in enumerate(selected):
        if _same_text(kept.text, hit.text):
            winner = hit if hit.report_date > kept.report_date else kept
            selected[i] = winner.model_copy(
                update={
                    "score": max(kept.score, hit.score),
                    "questions": list(dict.fromkeys([*kept.questions, *hit.questions])),
                }
            )
            return
    if limit is None or len(selected) < limit:
        selected.append(hit)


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
        self, ticker: str, accessions: list[str], queries: list[Query], k: int
    ) -> list[Passage]:
        if not accessions or not queries:
            return []
        return await self._run(self._search, ticker.upper(), accessions, queries, k)

    async def _run(self, function, *args):
        def locked():
            with self._lock:
                return function(*args)

        try:
            return await asyncio.wait_for(asyncio.to_thread(locked), self._timeout_s)
        except TimeoutError as e:
            raise RetrievalError(f"retrieval timed out after {self._timeout_s:.0f}s") from e
        except Exception as e:  # model download, torch, Chroma and disk errors
            raise RetrievalError(f"retrieval failed ({public_reason(e, log, 'retrieval')})") from e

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
        self, ticker: str, accessions: list[str], queries: list[Query], k: int
    ) -> list[Passage]:
        vectors = self._embedder.embed_queries([q.text for q in queries])
        found: list[Passage] = []
        for query, vector in zip(queries, vectors, strict=True):
            groups = [[a] for a in accessions] if query.each_filing else [accessions]
            share = math.ceil(k / len(groups))
            for group in groups:
                scope = [{"ticker": ticker}, {"accession": {"$in": group}}]
                hits = []
                if query.section:
                    # Filers without the usual headings keep that text under `full_document`.
                    wanted = {"section": {"$in": [query.section, "full_document"]}}
                    hits = self._nearest(query.text, vector, [*scope, wanted], share)
                best: list[Passage] = []  # in order of similarity
                for hit in hits or self._nearest(query.text, vector, scope, share):
                    _merge(best, hit, limit=share)
                for passage in best:
                    _merge(found, passage)
        return found

    def _nearest(
        self, question: str, vector: list[float], conditions: list[dict], k: int
    ) -> list[Passage]:
        result = self._open().query(
            query_embeddings=[vector],
            n_results=k * OVERFETCH,
            where={"$and": conditions},
            include=["documents", "metadatas", "distances"],
        )
        return [
            Passage(id=i, text=text, score=1 - distance, questions=[question], **metadata)
            for i, text, metadata, distance in zip(
                result["ids"][0],
                result["documents"][0],
                result["metadatas"][0],
                result["distances"][0],
                strict=True,
            )
        ]
