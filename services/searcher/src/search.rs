use crate::models::{
    RecentSearchesResponse, SearchMode, SearchRequest, SearchResponse, SearchResult,
};
use crate::operator_registry::OperatorRegistry;
use crate::query_parser;
use crate::search_repository::{LEXICAL_WINDOW, SearchDocumentRepository, SearchHit};
use anyhow::Result;
use redis::{AsyncCommands, Client as RedisClient};
use shared::clients::ai::TextEmbedding;
use shared::db::DocumentAccess;
use shared::db::repositories::{
    DocumentRepository, EmbeddingProviderRepository, EmbeddingRepository, GroupRepository,
    PersonRepository, SourceRepository,
};
use shared::models::{Document, Facet, FacetValue};
use shared::utils::safe_str_slice;
use shared::{
    AIClient, DatabasePool, ObjectStorage, Repository, SearcherConfig, StorageFactory,
    UserRepository,
};
use std::collections::hash_map::DefaultHasher;
use std::collections::{BTreeMap, HashMap, HashSet};
use std::hash::{Hash, Hasher};
use std::sync::Arc;
use std::time::{Duration, Instant};
use tracing::{debug, error, info};

// Keep the vector ranking independent of the page size. Limit the work for
// common queries even when the lexical candidate set is much larger.
const SEMANTIC_WINDOW: i64 = 100;

fn semantic_window(request: &SearchRequest) -> i64 {
    // The agent tool asks for a single page without facets. Fetching the
    // entire interactive window can exhaust its semantic timeout.
    if request.is_generated_query == Some(true)
        && *request.search_mode() == SearchMode::Hybrid
        && request.offset() == 0
        && !request.include_facets()
    {
        return request.limit();
    }
    SEMANTIC_WINDOW
}

struct Passage {
    index: i32,
    start: i32,
    end: i32,
}

struct SemanticContext {
    model_name: String,
    passages: HashMap<String, Vec<Passage>>,
}

struct RankedHit {
    hit: SearchHit,
    match_type: &'static str,
}

struct SearchPage {
    results: Vec<SearchResult>,
    total_count: i64,
    cacheable: bool,
}

/// Reciprocal rank fusion combines rank positions, not raw scores.
fn fuse_rankings(fulltext: Vec<SearchHit>, semantic: Vec<SearchHit>, k: f32) -> Vec<RankedHit> {
    let mut ranked = HashMap::new();
    for (rank, mut hit) in fulltext.into_iter().enumerate() {
        hit.score = 1.0 / (k + (rank + 1) as f32);
        ranked.insert(
            hit.id.clone(),
            RankedHit {
                hit,
                match_type: "fulltext",
            },
        );
    }
    for (rank, mut hit) in semantic.into_iter().enumerate() {
        hit.score = 1.0 / (k + (rank + 1) as f32);
        if let Some(existing) = ranked.get_mut(&hit.id) {
            existing.hit.score += hit.score;
            existing.match_type = "hybrid";
        } else {
            ranked.insert(
                hit.id.clone(),
                RankedHit {
                    hit,
                    match_type: "semantic",
                },
            );
        }
    }

    // Highest score first. Ties break on document id so the order, and therefore
    // pagination, doesn't depend on HashMap iteration order.
    let mut results: Vec<_> = ranked.into_values().collect();
    results.sort_by(|a, b| {
        b.hit
            .score
            .total_cmp(&a.hit.score)
            .then_with(|| a.hit.id.cmp(&b.hit.id))
    });

    // FTS and semantic search can choose different physical rows for the
    // same logical document. Collapse them using the SQL deduplication key.
    let mut seen = HashSet::new();
    results.retain(|r| seen.insert((r.hit.source_type.clone(), r.hit.external_id.clone())));
    results
}

