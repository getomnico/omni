use crate::utils::generate_ulid;
use anyhow::Result;
use sqlx::{PgPool, Row};
use std::collections::HashSet;
use time::OffsetDateTime;

use crate::models::{ConnectorEvent, ConnectorEventQueueItem, EventStatus, SyncRun, SyncType};

const CONTENT_ID_LENGTH: i32 = 26;

fn event_type_str(event: &ConnectorEvent) -> &'static str {
    match event {
        ConnectorEvent::DocumentCreated { .. } => "document_created",
        ConnectorEvent::DocumentUpdated { .. } => "document_updated",
        ConnectorEvent::DocumentDeleted { .. } => "document_deleted",
        ConnectorEvent::GroupMembershipSync { .. } => "group_membership_sync",
        ConnectorEvent::PersonSync { .. } => "person_sync",
        ConnectorEvent::PersonDeleted { .. } => "person_deleted",
    }
}

#[derive(Clone)]
pub struct EventQueue {
    pool: PgPool,
}

impl EventQueue {
    pub fn new(pool: PgPool) -> Self {
        Self { pool }
    }

    pub async fn enqueue(&self, source_id: &str, event: &ConnectorEvent) -> Result<String> {
        let id = generate_ulid();
        let event_type = event_type_str(event);

        sqlx::query(
            r#"
            INSERT INTO connector_events_queue (id, sync_run_id, source_id, event_type, payload)
            VALUES ($1, $2, $3, $4, $5)
            "#,
        )
        .bind(&id)
        .bind(event.sync_run_id())
        .bind(source_id)
        .bind(event_type)
        .bind(serde_json::to_value(event)?)
        .execute(&self.pool)
        .await?;

        Ok(id)
    }

    pub async fn enqueue_batch(
        &self,
        source_id: &str,
        events: &[ConnectorEvent],
    ) -> Result<Vec<String>> {
        if events.is_empty() {
            return Ok(Vec::new());
        }

        let mut ids: Vec<String> = Vec::with_capacity(events.len());
        let mut sync_run_ids: Vec<String> = Vec::with_capacity(events.len());
        let mut source_ids: Vec<String> = Vec::with_capacity(events.len());
        let mut event_types: Vec<String> = Vec::with_capacity(events.len());
        let mut payloads: Vec<serde_json::Value> = Vec::with_capacity(events.len());

        for event in events {
            ids.push(generate_ulid());
            sync_run_ids.push(event.sync_run_id().to_string());
            source_ids.push(source_id.to_string());
            event_types.push(event_type_str(event).to_string());
            payloads.push(serde_json::to_value(event)?);
        }

        sqlx::query(
            r#"
            INSERT INTO connector_events_queue (id, sync_run_id, source_id, event_type, payload)
            SELECT * FROM UNNEST($1::text[], $2::text[], $3::text[], $4::text[], $5::jsonb[])
            "#,
        )
        .bind(&ids)
        .bind(&sync_run_ids)
        .bind(&source_ids)
        .bind(&event_types)
        .bind(&payloads)
        .execute(&self.pool)
        .await?;

        Ok(ids)
    }

    /// Those of `document_ids` for which another sync run of the same source queued an event
    /// since `since` that isn't in the index yet.
    pub async fn documents_queued_by_other_runs(
        &self,
        run: &SyncRun,
        since: OffsetDateTime,
        document_ids: &[String],
    ) -> Result<HashSet<String>> {
        let ids: Vec<String> = sqlx::query_scalar(
            r#"
            SELECT DISTINCT payload->>'document_id'
            FROM connector_events_queue
            WHERE source_id = $1::bpchar AND sync_run_id <> $2::bpchar AND created_at >= $3
              AND status IN ('pending', 'processing', 'failed')
              AND payload->>'document_id' = ANY($4)
            "#,
        )
        .bind(&run.source_id)
        .bind(&run.id)
        .bind(since)
        .bind(document_ids)
        .fetch_all(&self.pool)
        .await?;

        Ok(ids.into_iter().collect())
    }

