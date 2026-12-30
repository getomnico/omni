use crate::models::SearchRequest;
use pgvector::Vector;
use serde_json::Value as JsonValue;
use shared::{
    db::{DatabaseError, DocumentAccess, DocumentRead},
    models::{AttributeFilter, DateFilter, Facet, FacetValue},
};
use sqlx::{FromRow, PgConnection, PgPool, Row, postgres::PgRow};
use std::collections::{HashMap, HashSet};
use tracing::debug;

/// Extra candidates fetched beyond offset+limit so that recency re-ranking
/// doesn't miss relevant results.
const CANDIDATE_PADDING: i64 = 200;

/// Shared candidate window for hybrid search and facets. TopN pushes this limit into
/// the Tantivy index scan, avoiding full result-set materialisation.
pub const LEXICAL_WINDOW: i64 = 10_000;

/// Attribute values are examples for the search tool, so they come from the most
/// recently updated documents. This keeps the query fast for people who can read
/// a very large number of documents.
const ATTRIBUTE_VALUES_WINDOW: i64 = 50_000;

/// With more matching chunks than this, a search made as the reader role uses the approximate
/// vector index instead of comparing the query with every chunk.
const EXACT_VECTOR_SEARCH_CHUNKS: i64 = 200_000;

/// The vector index also needs at least this share of all documents to match. It skips the others
/// as it goes, and with 3% matching it missed 1 in 8 of the closest chunks. With 7% it missed none.
const VECTOR_INDEX_MIN_SHARE: f64 = 0.05;

/// How widely the vector index searches when it stands in for comparing every chunk. The
/// default of 40 missed about 1 in 250 of the closest documents; 400 missed none and was no slower.
const VECTOR_INDEX_SEARCH_WIDTH: i64 = 400;

/// Drop weak fulltext matches relative to the strongest recency-adjusted score.
/// Keep this in SQL so `total_count` and pagination use the same row universe
/// as displayed fulltext hits.
const MIN_SCORE_RATIO: f32 = 0.15;

/// Fetch only ranking and deduplication fields until the final page is known.
#[derive(FromRow)]
pub struct SearchHit {
    pub id: String,
    pub external_id: String,
    pub source_type: String,
    pub author: Option<String>,
    pub score: f32,
    pub content_snippets: Option<Vec<String>>,
}

pub struct ChunkResult {
    pub hit: SearchHit,
    pub chunk_start_offset: i32,
    pub chunk_end_offset: i32,
    pub chunk_index: i32,
}

struct SearchHitWithTotalRow {
    hit: Option<SearchHit>,
    total_count: i64,
}

impl<'r> FromRow<'r, PgRow> for SearchHitWithTotalRow {
    fn from_row(row: &'r PgRow) -> Result<Self, sqlx::Error> {
        let total_count = row.try_get("total_count")?;
        let id: Option<String> = row.try_get("id")?;
        let hit = if id.is_some() {
            Some(SearchHit::from_row(row)?)
        } else {
            None
        };

        Ok(Self { hit, total_count })
    }
}

impl SearchHitWithTotalRow {
    fn into_search_hit(self) -> Option<SearchHit> {
        self.hit
    }
}

pub struct SearchDocumentRepository {
    pool: PgPool,
}

impl SearchDocumentRepository {
    pub fn new(pool: &PgPool) -> Self {
        Self { pool: pool.clone() }
    }

    pub async fn build_query_text(&self, query: &str) -> Result<Option<String>, DatabaseError> {
        if query.trim().is_empty() {
            return Ok(None);
        }

        // Tokenize query via ParadeDB: splits on non-alphanumeric, ASCII-folds.
        // No stemming or stopwords — dropping stopwords would remove valid words
        // in non-English languages (e.g. German "die", "in", "was").
        let raw_terms: Vec<String> =
            sqlx::query_scalar("SELECT unnest($1::pdb.simple('ascii_folding=true')::text[])")
                .bind(query)
                .fetch_all(&self.pool)
                .await?;

        let mut seen = HashSet::new();
        // Cap at 12 terms. Without stopword removal longer queries produce more
        // tokens than before. Each term adds field-boosted clauses to the Tantivy
        // query string, so this keeps query complexity bounded.
        let terms: Vec<String> = raw_terms
            .into_iter()
            .filter(|t| seen.insert(t.clone()))
            .take(12)
            .collect();

        Ok(Some(build_tantivy_query(&terms, query)))
    }

