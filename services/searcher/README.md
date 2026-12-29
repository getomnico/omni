# Omni searcher

Use `fulltext` for keywords, `semantic` for similar passages, or `hybrid` to combine both rankings. Filters such as `by:`, `before:`, and `after:` apply to both rankings. A query containing only filters works without an embedding provider.

Date filters include the selected calendar days in the user's time zone. Use an array in `attribute_filters` to match any listed value, or numeric `gte` and `lte` bounds for a numeric range.

Semantic search considers up to 100 documents. Hybrid search combines these with up to 10,000 keyword candidates. Fulltext queries with source or author boosts also rank up to 10,000 candidates before pagination. For these searches, `total_count` describes the distinct documents in the candidate window. Use `limit` and `offset` to page through them.

The agent's search tool requests a single page and limits semantic candidates to the requested result count. If vector retrieval exceeds `SEMANTIC_SEARCH_TIMEOUT_MS`, hybrid search returns keyword results and retries vector retrieval on the next request. AI summaries use hybrid search and expand matching passages according to `RAG_CONTEXT_WINDOW`.