    pub async fn dequeue_batch(&self, batch_size: i32) -> Result<Vec<ConnectorEventQueueItem>> {
        self.dequeue_batch_with_max_bytes(batch_size, i64::MAX)
            .await
    }

    pub async fn dequeue_batch_with_max_bytes(
        &self,
        batch_size: i32,
        max_bytes: i64,
    ) -> Result<Vec<ConnectorEventQueueItem>> {
        // Dequeue the oldest pending events across all sync_runs, bounded by both
        // count and referenced content size. Downstream processing groups by
        // sync_run_id for progress updates.
        let rows = sqlx::query(
            r#"
            WITH candidates AS (
                SELECT q.id,
                       COALESCE(cb.size_bytes, 0) + octet_length(q.payload::text) AS content_size_bytes
                FROM connector_events_queue q
                LEFT JOIN content_blobs cb ON cb.id = CASE
                    WHEN length(q.payload->>'content_id') = $3 THEN (q.payload->>'content_id')::char(26)
                    ELSE NULL
                END
                WHERE q.status = 'pending'
                  AND q.event_type NOT IN ('person_sync', 'person_deleted')
                ORDER BY q.id
                LIMIT $1
                FOR UPDATE OF q SKIP LOCKED
            ),
            ranked AS (
                SELECT id,
                       row_number() OVER (ORDER BY id) AS row_num,
                       SUM(content_size_bytes) OVER (ORDER BY id ROWS UNBOUNDED PRECEDING) AS running_bytes
                FROM candidates
            ),
            batch AS (
                SELECT id
                FROM ranked
                WHERE row_num = 1 OR running_bytes <= $2
            )
            UPDATE connector_events_queue q
            SET status = 'processing',
                processing_started_at = NOW()
            FROM batch
            WHERE q.id = batch.id
            RETURNING
                q.id,
                q.sync_run_id,
                q.source_id,
                q.event_type,
                q.payload,
                q.status,
                q.retry_count,
                q.max_retries,
                q.created_at,
                q.processed_at,
                q.error_message
            "#,
        )
        .bind(batch_size)
        .bind(max_bytes)
        .bind(CONTENT_ID_LENGTH)
        .fetch_all(&self.pool)
        .await?;

        Ok(Self::map_rows_to_items(rows))
    }