    pub async fn search(
        &self,
        query: &str,
        tantivy_query: Option<&str>,
        source_ids: &[String],
        content_types: Option<&[String]>,
        attribute_filters: Option<&HashMap<String, AttributeFilter>>,
        limit: i64,
        offset: i64,
        access: DocumentAccess<'_>,
        document_id: Option<&str>,
        date_filter: Option<&DateFilter>,
        person_filters: Option<&[String]>,
        recency_boost_weight: f32,
        recency_half_life_days: f32,
    ) -> Result<(Vec<SearchHit>, i64), DatabaseError> {
        if source_ids.is_empty() {
            return Ok((vec![], 0));
        }

        if query.trim().is_empty() {
            return self
                .filter_only_search(
                    source_ids,
                    content_types,
                    attribute_filters,
                    limit,
                    offset,
                    access,
                    date_filter,
                    person_filters,
                )
                .await;
        }

        let owned_tantivy_query;
        let tantivy_query = if let Some(tq) = tantivy_query {
            tq
        } else {
            owned_tantivy_query = self.build_query_text(query).await?.unwrap_or_default();
            &owned_tantivy_query
        };

        let mut read = DocumentRead::begin(&self.pool, access).await?;
        // Bind params: $1 = tantivy query string, then filters
        let mut param_idx = 2;

        let mut filters = Vec::new();
        build_common_filters(
            &mut filters,
            &mut param_idx,
            source_ids,
            content_types,
            attribute_filters,
            read.filter(),
            date_filter,
            person_filters,
        );

        if document_id.is_some() {
            filters.push(format!("d.id = ${}", param_idx));
            param_idx += 1;
        }

        let filter_where = if filters.is_empty() {
            String::new()
        } else {
            format!(" AND {}", filters.join(" AND "))
        };

        // Bind order: $1=tantivy_query, filters..., candidate_limit, limit,
        // offset, recency_weight, recency_half_life
        let candidate_limit_idx = param_idx;
        let limit_idx = param_idx + 1;
        let offset_idx = param_idx + 2;
        let weight_idx = param_idx + 3;
        let half_life_idx = param_idx + 4;
        let min_score_ratio_idx = param_idx + 5;

        let recency_expr = format!(
            "(1.0 + ${w}::double precision * EXP(-EXTRACT(EPOCH FROM \
                (CURRENT_TIMESTAMP - source_updated_at)) / (86400.0 * ${h}::double precision)))::real",
            w = weight_idx,
            h = half_life_idx,
        );

        let full_query = format!(
            r#"
            WITH filtered_candidates AS MATERIALIZED (
                SELECT d.id, pdb.score(d.id) as bm25_score, d.external_id, d.metadata, d.updated_at,
                       s.source_type::text AS source_type
                FROM documents d
                JOIN sources s ON s.id = d.source_id AND NOT s.is_deleted
                WHERE d.id @@@ pdb.parse($1, lenient => true){filter_where}
                ORDER BY bm25_score DESC
                LIMIT ${candidate_limit_idx}
            ),
            dated_candidates AS (
                SELECT id, bm25_score, external_id, source_type, metadata->>'author' AS author,
                       COALESCE(
                           CASE WHEN metadata->>'updated_at' IS NOT NULL
                                AND pg_input_is_valid(metadata->>'updated_at', 'timestamptz')
                           THEN (metadata->>'updated_at')::timestamptz END,
                           updated_at) AS source_updated_at
                FROM filtered_candidates
            ),
            scored_candidates AS (
                SELECT *, (bm25_score * {recency_expr}) as score
                FROM dated_candidates
            ),
            relevant_candidates AS (
                SELECT *
                FROM (SELECT *, MAX(score) OVER () AS max_score FROM scored_candidates) sc
                WHERE max_score <= 0 OR score >= (max_score * ${min_score_ratio_idx}::real)
            ),
            -- Dedupe by (source_type, external_id), not source_id. Connectors may emit
            -- the same logical document from multiple sources of the same type (for
            -- example two IMAP accounts seeing the same thread), but external_id is
            -- only considered canonical within a connector/source-type namespace.
            deduped_candidates AS MATERIALIZED (
                SELECT id, score, external_id, source_type, author
                FROM (
                    SELECT rc.*,
                           ROW_NUMBER() OVER (
                               PARTITION BY source_type, external_id
                               ORDER BY score DESC, source_updated_at DESC, id
                           ) AS dedupe_rank
                    FROM relevant_candidates rc
                ) ranked_candidates
                WHERE dedupe_rank = 1
            ),
            total AS (
                SELECT COUNT(*)::bigint AS total_count FROM deduped_candidates
            ),
            ranked AS (
                SELECT id, score, external_id, source_type, author
                FROM deduped_candidates
                ORDER BY score DESC, id
                LIMIT ${limit_idx} OFFSET ${offset_idx}
            )
            SELECT r.*, NULL::text[] AS content_snippets, t.total_count
            FROM total t
            LEFT JOIN ranked r ON TRUE
            ORDER BY r.score DESC NULLS LAST, r.id"#,
            filter_where = filter_where,
            recency_expr = recency_expr,
            candidate_limit_idx = candidate_limit_idx,
            limit_idx = limit_idx,
            offset_idx = offset_idx,
            min_score_ratio_idx = min_score_ratio_idx,
        );
        debug!("Full search query: {}", full_query);

        let mut query_builder =
            sqlx::query_as::<_, SearchHitWithTotalRow>(&full_query).bind(tantivy_query);

        query_builder = query_builder.bind(source_ids);

        if let Some(ct) = content_types {
            if !ct.is_empty() {
                query_builder = query_builder.bind(ct);
            }
        }

        if let Some(doc_id) = document_id {
            query_builder = query_builder.bind(doc_id);
        }

        let candidate_limit = LEXICAL_WINDOW.max(
            offset
                .saturating_add(limit)
                .saturating_add(CANDIDATE_PADDING),
        );
        query_builder = query_builder
            .bind(candidate_limit)
            .bind(limit)
            .bind(offset)
            .bind(recency_boost_weight as f64)
            .bind(recency_half_life_days as f64)
            .bind(MIN_SCORE_RATIO);

        let rows = query_builder.fetch_all(read.connection()).await?;
        read.finish().await?;
        let total_count = rows.first().map_or(0, |row| row.total_count);
        let results = rows
            .into_iter()
            .filter_map(SearchHitWithTotalRow::into_search_hit)
            .collect();

        Ok((results, total_count))
    }

