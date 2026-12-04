"""Azure AI Search index definition and ingestion.

One index holds every policy passage. Access control travels with each passage as ``group_ids``: the
Microsoft Entra object IDs of the security groups allowed to read the source document. The field is
filterable but not retrievable, so group membership of a document can never be returned to a caller.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence

from azure.search.documents.indexes.models import (
    HnswAlgorithmConfiguration,
    HnswParameters,
    SearchField,
    SearchFieldDataType,
    SearchIndex,
    SemanticConfiguration,
    SemanticField,
    SemanticPrioritizedFields,
    SemanticSearch,
    VectorSearch,
    VectorSearchProfile,
)

from storeops.chunking import Chunk
from storeops.config import Settings

VECTOR_PROFILE = "hnsw-cosine"
VECTOR_ALGORITHM = "hnsw"


def build_index(settings: Settings) -> SearchIndex:
    string = SearchFieldDataType.String
    fields = [
        SearchField(name="id", type=string, key=True, filterable=True),
        SearchField(name="doc_id", type=string, filterable=True, facetable=True),
        SearchField(name="title", type=string, searchable=True, analyzer_name="en.microsoft"),
        SearchField(name="section", type=string, searchable=True, analyzer_name="en.microsoft"),
        SearchField(name="content", type=string, searchable=True, analyzer_name="en.microsoft"),
        SearchField(name="version", type=string, filterable=True),
        SearchField(name="effective_date", type=string, filterable=True, sortable=True),
        SearchField(name="ordinal", type=SearchFieldDataType.Int32, sortable=True),
        # Security trimming field: filter-only, never returned.
        SearchField(
            name="group_ids", type=SearchFieldDataType.Collection(string), filterable=True, hidden=True
        ),
        SearchField(
            name="content_vector",
            type=SearchFieldDataType.Collection(SearchFieldDataType.Single),
            searchable=True,
            hidden=True,
            vector_search_dimensions=settings.embedding_dimensions,
            vector_search_profile_name=VECTOR_PROFILE,
        ),
    ]
    vector_search = VectorSearch(
        algorithms=[
            HnswAlgorithmConfiguration(
                name=VECTOR_ALGORITHM,
                parameters=HnswParameters(m=4, ef_construction=400, ef_search=500, metric="cosine"),
            )
        ],
        profiles=[VectorSearchProfile(name=VECTOR_PROFILE, algorithm_configuration_name=VECTOR_ALGORITHM)],
    )
    semantic_search = SemanticSearch(
        default_configuration_name=settings.semantic_configuration,
        configurations=[
            SemanticConfiguration(
                name=settings.semantic_configuration,
                prioritized_fields=SemanticPrioritizedFields(
                    title_field=SemanticField(field_name="title"),
                    content_fields=[SemanticField(field_name="content")],
                    keywords_fields=[SemanticField(field_name="section")],
                ),
            )
        ],
    )
    return SearchIndex(
        name=settings.search_index,
        fields=fields,
        vector_search=vector_search,
        semantic_search=semantic_search,
    )


def to_search_documents(
    chunks: Sequence[Chunk], vectors: Sequence[Sequence[float]], settings: Settings
) -> list[dict]:
    """Join passages with their vectors and translate audience keys into Entra group object IDs."""
    if len(chunks) != len(vectors):
        raise ValueError("one vector per chunk is required")
    documents = []
    for chunk, vector in zip(chunks, vectors, strict=True):
        if len(vector) != settings.embedding_dimensions:
            raise ValueError(
                f"{chunk.id}: vector has {len(vector)} dimensions, index expects {settings.embedding_dimensions}"
            )
        documents.append(
            {
                "id": chunk.id,
                "doc_id": chunk.doc_id,
                "title": chunk.title,
                "section": chunk.section,
                "content": chunk.content,
                "version": chunk.version,
                "effective_date": chunk.effective_date,
                "ordinal": chunk.ordinal,
                "group_ids": [settings.group_id_for(key) for key in chunk.audience],
                "content_vector": list(vector),
            }
        )
    return documents


def batched(items: Sequence, size: int) -> Iterable[Sequence]:
    for start in range(0, len(items), size):
        yield items[start : start + size]


def ingest(
    chunks: Sequence[Chunk],
    embed: Callable[[list[str]], list[list[float]]],
    upload: Callable[[list[dict]], None],
    settings: Settings,
    batch_size: int = 64,
) -> int:
    """Embed and upload every passage. ``embed`` and ``upload`` are injected so this is testable offline."""
    total = 0
    for batch in batched(chunks, batch_size):
        vectors = embed([chunk.embedding_text for chunk in batch])
        upload(to_search_documents(batch, vectors, settings))
        total += len(batch)
    return total
