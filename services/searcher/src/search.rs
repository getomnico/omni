use crate::models::{
    RecentSearchesResponse, SearchMode, SearchRequest, SearchResponse, SearchResult,
};
use crate::operator_registry::OperatorRegistry;
use crate::query_parser;
use crate::search_repository::SearchDocumentRepository;
use anyhow::Result;
use redis::{AsyncCommands, Client as RedisClient};
use serde::{Deserialize, Serialize};
use shared::clients::ai::TextEmbedding;
use shared::db::repositories::{
    DocumentRepository, EmbeddingProviderRepository, EmbeddingRepository, GroupRepository,
    PersonRepository, SourceRepository,
};
use shared::models::{ChunkResult, Document, Facet, FacetValue};
use shared::utils::safe_str_slice;
use shared::{
    AIClient, DatabasePool, ObjectStorage, Repository, SearcherConfig, StorageFactory,
    UserRepository,
};
use std::cmp::Ordering;
use std::collections::HashMap;
use std::collections::hash_map::DefaultHasher;
use std::hash::{Hash, Hasher};
use std::sync::Arc;
use std::time::{Duration, Instant};
use tracing::{debug, error, info};

/// Highest score first. Ties break on document id so the order, and therefore
/// pagination, doesn't depend on `HashMap` iteration order.
fn rank_order(a: &SearchResult, b: &SearchResult) -> Ordering {
    b.score
        .partial_cmp(&a.score)
        .unwrap_or(Ordering::Equal)
        .then_with(|| a.document.id.cmp(&b.document.id))
}

// Long enough to cover the AI summary that follows a search. Short enough
// that a new embedding model takes over quickly.
const QUERY_EMBEDDING_TTL_SECS: u64 = 60;

/// A query vector and the embedding model that produced it.
#[derive(Serialize, Deserialize)]
struct QueryEmbedding {
    vector: Vec<f32>,
    model_name: String,
}

pub struct SearchEngine {
    db_pool: DatabasePool,
    redis_client: RedisClient,
    ai_client: AIClient,
    content_storage: Arc<dyn ObjectStorage>,
    config: SearcherConfig,
    person_repo: PersonRepository,
    operator_registry: Arc<OperatorRegistry>,
}

/// Combines the caller's source types with those from `in:` in the query text.
///
/// The caller's list can be an access limit, such as an API key's, so the query
/// text can narrow it but never add to it.
fn narrow_source_types(requested: Option<Vec<String>>, parsed: Vec<String>) -> Option<Vec<String>> {
    if parsed.is_empty() {
        return requested;
    }
    match requested {
        Some(requested) if !requested.is_empty() => {
            let both: Vec<String> = requested
                .iter()
                .filter(|source| parsed.contains(source))
                .cloned()
                .collect();
            // An empty list means "no filter", so keep the caller's list instead.
            Some(if both.is_empty() { requested } else { both })
        }
        _ => Some(parsed),
    }
}

impl SearchEngine {
    const CONTENT_SIZE_THRESHOLD: usize = 50_000; // 50KB threshold

    pub async fn new(
        db_pool: DatabasePool,
        redis_client: RedisClient,
        ai_client: AIClient,
        config: SearcherConfig,
        operator_registry: Arc<OperatorRegistry>,
    ) -> Result<Self> {
        let content_storage = StorageFactory::from_env(db_pool.pool().clone()).await?;
        let person_repo = PersonRepository::new(db_pool.pool());

        Ok(Self {
            db_pool,
            redis_client,
            ai_client,
            content_storage,
            config,
            person_repo,
            operator_registry,
        })
    }

    async fn populate_source_types(&self, results: &mut [SearchResult]) -> Result<()> {
        let source_ids: Vec<String> = results
            .iter()
            .map(|r| r.document.source_id.clone())
            .collect::<std::collections::HashSet<_>>()
            .into_iter()
            .collect();

        let source_repo = SourceRepository::new(self.db_pool.pool());
        let type_map = source_repo.fetch_source_type_map(&source_ids).await?;
        for result in results.iter_mut() {
            let source_type = type_map
                .get(&result.document.source_id)
                .cloned()
                .ok_or_else(|| {
                    anyhow::anyhow!(
                        "Source type not found for source_id {}",
                        result.document.source_id
                    )
                })?;
            result.source_type = Some(source_type);
        }

        Ok(())
    }

    fn prepare_document_for_response(&self, mut doc: Document) -> Document {
        doc.content_id = None;

        // Append metadata hash to URL for frontend icon resolution
        if let Some(url_str) = &doc.url {
            if doc.content_type.is_some() {
                let mut metadata_parts = Vec::new();
                if let Some(ref ct) = doc.content_type {
                    metadata_parts.push(ct.clone());
                }
                if !metadata_parts.is_empty() {
                    // Parse URL and update/replace hash fragment
                    if let Ok(mut parsed_url) = url::Url::parse(url_str) {
                        parsed_url
                            .set_fragment(Some(&format!("meta={}", metadata_parts.join(","))));
                        doc.url = Some(parsed_url.to_string());
                    } else {
                        // Fallback for unparseable URLs (shouldn't happen, but be defensive)
                        doc.url = Some(format!("{}#meta={}", url_str, metadata_parts.join(",")));
                    }
                }
            }
        }

        doc
    }

    pub async fn validate_request_identity(&self, request: &mut SearchRequest) -> Result<()> {
        request.user_email = request
            .user_email
            .take()
            .filter(|value| !value.trim().is_empty());
        request.user_id = request
            .user_id
            .take()
            .filter(|value| !value.trim().is_empty());

        if request.admin_access {
            return Ok(());
        }

        let user_repo = UserRepository::new(self.db_pool.pool());
        match (&request.user_id, &request.user_email) {
            (Some(user_id), Some(email)) => {
                let user = user_repo
                    .find_by_id(user_id.clone())
                    .await?
                    .ok_or_else(|| anyhow::anyhow!("Search user was not found"))?;
                if !user.email.eq_ignore_ascii_case(email) {
                    return Err(anyhow::anyhow!("Search user identity does not match"));
                }
            }
            (Some(user_id), None) => {
                let user = user_repo
                    .find_by_id(user_id.clone())
                    .await?
                    .ok_or_else(|| anyhow::anyhow!("Search user was not found"))?;
                request.user_email = Some(user.email);
            }
            (None, Some(email)) => {
                let user = user_repo
                    .find_by_email(email)
                    .await?
                    .ok_or_else(|| anyhow::anyhow!("Search user was not found"))?;
                request.user_id = Some(user.id);
                request.user_email = Some(user.email);
            }
            (None, None) => return Err(anyhow::anyhow!("Search user identity is required")),
        }

        Ok(())
    }