    async fn filter_only_search(
        &self,
        source_ids: &[String],
        content_types: Option<&[String]>,
        attribute_filters: Option<&HashMap<String, AttributeFilter>>,
        limit: i64,
        offset: i64,
        access: DocumentAccess<'_>,
        date_filter: Option<&DateFilter>,
        person_filters: Option<&[String]>,
    ) -> Result<(Vec<SearchHit>, i64), DatabaseError> {
        let mut read = DocumentRead::begin(&self.pool, access).await?;
        let mut param_idx = 1;
        let mut filters = Vec::new();
        build_common_filters(
            &mut filters,
            &mut param_idx,
            source_ids,
            content_types,
            attribute_filters,
            read.filter(),
            date_filter,
            person_filters,
        );

        let filter_where = if filters.is_empty() {
            String::new()
        } else {
            format!("WHERE {}", filters.join(" AND "))
        };

        let query_str = format!(
            r#"
            WITH filtered_scope AS MATERIALIZED (
                SELECT d.id, d.external_id, d.metadata->>'author' AS author,
                       s.source_type::text AS source_type,
                       COALESCE(
                           CASE WHEN d.metadata->>'updated_at' IS NOT NULL
                                AND pg_input_is_valid(d.metadata->>'updated_at', 'timestamptz')
                           THEN (d.metadata->>'updated_at')::timestamptz END,
                           d.updated_at) AS sort_date
                FROM documents d
                JOIN sources s ON s.id = d.source_id AND NOT s.is_deleted
                {filter_where}
            ),
            -- Dedupe by (source_type, external_id), not source_id. Connectors may emit
            -- the same logical document from multiple sources of the same type, but
            -- external_id is only considered canonical within a connector/source-type
            -- namespace, so different source types with matching IDs remain distinct.
            deduped_scope AS MATERIALIZED (
                SELECT id, external_id, author, source_type, sort_date
                FROM (
                    SELECT fs.*,
                           ROW_NUMBER() OVER (
                               PARTITION BY source_type, external_id
                               ORDER BY sort_date DESC, id
                           ) AS dedupe_rank
                    FROM filtered_scope fs
                ) ranked_scope
                WHERE dedupe_rank = 1
            ),
            total AS (
                SELECT COUNT(*)::bigint AS total_count FROM deduped_scope
            ),
            ranked AS MATERIALIZED (
                SELECT id, external_id, author, source_type, sort_date
                FROM deduped_scope
                ORDER BY sort_date DESC, id
                LIMIT ${limit_idx} OFFSET ${offset_idx}
            ),
            snippets AS MATERIALIZED (
                SELECT id, CASE WHEN content IS NOT NULL THEN ARRAY[LEFT(content, 240)] END AS content_snippets
                FROM documents
                WHERE id @@@ pdb.term_set(ARRAY(SELECT id::text FROM ranked)) AND {access_filter}
            ),
            hits AS (
                SELECT r.id, 0.0::real as score, r.external_id, r.sort_date, r.author,
                       sn.content_snippets, r.source_type
                FROM ranked r
                JOIN snippets sn ON sn.id = r.id
            )
            SELECT h.*, t.total_count
            FROM total t
            LEFT JOIN hits h ON TRUE
            ORDER BY h.sort_date DESC NULLS LAST, h.id
            "#,
            filter_where = filter_where,
            access_filter = read.filter(),
            limit_idx = param_idx,
            offset_idx = param_idx + 1,
        );

        let mut query_builder = sqlx::query_as::<_, SearchHitWithTotalRow>(&query_str);

        query_builder = query_builder.bind(source_ids);

        if let Some(ct) = content_types {
            if !ct.is_empty() {
                query_builder = query_builder.bind(ct);
            }
        }

        query_builder = query_builder.bind(limit).bind(offset);

        let rows = query_builder.fetch_all(read.connection()).await?;
        read.finish().await?;
        let total_count = rows.first().map_or(0, |row| row.total_count);
        let results = rows
            .into_iter()
            .filter_map(SearchHitWithTotalRow::into_search_hit)
            .collect();
        Ok((results, total_count))
    }

