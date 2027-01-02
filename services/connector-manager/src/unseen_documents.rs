//! Removes documents that a connector no longer finds in the app.
//!
//! After a sync that listed everything, the SDK pages through the documents Omni holds for the
//! source, sends the ones the connector didn't see, and asks for a decision. Only then can it
//! remove them, as normal delete events. Large sources make this too big for one request.

use crate::AppState;
use crate::connector_auth::SdkCaller;
use crate::handlers::{ApiError, lock_and_validate_sdk_event_source};
use crate::models::SdkStatusResponse;
use axum::{
    Extension, Json,
    extract::{Path, Query, State},
};
use redis::{AsyncCommands, Client as RedisClient};
use serde::{Deserialize, Serialize};
use shared::DocumentRepository;
use shared::db::repositories::SyncRunRepository;
use shared::models::{ConnectorEvent, SyncRun, SyncStatus};
use shared::queue::EventQueue;
use time::OffsetDateTime;
use tracing::{info, warn};

const LIST_PAGE_SIZE: i64 = 5_000;
const REMOVE_PAGE_SIZE: usize = 1_000;

/// Losing more than this many documents and this share of the source at once may be a fault in
/// the app, and so may finding nothing at all. A later sync has to find the same ones missing.
const LARGE_DROP_DOCUMENTS: usize = 50;
const LARGE_DROP_PERCENT: usize = 20;
const MIN_SECONDS_BEFORE_SECOND_SYNC: i64 = 30 * 60;

const RUN_TTL_SECONDS: i64 = 24 * 60 * 60;
/// Losing these notes only means waiting for one more sync.
const HELD_TTL_SECONDS: i64 = 60 * 24 * 60 * 60;

#[derive(Debug, Deserialize)]
pub struct ListDocumentsQuery {
    pub after: Option<String>,
}

#[derive(Debug, Serialize, Deserialize)]
pub struct DocumentIdsResponse {
    pub document_ids: Vec<String>,
    /// Whether this was the last page.
    pub done: bool,
}

#[derive(Debug, Deserialize)]
pub struct UnseenDocumentsRequest {
    pub document_ids: Vec<String>,
}