    pub async fn search(&self, request: SearchRequest) -> Result<SearchResponse> {
        let start_time = Instant::now();

        info!(
            "Searching for query: '{}', mode: {:?}",
            request.query,
            request.search_mode()
        );

        let mut request = request;
        request.document_id = request.document_id.filter(|s| !s.trim().is_empty());
        self.validate_request_identity(&mut request).await?;

        // Resolve user's group memberships for permission filtering
        let user_groups = if let Some(email) = request.user_email() {
            let group_repo = GroupRepository::new(self.db_pool.pool());
            group_repo.find_groups_for_user(email.as_str()).await?
        } else {
            vec![]
        };

        // Handle document_id filter for read_document tool
        if let Some(document_id) = &request.document_id {
            info!("Document ID filter detected: {}", document_id);
            return self
                .read_document_by_id(document_id, &request, &user_groups)
                .await;
        }

        // Parse query for structured operators (from:, in:, before:, etc.)
        let parsed = query_parser::parse(
            &request.query,
            &self.person_repo as &dyn query_parser::PersonLookup,
            &self.operator_registry,
            &request.user_configuration,
        )
        .await;
        info!("Parsed query: {:?}", parsed);
        let has_parsed_filters = !parsed.attribute_filters.is_empty()
            || !parsed.source_types.is_empty()
            || !parsed.boosted_source_types.is_empty()
            || !parsed.content_types.is_empty()
            || parsed.date_filter.is_some()
            || !parsed.person_filters.is_empty()
            || !parsed.person_boosts.is_empty();

        // Preserve the original query (with operators) for display in the response
        request
            .original_user_query
            .get_or_insert(request.query.clone());
        request.query = parsed.cleaned_query;

        // Merge parsed attribute filters
        if !parsed.attribute_filters.is_empty() {
            let filters = request.attribute_filters.get_or_insert_with(HashMap::new);
            for (key, filter) in parsed.attribute_filters {
                filters.entry(key).or_insert(filter);
            }
        }

        // Merge parsed content types
        if !parsed.content_types.is_empty() {
            let cts = request.content_types.get_or_insert_with(Vec::new);
            for ct in parsed.content_types {
                if !cts.contains(&ct) {
                    cts.push(ct);
                }
            }
        }

        // Merge parsed source types
        request.source_types = narrow_source_types(request.source_types, parsed.source_types);

        if parsed.date_filter.is_some() {
            request.date_filter = parsed.date_filter;
        }
        if !parsed.person_filters.is_empty() {
            request.person_filters = Some(parsed.person_filters);
        }

        // Generate cache key based on request parameters
        let cache_key = self.generate_cache_key(&request);

        // Try to get from cache first
        if let Ok(mut conn) = self.redis_client.get_multiplexed_async_connection().await {
            if let Ok(cached_response) = conn.get::<_, String>(&cache_key).await {
                if let Ok(response) = serde_json::from_str::<SearchResponse>(&cached_response) {
                    info!("Cache hit for request: {:?}", request);
                    return Ok(response);
                }
            }
        }

        let repo = DocumentRepository::new(self.db_pool.pool());
        let search_repo = SearchDocumentRepository::new(self.db_pool.pool());

        // Empty query is allowed ONLY if some narrowing filter will scope the
        // result set. Otherwise `filter_only_search` would scan the entire
        // corpus. Accept either parser-extracted filters (from query operators)
        // OR body-provided filters (attribute_filters, source_types, content_types)
        // that were merged into `request` above.
        let has_body_filters = request
            .attribute_filters
            .as_ref()
            .map_or(false, |m| !m.is_empty())
            || request
                .source_types
                .as_ref()
                .map_or(false, |v| !v.is_empty())
            || request
                .content_types
                .as_ref()
                .map_or(false, |v| !v.is_empty());
        if request.query.trim().is_empty() && !has_parsed_filters && !has_body_filters {
            return Err(anyhow::anyhow!("Search query cannot be empty"));
        }

        let all_sources = repo.fetch_active_sources().await?;
        let all_source_ids: Vec<String> = all_sources.iter().map(|(id, _)| id.clone()).collect();
        let filtered_source_ids: Vec<String> = if let Some(ref st) = request.source_types {
            all_sources
                .iter()
                .filter(|(_, source_type)| st.iter().any(|t| t.as_str() == source_type.as_str()))
                .map(|(id, _)| id.clone())
                .collect()
        } else {
            all_source_ids.clone()
        };

        let tantivy_query = search_repo.build_query_text(&request.query).await?;

        let search_future = async {
            let start_ts = Instant::now();
            let res = match request.search_mode() {
                SearchMode::Fulltext => {
                    self.fulltext_search(
                        &search_repo,
                        &request,
                        &filtered_source_ids,
                        &user_groups,
                        tantivy_query.as_deref(),
                        request.limit(),
                        request.offset(),
                    )
                    .await
                }
                SearchMode::Semantic => {
                    let results = self
                        .semantic_search(&request, &user_groups, request.limit(), request.offset())
                        .await?;
                    let total_count = results.len() as i64;
                    Ok((results, total_count))
                }
                SearchMode::Hybrid => {
                    self.hybrid_search(&request, &user_groups, tantivy_query.as_deref())
                        .await
                }
            };

            debug!("Search future completed in: {:?}", start_ts.elapsed());
            res
        };

        // Unfiltered facets: query + permissions only, no source_type/date/person/content filters
        let unfiltered_facets_future = async {
            if request.include_facets() {
                let start_ts = Instant::now();
                let facets = search_repo
                    .get_facet_counts(
                        &request.query,
                        tantivy_query.as_deref(),
                        &all_source_ids,
                        None,
                        None,
                        request.user_email().map(|e| e.as_str()),
                        &user_groups,
                        None,
                        None,
                    )
                    .await
                    .unwrap_or_else(|e| {
                        info!("Failed to get unfiltered facet counts: {}", e);
                        vec![]
                    });

                debug!("Unfiltered facets fetched in {:?}", start_ts.elapsed());
                facets
            } else {
                vec![]
            }
        };

        let (search_result, facets) = tokio::join!(search_future, unfiltered_facets_future);
        let (mut results, total_count) = search_result?;

        // Apply source boost for implicit source words (e.g. "standup slack")
        if !parsed.boosted_source_types.is_empty() {
            let boosted_source_ids: Vec<String> = all_sources
                .iter()
                .filter(|(_, st)| parsed.boosted_source_types.contains(st))
                .map(|(id, _)| id.clone())
                .collect();
            if !boosted_source_ids.is_empty() {
                const SOURCE_BOOST_MULTIPLIER: f32 = 1.5;
                for result in &mut results {
                    if boosted_source_ids.contains(&result.document.source_id) {
                        result.score *= SOURCE_BOOST_MULTIPLIER;
                    }
                }
            }
        }

        // Apply person boost for natural language patterns (e.g. "emails from john")
        if !parsed.person_boosts.is_empty() {
            const PERSON_BOOST_MULTIPLIER: f32 = 2.0;
            let boosts_lower: Vec<String> = parsed
                .person_boosts
                .iter()
                .map(|p| p.to_lowercase())
                .collect();
            for result in &mut results {
                if let Some(author) = result
                    .document
                    .metadata
                    .get("author")
                    .and_then(|a| a.as_str())
                {
                    let author_lower = author.to_lowercase();
                    if boosts_lower.iter().any(|p| author_lower.contains(p)) {
                        result.score *= PERSON_BOOST_MULTIPLIER;
                    }
                }
            }
        }

        // Re-sort if any boosts were applied
        if !parsed.boosted_source_types.is_empty() || !parsed.person_boosts.is_empty() {
            results.sort_by(|a, b| b.score.partial_cmp(&a.score).unwrap_or(Ordering::Equal));
        }

        self.populate_fulltext_highlights(&search_repo, &request.query, &mut results)
            .await?;

        let mut cacheable = true;
        if request.include_passages() {
            cacheable = self
                .add_best_passages(&search_repo, &request, &mut results)
                .await;
        }

        let has_more = request.offset() + request.limit() < total_count;
        let query_time = start_time.elapsed().as_millis() as u64;

        if !matches!(request.search_mode(), SearchMode::Fulltext)
            && results.iter().any(|result| result.source_type.is_none())
        {
            self.populate_source_types(&mut results).await?;
        }

        // Build active_filters from merged request state
        let active_filters = build_active_filters(&request);

        info!(
            "Search completed in {}ms, found {} results",
            query_time,
            results.len()
        );

        let response = SearchResponse {
            results,
            total_count,
            query_time_ms: query_time,
            has_more,
            query: request
                .original_user_query
                .clone()
                .unwrap_or(request.query.clone()),
            facets: if facets.is_empty() {
                None
            } else {
                Some(facets)
            },
            active_filters: if active_filters.is_empty() {
                None
            } else {
                Some(active_filters)
            },
        };

        // Cache the response for 5 minutes. A short outage must not hide the
        // passages for that long.
        if cacheable
            && let Ok(mut conn) = self.redis_client.get_multiplexed_async_connection().await
        {
            if let Ok(response_json) = serde_json::to_string(&response) {
                let _: Result<(), _> = conn.set_ex(&cache_key, response_json, 300).await;
            }
        }

        Ok(response)
    }

