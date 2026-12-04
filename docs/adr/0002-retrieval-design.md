# ADR 0002: Retrieval design

## Status

Accepted. Implemented in `src/storeops/search_index.py`, `src/storeops/chunking.py` and
`src/storeops/retrieval.py`, and run against Azure AI Search.

**Measured 2026-12-04** on the 36 answerable questions, top 5 ([baseline report](../results/baseline-2026-12-04.md)):

| Mode | Right section | MRR |
|---|---|---|
| Keyword | 94.4% | 0.838 |
| Vector | 100% | 1.000 |
| Hybrid | 100% | 0.968 |
| Hybrid + semantic ranker | 97.2% | 0.905 |

On this small, clean corpus vector search alone ranked best and the semantic ranker did not improve on
plain hybrid. The decision to run retrieval inside the service stands on its other merits (one round trip,
one place for the security filter); the choice of mode should be re-measured on a larger corpus.

## Context

Policy questions mix exact tokens and paraphrase. "Form LP-7" and "$150" need keyword matching. "Can I take
back opened formula?" needs meaning. Either leg alone misses one kind. The system also has to apply a
per-caller security filter (ADR 0001) to whatever it retrieves.

## Decision

Run hybrid retrieval inside Azure AI Search, in one request:

1. Keyword leg: BM25 over `title`, `section` and `content` with the `en.microsoft` analyzer.
2. Vector leg: HNSW nearest neighbors on `content_vector`, 50 candidates.
3. The service merges the two ranked lists with Reciprocal Rank Fusion.
4. The semantic ranker re-scores the fused top results by reading the query and passage together.
5. The top 5 passages go to the model.

The retriever supports all four modes behind one enum so the comparison can be run on the same index.

### Configuration

| Setting | Value | Where |
|---|---|---|
| Embedding model | `text-embedding-3-small` | `config.py` |
| Vector dimensions | 1536 | `config.py`, index field |
| Similarity | cosine | index |
| HNSW | m=4, efConstruction=400, efSearch=500 | index |
| Chunking | cut at `##` headings, then 400-token window with 60-token overlap | `chunking.py` |
| Embedded text | title, section heading, passage | `Chunk.embedding_text` |
| Vector candidates | 50 | `knn_candidates` |
| Passages to the model | 5 | `top_k` |

In the current corpus every section is shorter than the window: 14 documents produce 70 chunks, median 105
tokens, maximum 164 (output of `storeops data chunks`). The effective chunk is one policy section. The
400/60 window only takes effect on longer documents, and the overlap exists so a rule that straddles a
window boundary is whole in at least one passage.

### Why 1536 dimensions

1536 is the native output size of `text-embedding-3-small`. `text-embedding-3-large` at 3072 doubles vector
storage and costs more per token; on a corpus of 70 short passages with a reranker behind it, the expected
gain is small. Shortening to 512 or 256 saves storage that this corpus does not need to save. These are
expectations. The measured table decides whether to change them.

## Alternatives considered

- **Compose hybrid retrieval in application code**, for example a LangChain `EnsembleRetriever` over a
  keyword store and a vector store. It works, and it is the right choice when the two stores already exist
  and cannot be merged. Here it would mean two round trips, the security filter implemented twice (once per
  store, in two filter dialects), fusion code to own and test, and reranking as a third call. With one
  service doing all of it, the filter is written once and applies to both legs.
- **Vector search only.** Loses exact matches on form numbers, dollar limits and store IDs.
- **Keyword search only.** Loses paraphrased questions.
- **A separate reranker model.** Another deployment to run and pay for. The service's ranker is one request
  flag.

## Consequences

- One index, one request, one place for the security filter.
- Relevance tuning happens in service configuration (analyzer, HNSW parameters, semantic configuration),
  not in code.
- The design depends on Azure AI Search features. The semantic ranker has usage limits on lower tiers, and
  its availability on the free tier has to be confirmed on a live service. If it is unavailable, the
  `hybrid` mode still works and the comparison reports three modes.
- Changing the embedding model or dimension means recreating the vector field and re-ingesting.
