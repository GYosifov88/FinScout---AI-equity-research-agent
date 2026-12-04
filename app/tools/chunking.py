"""Pure splitting of filing sections into passages that fit the embedding model."""

import re
from collections.abc import Callable
from dataclasses import dataclass

from app.tools.filings import Section, SectionName

MAX_TOKENS = 380  # the embedding model silently truncates at 512
OVERLAP_TOKENS = 60

TokenCounter = Callable[[str], int]


@dataclass(frozen=True)
class Chunk:
    section: SectionName
    section_title: str
    index: int  # position within the section
    text: str


def _split_long(line: str, count: TokenCounter, limit: int) -> list[str]:
    """Pieces of at most `limit` tokens: by sentence, else by halving."""
    if count(line) <= limit:
        return [line]
    parts = re.split(r"(?<=[.!?;])\s+", line)
    if len(parts) == 1:
        words = line.split(" ")
        if len(words) > 1:
            middle = len(words) // 2
            parts = [" ".join(words[:middle]), " ".join(words[middle:])]
        else:
            middle = len(line) // 2
            parts = [line[:middle], line[middle:]]
    return [piece for part in parts for piece in _split_long(part, count, limit)]


def split_text(
    text: str, count: TokenCounter, max_tokens: int = MAX_TOKENS, overlap: int = OVERLAP_TOKENS
) -> list[str]:
    """Whole lines packed up to `max_tokens`; each chunk repeats the last lines of the previous."""
    units = [
        (piece, count(piece))
        for line in text.splitlines()
        if line.strip()
        for piece in _split_long(line.strip(), count, max_tokens)
    ]
    chunks: list[str] = []
    current: list[tuple[str, int]] = []
    size = 0
    for unit, tokens in units:
        if current and size + tokens > max_tokens:
            chunks.append("\n".join(u for u, _ in current))
            tail: list[tuple[str, int]] = []
            size = 0
            for previous in reversed(current):
                if size + previous[1] > overlap or size + previous[1] + tokens > max_tokens:
                    break
                tail.insert(0, previous)
                size += previous[1]
            current = tail
        current.append((unit, tokens))
        size += tokens
    if current:
        chunks.append("\n".join(u for u, _ in current))
    # Runs of page numbers and rules carry nothing to retrieve.
    return [c for c in chunks if re.search(r"[A-Za-z]{3}", c)]


def chunk_sections(sections: list[Section], count: TokenCounter) -> list[Chunk]:
    """Text of extracted sections is cut out of the whole-document fallback, not indexed twice."""
    named = [s for s in sections if s.name != "full_document"]
    chunks: list[Chunk] = []
    for section in sections:
        parts = [section.text]
        if section.name == "full_document":
            for other in named:
                parts = [piece for part in parts for piece in part.split(other.text)]
        texts = [chunk for part in parts for chunk in split_text(part, count)]
        chunks += [Chunk(section.name, section.title, i, t) for i, t in enumerate(texts)]
    return chunks