    async fn populate_fulltext_highlights(
        &self,
        repo: &SearchDocumentRepository,
        query: &str,
        results: &mut [SearchResult],
    ) -> Result<()> {
        if query.trim().is_empty() {
            return Ok(());
        }

        let document_ids: Vec<String> = results
            .iter()
            .filter(|result| matches!(result.match_type.as_str(), "fulltext" | "hybrid"))
            .map(|result| result.document.id.clone())
            .collect();

        if document_ids.is_empty() {
            return Ok(());
        }

        let highlights = repo.fetch_highlights(&document_ids, query).await?;
        for result in results.iter_mut() {
            if let Some(snippets) = highlights.get(&result.document.id) {
                result.highlights = snippets.clone();
            }
        }

        Ok(())
    }

    /// Adds the passage closest to the query to each keyword match.
    ///
    /// A keyword excerpt shows where the query words occur. That is often not
    /// where the answer is, and its word matching follows English rules. The
    /// embedded chunks give a passage in any language. A failure keeps the
    /// excerpts, as a failed vector search keeps the keyword results.
    ///
    /// Returns false after a failure, because the same search can find the
    /// passages later.
    async fn add_best_passages(
        &self,
        repo: &SearchDocumentRepository,
        request: &SearchRequest,
        results: &mut [SearchResult],
    ) -> bool {
        let timeout = Duration::from_millis(self.config.semantic_search_timeout_ms);
        let passages = self.find_best_passages(repo, request, results);
        match tokio::time::timeout(timeout, passages).await {
            Ok(Ok(passages)) => {
                for result in results.iter_mut() {
                    if let Some(passage) = passages.get(&result.document.id)
                        && !result.highlights.contains(passage)
                    {
                        result.highlights.push(passage.clone());
                    }
                }
                true
            }
            Ok(Err(e)) => {
                info!("Passage selection failed: {}, keeping keyword excerpts", e);
                false
            }
            Err(_) => {
                info!(
                    "Passage selection timed out after {:?}, keeping keyword excerpts",
                    timeout
                );
                false
            }
        }
    }

    async fn find_best_passages(
        &self,
        repo: &SearchDocumentRepository,
        request: &SearchRequest,
        results: &[SearchResult],
    ) -> Result<HashMap<String, String>> {
        // A document read returns content, not matches. Semantic matches
        // already carry the chunks that vector search found.
        let document_ids: Vec<String> = results
            .iter()
            .filter(|result| matches!(result.match_type.as_str(), "fulltext" | "hybrid"))
            .map(|result| result.document.id.clone())
            .collect();
        if document_ids.is_empty()
            || request.document_id.is_some()
            || request.query.trim().is_empty()
        {
            return Ok(HashMap::new());
        }

        // Embeddings are optional. Without a provider there are no chunks to choose from.
        let providers = EmbeddingProviderRepository::new(self.db_pool.pool());
        if !providers.has_active_provider().await? {
            return Ok(HashMap::new());
        }

        let query = match self.cached_query_embedding(&request.query).await {
            Some(query) => query,
            // Hybrid search has just tried to embed this query. Trying again
            // while the provider is down would double the wait.
            None if *request.search_mode() == SearchMode::Hybrid => {
                return Err(anyhow::anyhow!("vector search left no query embedding"));
            }
            None => self.generate_query_embedding(&request.query).await?,
        };
        let chunks = repo
            .find_best_chunks(&query.vector, &query.model_name, &document_ids)
            .await?;
        let content_ids = chunks
            .iter()
            .filter_map(|chunk| chunk.content_id.clone())
            .collect();
        let contents = self.content_storage.batch_get_text(content_ids).await?;

        let mut passages = HashMap::new();
        for chunk in chunks {
            let Some(content) = chunk.content_id.as_ref().and_then(|id| contents.get(id)) else {
                continue;
            };
            let passage = self.extract_chunk_from_content(
                content,
                chunk.chunk_start_offset,
                chunk.chunk_end_offset,
            );
            let passage = passage.trim();
            if !passage.is_empty() {
                passages.insert(chunk.document_id, passage.to_owned());
            }
        }
        Ok(passages)
    }