    pub async fn fetch_highlights(
        &self,
        document_ids: &[String],
        query: &str,
        access: DocumentAccess<'_>,
    ) -> Result<HashMap<String, Vec<String>>, DatabaseError> {
        if document_ids.is_empty() || query.trim().is_empty() {
            return Ok(HashMap::new());
        }

        let mut read = DocumentRead::begin(&self.pool, access).await?;
        let rows: Vec<(String, Option<Vec<String>>)> = sqlx::query_as(&format!(
            r#"
            SELECT id,
                   CASE WHEN content IS NOT NULL THEN ARRAY[ts_headline('english', content,
                       plainto_tsquery('english', $2),
                       'StartSel=**, StopSel=**, MaxFragments=3, MaxWords=30, MinWords=10'
                   )] END as content_snippets
            FROM documents
            WHERE id @@@ pdb.term_set($1::text[])
              AND {}
            "#,
            read.filter()
        ))
        .bind(document_ids)
        .bind(query)
        .fetch_all(read.connection())
        .await?;
        read.finish().await?;

        Ok(rows
            .into_iter()
            .filter_map(|(id, snippets)| {
                let snippets = snippets?
                    .into_iter()
                    .filter(|snippet| !snippet.is_empty())
                    .collect::<Vec<String>>();
                if snippets.is_empty() {
                    None
                } else {
                    Some((id, snippets))
                }
            })
            .collect())
    }