fn apply_boosts(ranked: &mut [RankedHit], request: &SearchRequest) {
    for result in ranked.iter_mut() {
        // Implicit source words (e.g. "standup slack").
        if request
            .boosted_source_types
            .contains(&result.hit.source_type)
        {
            result.hit.score *= 1.5;
        }
        // Natural language person patterns (e.g. "emails from john").
        if !request.person_boosts.is_empty()
            && let Some(author) = &result.hit.author
            && author
                .to_lowercase()
                .split(|c: char| !c.is_alphanumeric() && c != '_')
                .any(|word| request.person_boosts.iter().any(|name| word == name))
        {
            result.hit.score *= 2.0;
        }
    }
    // Preserve the deterministic retrieval order for equal boosted scores.
    ranked.sort_by(|a, b| b.hit.score.total_cmp(&a.hit.score));
}

/// A query vector and the embedding model that produced it.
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

/// Whether every saved result is still there, in an active source, and readable for this request.
async fn still_current(
    repo: &DocumentRepository,
    active_sources: &[(String, String)],
    request: &SearchRequest,
    results: &[SearchResult],
) -> Result<bool> {
    let in_active_source = |result: &SearchResult| {
        active_sources
            .iter()
            .any(|(id, _)| *id == result.document.source_id)
    };
    if !results.iter().all(in_active_source) {
        return Ok(false);
    }
    let ids: HashSet<String> = results
        .iter()
        .map(|result| result.document.id.clone())
        .collect();
    let ids: Vec<String> = ids.into_iter().collect();
    let readable = repo
        .find_readable_by_ids(&ids, request.document_access())
        .await?;
    Ok(readable.len() == ids.len())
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
        self.search_internal(request, false).await
    }

    async fn search_internal(
        &self,
        request: SearchRequest,
        expand_context: bool,
    ) -> Result<SearchResponse> {
        let start_time = Instant::now();

        info!(
            "Searching for query: '{}', mode: {:?}",
            request.query,
            request.search_mode()
        );

        let mut request = request;
        request.document_id = request.document_id.filter(|s| !s.trim().is_empty());
        self.validate_request_identity(&mut request).await?;

        // Results depend on the user's groups, so they're part of the cache key.
        let user_groups = if let Some(email) = request.user_email() {
            let group_repo = GroupRepository::new(self.db_pool.pool());
            group_repo.find_groups_for_user(email.as_str()).await?
        } else {
            vec![]
        };

        // Handle document_id filter for read_document tool
        if let Some(document_id) = &request.document_id {
            info!("Document ID filter detected: {}", document_id);
            return self.read_document_by_id(document_id, &request).await;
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
            || !parsed.content_types.is_empty()
            || parsed.date_filter.is_some()
            || !parsed.person_filters.is_empty();

        // Preserve the original query (with operators) for display in the response
        request
            .original_user_query
            .get_or_insert(request.query.clone());
        request.query = parsed.cleaned_query;
        request.boosted_source_types = parsed.boosted_source_types;
        request.person_boosts = parsed
            .person_boosts
            .into_iter()
            .map(|name| name.to_lowercase())
            .collect();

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
        let cache_key = Self::generate_cache_key(&request, &user_groups)?;

        let repo = DocumentRepository::new(self.db_pool.pool());
        let all_sources = repo.fetch_active_sources().await?;

        // Summaries expand matching passages and need fresh document context.
        if !expand_context
            && let Ok(mut conn) = self.redis_client.get_multiplexed_async_connection().await
        {
            if let Ok(cached_response) = conn.get::<_, String>(&cache_key).await {
                if let Ok(response) = serde_json::from_str::<SearchResponse>(&cached_response) {
                    // Searching again, rather than dropping results, keeps the counts and pages right.
                    if still_current(&repo, &all_sources, &request, &response.results).await? {
                        info!("Cache hit for request: {:?}", request);
                        return Ok(response);
                    }
                }
            }
        }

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

        let all_source_ids: Vec<String> = all_sources.iter().map(|(id, _)| id.clone()).collect();
        let filtered_source_ids: Vec<String> = if let Some(st) = request
            .source_types
            .as_ref()
            .filter(|types| !types.is_empty())
        {
            all_sources
                .iter()
                .filter(|(_, source_type)| st.iter().any(|t| t.as_str() == source_type.as_str()))
                .map(|(id, _)| id.clone())
                .collect()
        } else {
            all_source_ids.clone()
        };

        let tantivy_query = search_repo.build_query_text(&request.query).await?;

        let search_future = self.retrieve_page(
            &search_repo,
            &request,
            &filtered_source_ids,
            tantivy_query.as_deref(),
            expand_context,
        );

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
                        request.document_access(),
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
        let SearchPage {
            results,
            total_count,
            cacheable,
        } = search_result?;

        let has_more = request.offset().saturating_add(request.limit()) < total_count;
        let query_time = start_time.elapsed().as_millis() as u64;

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

        // A transient timeout must not turn into five minutes of keyword-only results.
        if cacheable
            && !expand_context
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
        request: &SearchRequest,
        results: &mut [SearchResult],
    ) -> Result<()> {
        if request.query.trim().is_empty() {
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

        let highlights = repo
            .fetch_highlights(&document_ids, &request.query, request.document_access())
            .await?;
        for result in results.iter_mut() {
            if let Some(snippets) = highlights.get(&result.document.id) {
                for snippet in snippets {
                    if !result.highlights.contains(snippet) {
                        result.highlights.push(snippet.clone());
                    }
                }
            }
        }

        Ok(())
    }

    async fn retrieve_page(
        &self,
        repo: &SearchDocumentRepository,
        request: &SearchRequest,
        source_ids: &[String],
        tantivy_query: Option<&str>,
        expand_context: bool,
    ) -> Result<SearchPage> {
        // There is nothing to embed when all terms were filter operators.
        let mode = if request.query.trim().is_empty() {
            &SearchMode::Fulltext
        } else {
            request.search_mode()
        };
        let limit = request.limit();
        let offset = request.offset();
        let fulltext = |count, start| {
            repo.search(
                &request.query,
                tantivy_query,
                source_ids,
                request.content_types.as_deref(),
                request.attribute_filters.as_ref(),
                count,
                start,
                request.document_access(),
                request.document_id.as_deref(),
                request.date_filter.as_ref(),
                request.person_filters.as_deref(),
                self.config.recency_boost_weight,
                self.config.recency_half_life_days,
            )
        };

        let mut cacheable = true;
        let boosted = !request.query.trim().is_empty()
            && (!request.boosted_source_types.is_empty() || !request.person_boosts.is_empty());
        let sql_paged = *mode == SearchMode::Fulltext && !boosted;
        let (mut ranked, total_count, context) = match mode {
            SearchMode::Fulltext => {
                let (hits, total) = if sql_paged {
                    fulltext(limit, offset).await?
                } else {
                    let (hits, _) = fulltext(LEXICAL_WINDOW, 0).await?;
                    let total = hits.len() as i64;
                    (hits, total)
                };
                let ranked = hits
                    .into_iter()
                    .map(|hit| RankedHit {
                        hit,
                        match_type: "fulltext",
                    })
                    .collect();
                (ranked, total, None)
            }
            SearchMode::Semantic => {
                let (hits, context) = self.semantic_candidates(repo, request).await?;
                let total = hits.len() as i64;
                let ranked = hits
                    .into_iter()
                    .map(|hit| RankedHit {
                        hit,
                        match_type: "semantic",
                    })
                    .collect();
                (ranked, total, Some(context))
            }
            SearchMode::Hybrid => {
                let semantic = async {
                    // Embeddings are optional, so without a provider this is a keyword search.
                    let providers = EmbeddingProviderRepository::new(self.db_pool.pool());
                    if !providers.has_active_provider().await? {
                        return Ok(None);
                    }
                    self.semantic_candidates(repo, request).await.map(Some)
                };
                let timeout = Duration::from_millis(self.config.semantic_search_timeout_ms);
                let (lexical, vectors) = tokio::join!(
                    fulltext(LEXICAL_WINDOW, 0),
                    tokio::time::timeout(timeout, semantic),
                );
                let (hits, _) = lexical?;
                let (semantic_hits, context) = match vectors {
                    Ok(Ok(Some((hits, context)))) => (hits, Some(context)),
                    Ok(Ok(None)) => (vec![], None),
                    Ok(Err(e)) => {
                        info!("Semantic search failed: {}, falling back to FTS only", e);
                        cacheable = false;
                        (vec![], None)
                    }
                    Err(_) => {
                        info!(
                            "Semantic search timed out after {:?}, falling back to FTS only",
                            timeout
                        );
                        cacheable = false;
                        (vec![], None)
                    }
                };
                let ranked = fuse_rankings(hits, semantic_hits, self.config.rrf_k);
                let total = ranked.len() as i64;
                (ranked, total, context)
            }
        };

        // A boost can move a candidate across a page boundary. Only unboosted
        // fulltext searches can safely apply the requested offset in SQL.
        if boosted {
            apply_boosts(&mut ranked, request);
        }
        let skip = if sql_paged { 0 } else { offset };
        let page: Vec<_> = ranked
            .into_iter()
            .skip(skip as usize)
            .take(limit as usize)
            .collect();
        let mut results = self
            .load_page(page, context, request.document_access(), expand_context)
            .await?;
        self.populate_fulltext_highlights(repo, request, &mut results)
            .await?;
        Ok(SearchPage {
            results,
            total_count,
            cacheable,
        })
    }

    async fn semantic_candidates(
        &self,
        repo: &SearchDocumentRepository,
        request: &SearchRequest,
    ) -> Result<(Vec<SearchHit>, SemanticContext)> {
        let query = self.generate_query_embedding(&request.query).await?;
        // Recency boost is applied in SQL by over-fetching candidates and
        // re-ranking with an exponential decay factor, as in fulltext search.
        let chunks = repo
            .find_similar_with_filters(
                query.vector,
                &query.model_name,
                request,
                semantic_window(request),
                0,
                request.document_access(),
                self.config.recency_boost_weight,
                self.config.recency_half_life_days,
            )
            .await?;
        let mut hits = Vec::new();
        let mut passages: HashMap<String, Vec<Passage>> = HashMap::new();
        for chunk in chunks {
            let group = passages.entry(chunk.hit.id.clone()).or_default();
            // SQL returns the highest scoring chunk of each document first.
            if group.is_empty() {
                hits.push(chunk.hit);
            }
            group.push(Passage {
                index: chunk.chunk_index,
                start: chunk.chunk_start_offset,
                end: chunk.chunk_end_offset,
            });
        }
        Ok((
            hits,
            SemanticContext {
                model_name: query.model_name,
                passages,
            },
        ))
    }

    async fn load_page(
        &self,
        page: Vec<RankedHit>,
        context: Option<SemanticContext>,
        access: DocumentAccess<'_>,
        expand_context: bool,
    ) -> Result<Vec<SearchResult>> {
        let ids: Vec<_> = page.iter().map(|item| item.hit.id.clone()).collect();
        let repo = DocumentRepository::new(self.db_pool.pool());
        let mut documents: HashMap<_, _> = repo
            .find_readable_by_ids(&ids, access)
            .await?
            .into_iter()
            .map(|doc| (doc.id.clone(), doc))
            .collect();
        let content_ids = documents
            .values()
            .filter(|doc| {
                context
                    .as_ref()
                    .is_some_and(|c| c.passages.contains_key(&doc.id))
            })
            .filter_map(|doc| doc.content_id.clone())
            .collect();
        let contents = self.content_storage.batch_get_text(content_ids).await?;
        let embeddings = EmbeddingRepository::new(self.db_pool.pool());
        let mut results = Vec::with_capacity(page.len());
        for RankedHit { hit, match_type } in page {
            let Some(doc) = documents.remove(&hit.id) else {
                // A connector can delete the document between ranking and loading.
                continue;
            };
            let mut highlights = hit.content_snippets.unwrap_or_default();
            if let Some(context) = &context
                && let Some(passages) = context.passages.get(&hit.id)
                && let Some(content) = doc.content_id.as_ref().and_then(|id| contents.get(id))
            {
                let expanded;
                let passages = if expand_context && self.config.rag_context_window > 0 {
                    let indices: Vec<_> = passages.iter().map(|p| p.index).collect();
                    expanded = embeddings
                        .find_surrounding_chunks_for_document(
                            &hit.id,
                            &indices,
                            self.config.rag_context_window,
                            &context.model_name,
                        )
                        .await?
                        .into_iter()
                        .map(|chunk| Passage {
                            index: chunk.chunk_index,
                            start: chunk.chunk_start_offset,
                            end: chunk.chunk_end_offset,
                        })
                        .collect::<Vec<_>>();
                    &expanded
                } else {
                    passages
                };
                for passage in passages {
                    let text = self.extract_chunk_from_content(content, passage.start, passage.end);
                    if !text.trim().is_empty() {
                        highlights.push(text.trim().to_owned());
                    }
                }
            }
            results.push(SearchResult {
                document: self.prepare_document_for_response(doc),
                score: hit.score,
                highlights,
                match_type: match_type.to_string(),
                content: None,
                source_type: Some(hit.source_type),
                also_in: Vec::new(),
            });
        }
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
    ) -> Result<SearchResponse> {
        let start_time = Instant::now();
        info!("Reading document by ID: {}", document_id);

        let doc_repo = DocumentRepository::new(self.db_pool.pool());
        let doc = doc_repo
            .find_readable_by_ids(&[document_id.to_string()], request.document_access())
            .await?
            .pop()
            .ok_or_else(|| anyhow::anyhow!("Document not found: {}", document_id))?;

        // Documents of a deleted source stay readable for admin requests only.
        if let Some(email) = request.user_email() {
            let accessible = doc_repo
                .filter_accessible_titles(std::slice::from_ref(&doc.id), email)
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
                                self.read_document_chunks(&doc, request).await?
                            }
                        }
                    }
                }
                Err(e) => {
                    info!(
                        "Failed to read document content: {}, falling back to chunk retrieval",
                        e
                    );
                    self.read_document_chunks(&doc, request).await?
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
        doc: &Document,
        request: &SearchRequest,
    ) -> Result<Vec<SearchResult>> {
        let document_id = &doc.id;
        let results = if !request.query.trim().is_empty() {
            // Query provided: do hybrid search within document
            info!("Query provided, hybrid search within document");
            let search_repo = SearchDocumentRepository::new(self.db_pool.pool());
            let tantivy_query = search_repo.build_query_text(&request.query).await?;
            let source_ids = DocumentRepository::new(self.db_pool.pool())
                .fetch_active_source_ids(request.source_types.as_deref())
                .await?;
            let mut request = request.clone();
            request.mode = Some(SearchMode::Hybrid);
            self.retrieve_page(
                &search_repo,
                &request,
                &source_ids,
                tantivy_query.as_deref(),
                false,
            )
            .await?
            .results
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
                    document: self.prepare_document_for_response(doc.clone()),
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

    async fn generate_query_embedding(&self, query: &str) -> Result<QueryEmbedding> {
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
        Ok(QueryEmbedding { vector, model_name })
    }

    fn generate_cache_key(request: &SearchRequest, user_groups: &[String]) -> Result<String> {
        let mut hasher = DefaultHasher::new();
        request.query.hash(&mut hasher);
        request.original_user_query.hash(&mut hasher);
        request.is_generated_query.hash(&mut hasher);
        request.user_id.hash(&mut hasher);
        request.admin_access.hash(&mut hasher);
        user_groups.hash(&mut hasher);
        request.search_mode().hash(&mut hasher);
        request.limit().hash(&mut hasher);
        request.offset().hash(&mut hasher);

        request.source_types.hash(&mut hasher);
        request.content_types.hash(&mut hasher);
        request.include_facets().hash(&mut hasher);
        request.user_email.hash(&mut hasher);
        request.person_filters.hash(&mut hasher);
        request.boosted_source_types.hash(&mut hasher);
        request.person_boosts.hash(&mut hasher);
        request.user_configuration.hash(&mut hasher);
        if let Some(date) = &request.date_filter {
            date.after.hash(&mut hasher);
            date.before.hash(&mut hasher);
        }
        if let Some(attributes) = &request.attribute_filters {
            let ordered: BTreeMap<_, _> = attributes.iter().collect();
            serde_json::to_string(&ordered)?.hash(&mut hasher);
        }

        Ok(format!("search:{:x}", hasher.finish()))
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
        request.mode = Some(SearchMode::Hybrid);
        request.include_facets = Some(false);
        request.limit = Some(request.limit().min(10));
        Ok(self.search_internal(request, true).await?.results)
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

            if !result.highlights.is_empty() {
                prompt.push_str(&format!("Content: {}\n", result.highlights.join("\n")));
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
                value: format!(
                    "after:{}",
                    query_parser::local_date(after, &request.user_configuration)
                ),
                count: None,
            });
        }
        if let Some(before) = date_filter.before {
            values.push(FacetValue {
                value: format!(
                    "before:{}",
                    query_parser::local_date(
                        before - time::Duration::SECOND,
                        &request.user_configuration
                    )
                ),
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
mod tests {
    use super::{
        SearchEngine, SearchMode, SearchRequest, build_active_filters, narrow_source_types,
        semantic_window,
    };
    use shared::models::{DateFilter, UserConfiguration};

    #[test]
    fn agent_search_uses_its_own_candidate_window_and_cache_entry() {
        let mut request = SearchRequest {
            query: "report".into(),
            mode: Some(SearchMode::Hybrid),
            limit: Some(10),
            include_facets: Some(false),
            is_generated_query: Some(true),
            ..Default::default()
        };
        assert_eq!(semantic_window(&request), 10);
        let agent_key = SearchEngine::generate_cache_key(&request, &[]).unwrap();
        request.is_generated_query = None;
        assert_ne!(
            agent_key,
            SearchEngine::generate_cache_key(&request, &[]).unwrap()
        );
        assert_eq!(semantic_window(&request), 100);
        request.is_generated_query = Some(true);
        request.offset = Some(10);
        assert_eq!(semantic_window(&request), 100);
        request.offset = None;
        request.include_facets = Some(true);
        assert_eq!(semantic_window(&request), 100);
        request.include_facets = Some(false);
        request.mode = Some(SearchMode::Semantic);
        assert_eq!(semantic_window(&request), 100);
    }

    #[test]
    fn date_labels_show_the_selected_days_in_the_users_timezone() {
        let request = SearchRequest {
            user_configuration: UserConfiguration {
                timezone: Some("Europe/Berlin".into()),
                ..Default::default()
            },
            date_filter: Some(DateFilter {
                after: Some(time::macros::datetime!(2025-03-29 23:00 UTC)),
                before: Some(time::macros::datetime!(2025-03-30 22:00 UTC)),
            }),
            ..Default::default()
        };
        let filters = build_active_filters(&request);
        assert_eq!(filters[0].values[0].value, "after:2025-03-30");
        assert_eq!(filters[0].values[1].value, "before:2025-03-30");
    }

    #[test]
    fn search_cache_distinguishes_filter_fields_and_membership() {
        let mut request = SearchRequest {
            query: "report".into(),
            source_types: Some(types(&["document"])),
            ..Default::default()
        };
        let source_key = SearchEngine::generate_cache_key(&request, &[]).unwrap();
        request.content_types = request.source_types.take();
        let content_key = SearchEngine::generate_cache_key(&request, &[]).unwrap();
        assert_ne!(source_key, content_key);
        assert_ne!(
            content_key,
            SearchEngine::generate_cache_key(&request, &types(&["team"])).unwrap()
        );
    }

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