    /// Run fulltext search for a specific fetch window.
    ///
    /// `fetch_limit`/`fetch_offset` are intentionally separate from
    /// `SearchRequest::limit`/`offset`: direct fulltext search uses the request
    /// window, while hybrid search fetches from offset 0 with enough candidates
    /// to apply RRF before final pagination.
    async fn fulltext_search(
        &self,
        repo: &SearchDocumentRepository,
        request: &SearchRequest,
        source_ids: &[String],
        user_groups: &[String],
        tantivy_query: Option<&str>,
        fetch_limit: i64,
        fetch_offset: i64,
    ) -> Result<(Vec<SearchResult>, i64)> {
        let start_time = Instant::now();
        let content_types = request.content_types.as_deref();
        let attribute_filters = request.attribute_filters.as_ref();

        debug!("Running fulltext search for {}", &request.query);
        let search_hits = repo
            .search(
                &request.query,
                tantivy_query,
                source_ids,
                content_types,
                attribute_filters,
                fetch_limit,
                fetch_offset,
                request.user_email().map(|e| e.as_str()),
                user_groups,
                request.document_id.as_deref(),
                request.date_filter.as_ref(),
                request.person_filters.as_deref(),
                self.config.recency_boost_weight,
                self.config.recency_half_life_days,
            )
            .await?;
        let (search_hits, total_count) = search_hits;

        let mut results = Vec::new();

        for search_hit in search_hits {
            let doc = search_hit.document;
            debug!(
                "[FTS] Document {} [id={}] score={}",
                doc.title, doc.id, search_hit.score,
            );
            let prepared_doc = self.prepare_document_for_response(doc);

            let highlights = search_hit
                .content_snippets
                .unwrap_or_default()
                .into_iter()
                .filter(|s| !s.is_empty())
                .collect::<Vec<String>>();

            results.push(SearchResult {
                document: prepared_doc,
                score: search_hit.score as f32,
                highlights,
                match_type: "fulltext".to_string(),
                content: None,
                source_type: search_hit.source_type,
                also_in: Vec::new(),
            });
        }

        info!(
            "Fulltext search completed in {}ms",
            start_time.elapsed().as_millis()
        );
        Ok((results, total_count))
    }

    async fn semantic_search(
        &self,
        request: &SearchRequest,
        user_groups: &[String],
        limit: i64,
        offset: i64,
    ) -> Result<Vec<SearchResult>> {
        let start_time = Instant::now();
        info!("Performing semantic search for query: '{}'", request.query);

        let query_embedding = self.generate_query_embedding(&request.query).await?;

        let search_repo = SearchDocumentRepository::new(self.db_pool.pool());
        let doc_repo = DocumentRepository::new(self.db_pool.pool());

        let sources = request.source_types.as_deref();
        let content_types = request.content_types.as_deref();

        // Recency boost is applied in SQL (inside find_similar_with_filters)
        // by over-fetching candidates and re-ranking with an exponential decay
        // factor, consistent with how FTS handles recency in search_repository.
        let chunk_results = search_repo
            .find_similar_with_filters(
                query_embedding.vector,
                &query_embedding.model_name,
                sources,
                content_types,
                limit,
                offset,
                request.user_email().map(|e| e.as_str()),
                user_groups,
                request.document_id.as_deref(),
                self.config.recency_boost_weight,
                self.config.recency_half_life_days,
            )
            .await?;

        // Get unique document IDs and batch fetch documents
        let document_ids: Vec<String> = chunk_results
            .iter()
            .map(|chunk| chunk.document_id.clone())
            .collect::<std::collections::HashSet<_>>()
            .into_iter()
            .collect();

        let documents = doc_repo.find_by_ids(&document_ids).await?;
        let documents_map: HashMap<String, _> = documents
            .into_iter()
            .map(|doc| (doc.id.clone(), doc))
            .collect();

        // Group chunks by document_id to collect all matching chunks per document
        let mut document_chunks: HashMap<String, Vec<&ChunkResult>> = HashMap::new();
        for chunk_result in &chunk_results {
            document_chunks
                .entry(chunk_result.document_id.clone())
                .or_insert_with(Vec::new)
                .push(chunk_result);
        }

        let mut results = Vec::new();
        for (document_id, chunks) in document_chunks {
            if let Some(doc) = documents_map.get(&document_id) {
                // Use the highest scoring chunk as the document score.
                // similarity_score already includes the recency boost from SQL.
                let max_score = chunks
                    .iter()
                    .map(|chunk| chunk.similarity_score)
                    .fold(f32::NEG_INFINITY, f32::max);

                // Fetch document content and extract chunk text using offsets
                let mut chunk_highlights: Vec<(f32, String)> = Vec::new();
                if let Some(content_id) = &doc.content_id {
                    if let Ok(content) = self.content_storage.get_text(content_id).await {
                        for chunk in chunks {
                            let chunk_text = self.extract_chunk_from_content(
                                &content,
                                chunk.chunk_start_offset,
                                chunk.chunk_end_offset,
                            );
                            chunk_highlights
                                .push((chunk.similarity_score, chunk_text.trim().to_string()));
                        }
                    }
                }

                // Sort by similarity score (highest first)
                chunk_highlights.sort_by(|a, b| b.0.partial_cmp(&a.0).unwrap_or(Ordering::Equal));

                // Extract just the snippets in sorted order, limited to top 5
                let all_highlights: Vec<String> = chunk_highlights
                    .into_iter()
                    .take(5)
                    .map(|(_, snippet)| snippet)
                    .collect();

                let prepared_doc = self.prepare_document_for_response(doc.clone());
                results.push(SearchResult {
                    document: prepared_doc,
                    score: max_score,
                    highlights: all_highlights,
                    match_type: "semantic".to_string(),
                    content: None,
                    source_type: None,
                    also_in: Vec::new(),
                });
            }
        }

        // Sort results by score in descending order
        results.sort_by(rank_order);

        info!(
            "Semantic search completed in {}ms",
            start_time.elapsed().as_millis()
        );
        Ok(results)
    }

    fn extract_chunk_from_content(
        &self,
        content: &str,
        start_offset: i32,
        end_offset: i32,
    ) -> String {
        // Offsets are character offsets into the stored content (see the
        // chunking pipeline); safe_str_slice clamps out-of-range ranges.
        if start_offset < 0 || end_offset < 0 || start_offset >= end_offset {
            return String::new();
        }

        safe_str_slice(content, start_offset as usize, end_offset as usize).to_string()
    }

