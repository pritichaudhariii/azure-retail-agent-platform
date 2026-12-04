"""Permission-trimmed retrieval over Azure AI Search.

A query has up to three stages, all executed inside the search service:

1. keyword leg  - BM25 over title, section and content;
2. vector leg   - HNSW nearest neighbours on the passage embedding;
3. the two ranked lists are merged with Reciprocal Rank Fusion, and (optionally) the top results are
   re-scored by the semantic ranker, a cross-encoder that reads query and passage together.

The security filter is applied by the service to both legs *before* ranking, so a passage the caller may
not read is never scored, never returned and never reaches the model.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Protocol

from opentelemetry import trace

_tracer = trace.get_tracer("storeops.retrieval")
_GUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


class RetrievalMode(StrEnum):
    KEYWORD = "keyword"
    VECTOR = "vector"
    HYBRID = "hybrid"
    HYBRID_SEMANTIC = "hybrid_semantic"


@dataclass(frozen=True)
class Passage:
    id: str
    doc_id: str
    title: str
    section: str
    content: str
    version: str
    score: float
    reranker_score: float | None = None

    @property
    def citation(self) -> str:
        return f"{self.doc_id}#{self.section}"


class SearchBackend(Protocol):
    """The slice of ``azure.search.documents.SearchClient`` this module depends on."""

    def search(self, search_text: str | None = None, **kwargs: Any) -> Any: ...


def build_security_filter(group_ids: Sequence[str]) -> str:
    """OData filter that keeps passages shared with at least one of the caller's groups.

    Group IDs come from a validated token, but they are still checked against the GUID shape before being
    placed in the filter: nothing that is not a GUID can enter the expression.
    """
    if not group_ids:
        raise PermissionError("caller has no group memberships; nothing is readable")
    bad = [g for g in group_ids if not _GUID.match(g)]
    if bad:
        raise ValueError(f"group IDs must be GUIDs, got {bad!r}")
    joined = ",".join(sorted(set(group_ids)))
    return f"group_ids/any(g: search.in(g, '{joined}', ','))"


class PolicyRetriever:
    def __init__(
        self,
        backend: SearchBackend,
        embed_query: Callable[[str], list[float]],
        *,
        semantic_configuration: str,
        top_k: int = 5,
        knn_candidates: int = 50,
    ) -> None:
        self._backend = backend
        self._embed_query = embed_query
        self._semantic_configuration = semantic_configuration
        self._top_k = top_k
        self._knn = knn_candidates

    def search(
        self,
        query: str,
        group_ids: Sequence[str],
        *,
        mode: RetrievalMode = RetrievalMode.HYBRID_SEMANTIC,
        top_k: int | None = None,
    ) -> list[Passage]:
        top = top_k or self._top_k
        with _tracer.start_as_current_span("retrieval.search") as span:
            span.set_attribute("retrieval.mode", mode.value)
            span.set_attribute("retrieval.top_k", top)
            span.set_attribute("retrieval.caller_group_count", len(group_ids))
            if not group_ids:
                # Fail closed without calling the service.
                span.set_attribute("retrieval.result_count", 0)
                return []
            request: dict[str, Any] = {
                "filter": build_security_filter(group_ids),
                "top": top,
                "select": ["id", "doc_id", "title", "section", "content", "version"],
            }
            if mode is not RetrievalMode.VECTOR:
                request["search_text"] = query
                request["search_fields"] = ["title", "section", "content"]
            if mode is not RetrievalMode.KEYWORD:
                from azure.search.documents.models import VectorizedQuery

                request["vector_queries"] = [
                    VectorizedQuery(
                        vector=self._embed_query(query),
                        k_nearest_neighbors=self._knn,
                        fields="content_vector",
                    )
                ]
                # Apply the security filter before the nearest-neighbour search, not after it.
                request["vector_filter_mode"] = "preFilter"
            if mode is RetrievalMode.HYBRID_SEMANTIC:
                request["query_type"] = "semantic"
                request["semantic_configuration_name"] = self._semantic_configuration
            passages = [_to_passage(hit) for hit in self._backend.search(**request)]
            span.set_attribute("retrieval.result_count", len(passages))
            span.set_attribute("retrieval.doc_ids", sorted({p.doc_id for p in passages}))
            return passages


def _to_passage(hit: dict) -> Passage:
    return Passage(
        id=hit["id"],
        doc_id=hit["doc_id"],
        title=hit["title"],
        section=hit["section"],
        content=hit["content"],
        version=hit.get("version", ""),
        score=float(hit.get("@search.score") or 0.0),
        reranker_score=hit.get("@search.reranker_score"),
    )