    pub async fn find_similar_with_filters(
        &self,
        embedding: Vec<f32>,
        model_name: &str,
        request: &SearchRequest,
        limit: i64,
        offset: i64,
        access: DocumentAccess<'_>,
        recency_boost_weight: f32,
        recency_half_life_days: f32,
    ) -> Result<Vec<ChunkResult>, DatabaseError> {
        let SearchRequest {
            source_types,
            content_types,
            document_id,
            ..
        } = request;
        let mut read = DocumentRead::begin(&self.pool, access).await?;
        let dims = embedding.len();
        let vector = Vector::from(embedding);

        // The partial HNSW indexes require both the cast and a dimension predicate
        // the planner can prove even with a generic prepared plan. A single
        // document is better served by an exact scan of its own chunks.
        let indexed = document_id.is_none() && matches!(dims, 512 | 768 | 1024);
        let distance = if indexed {
            format!("e.embedding::vector({dims}) <=> $1")
        } else {
            "e.embedding <=> $1".to_string()
        };
        // Only vectors from the model that embedded the query are comparable.
        let mut where_conditions = vec![
            format!("e.dimensions = {dims}"),
            "e.model_name = $4".to_string(),
        ];
        // $1=vector, $2=limit, $3=offset, $4=model, $5 and $6 control recency.
        let mut bind_index = 7;

        if document_id.is_some() {
            where_conditions.push(format!("e.document_id = ${}", bind_index));
            bind_index += 1;
        }
        let document_conditions = vector_document_conditions(request, bind_index, read.filter());

        // The planner assumes that the reader role can see hardly any documents, and compares
        // the query with every chunk they can read. That's right for most people, but too slow
        // for someone who can read very many documents.
        let use_index = indexed
            && read.enforced_by_postgres()
            && suits_vector_index(read.connection(), request).await?;

        // Recency-boosted vector search (mirrors the FTS approach).
        // First materialize top vector candidates, then rerank by recency and
        // dedupe by the same `(source_type, external_id)` key used for FTS.
        let recency_expr = format!(
            "(1.0 + $5::double precision * EXP(\
                -EXTRACT(EPOCH FROM (CURRENT_TIMESTAMP - COALESCE(\
                    CASE WHEN c.doc_metadata->>'updated_at' IS NOT NULL \
                         AND pg_input_is_valid(c.doc_metadata->>'updated_at', 'timestamptz') \
                    THEN (c.doc_metadata->>'updated_at')::timestamptz END, \
                    c.doc_updated_at))) \
                / (86400.0 * $6::double precision)))::real"
        );

        // A generic plan cannot estimate a parameterized LIMIT and may sort
        // the entire embedding table. Expose the integer bound to the planner.
        let candidate_limit = limit.saturating_add(offset).saturating_mul(3);
        let embedding_conditions = where_conditions.join(" AND ");
        let candidates = if use_index {
            // A hashed subquery leaves the vector index as the only way to order the chunks.
            format!(
                r#"
            nearest AS MATERIALIZED (
                SELECT e.document_id, {distance} as distance,
                       e.chunk_start_offset, e.chunk_end_offset, e.chunk_index
                FROM embeddings e
                WHERE {embedding_conditions}
                  AND (e.document_id IN (
                      SELECT d.id
                      FROM documents d
                      JOIN sources s ON s.id = d.source_id AND NOT s.is_deleted
                      WHERE {document_conditions}
                  )) IS TRUE
                ORDER BY {distance}
                LIMIT {candidate_limit}
            ),
            candidates AS MATERIALIZED (
                SELECT n.*, d.external_id, d.updated_at as doc_updated_at,
                       d.metadata as doc_metadata, s.source_type
                FROM nearest n
                JOIN documents d ON d.id = n.document_id
                JOIN sources s ON s.id = d.source_id
                WHERE d.id @@@ pdb.term_set(ARRAY(SELECT document_id::text FROM nearest))
            )"#
            )
        } else {
            format!(
                r#"
            candidates AS MATERIALIZED (
                SELECT
                    e.document_id,
                    {distance} as distance,
                    e.chunk_start_offset,
                    e.chunk_end_offset,
                    e.chunk_index,
                    d.external_id,
                    d.updated_at as doc_updated_at,
                    d.metadata as doc_metadata,
                    s.source_type
                FROM embeddings e
                JOIN documents d ON e.document_id = d.id
                JOIN sources s ON s.id = d.source_id AND NOT s.is_deleted
                WHERE {embedding_conditions} AND {document_conditions}
                ORDER BY {distance}
                LIMIT {candidate_limit}
            )"#
            )
        };
        let query_str = format!(
            r#"
            WITH {candidates},
            scored_candidates AS (
                SELECT
                    c.document_id,
                    c.distance / {recency_expr} as distance,
                    c.chunk_start_offset,
                    c.chunk_end_offset,
                    c.chunk_index,
                    c.external_id,
                    c.doc_updated_at,
                    c.doc_metadata->>'author' AS author,
                    c.source_type
                FROM candidates c
            ),
            deduped_candidates AS (
                SELECT document_id, distance
                FROM (
                    SELECT sc.*,
                           ROW_NUMBER() OVER (
                               PARTITION BY sc.source_type, sc.external_id
                               ORDER BY sc.distance ASC, sc.doc_updated_at DESC, sc.document_id, sc.chunk_index
                           ) AS dedupe_rank
                    FROM scored_candidates sc
                ) ranked_candidates
                WHERE dedupe_rank = 1
                ORDER BY distance, document_id
                LIMIT $2 OFFSET $3
            ),
            -- A document consumes one rank even when several passages match.
            passages AS (
                SELECT sc.*,
                       ROW_NUMBER() OVER (
                           PARTITION BY sc.document_id ORDER BY sc.distance, sc.chunk_index
                       ) AS passage_rank
                FROM scored_candidates sc
                JOIN deduped_candidates dc USING (document_id)
            )
            SELECT document_id, external_id, source_type::text, author, distance,
                   chunk_start_offset, chunk_end_offset, chunk_index
            FROM passages
            WHERE passage_rank <= 5
            ORDER BY distance, document_id, chunk_index
            "#,
            recency_expr = recency_expr,
        );

        let mut query = sqlx::query(&query_str)
            .bind(&vector)
            .bind(limit)
            .bind(offset)
            .bind(model_name)
            .bind(recency_boost_weight as f64)
            .bind(recency_half_life_days as f64);

        if let Some(doc_id) = document_id {
            query = query.bind(doc_id);
        }

        if let Some(src) = source_types {
            if !src.is_empty() {
                query = query.bind(src);
            }
        }

        if let Some(ct) = content_types {
            if !ct.is_empty() {
                query = query.bind(ct);
            }
        }

        if indexed {
            // pgvector filters after scanning the graph. Keep scanning past
            // rejected candidates without changing settings on pooled connections.
            sqlx::query("SET LOCAL hnsw.iterative_scan = strict_order")
                .execute(read.connection())
                .await?;
        }
        if use_index {
            sqlx::query(&format!(
                "SET LOCAL hnsw.ef_search = {VECTOR_INDEX_SEARCH_WIDTH}"
            ))
            .execute(read.connection())
            .await?;
        }
        let results = query.fetch_all(read.connection()).await?;
        read.finish().await?;
        let chunk_results = results
            .into_iter()
            .map(|row| {
                let distance: Option<f64> = row.get("distance");
                let similarity = (1.0 - distance.unwrap_or(1.0)) as f32;
                ChunkResult {
                    hit: SearchHit {
                        id: row.get("document_id"),
                        external_id: row.get("external_id"),
                        source_type: row.get("source_type"),
                        score: similarity,
                        author: row.get("author"),
                        content_snippets: None,
                    },
                    chunk_start_offset: row.get("chunk_start_offset"),
                    chunk_end_offset: row.get("chunk_end_offset"),
                    chunk_index: row.get("chunk_index"),
                }
            })
            .collect();

        Ok(chunk_results)
    }