    /// Dequeue Person mutations independently of sync-run type while preserving
    /// FIFO for each `(source_id, normalized email)` identity.
    ///
    /// An older retryable mutation blocks only newer mutations for the same
    /// identity. Completed and dead-lettered predecessors do not block, so a
    /// failure for one person does not stall unrelated people. A failed
    /// predecessor only blocks while it is still eligible for retry (within
    /// the 24-hour retry window); expired failures are dead-lettered by
    /// `retry_failed_events` and never wedge the identity.
    pub async fn dequeue_person_mutations_with_max_bytes(
        &self,
        batch_size: i32,
        max_bytes: i64,
    ) -> Result<Vec<ConnectorEventQueueItem>> {
        let rows = sqlx::query(
            r#"
            WITH candidates AS (
                SELECT q.id,
                       octet_length(q.payload::text) AS content_size_bytes
                FROM connector_events_queue q
                WHERE q.status = 'pending'
                  AND q.event_type IN ('person_sync', 'person_deleted')
                  AND NOT EXISTS (
                      SELECT 1
                      FROM connector_events_queue older
                      WHERE older.id < q.id
                        AND older.source_id = q.source_id
                        AND older.event_type IN ('person_sync', 'person_deleted')
                        AND CASE older.event_type
                              WHEN 'person_sync' THEN lower(btrim(older.payload #>> '{person,email}'))
                              ELSE lower(btrim(older.payload ->> 'email'))
                            END IS NOT DISTINCT FROM
                            CASE q.event_type
                              WHEN 'person_sync' THEN lower(btrim(q.payload #>> '{person,email}'))
                              ELSE lower(btrim(q.payload ->> 'email'))
                            END
                        AND (
                            older.status IN ('pending', 'processing')
                            OR (
                                older.status = 'failed'
                                AND older.retry_count < older.max_retries
                                AND older.created_at > NOW() - INTERVAL '24 hours'
                            )
                        )
                  )
                ORDER BY q.id
                LIMIT $1
                FOR UPDATE OF q SKIP LOCKED
            ),
            ranked AS (
                SELECT id,
                       row_number() OVER (ORDER BY id) AS row_num,
                       SUM(content_size_bytes) OVER (
                           ORDER BY id ROWS UNBOUNDED PRECEDING
                       ) AS running_bytes
                FROM candidates
            ),
            batch AS (
                SELECT id
                FROM ranked
                WHERE row_num = 1 OR running_bytes <= $2
            )
            UPDATE connector_events_queue q
            SET status = 'processing',
                processing_started_at = NOW()
            FROM batch
            WHERE q.id = batch.id
            RETURNING
                q.id,
                q.sync_run_id,
                q.source_id,
                q.event_type,
                q.payload,
                q.status,
                q.retry_count,
                q.max_retries,
                q.created_at,
                q.processed_at,
                q.error_message
            "#,
        )
        .bind(batch_size)
        .bind(max_bytes)
        .fetch_all(&self.pool)
        .await?;

        Ok(Self::map_rows_to_items(rows))
    }

    pub async fn dequeue_batch_by_sync_type(
        &self,
        batch_size: i32,
        sync_type: SyncType,
    ) -> Result<Vec<ConnectorEventQueueItem>> {
        self.dequeue_batch_by_sync_type_with_max_bytes(batch_size, sync_type, i64::MAX)
            .await
    }

    pub async fn dequeue_batch_by_sync_type_with_max_bytes(
        &self,
        batch_size: i32,
        sync_type: SyncType,
        max_bytes: i64,
    ) -> Result<Vec<ConnectorEventQueueItem>> {
        let rows = sqlx::query(
            r#"
            WITH candidates AS (
                SELECT q.id,
                       COALESCE(cb.size_bytes, 0) + octet_length(q.payload::text) AS content_size_bytes
                FROM connector_events_queue q
                JOIN sync_runs s ON q.sync_run_id = s.id
                LEFT JOIN content_blobs cb ON cb.id = CASE
                    WHEN length(q.payload->>'content_id') = $4 THEN (q.payload->>'content_id')::char(26)
                    ELSE NULL
                END
                WHERE q.status = 'pending'
                  AND q.event_type NOT IN ('person_sync', 'person_deleted')
                  AND s.sync_type = $2
                ORDER BY q.id
                LIMIT $1
                FOR UPDATE OF q SKIP LOCKED
            ),
            ranked AS (
                SELECT id,
                       row_number() OVER (ORDER BY id) AS row_num,
                       SUM(content_size_bytes) OVER (ORDER BY id ROWS UNBOUNDED PRECEDING) AS running_bytes
                FROM candidates
            ),
            batch AS (
                SELECT id
                FROM ranked
                WHERE row_num = 1 OR running_bytes <= $3
            )
            UPDATE connector_events_queue q
            SET status = 'processing',
                processing_started_at = NOW()
            FROM batch
            WHERE q.id = batch.id
            RETURNING
                q.id,
                q.sync_run_id,
                q.source_id,
                q.event_type,
                q.payload,
                q.status,
                q.retry_count,
                q.max_retries,
                q.created_at,
                q.processed_at,
                q.error_message
            "#,
        )
        .bind(batch_size)
        .bind(sync_type)
        .bind(max_bytes)
        .bind(CONTENT_ID_LENGTH)
        .fetch_all(&self.pool)
        .await?;

        Ok(Self::map_rows_to_items(rows))
    }

    pub async fn dequeue_batch_orphans(
        &self,
        batch_size: i32,
    ) -> Result<Vec<ConnectorEventQueueItem>> {
        self.dequeue_batch_orphans_with_max_bytes(batch_size, i64::MAX)
            .await
    }

    pub async fn dequeue_batch_orphans_with_max_bytes(
        &self,
        batch_size: i32,
        max_bytes: i64,
    ) -> Result<Vec<ConnectorEventQueueItem>> {
        let rows = sqlx::query(
            r#"
            WITH candidates AS (
                SELECT q.id,
                       COALESCE(cb.size_bytes, 0) + octet_length(q.payload::text) AS content_size_bytes
                FROM connector_events_queue q
                LEFT JOIN sync_runs s ON q.sync_run_id = s.id
                LEFT JOIN content_blobs cb ON cb.id = CASE
                    WHEN length(q.payload->>'content_id') = $3 THEN (q.payload->>'content_id')::char(26)
                    ELSE NULL
                END
                WHERE q.status = 'pending'
                  AND q.event_type NOT IN ('person_sync', 'person_deleted')
                  AND s.id IS NULL
                ORDER BY q.id
                LIMIT $1
                FOR UPDATE OF q SKIP LOCKED
            ),
            ranked AS (
                SELECT id,
                       row_number() OVER (ORDER BY id) AS row_num,
                       SUM(content_size_bytes) OVER (ORDER BY id ROWS UNBOUNDED PRECEDING) AS running_bytes
                FROM candidates
            ),
            batch AS (
                SELECT id
                FROM ranked
                WHERE row_num = 1 OR running_bytes <= $2
            )
            UPDATE connector_events_queue q
            SET status = 'processing',
                processing_started_at = NOW()
            FROM batch
            WHERE q.id = batch.id
            RETURNING
                q.id,
                q.sync_run_id,
                q.source_id,
                q.event_type,
                q.payload,
                q.status,
                q.retry_count,
                q.max_retries,
                q.created_at,
                q.processed_at,
                q.error_message
            "#,
        )
        .bind(batch_size)
        .bind(max_bytes)
        .bind(CONTENT_ID_LENGTH)
        .fetch_all(&self.pool)
        .await?;

        Ok(Self::map_rows_to_items(rows))
    }

    fn map_rows_to_items(rows: Vec<sqlx::postgres::PgRow>) -> Vec<ConnectorEventQueueItem> {
        let mut events = Vec::new();
        for row in rows {
            let status_str: String = row.get("status");
            let status = match status_str.as_str() {
                "pending" => crate::models::EventStatus::Pending,
                "processing" => crate::models::EventStatus::Processing,
                "completed" => crate::models::EventStatus::Completed,
                "failed" => crate::models::EventStatus::Failed,
                "dead_letter" => crate::models::EventStatus::DeadLetter,
                _ => crate::models::EventStatus::Pending,
            };

            events.push(ConnectorEventQueueItem {
                id: row.get("id"),
                sync_run_id: row.get("sync_run_id"),
                source_id: row.get("source_id"),
                event_type: row.get("event_type"),
                payload: row.get("payload"),
                status,
                retry_count: row.get("retry_count"),
                max_retries: row.get("max_retries"),
                created_at: row.get("created_at"),
                processed_at: row.get("processed_at"),
                error_message: row.get("error_message"),
            });
        }
        events
    }

    pub async fn mark_completed(&self, event_id: &str) -> Result<()> {
        sqlx::query(
            r#"
            UPDATE connector_events_queue
            SET status = 'completed', processed_at = NOW()
            WHERE id = $1
            "#,
        )
        .bind(event_id)
        .execute(&self.pool)
        .await?;

        Ok(())
    }

    pub async fn mark_failed(&self, event_id: &str, error: &str) -> Result<()> {
        let result = sqlx::query(
            r#"
            UPDATE connector_events_queue
            SET 
                retry_count = retry_count + 1,
                error_message = $2,
                status = CASE 
                    WHEN retry_count + 1 >= max_retries THEN 'dead_letter'
                    ELSE 'failed'
                END
            WHERE id = $1
            RETURNING retry_count, max_retries
            "#,
        )
        .bind(event_id)
        .bind(error)
        .fetch_one(&self.pool)
        .await?;

        let retry_count: i32 = result.get("retry_count");
        let max_retries: i32 = result.get("max_retries");

        if retry_count >= max_retries {
            tracing::error!(
                "Event {} moved to dead letter queue after {} retries",
                event_id,
                retry_count
            );
        }

        Ok(())
    }

    pub async fn retry_failed_events(&self) -> Result<i64> {
        let result = sqlx::query(
            r#"
            UPDATE connector_events_queue
            SET status = 'pending'
            WHERE status = 'failed'
            AND retry_count < max_retries
            AND created_at > NOW() - INTERVAL '24 hours'
            "#,
        )
        .execute(&self.pool)
        .await?;

        // Failures that will never be requeued (their retry window expired)
        // must not linger: a failed person event otherwise blocks every newer
        // mutation for the same identity forever.
        let expired = sqlx::query(
            r#"
            UPDATE connector_events_queue
            SET status = 'dead_letter',
                error_message = 'Retry window expired'
            WHERE status = 'failed'
            AND retry_count < max_retries
            AND created_at <= NOW() - INTERVAL '24 hours'
            "#,
        )
        .execute(&self.pool)
        .await?;
        if expired.rows_affected() > 0 {
            tracing::info!(
                "Dead-lettered {} failed events outside the 24h retry window",
                expired.rows_affected()
            );
        }

        Ok(result.rows_affected() as i64)
    }

    pub async fn recover_stale_processing_items(&self, timeout_seconds: i32) -> Result<i64> {
        let result = sqlx::query(
            r#"
            UPDATE connector_events_queue
            SET status = 'pending',
                processing_started_at = NULL
            WHERE status = 'processing'
            AND processing_started_at < NOW() - INTERVAL '1 second' * $1
            "#,
        )
        .bind(timeout_seconds)
        .execute(&self.pool)
        .await?;

        let recovered_count = result.rows_affected() as i64;
        if recovered_count > 0 {
            tracing::info!(
                "Recovered {} stale processing items (timeout: {}s)",
                recovered_count,
                timeout_seconds
            );
        }

        Ok(recovered_count)
    }

    pub async fn get_queue_stats(&self) -> Result<QueueStats> {
        let rows = sqlx::query(
            r#"
            SELECT
                status,
                COUNT(*) as count
            FROM connector_events_queue
            WHERE created_at > NOW() - INTERVAL '24 hours'
            GROUP BY status
            "#,
        )
        .fetch_all(&self.pool)
        .await?;

        let mut pending = 0;
        let mut processing = 0;
        let mut completed = 0;
        let mut failed = 0;
        let mut dead_letter = 0;

        for row in rows {
            let status: String = row.get("status");
            let count: i64 = row.get("count");

            match status.as_str() {
                "pending" => pending = count,
                "processing" => processing = count,
                "completed" => completed = count,
                "failed" => failed = count,
                "dead_letter" => dead_letter = count,
                _ => {}
            }
        }

        Ok(QueueStats {
            pending,
            processing,
            completed,
            failed,
            dead_letter,
        })
    }

    pub async fn get_queue_summary(&self) -> Result<QueueSummary> {
        self.get_queue_summary_filtered(false).await
    }

    /// Summary used by document/group readiness thresholds. Person mutations
    /// bypass those thresholds through their dedicated dequeue path.
    pub async fn get_non_person_queue_summary(&self) -> Result<QueueSummary> {
        self.get_queue_summary_filtered(true).await
    }

    async fn get_queue_summary_filtered(
        &self,
        exclude_person_mutations: bool,
    ) -> Result<QueueSummary> {
        let rows = sqlx::query(
            r#"
            SELECT
                s.sync_type,
                q.status,
                COUNT(*) as count,
                MIN(q.created_at) as oldest,
                COALESCE(SUM(
                    COALESCE(cb.size_bytes, 0) + pg_column_size(q.payload)::BIGINT
                ), 0)::BIGINT as size_bytes,
                COALESCE(BOOL_OR(s.status = 'completed'), false) as has_completed_sync
            FROM connector_events_queue q
            LEFT JOIN sync_runs s ON q.sync_run_id = s.id
            LEFT JOIN content_blobs cb ON cb.id = CASE
                WHEN length(q.payload->>'content_id') = $1 THEN (q.payload->>'content_id')::char(26)
                ELSE NULL
            END
            WHERE NOT $2
               OR q.event_type NOT IN ('person_sync', 'person_deleted')
            GROUP BY s.sync_type, q.status
            "#,
        )
        .bind(CONTENT_ID_LENGTH)
        .bind(exclude_person_mutations)
        .fetch_all(&self.pool)
        .await?;

        let mut entries = Vec::new();

        for row in rows {
            let sync_type_str: Option<String> = row.get("sync_type");
            let status_str: String = row.get("status");
            let count: i64 = row.get("count");
            let oldest: Option<chrono::DateTime<chrono::Utc>> = row.get("oldest");
            let size_bytes: i64 = row.get("size_bytes");
            let has_completed_sync: bool = row.get("has_completed_sync");

            let sync_type = match sync_type_str.as_deref() {
                None => None,
                Some("full") => Some(SyncType::Full),
                Some("realtime") => Some(SyncType::Realtime),
                Some(_) => Some(SyncType::Incremental),
            };

            let status = match status_str.as_str() {
                "pending" => EventStatus::Pending,
                "processing" => EventStatus::Processing,
                "completed" => EventStatus::Completed,
                "failed" => EventStatus::Failed,
                "dead_letter" => EventStatus::DeadLetter,
                _ => continue,
            };

            entries.push(QueueSummaryEntry {
                sync_type,
                status,
                count,
                oldest,
                size_bytes,
                has_completed_sync,
            });
        }

        Ok(QueueSummary { entries })
    }

    pub async fn get_pending_count(&self) -> Result<i64> {
        let row: (i64,) =
            sqlx::query_as("SELECT COUNT(*) FROM connector_events_queue WHERE status = 'pending'")
                .fetch_one(&self.pool)
                .await?;
        Ok(row.0)
    }

    pub async fn cleanup_old_events(&self, retention_days: i32) -> Result<CleanupResult> {
        let mut tx = self.pool.begin().await?;

        // Delete completed events older than retention period
        let completed_result = sqlx::query(
            r#"
            DELETE FROM connector_events_queue
            WHERE status = 'completed'
            AND processed_at < NOW() - INTERVAL '1 day' * $1
            "#,
        )
        .bind(retention_days)
        .execute(&mut *tx)
        .await?;

        // Delete dead letter events older than retention period (they're unlikely to be retried)
        let dead_letter_result = sqlx::query(
            r#"
            DELETE FROM connector_events_queue
            WHERE status = 'dead_letter'
            AND created_at < NOW() - INTERVAL '1 day' * $1
            "#,
        )
        .bind(retention_days)
        .execute(&mut *tx)
        .await?;

        // Run VACUUM to reclaim space (this will run after the transaction commits)
        tx.commit().await?;

        // VACUUM cannot run inside a transaction, so we run it separately
        sqlx::query("VACUUM ANALYZE connector_events_queue")
            .execute(&self.pool)
            .await?;

        Ok(CleanupResult {
            completed_deleted: completed_result.rows_affected(),
            dead_letter_deleted: dead_letter_result.rows_affected(),
        })
    }

    // Batch operations for improved performance
    pub async fn mark_events_completed_batch(&self, event_ids: Vec<String>) -> Result<i64> {
        if event_ids.is_empty() {
            return Ok(0);
        }

        let result = sqlx::query(
            r#"
            UPDATE connector_events_queue
            SET status = 'completed', processed_at = NOW()
            WHERE id = ANY($1)
            "#,
        )
        .bind(&event_ids)
        .execute(&self.pool)
        .await?;

        Ok(result.rows_affected() as i64)
    }

    pub async fn mark_events_failed_batch(
        &self,
        event_ids_with_errors: Vec<(String, String)>,
    ) -> Result<i64> {
        if event_ids_with_errors.is_empty() {
            return Ok(0);
        }

        let event_ids: Vec<String> = event_ids_with_errors
            .iter()
            .map(|(id, _)| id.clone())
            .collect();
        let error_messages: Vec<String> = event_ids_with_errors
            .iter()
            .map(|(_, err)| err.clone())
            .collect();

        let result = sqlx::query(
            r#"
            UPDATE connector_events_queue
            SET status = 'failed',
                retry_count = retry_count + 1,
                error_message = data_table.error_message,
                processed_at = NOW()
            FROM (
                SELECT * FROM UNNEST($1::text[], $2::text[]) AS t(id, error_message)
            ) AS data_table
            WHERE connector_events_queue.id = data_table.id
            "#,
        )
        .bind(&event_ids)
        .bind(&error_messages)
        .execute(&self.pool)
        .await?;

        Ok(result.rows_affected() as i64)
    }

    pub async fn mark_events_dead_letter_batch(
        &self,
        event_ids_with_errors: Vec<(String, String)>,
    ) -> Result<i64> {
        if event_ids_with_errors.is_empty() {
            return Ok(0);
        }

        let event_ids: Vec<String> = event_ids_with_errors
            .iter()
            .map(|(id, _)| id.clone())
            .collect();
        let error_messages: Vec<String> = event_ids_with_errors
            .iter()
            .map(|(_, err)| err.clone())
            .collect();

        let result = sqlx::query(
            r#"
            UPDATE connector_events_queue
            SET status = CASE 
                    WHEN retry_count + 1 >= max_retries THEN 'dead_letter'
                    ELSE 'failed'
                END,
                retry_count = retry_count + 1,
                error_message = data_table.error_message,
                processed_at = NOW()
            FROM (
                SELECT * FROM UNNEST($1::text[], $2::text[]) AS t(id, error_message)
            ) AS data_table
            WHERE connector_events_queue.id = data_table.id
            "#,
        )
        .bind(&event_ids)
        .bind(&error_messages)
        .execute(&self.pool)
        .await?;

        Ok(result.rows_affected() as i64)
    }
}

#[derive(Debug)]
pub struct QueueSummaryEntry {
    pub sync_type: Option<SyncType>,
    pub status: EventStatus,
    pub count: i64,
    pub oldest: Option<chrono::DateTime<chrono::Utc>>,
    pub size_bytes: i64,
    pub has_completed_sync: bool,
}

#[derive(Debug)]
pub struct QueueSummary {
    pub entries: Vec<QueueSummaryEntry>,
}

// TODO: consolidate QueueStats and QueueSummary into a single type.
// QueueStats is flat (count only) and QueueSummary is keyed by EventStatus
// with count + oldest. Merge them and update callers in a follow-up PR.
#[derive(Debug, serde::Serialize)]
pub struct QueueStats {
    pub pending: i64,
    pub processing: i64,
    pub completed: i64,
    pub failed: i64,
    pub dead_letter: i64,
}

#[derive(Debug, serde::Serialize)]
pub struct CleanupResult {
    pub completed_deleted: u64,
    pub dead_letter_deleted: u64,
}
