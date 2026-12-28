# Omni searcher

Use `fulltext` for keywords, `semantic` for similar passages, or `hybrid` to combine both rankings. Filters such as `by:`, `before:`, and `after:` apply to both rankings. A query containing only filters works without an embedding provider.

Semantic search considers up to 100 documents. Hybrid search combines these with up to 10,000 keyword candidates. For both modes, `total_count` describes the distinct documents in the candidate window. Use `limit` and `offset` to page through them.

If vector retrieval exceeds `SEMANTIC_SEARCH_TIMEOUT_MS`, hybrid search returns keyword results and retries vector retrieval on the next request. AI summaries use hybrid search and expand matching passages according to `RAG_CONTEXT_WINDOW`.
