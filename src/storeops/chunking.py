"""Split policy documents into retrievable passages.

Strategy: cut at ``##`` headings first (a section is the natural unit of a policy), then window any section
longer than ``chunk_tokens`` with ``overlap_tokens`` of overlap so a rule that straddles a window boundary
is still whole in at least one passage. Token counts use the same tokenizer family as the embedding model,
so "400 tokens" here means 400 tokens to the model.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

import tiktoken

from storeops.corpus import PolicyDocument

_HEADING = re.compile(r"^##\s+(.+?)\s*$", re.MULTILINE)
_KEY_UNSAFE = re.compile(r"[^A-Za-z0-9_\-=]")


@lru_cache
def _encoder() -> tiktoken.Encoding:
    return tiktoken.get_encoding("cl100k_base")


def count_tokens(text: str) -> int:
    return len(_encoder().encode(text))


@dataclass(frozen=True)
class Chunk:
    id: str
    doc_id: str
    title: str
    section: str
    content: str
    audience: tuple[str, ...]
    version: str
    effective_date: str
    ordinal: int

    @property
    def embedding_text(self) -> str:
        """Text sent to the embedding model: the passage with its title and heading for context."""
        return f"{self.title}\n{self.section}\n\n{self.content}"


def split_sections(body: str) -> list[tuple[str, str]]:
    """Return ``(heading, text)`` pairs. Text before the first ``##`` is filed under 'Overview'."""
    sections: list[tuple[str, str]] = []
    matches = list(_HEADING.finditer(body))
    preamble = body[: matches[0].start()] if matches else body
    preamble = re.sub(r"^#\s+.+$", "", preamble, count=1, flags=re.MULTILINE).strip()
    if preamble:
        sections.append(("Overview", preamble))
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(body)
        text = body[match.end() : end].strip()
        if text:
            sections.append((match.group(1), text))
    return sections


def window_tokens(text: str, chunk_tokens: int, overlap_tokens: int) -> list[str]:
    if chunk_tokens <= 0 or not 0 <= overlap_tokens < chunk_tokens:
        raise ValueError("need chunk_tokens > 0 and 0 <= overlap_tokens < chunk_tokens")
    tokens = _encoder().encode(text)
    if len(tokens) <= chunk_tokens:
        return [text]
    windows = []
    step = chunk_tokens - overlap_tokens
    for start in range(0, len(tokens), step):
        windows.append(_encoder().decode(tokens[start : start + chunk_tokens]).strip())
        if start + chunk_tokens >= len(tokens):
            break
    return windows


def chunk_document(doc: PolicyDocument, chunk_tokens: int = 400, overlap_tokens: int = 60) -> list[Chunk]:
    chunks: list[Chunk] = []
    for heading, text in split_sections(doc.body):
        for window in window_tokens(text, chunk_tokens, overlap_tokens):
            ordinal = len(chunks)
            chunks.append(
                Chunk(
                    id=_KEY_UNSAFE.sub("-", f"{doc.doc_id}-{ordinal:03d}"),
                    doc_id=doc.doc_id,
                    title=doc.title,
                    section=heading,
                    content=window,
                    audience=doc.audience,
                    version=doc.version,
                    effective_date=doc.effective_date,
                    ordinal=ordinal,
                )
            )
    return chunks
