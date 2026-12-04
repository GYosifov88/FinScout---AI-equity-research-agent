"""Local text embeddings (sentence-transformers, CPU). No text leaves the machine."""

import threading
from typing import Protocol

DEFAULT_MODEL = "BAAI/bge-small-en-v1.5"
# bge v1.5 expects this on search queries, not on passages; the model files do not set it.
BGE_QUERY_PROMPT = "Represent this sentence for searching relevant passages: "
BATCH_SIZE = 32


class Embedder(Protocol):
    name: str

    def count_tokens(self, text: str) -> int: ...

    def embed_passages(self, texts: list[str]) -> list[list[float]]: ...

    def embed_queries(self, texts: list[str]) -> list[list[float]]: ...


class SentenceTransformerEmbedder:
    """Loads the model on first use: importing torch and the weights takes seconds."""

    def __init__(self, name: str = DEFAULT_MODEL):
        self.name = name
        self._model = None
        self._lock = threading.Lock()

    def _load(self):
        with self._lock:
            if self._model is None:
                from sentence_transformers import SentenceTransformer

                try:  # no network once the model is downloaded
                    self._model = SentenceTransformer(
                        self.name, device="cpu", local_files_only=True
                    )
                except OSError:
                    self._model = SentenceTransformer(self.name, device="cpu")
        return self._model

    def count_tokens(self, text: str) -> int:
        # verbose=False: long lines are counted precisely so that they can be split.
        encoded = self._load().tokenizer(text, add_special_tokens=False, verbose=False)
        return len(encoded["input_ids"])

    def _encode(self, texts: list[str], prompt: str) -> list[list[float]]:
        vectors = self._load().encode(
            texts,
            prompt=prompt,
            batch_size=BATCH_SIZE,
            normalize_embeddings=True,
            show_progress_bar=False,
        )
        return vectors.tolist()

    def embed_passages(self, texts: list[str]) -> list[list[float]]:
        return self._encode(texts, "")

    def embed_queries(self, texts: list[str]) -> list[list[float]]:
        return self._encode(texts, BGE_QUERY_PROMPT if "bge" in self.name.lower() else "")