#[derive(Debug, Deserialize)]
pub struct DecideUnseenRequest {
    /// How many documents the connector saw in the app.
    pub seen: usize,
    /// How many unseen ids the connector sent, to notice when some were lost on the way.
    pub unseen: usize,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum UnseenDecision {
    Remove,
    /// Too many at once, or everything, so a later complete sync decides.
    Wait,
}

#[derive(Debug, Serialize, Deserialize)]
pub struct DecideUnseenResponse {
    pub decision: UnseenDecision,
    /// Whether unseen documents stay for now.
    pub waiting: bool,
}

/// Redis sets of document ids.
struct Keys {
    /// Sent by the connector in this sync.
    unseen: String,
    /// Cleared for removal in this sync.
    removable: String,
    /// Missing in an earlier sync that lost too many at once, and when that was.
    held: String,
    held_at: String,
}

impl Keys {
    fn new(run: &SyncRun) -> Self {
        Self {
            unseen: format!("unseen_documents:run:{}:unseen", run.id),
            removable: format!("unseen_documents:run:{}:removable", run.id),
            held: format!("unseen_documents:source:{}:held", run.source_id),
            held_at: format!("unseen_documents:source:{}:held_at", run.source_id),
        }
    }
}

fn is_large_drop(unseen: usize, total: usize) -> bool {
    unseen > LARGE_DROP_DOCUMENTS && unseen * 100 > total * LARGE_DROP_PERCENT
}

fn internal(action: &str, error: impl std::fmt::Display) -> ApiError {
    ApiError::Internal(format!("Failed to {action}: {error}"))
}

async fn redis_connection(
    client: &RedisClient,
) -> Result<redis::aio::MultiplexedConnection, ApiError> {
    client
        .get_multiplexed_async_connection()
        .await
        .map_err(|e| internal("connect to Redis", e))
}

/// The caller's own running sync. Also counts as activity, because these steps take a while for
/// a large source.
async fn running_sync(
    state: &AppState,
    caller: &SdkCaller,
    sync_run_id: &str,
) -> Result<SyncRun, ApiError> {
    let run = caller.require_sync_run(state, sync_run_id).await?;
    if run.status != SyncStatus::Running {
        return Err(ApiError::Conflict(format!(
            "Sync run is not running: {sync_run_id}"
        )));
    }
    SyncRunRepository::new(state.db_pool.pool())
        .update_activity(sync_run_id)
        .await
        .map_err(|e| internal("update activity", e))?;
    Ok(run)
}

/// A live update can add documents that the listing was too early to see, so only those indexed
/// before the sync started count.
fn started_at(run: &SyncRun) -> Result<OffsetDateTime, ApiError> {
    run.started_at
        .ok_or_else(|| ApiError::Internal(format!("Sync run has no start time: {}", run.id)))
}

pub async fn sdk_list_documents(
    State(state): State<AppState>,
    Extension(caller): Extension<SdkCaller>,
    Path(sync_run_id): Path<String>,
    Query(query): Query<ListDocumentsQuery>,
) -> Result<Json<DocumentIdsResponse>, ApiError> {
    let run = running_sync(&state, &caller, &sync_run_id).await?;
    let document_ids = DocumentRepository::new(state.db_pool.pool())
        .list_external_ids_indexed_before(
            &run.source_id,
            started_at(&run)?,
            query.after.as_deref(),
            LIST_PAGE_SIZE,
        )
        .await
        .map_err(|e| internal("list documents", e))?;
    Ok(Json(DocumentIdsResponse {
        done: (document_ids.len() as i64) < LIST_PAGE_SIZE,
        document_ids,
    }))
}

pub async fn sdk_add_unseen(
    State(state): State<AppState>,
    Extension(caller): Extension<SdkCaller>,
    Path(sync_run_id): Path<String>,
    Json(request): Json<UnseenDocumentsRequest>,
) -> Result<Json<SdkStatusResponse>, ApiError> {
    let run = running_sync(&state, &caller, &sync_run_id).await?;
    if !request.document_ids.is_empty() {
        let keys = Keys::new(&run);
        let mut redis = redis_connection(&state.redis_client).await?;
        redis::pipe()
            .atomic()
            .sadd(&keys.unseen, &request.document_ids)
            .expire(&keys.unseen, RUN_TTL_SECONDS)
            .query_async::<()>(&mut redis)
            .await
            .map_err(|e| internal("save unseen documents", e))?;
    }
    Ok(Json(SdkStatusResponse {
        status: "ok".to_string(),
    }))
}

pub async fn sdk_decide_unseen(
    State(state): State<AppState>,
    Extension(caller): Extension<SdkCaller>,
    Path(sync_run_id): Path<String>,
    Json(request): Json<DecideUnseenRequest>,
) -> Result<Json<DecideUnseenResponse>, ApiError> {
    let run = running_sync(&state, &caller, &sync_run_id).await?;
    let keys = Keys::new(&run);
    let mut redis = redis_connection(&state.redis_client).await?;

    let unseen: usize = redis
        .scard(&keys.unseen)
        .await
        .map_err(|e| internal("count unseen documents", e))?;
    if unseen != request.unseen {
        return Err(ApiError::Conflict(format!(
            "Expected {} unseen documents but have {unseen}",
            request.unseen
        )));
    }

    let total = DocumentRepository::new(state.db_pool.pool())
        .count_by_source(&run.source_id)
        .await
        .map_err(|e| internal("count documents", e))? as usize;
    let response = decide(&mut redis, &run, &keys, request.seen, unseen, total).await?;
    Ok(Json(response))
}

async fn decide(
    redis: &mut redis::aio::MultiplexedConnection,
    run: &SyncRun,
    keys: &Keys,
    seen: usize,
    unseen: usize,
    total: usize,
) -> Result<DecideUnseenResponse, ApiError> {
    let nothing_found = seen == 0 && unseen > 0;
    if nothing_found {
        warn!(
            source_id = %run.source_id,
            unseen,
            "The sync found nothing in the app. Check the source's login and settings"
        );
    }
    if !nothing_found && !is_large_drop(unseen, total) {
        let mut pipe = redis::pipe();
        pipe.atomic().del(&[&keys.held, &keys.held_at]);
        if unseen > 0 {
            pipe.rename(&keys.unseen, &keys.removable);
        }
        pipe.query_async::<()>(redis)
            .await
            .map_err(|e| internal("clear documents for removal", e))?;
        return Ok(DecideUnseenResponse {
            decision: UnseenDecision::Remove,
            waiting: false,
        });
    }

    let held: usize = redis
        .scard(&keys.held)
        .await
        .map_err(|e| internal("read held documents", e))?;
    let held_at: Option<i64> = redis
        .get(&keys.held_at)
        .await
        .map_err(|e| internal("read held documents", e))?;
    let now = OffsetDateTime::now_utc().unix_timestamp();

    match held_at.filter(|_| held > 0) {
        None => {
            redis::pipe()
                .atomic()
                .rename(&keys.unseen, &keys.held)
                .expire(&keys.held, HELD_TTL_SECONDS)
                .set_ex(&keys.held_at, now, HELD_TTL_SECONDS as u64)
                .query_async::<()>(redis)
                .await
                .map_err(|e| internal("hold unseen documents", e))?;
        }
        Some(held_at)
            if started_at(run)?.unix_timestamp() >= held_at + MIN_SECONDS_BEFORE_SECOND_SYNC =>
        {
            // What is missing for the first time now waits for the next sync in turn.
            let (still_held,): (usize,) = redis::pipe()
                .atomic()
                .sinterstore(&keys.removable, &[&keys.unseen, &keys.held])
                .ignore()
                .expire(&keys.removable, RUN_TTL_SECONDS)
                .ignore()
                .sdiffstore(&keys.held, &[&keys.unseen, &keys.held])
                .expire(&keys.held, HELD_TTL_SECONDS)
                .ignore()
                .set_ex(&keys.held_at, now, HELD_TTL_SECONDS as u64)
                .ignore()
                .del(&keys.unseen)
                .ignore()
                .query_async(redis)
                .await
                .map_err(|e| internal("compare with held documents", e))?;
            return Ok(DecideUnseenResponse {
                decision: UnseenDecision::Remove,
                waiting: still_held > 0,
            });
        }
        Some(_) => {
            // What this sync did find is no longer missing.
            redis::cmd("SINTERSTORE")
                .arg(&keys.held)
                .arg(&keys.held)
                .arg(&keys.unseen)
                .query_async::<()>(redis)
                .await
                .map_err(|e| internal("compare with held documents", e))?;
            redis
                .expire::<_, ()>(&keys.held, HELD_TTL_SECONDS)
                .await
                .map_err(|e| internal("compare with held documents", e))?;
        }
    }
    warn!(
        source_id = %run.source_id,
        unseen,
        total,
        "Many documents are missing in the app at once. They stay until a later sync misses them too"
    );
    Ok(DecideUnseenResponse {
        decision: UnseenDecision::Wait,
        waiting: true,
    })
}

pub async fn sdk_remove_unseen(
    State(state): State<AppState>,
    Extension(caller): Extension<SdkCaller>,
    Path(sync_run_id): Path<String>,
) -> Result<Json<DocumentIdsResponse>, ApiError> {
    let run = caller.require_sync_run(&state, &sync_run_id).await?;
    let pool = state.db_pool.pool();
    let mut source_guard = pool
        .begin()
        .await
        .map_err(|e| internal("lock event source", e))?;
    lock_and_validate_sdk_event_source(&mut source_guard, &run.source_id).await?;
    // Checked again after waiting for the lock. A cancel can still miss this one page.
    let run = running_sync(&state, &caller, &sync_run_id).await?;

    let keys = Keys::new(&run);
    let mut redis = redis_connection(&state.redis_client).await?;
    let candidates: Vec<String> = redis::cmd("SPOP")
        .arg(&keys.removable)
        .arg(REMOVE_PAGE_SIZE)
        .query_async(&mut redis)
        .await
        .map_err(|e| internal("read documents for removal", e))?;
    let done = candidates.len() < REMOVE_PAGE_SIZE;

    let documents = DocumentRepository::new(pool);
    let queue = EventQueue::new(pool.clone());
    // A live update since the start may still be on its way to the index.
    let updating = queue
        .documents_queued_by_other_runs(&run, started_at(&run)?, &candidates)
        .await
        .map_err(|e| internal("check documents for removal", e))?;
    let mut document_ids = documents
        .filter_external_ids_indexed_before(&run.source_id, started_at(&run)?, &candidates)
        .await
        .map_err(|e| internal("check documents for removal", e))?;
    document_ids.retain(|id| !updating.contains(id));
    let events: Vec<ConnectorEvent> = document_ids
        .iter()
        .map(|document_id| ConnectorEvent::DocumentDeleted {
            sync_run_id: run.id.clone(),
            source_id: run.source_id.clone(),
            document_id: document_id.clone(),
        })
        .collect();
    queue
        .enqueue_batch(&run.source_id, &events)
        .await
        .map_err(|e| internal("queue removals", e))?;
    source_guard
        .commit()
        .await
        .map_err(|e| internal("unlock event source", e))?;

    if !document_ids.is_empty() {
        info!(
            source_id = %run.source_id,
            count = document_ids.len(),
            "Removing documents that are no longer in the app"
        );
    }
    Ok(Json(DocumentIdsResponse { document_ids, done }))
}

#[cfg(test)]
mod tests {
    use super::is_large_drop;

    #[test]
    fn a_drop_is_large_only_by_count_and_by_share() {
        assert!(!is_large_drop(50, 50));
        assert!(is_large_drop(51, 51));
        assert!(!is_large_drop(200, 1_000));
        assert!(is_large_drop(201, 1_000));
    }
}