    pub async fn get_facet_counts(
        &self,
        query: &str,
        tantivy_query: Option<&str>,
        source_ids: &[String],
        content_types: Option<&[String]>,
        attribute_filters: Option<&HashMap<String, AttributeFilter>>,
        access: DocumentAccess<'_>,
        date_filter: Option<&DateFilter>,
        person_filters: Option<&[String]>,
    ) -> Result<Vec<Facet>, DatabaseError> {
        if source_ids.is_empty() {
            return Ok(vec![]);
        }

        if query.trim().is_empty() {
            // No BM25 scoring possible — count all docs matching filters
            let mut read = DocumentRead::begin(&self.pool, access).await?;
            let mut param_idx = 1;
            let mut filters = Vec::new();
            build_common_filters(
                &mut filters,
                &mut param_idx,
                source_ids,
                content_types,
                attribute_filters,
                read.filter(),
                date_filter,
                person_filters,
            );
            let where_clause = if filters.is_empty() {
                String::new()
            } else {
                format!("WHERE {}", filters.join(" AND "))
            };
            let query_str = format!(
                r#"
                SELECT 'source_type' as facet, s.source_type as value, count(*) as count
                FROM documents d
                JOIN sources s ON d.source_id = s.id
                {where_clause}
                GROUP BY s.source_type
                ORDER BY count DESC
                "#,
            );
            let mut qb = sqlx::query_as::<_, (String, String, i64)>(&query_str).bind(source_ids);
            if let Some(ct) = content_types {
                if !ct.is_empty() {
                    qb = qb.bind(ct);
                }
            }
            let rows = qb.fetch_all(read.connection()).await?;
            read.finish().await?;
            return Ok(rows_to_facets(rows));
        }

        let tantivy_query = tantivy_query.ok_or_else(|| {
            DatabaseError::InvalidInput("tantivy query is required for facet counts".to_string())
        })?;

        let mut read = DocumentRead::begin(&self.pool, access).await?;
        // Bind params: $1 = tantivy query string, then filters
        let mut param_idx = 2;

        let mut filters = Vec::new();
        build_common_filters(
            &mut filters,
            &mut param_idx,
            source_ids,
            content_types,
            attribute_filters,
            read.filter(),
            date_filter,
            person_filters,
        );

        let filter_where = if filters.is_empty() {
            String::new()
        } else {
            format!(" AND {}", filters.join(" AND "))
        };

        let facet_limit_idx = param_idx;

        let query_str = format!(
            r#"
            WITH candidates AS (
                SELECT source_id, pdb.score(id) as score
                FROM documents
                WHERE id @@@ pdb.parse($1, lenient => true){filter_where}
                ORDER BY score DESC
                LIMIT ${facet_limit_idx}
            )
            SELECT 'source_type' as facet, s.source_type as value, count(*) as count
            FROM candidates c
            JOIN sources s ON c.source_id = s.id
            GROUP BY s.source_type
            ORDER BY count DESC
            "#,
            filter_where = filter_where,
            facet_limit_idx = facet_limit_idx,
        );

        let mut query_builder =
            sqlx::query_as::<_, (String, String, i64)>(&query_str).bind(tantivy_query);

        query_builder = query_builder.bind(source_ids);

        if let Some(ct) = content_types {
            if !ct.is_empty() {
                query_builder = query_builder.bind(ct);
            }
        }

        query_builder = query_builder.bind(LEXICAL_WINDOW);

        let facet_rows = query_builder.fetch_all(read.connection()).await?;
        read.finish().await?;
        Ok(rows_to_facets(facet_rows))
    }

