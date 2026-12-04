"""A tiny deterministic embedder: bag of words hashed into a vector. Real Chroma, no model."""

import hashlib
import math
import re

DIMENSIONS = 256


class WordHashEmbedder:
    name = "test/word-hash"

    def __init__(self):
        self.passages_embedded = 0
        self.queries: list[str] = []

    def count_tokens(self, text: str) -> int:
        return len(text.split())

    def _vector(self, text: str) -> list[float]:
        vector = [0.0] * DIMENSIONS
        for word in re.findall(r"[a-z]+", text.lower()):
            vector[int(hashlib.sha256(word.encode()).hexdigest(), 16) % DIMENSIONS] += 1
        norm = math.sqrt(sum(v * v for v in vector)) or 1.0
        return [v / norm for v in vector]

    def embed_passages(self, texts: list[str]) -> list[list[float]]:
        self.passages_embedded += len(texts)
        return [self._vector(t) for t in texts]

    def embed_queries(self, texts: list[str]) -> list[list[float]]:
        self.queries += texts
        return [self._vector(t) for t in texts]