    /// Read a specific document by ID, returning full content for small documents
    /// or relevant chunks for large documents
    async fn read_document_by_id(
        &self,
        document_id: &str,
        request: &SearchRequest,
        user_groups: &[String],
    ) -> Result<SearchResponse> {
        let start_time = Instant::now();
        info!("Reading document by ID: {}", document_id);

        let doc_repo = DocumentRepository::new(self.db_pool.pool());
        let doc = doc_repo
            .find_by_id(document_id)
            .await?
            .ok_or_else(|| anyhow::anyhow!("Document not found: {}", document_id))?;

        // Full-content and line-range reads return stored text directly, bypassing the
        // permission-filtered search queries, so access must be checked up front.
        // Inaccessible documents are reported as missing to avoid leaking their existence.
        if let Some(email) = request.user_email() {
            let accessible = doc_repo
                .filter_accessible_titles(std::slice::from_ref(&doc.id), email, user_groups)
                .await?;
            if accessible.is_empty() {
                return Err(anyhow::anyhow!("Document not found: {}", document_id));
            }
        }

        // Get actual content size (extracted text, not original file)
        let mut results = if let Some(content_id) = &doc.content_id {
            match self.content_storage.get_text(content_id).await {
                Ok(content) => {
                    let content_size = content.len();
                    if content_size < Self::CONTENT_SIZE_THRESHOLD {
                        // Small document: return full content
                        info!(
                            "Document content is small ({}B), returning full content",
                            content_size
                        );
                        vec![SearchResult {
                            document: self.prepare_document_for_response(doc.clone()),
                            score: 1.0,
                            highlights: vec![content],
                            match_type: "full_content".to_string(),
                            content: None,
                            source_type: None,
                            also_in: Vec::new(),
                        }]
                    } else {
                        // Check if specific line range is requested
                        match (
                            request.document_content_start_line,
                            request.document_content_end_line,
                        ) {
                            (Some(start_line), Some(end_line)) => {
                                debug!(
                                    "Start ({}) and end ({}) line numbers are specified, returning these specific lines.",
                                    start_line, end_line
                                );

                                // Validate line numbers (1-indexed from user perspective)
                                if start_line < 1 || end_line < start_line {
                                    return Err(anyhow::anyhow!(
                                        "Invalid line range: start={}, end={}",
                                        start_line,
                                        end_line
                                    ));
                                }

                                let mut selected_lines = Vec::new();
                                let start_idx = start_line as usize;
                                let end_idx = end_line as usize;

                                for (line_num, line) in content.lines().enumerate() {
                                    let current_line = line_num + 1; // Convert to 1-indexed

                                    if current_line >= start_idx && current_line <= end_idx {
                                        // Prefix each line with its line number
                                        selected_lines.push(format!("{} | {}", current_line, line));
                                    }

                                    // Stop iteration once we've passed the end line
                                    if current_line > end_idx {
                                        break;
                                    }
                                }

                                if selected_lines.is_empty() {
                                    return Err(anyhow::anyhow!(
                                        "Line range {}-{} is out of bounds for document",
                                        start_line,
                                        end_line
                                    ));
                                }

                                let selected_content = selected_lines.join("\n");

                                info!(
                                    "Returning lines {}-{} from document ({} lines, {}B)",
                                    start_line,
                                    start_line + (selected_lines.len() as u32) - 1,
                                    selected_lines.len(),
                                    selected_content.len()
                                );

                                vec![SearchResult {
                                    document: self.prepare_document_for_response(doc.clone()),
                                    score: 1.0,
                                    highlights: vec![selected_content],
                                    match_type: "line_range".to_string(),
                                    content: None,
                                    source_type: None,
                                    also_in: Vec::new(),
                                }]
                            }
                            _ => {
                                info!(
                                    "Document content is large ({}B), using chunk-based retrieval",
                                    content_size
                                );
                                self.read_document_chunks(document_id, &doc, request)
                                    .await?
                            }
                        }
                    }
                }
                Err(e) => {
                    info!(
                        "Failed to read document content: {}, falling back to chunk retrieval",
                        e
                    );
                    self.read_document_chunks(document_id, &doc, request)
                        .await?
                }
            }
        } else {
            info!("No content_id available for document");
            vec![]
        };

        self.populate_source_types(&mut results).await?;

        let total_count = results.len() as i64;
        let query_time = start_time.elapsed().as_millis() as u64;

        info!(
            "Read document completed in {}ms, returned {} chunks",
            query_time,
            results.len()
        );

        Ok(SearchResponse {
            results,
            total_count,
            query_time_ms: query_time,
            has_more: false,
            query: request.query.clone(),
            facets: None,
            active_filters: None,
        })
    }

    /// Read document chunks, optionally filtered by query for semantic search
    async fn read_document_chunks(
        &self,
        document_id: &str,
        doc: &shared::models::Document,
        request: &SearchRequest,
    ) -> Result<Vec<SearchResult>> {
        let user_groups = if let Some(email) = request.user_email() {
            let group_repo = GroupRepository::new(self.db_pool.pool());
            group_repo.find_groups_for_user(email.as_str()).await?
        } else {
            vec![]
        };

        let results = if !request.query.trim().is_empty() {
            // Query provided: do hybrid search within document
            info!("Query provided, hybrid search within document");
            let search_repo = SearchDocumentRepository::new(self.db_pool.pool());
            let tantivy_query = search_repo.build_query_text(&request.query).await?;
            let (results, _total_count) = self
                .hybrid_search(request, &user_groups, tantivy_query.as_deref())
                .await?;
            results
        } else {
            info!(
                "No query provided, returning first 500 lines from document ID {}",
                document_id
            );
            if let Some(content_id) = &doc.content_id {
                let content = self.content_storage.get_text(content_id).await?;

                // Take first 500 lines and prefix with line numbers
                let prefixed_content: String = content
                    .lines()
                    .take(500)
                    .enumerate()
                    .map(|(idx, line)| format!("{} | {}", idx + 1, line))
                    .collect::<Vec<_>>()
                    .join("\n");

                // Apply character limit after line prefixing
                let truncated: String = prefixed_content
                    .chars()
                    .take(Self::CONTENT_SIZE_THRESHOLD)
                    .collect();

                vec![SearchResult {
                    document: doc.clone(),
                    score: 1.0,
                    highlights: vec![truncated],
                    match_type: "fulltext".to_string(),
                    content: None,
                    source_type: None,
                    also_in: Vec::new(),
                }]
            } else {
                error!(
                    "Content ID not found for document ID [{}], content ID [{:?}]",
                    document_id, doc.content_id
                );
                vec![]
            }
        };

        Ok(results)
    }

    fn query_embedding_cache_key(query: &str) -> String {
        let mut hasher = DefaultHasher::new();
        query.hash(&mut hasher);
        format!("query_embedding:{:x}", hasher.finish())
    }

    /// One search can need the query vector twice: to find documents and to
    /// choose their passages. The AI summary of the same query needs it again.
    async fn cached_query_embedding(&self, query: &str) -> Option<QueryEmbedding> {
        let mut conn = self
            .redis_client
            .get_multiplexed_async_connection()
            .await
            .ok()?;
        let cached: String = conn
            .get(Self::query_embedding_cache_key(query))
            .await
            .ok()?;
        serde_json::from_str(&cached).ok()
    }