    pub async fn get_distinct_attribute_values(
        &self,
        keys: &[String],
        limit: i64,
        source_ids: &[String],
        access: DocumentAccess<'_>,
    ) -> Result<HashMap<String, Vec<String>>, DatabaseError> {
        if keys.is_empty() || source_ids.is_empty() {
            return Ok(HashMap::new());
        }

        let mut read = DocumentRead::begin(&self.pool, access).await?;
        let query = format!(
            r#"
            WITH recent AS (
                SELECT attributes
                FROM documents
                WHERE source_id = ANY($3) AND {}
                ORDER BY updated_at DESC
                LIMIT {ATTRIBUTE_VALUES_WINDOW}
            )
            SELECT key, val FROM (
                SELECT
                    key,
                    val,
                    ROW_NUMBER() OVER (PARTITION BY key ORDER BY val) AS rn
                FROM (
                    SELECT DISTINCT k AS key, attributes->>k AS val
                    FROM recent, UNNEST($1::text[]) AS k
                    WHERE attributes ? k AND attributes->>k IS NOT NULL
                ) distinct_vals
            ) ranked
            WHERE rn <= $2
            ORDER BY key, val
            "#,
            read.filter()
        );
        let rows: Vec<(String, String)> = sqlx::query_as(&query)
            .bind(keys)
            .bind(limit)
            .bind(source_ids)
            .fetch_all(read.connection())
            .await?;
        read.finish().await?;

        let mut result: HashMap<String, Vec<String>> = HashMap::new();
        for (key, val) in rows {
            result.entry(key).or_default().push(val);
        }
        Ok(result)
    }
}

fn rows_to_facets(rows: Vec<(String, String, i64)>) -> Vec<Facet> {
    let mut facets_map: HashMap<String, Vec<FacetValue>> = HashMap::new();
    for (facet_name, value, count) in rows {
        facets_map.entry(facet_name).or_default().push(FacetValue {
            value,
            count: Some(count),
        });
    }
    facets_map
        .into_iter()
        .map(|(name, values)| Facet { name, values })
        .collect()
}

// TODO: use tantivy crate for query string validation
fn build_tantivy_query(terms: &[String], original_query: &str) -> String {
    let mut clauses = Vec::new();

    for term in terms {
        let escaped = escape_tantivy_term(term);
        clauses.push(format!("title:{escaped}^2"));
        clauses.push(format!("title_secondary:{escaped}^2"));
        clauses.push(format!("title_en:{escaped}^2"));
        clauses.push(format!("content:{escaped}"));
        clauses.push(format!("content_en:{escaped}"));
    }

    // Phrase matching on the original query with slop and boost
    let escaped_phrase = original_query.replace('\\', "\\\\").replace('"', "\\\"");
    clauses.push(format!("title:\"{escaped_phrase}\"~2^10"));
    clauses.push(format!("title_en:\"{escaped_phrase}\"~2^10"));
    clauses.push(format!("content:\"{escaped_phrase}\"~2^5"));
    clauses.push(format!("content_en:\"{escaped_phrase}\"~2^5"));

    clauses.join(" ")
}

fn escape_tantivy_term(term: &str) -> String {
    let mut escaped = String::with_capacity(term.len());
    for ch in term.chars() {
        if matches!(
            ch,
            '+' | '-'
                | '('
                | ')'
                | '{'
                | '}'
                | '['
                | ']'
                | '^'
                | '"'
                | '~'
                | '*'
                | '?'
                | '\\'
                | '/'
                | ':'
        ) {
            escaped.push('\\');
        }
        escaped.push(ch);
    }
    escaped
}

fn json_value_to_term_string(value: &JsonValue) -> String {
    match value {
        JsonValue::String(s) => s.clone(),
        JsonValue::Number(n) => n.to_string(),
        JsonValue::Bool(b) => b.to_string(),
        JsonValue::Null => "null".to_string(),
        _ => value.to_string(),
    }
}

fn build_common_filters(
    filters: &mut Vec<String>,
    param_idx: &mut usize,
    source_ids: &[String],
    content_types: Option<&[String]>,
    attribute_filters: Option<&HashMap<String, AttributeFilter>>,
    access_filter: &str,
    date_filter: Option<&DateFilter>,
    person_filters: Option<&[String]>,
) {
    if !source_ids.is_empty() {
        filters.push(format!("source_id = ANY(${})", param_idx));
        *param_idx += 1;
    }

    let has_content_types = content_types.is_some_and(|ct| !ct.is_empty());
    if has_content_types {
        filters.push(format!("content_type = ANY(${})", param_idx));
        *param_idx += 1;
    }

    filters.push(access_filter.to_string());
    add_metadata_filters(filters, attribute_filters, date_filter, person_filters);
}

fn attribute_match(key: &str, value: &JsonValue) -> String {
    let escaped_key = key.replace('\'', "''");
    let term = json_value_to_term_string(value).replace('\'', "''");
    // A type is a single classification. A term query for "Invoice" would
    // also select "Final Invoice". Other operators can address token lists.
    if key == "document_type" {
        return format!("lower(attributes->>'{escaped_key}') = lower('{term}')");
    }
    format!("attributes @@@ '{escaped_key}:{term}'")
}