    async fn generate_query_embedding(&self, query: &str) -> Result<QueryEmbedding> {
        if let Some(embedding) = self.cached_query_embedding(query).await {
            return Ok(embedding);
        }

        debug!("Generating query embeddings for query '{}'", query);
        let embeddings = self
            .ai_client
            .generate_embeddings_with_options(
                vec![query.to_string()],
                Some("query".to_string()),
                None,
                Some("none".to_string()),
                Some("high".to_string()), // High priority for search queries
            )
            .await?;
        let Some(TextEmbedding {
            chunk_embeddings,
            model_name,
            ..
        }) = embeddings.into_iter().next()
        else {
            return Err(anyhow::anyhow!("Failed to generate embedding for query"));
        };
        let Some(vector) = chunk_embeddings.into_iter().next() else {
            return Err(anyhow::anyhow!("Failed to generate embedding for query"));
        };
        let embedding = QueryEmbedding { vector, model_name };
        if let Ok(mut conn) = self.redis_client.get_multiplexed_async_connection().await
            && let Ok(cached) = serde_json::to_string(&embedding)
        {
            let key = Self::query_embedding_cache_key(query);
            let _: Result<(), _> = conn.set_ex(key, cached, QUERY_EMBEDDING_TTL_SECS).await;
        }
        Ok(embedding)
    }

    /// Get semantic search results enhanced with expanded context for RAG
    async fn get_enhanced_semantic_results_for_rag(
        &self,
        request: &SearchRequest,
        user_groups: &[String],
    ) -> Result<Vec<SearchResult>> {
        let start_time = Instant::now();
        info!(
            "Generating enhanced semantic search results for RAG query: '{}'",
            request.query
        );

        let query_embedding = self.generate_query_embedding(&request.query).await?;
        let search_repo = SearchDocumentRepository::new(self.db_pool.pool());
        let embedding_repo = EmbeddingRepository::new(self.db_pool.pool());
        let doc_repo = DocumentRepository::new(self.db_pool.pool());

        let sources = request.source_types.as_deref();
        let content_types = request.content_types.as_deref();

        // Recency boost is applied in SQL (see find_similar_with_filters).
        let chunk_results = search_repo
            .find_similar_with_filters(
                query_embedding.vector,
                &query_embedding.model_name,
                sources,
                content_types,
                request.limit(),
                request.offset(),
                request.user_email().map(|e| e.as_str()),
                user_groups,
                None,
                self.config.recency_boost_weight,
                self.config.recency_half_life_days,
            )
            .await?;

        // Group chunks by document_id
        let mut document_chunks: HashMap<String, Vec<&ChunkResult>> = HashMap::new();
        for chunk_result in &chunk_results {
            document_chunks
                .entry(chunk_result.document_id.clone())
                .or_insert_with(Vec::new)
                .push(chunk_result);
        }

        // Get documents
        let document_ids: Vec<String> = document_chunks.keys().cloned().collect();
        let documents = doc_repo.find_by_ids(&document_ids).await?;
        let documents_map: HashMap<String, _> = documents
            .into_iter()
            .map(|doc| (doc.id.clone(), doc))
            .collect();

        let mut results = Vec::new();

        for (document_id, chunks) in document_chunks {
            if let Some(doc) = documents_map.get(&document_id) {
                let max_score = chunks
                    .iter()
                    .map(|chunk| chunk.similarity_score)
                    .fold(f32::NEG_INFINITY, f32::max);

                // Extract chunk indices for this document
                let chunk_indices: Vec<i32> = chunks.iter().map(|c| c.chunk_index).collect();

                // Fetch expanded context using surrounding chunks
                let expanded_chunks = embedding_repo
                    .find_surrounding_chunks_for_document(
                        &document_id,
                        &chunk_indices,
                        self.config.rag_context_window,
                        &query_embedding.model_name,
                    )
                    .await?;

                // Combine expanded chunks into continuous text
                let expanded_context = if let Some(content_id) = &doc.content_id {
                    if let Ok(content) = self.content_storage.get_text(content_id).await {
                        let mut chunk_texts = Vec::new();
                        for chunk in &expanded_chunks {
                            let chunk_text = self.extract_chunk_from_content(
                                &content,
                                chunk.chunk_start_offset,
                                chunk.chunk_end_offset,
                            );
                            if !chunk_text.trim().is_empty() {
                                chunk_texts.push(chunk_text.trim().to_string());
                            }
                        }
                        chunk_texts.join(" ")
                    } else {
                        String::new()
                    }
                } else {
                    String::new()
                };

                let prepared_doc = self.prepare_document_for_response(doc.clone());
                results.push(SearchResult {
                    document: prepared_doc,
                    score: max_score,
                    highlights: if expanded_context.trim().is_empty() {
                        vec![]
                    } else {
                        vec![expanded_context]
                    },
                    match_type: "semantic".to_string(),
                    content: None,
                    source_type: None,
                    also_in: Vec::new(),
                });
            }
        }

        // Sort results by score in descending order
        results.sort_by(|a, b| b.score.partial_cmp(&a.score).unwrap_or(Ordering::Equal));

        info!(
            "Enhanced semantic search for RAG completed in {}ms",
            start_time.elapsed().as_millis()
        );
        Ok(results)
    }