fn attribute_bound(key: &str, op: &str, bound: &JsonValue) -> String {
    let key = key.replace('\'', "''");
    let field = format!("attributes->>'{key}'");
    if let Some(number) = bound.as_number() {
        // Documents from other connectors can store text under the same key.
        return format!(
            "CASE WHEN pg_input_is_valid({field}, 'numeric') THEN ({field})::numeric END {op} {number}"
        );
    }
    let value = json_value_to_term_string(bound).replace('\'', "''");
    format!("{field} {op} '{value}'")
}

/// The conditions on `documents` for a vector search. Binds the source types and then the content
/// types, starting at `bind_index`.
fn vector_document_conditions(
    request: &SearchRequest,
    mut bind_index: usize,
    access_filter: &str,
) -> String {
    let mut conditions = Vec::new();
    if request.source_types.as_ref().is_some_and(|s| !s.is_empty()) {
        conditions.push(format!(
            "d.source_id IN (SELECT id FROM sources WHERE source_type = ANY(${bind_index}))"
        ));
        bind_index += 1;
    }
    if request
        .content_types
        .as_ref()
        .is_some_and(|c| !c.is_empty())
    {
        conditions.push(format!("d.content_type = ANY(${bind_index})"));
    }
    add_metadata_filters(
        &mut conditions,
        request.attribute_filters.as_ref(),
        request.date_filter.as_ref(),
        request.person_filters.as_deref(),
    );
    conditions.push(access_filter.to_string());
    conditions.join(" AND ")
}

/// Counts the matching documents and assumes that each has the average number of chunks. Counting
/// the chunks themselves would take about as long as the search.
async fn suits_vector_index(
    connection: &mut PgConnection,
    request: &SearchRequest,
) -> Result<bool, DatabaseError> {
    let query = format!(
        "WITH matching AS (SELECT count(*)::float8 AS documents FROM documents d WHERE {})
         SELECT m.documents * greatest(e.reltuples, 0) / greatest(d.reltuples, 1) > {EXACT_VECTOR_SEARCH_CHUNKS}
             AND m.documents > {VECTOR_INDEX_MIN_SHARE} * d.reltuples
         FROM matching m, pg_class e, pg_class d
         WHERE e.oid = 'embeddings'::regclass AND d.oid = 'documents'::regclass",
        vector_document_conditions(request, 1, "TRUE")
    );
    let mut query = sqlx::query_scalar(&query);
    for values in [&request.source_types, &request.content_types]
        .into_iter()
        .flatten()
        .filter(|values| !values.is_empty())
    {
        query = query.bind(values);
    }
    Ok(query.fetch_one(connection).await?)
}

fn add_metadata_filters(
    filters: &mut Vec<String>,
    attribute_filters: Option<&HashMap<String, AttributeFilter>>,
    date_filter: Option<&DateFilter>,
    person_filters: Option<&[String]>,
) {
    // Match the author even when there is no BM25 scoring context (filter-only
    // browsing or vector retrieval). A name can be part of a full name or
    // email address, but it should not match inside another name.
    if let Some(persons) = person_filters.filter(|people| !people.is_empty()) {
        let conditions: Vec<_> = persons
            .iter()
            .map(|person| {
                let name = regex::escape(person).replace('\'', "''");
                format!("metadata->>'author' ~* '(^|[^[:alnum:]]){name}([^[:alnum:]]|$)'")
            })
            .collect();
        filters.push(format!("({})", conditions.join(" OR ")));
    }

    if let Some(attr_filters) = attribute_filters {
        for (key, filter) in attr_filters {
            match filter {
                AttributeFilter::Exact(value) => filters.push(attribute_match(key, value)),
                AttributeFilter::AnyOf(values) => {
                    let conditions: Vec<_> = values
                        .iter()
                        .map(|value| attribute_match(key, value))
                        .collect();
                    filters.push(format!("({})", conditions.join(" OR ")));
                }
                AttributeFilter::Range { gte, lte } => {
                    if let Some(bound) = gte {
                        filters.push(attribute_bound(key, ">=", bound));
                    }
                    if let Some(bound) = lte {
                        filters.push(attribute_bound(key, "<=", bound));
                    }
                }
            }
        }
    }

    if let Some(df) = date_filter {
        // Connectors can send different UTC offsets. Compare instants and
        // fall back to the creation date when no valid edit date exists.
        let date = "CASE
            WHEN pg_input_is_valid(metadata->>'updated_at', 'timestamptz')
                THEN (metadata->>'updated_at')::timestamptz
            WHEN pg_input_is_valid(metadata->>'created_at', 'timestamptz')
                THEN (metadata->>'created_at')::timestamptz
        END";
        if let Some(after) = df.after {
            filters.push(format!(
                "{date} >= to_timestamp({})",
                after.unix_timestamp()
            ));
        }
        if let Some(before) = df.before {
            filters.push(format!(
                "{date} < to_timestamp({})",
                before.unix_timestamp()
            ));
        }
    }
}