    async fn hybrid_search(
        &self,
        request: &SearchRequest,
        user_groups: &[String],
        tantivy_query: Option<&str>,
    ) -> Result<(Vec<SearchResult>, i64)> {
        info!("Performing hybrid search for query: '{}'", request.query);
        let start_time = Instant::now();

        let doc_repo = DocumentRepository::new(self.db_pool.pool());
        let search_repo = SearchDocumentRepository::new(self.db_pool.pool());
        let source_ids = doc_repo
            .fetch_active_source_ids(request.source_types.as_deref())
            .await?;
        let candidate_limit = request.offset() + request.limit();
        let fts_future = self.fulltext_search(
            &search_repo,
            request,
            &source_ids,
            user_groups,
            tantivy_query,
            candidate_limit,
            0,
        );

        let embedding_providers = EmbeddingProviderRepository::new(self.db_pool.pool());
        let semantic_search = async {
            // Embeddings are optional, so without a provider this is a keyword search.
            if !embedding_providers.has_active_provider().await? {
                return Ok(vec![]);
            }
            self.semantic_search(request, user_groups, candidate_limit, 0)
                .await
        };

        // Apply timeout to semantic search
        let semantic_future = tokio::time::timeout(
            Duration::from_millis(self.config.semantic_search_timeout_ms),
            semantic_search,
        );

        let (fts_results, semantic_results) = tokio::join!(fts_future, semantic_future);
        let (fts_results, fts_total_count) = fts_results?;

        // Handle semantic search timeout gracefully
        let semantic_results = match semantic_results {
            Ok(Ok(results)) => results,
            Ok(Err(e)) => {
                info!("Semantic search failed: {}, falling back to FTS only", e);
                vec![]
            }
            Err(_) => {
                info!(
                    "Semantic search timed out after {}ms, falling back to FTS only",
                    self.config.semantic_search_timeout_ms
                );
                vec![]
            }
        };
        info!("Retrieved {} results from FTS", fts_results.len());
        info!(
            "Retrieved {} results from semantic search",
            semantic_results.len()
        );

        // Reciprocal Rank Fusion: score by rank position, not raw scores
        let k = self.config.rrf_k;
        let mut combined_results: HashMap<String, SearchResult> = HashMap::new();
        let mut rrf_scores: HashMap<String, f32> = HashMap::new();

        for (rank, result) in fts_results.into_iter().enumerate() {
            let doc_id = result.document.id.clone();
            let rrf_contrib = 1.0 / (k + (rank + 1) as f32);
            debug!(
                "FTS result document {} [id={}], rank={}, rrf_contrib={:.6}",
                result.document.title,
                doc_id,
                rank + 1,
                rrf_contrib
            );
            *rrf_scores.entry(doc_id.clone()).or_insert(0.0) += rrf_contrib;
            let prepared_doc = self.prepare_document_for_response(result.document);
            combined_results.insert(
                doc_id,
                SearchResult {
                    document: prepared_doc,
                    score: 0.0,
                    highlights: result.highlights,
                    match_type: "fulltext".to_string(),
                    content: result.content,
                    source_type: result.source_type,
                    also_in: Vec::new(),
                },
            );
        }

        for (rank, result) in semantic_results.into_iter().enumerate() {
            let doc_id = result.document.id.clone();
            let rrf_contrib = 1.0 / (k + (rank + 1) as f32);
            debug!(
                "Semantic result document {} [id={}], rank={}, rrf_contrib={:.6}",
                result.document.title,
                doc_id,
                rank + 1,
                rrf_contrib
            );
            *rrf_scores.entry(doc_id.clone()).or_insert(0.0) += rrf_contrib;
            combined_results
                .entry(doc_id)
                .and_modify(|existing| {
                    existing.match_type = "hybrid".to_string();
                })
                .or_insert_with(|| {
                    let prepared_doc = self.prepare_document_for_response(result.document);
                    SearchResult {
                        document: prepared_doc,
                        score: 0.0,
                        highlights: result.highlights,
                        match_type: "semantic".to_string(),
                        content: result.content,
                        source_type: None,
                        also_in: Vec::new(),
                    }
                });
        }

        // Apply RRF scores and sort
        let mut final_results: Vec<SearchResult> = combined_results
            .into_iter()
            .map(|(doc_id, mut result)| {
                result.score = rrf_scores[&doc_id];
                result
            })
            .collect();
        final_results.sort_by(rank_order);
        self.populate_source_types(&mut final_results).await?;
        final_results = Self::deduplicate_ranked_results_by_external_id(final_results);

        final_results = final_results
            .into_iter()
            .skip(request.offset() as usize)
            .take(request.limit() as usize)
            .collect();

        info!(
            "Hybrid search completed in {}ms",
            start_time.elapsed().as_millis()
        );
        Ok((final_results, fts_total_count))
    }

    /// Collapse an already-ranked result list by the same generic dedupe key
    /// used by SQL search: `(source_type, external_id)`. Hybrid search needs
    /// this final pass because FTS and semantic search dedupe independently and
    /// can choose different physical rows for the same logical document.
    fn deduplicate_ranked_results_by_external_id(results: Vec<SearchResult>) -> Vec<SearchResult> {
        let mut seen = std::collections::HashSet::new();
        results
            .into_iter()
            .filter(|result| {
                let source_type = result
                    .source_type
                    .as_ref()
                    .expect("source_type is populated before hybrid dedupe");
                seen.insert((source_type.clone(), result.document.external_id.clone()))
            })
            .collect()
    }

    fn generate_cache_key(&self, request: &SearchRequest) -> String {
        let mut hasher = DefaultHasher::new();
        request.query.hash(&mut hasher);
        request.search_mode().hash(&mut hasher);
        request.limit().hash(&mut hasher);
        request.offset().hash(&mut hasher);

        if let Some(sources) = &request.source_types {
            for source in sources {
                source.hash(&mut hasher);
            }
        }

        if let Some(content_types) = &request.content_types {
            for ct in content_types {
                ct.hash(&mut hasher);
            }
        }

        request.include_facets().hash(&mut hasher);
        request.include_passages().hash(&mut hasher);

        if let Some(attribute_filters) = &request.attribute_filters {
            let json = serde_json::to_string(attribute_filters).unwrap_or_default();
            json.hash(&mut hasher);
        }

        if let Some(user_email) = &request.user_email {
            user_email.hash(&mut hasher);
        }

        if let Some(date_filter) = &request.date_filter {
            if let Some(after) = &date_filter.after {
                after.unix_timestamp().hash(&mut hasher);
            }
            if let Some(before) = &date_filter.before {
                before.unix_timestamp().hash(&mut hasher);
            }
        }

        if let Some(person_filters) = &request.person_filters {
            for person in person_filters {
                person.hash(&mut hasher);
            }
        }

        format!("search:{:x}", hasher.finish())
    }

    /// Store search history for a user in Redis
    pub async fn store_search_history(&self, user_id: &str, query: &str) -> Result<()> {
        let trimmed_query = query.trim();
        if trimmed_query.is_empty() {
            return Ok(());
        }

        let key = format!("search_history:{}", user_id);
        let mut conn = self.redis_client.get_multiplexed_async_connection().await?;

        // Get all existing searches
        let existing_searches: Vec<String> = conn.lrange(&key, 0, -1).await.unwrap_or_default();

        // Remove any existing occurrence of this query
        let mut deduped_searches: Vec<String> = existing_searches
            .into_iter()
            .filter(|s| s != trimmed_query)
            .collect();

        // Add the new query at the beginning
        deduped_searches.insert(0, trimmed_query.to_string());

        // Keep only the latest 5
        deduped_searches.truncate(5);

        // Clear the list and repopulate with deduplicated searches
        let _: () = conn.del(&key).await?;
        if !deduped_searches.is_empty() {
            for search in deduped_searches.iter() {
                let _: () = conn.rpush(&key, search).await?;
            }

            // Set TTL to 30 days for the search history
            let _: () = conn.expire(&key, 30 * 24 * 60 * 60).await?;
        }

        debug!(
            "Stored search query '{}' for user {}",
            trimmed_query, user_id
        );

        Ok(())
    }

    /// Get recent searches for a user from Redis
    pub async fn get_recent_searches(&self, user_id: &str) -> Result<RecentSearchesResponse> {
        let key = format!("search_history:{}", user_id);
        let mut conn = self.redis_client.get_multiplexed_async_connection().await?;

        // Get all searches (up to 5 as we maintain that limit)
        let searches: Vec<String> = conn.lrange(&key, 0, -1).await.unwrap_or_default();

        debug!(
            "Retrieved {} recent searches for user {}",
            searches.len(),
            user_id
        );

        Ok(RecentSearchesResponse { searches })
    }

    /// Generate RAG context from search request using chunk-based approach with expanded context
    pub async fn get_rag_context(&self, request: &SearchRequest) -> Result<Vec<SearchResult>> {
        info!("Generating RAG context for query: '{}'", request.query);
        let mut request = request.clone();
        self.validate_request_identity(&mut request).await?;

        let user_groups = if let Some(email) = request.user_email() {
            let group_repo = GroupRepository::new(self.db_pool.pool());
            group_repo.find_groups_for_user(email.as_str()).await?
        } else {
            vec![]
        };

        let doc_repo = DocumentRepository::new(self.db_pool.pool());
        let search_repo = SearchDocumentRepository::new(self.db_pool.pool());
        let source_ids = doc_repo
            .fetch_active_source_ids(request.source_types.as_deref())
            .await?;
        let tantivy_query = search_repo.build_query_text(&request.query).await?;
        let (fts_results, _fts_total_count) = self
            .fulltext_search(
                &search_repo,
                &request,
                &source_ids,
                &user_groups,
                tantivy_query.as_deref(),
                request.limit(),
                request.offset(),
            )
            .await?;

        // Get semantic search results enhanced with expanded context for RAG
        let semantic_results = self
            .get_enhanced_semantic_results_for_rag(&request, &user_groups)
            .await?;

        // Combine semantic and fulltext context
        let mut combined_results = Vec::new();

        // Add enhanced semantic search results
        for semantic_result in semantic_results {
            combined_results.push(semantic_result);
        }

        // Add context around fulltext matches
        for fts_result in fts_results.into_iter().take(5) {
            // For fulltext matches, we already have highlights generated
            combined_results.push(fts_result);
        }

        // Sort by score and take top results
        combined_results.sort_by(|a, b| b.score.partial_cmp(&a.score).unwrap_or(Ordering::Equal));
        combined_results.truncate(10);

        info!(
            "Generated RAG context with {} chunks",
            combined_results.len()
        );
        Ok(combined_results)
    }

    /// Generate cache key for AI answers based on query and timezone-sensitive context.
    pub fn generate_ai_cache_key(&self, request: &SearchRequest) -> String {
        let mut hasher = DefaultHasher::new();
        request.query.trim().to_lowercase().hash(&mut hasher);
        request.user_configuration.hash(&mut hasher);
        format!("ai_answer:{:x}", hasher.finish())
    }

    /// Build RAG prompt with context chunks and citation instructions
    pub fn build_rag_prompt(&self, query: &str, context: &[SearchResult]) -> String {
        let mut prompt = String::new();

        prompt.push_str("You are Omni - an AI assistant that assists users with their queries. ");
        prompt.push_str(
            "Please provide a response to the user's question/instruction using the information from the provided context. ",
        );
        prompt.push_str(
            "When referencing information, cite it using the format [<Document Title>](<Document URL>). Return your response in markdown format. Only reference documents provided as context below, do not cite anything else. ",
        );

        prompt.push_str("Context Information:\n");
        for (i, result) in context.iter().enumerate() {
            prompt.push_str(&format!(
                "Context {}: \nTitle: \"{}\"\nURL: {}\nMatch Type: {}\n",
                i + 1,
                result.document.title,
                result.document.url.as_deref().unwrap_or("<unknown>"),
                result.match_type,
            ));

            match result.match_type.as_str() {
                "semantic" => {
                    // For semantic chunks, use the highlights if available
                    if !result.highlights.is_empty() {
                        prompt.push_str(&format!("Content: {}\n", result.highlights[0]));
                    }
                }
                "fulltext" => {
                    // For fulltext matches, use the highlights which contain context around matches
                    if !result.highlights.is_empty() {
                        prompt.push_str(&format!("Relevant excerpt: {}\n", result.highlights[0]));
                    }
                }
                _ => {
                    if let Some(_content_id) = &result.document.content_id {
                        if !result.highlights.is_empty() {
                            prompt.push_str(&format!("Content: {}\n", result.highlights[0]));
                        }
                    }
                }
            }
            prompt.push_str("\n");
        }

        prompt.push_str(&format!("Question: {}\n\n", query));

        prompt
    }
}

fn build_active_filters(request: &SearchRequest) -> Vec<Facet> {
    let mut filters = Vec::new();

    if let Some(ref source_types) = request.source_types {
        if !source_types.is_empty() {
            filters.push(Facet {
                name: "source_type".to_string(),
                values: source_types
                    .iter()
                    .map(|st| FacetValue {
                        value: st.clone(),
                        count: None,
                    })
                    .collect(),
            });
        }
    }

    if let Some(ref date_filter) = request.date_filter {
        let mut values = Vec::new();
        if let Some(after) = date_filter.after {
            values.push(FacetValue {
                value: format!("after:{}", after.date()),
                count: None,
            });
        }
        if let Some(before) = date_filter.before {
            values.push(FacetValue {
                value: format!("before:{}", before.date()),
                count: None,
            });
        }
        if !values.is_empty() {
            filters.push(Facet {
                name: "date_filter".to_string(),
                values,
            });
        }
    }

    if let Some(ref person_filters) = request.person_filters {
        if !person_filters.is_empty() {
            filters.push(Facet {
                name: "person_filter".to_string(),
                values: person_filters
                    .iter()
                    .map(|p| FacetValue {
                        value: p.clone(),
                        count: None,
                    })
                    .collect(),
            });
        }
    }

    if let Some(ref content_types) = request.content_types {
        if !content_types.is_empty() {
            filters.push(Facet {
                name: "content_type".to_string(),
                values: content_types
                    .iter()
                    .map(|ct| FacetValue {
                        value: ct.clone(),
                        count: None,
                    })
                    .collect(),
            });
        }
    }

    if let Some(ref attribute_filters) = request.attribute_filters {
        for (key, filter) in attribute_filters {
            let value = serde_json::to_string(filter).unwrap_or_default();
            filters.push(Facet {
                name: format!("attribute:{}", key),
                values: vec![FacetValue { value, count: None }],
            });
        }
    }

    filters
}

#[cfg(test)]
mod narrow_source_types_tests {
    use super::narrow_source_types;

    fn types(names: &[&str]) -> Vec<String> {
        names.iter().map(|name| name.to_string()).collect()
    }

    #[test]
    fn query_text_narrows_but_never_widens() {
        for (requested, parsed, expected) in [
            (None, vec!["slack"], vec!["slack"]),
            (Some(vec![]), vec!["slack"], vec!["slack"]),
            (Some(vec!["gmail"]), vec![], vec!["gmail"]),
            (Some(vec!["gmail"]), vec!["slack"], vec!["gmail"]),
            (
                Some(vec!["gmail", "slack"]),
                vec!["slack", "jira"],
                vec!["slack"],
            ),
        ] {
            assert_eq!(
                narrow_source_types(requested.map(|r| types(&r)), types(&parsed)),
                Some(types(&expected))
            );
        }
        assert_eq!(narrow_source_types(None, vec![]), None);
    }
}
