mod common;

use axum::http::{HeaderName, HeaderValue, StatusCode};
use axum_test::{TestResponse, TestServer, TestServerConfig};
use common::TEST_SOURCE_ID;
use omni_connector_manager::create_app;
use omni_connector_manager::scheduler::Scheduler;
use omni_connector_manager::source_cleanup::SourceCleanup;
use omni_connector_manager::sync_manager::{SyncError, TriggerType};
use redis::AsyncCommands;
use serde_json::json;
use shared::callers::CALLER_SECRET_HEADER;
use shared::db::repositories::{
    ConnectorOrigin, ConnectorRegistration, ConnectorRegistryRepository, DeliveryMode,
    ServiceCredentialsRepo, SourceReaders, SourceRepository, SourceTypeRegistration,
    SyncRunRepository,
};
use shared::models::{
    ActionCredentialScope, ActionDefinition, ActionMode, ActionOrigin, AuthType, ConnectorEvent,
    ConnectorManifest, DocumentMetadata, DocumentPermissions, IntegrationType, PersonSyncRecord,
    ServiceCredential, SyncStatus, SyncType,
};
use shared::queue::EventQueue;
use shared::test_utils::{TEST_AI_SECRET, TEST_WEB_SECRET};
use std::collections::HashMap;
use time::OffsetDateTime;

struct DummyConnectorEmitter<'a> {
    connector_id: &'static str,
    server: &'a TestServer,
    source_id: String,
    sync_run_id: String,
}

impl<'a> DummyConnectorEmitter<'a> {
    async fn emit(&self, event: ConnectorEvent) {
        self.server
            .post("/sdk/events")
            .add_header(
                HeaderName::from_static(CALLER_SECRET_HEADER),
                common::connector_header(self.connector_id),
            )
            .json(&json!({
                "sync_run_id": self.sync_run_id,
                "source_id": self.source_id,
                "event": event,
            }))
            .await
            .assert_status(StatusCode::OK);
    }
}

fn test_server(fixture: &common::TestFixture) -> TestServer {
    let config = TestServerConfig::builder()
        .default_content_type("application/json")
        .expect_success_by_default()
        .build();
    TestServer::new_with_config(fixture.app.clone(), config).unwrap()
}

fn test_server_no_expect(fixture: &common::TestFixture) -> TestServer {
    let config = TestServerConfig::builder()
        .default_content_type("application/json")
        .build();
    TestServer::new_with_config(fixture.app.clone(), config).unwrap()
}

async fn trigger_sync(server: &TestServer) -> String {
    let resp = server
        .post("/sync")
        .json(&json!({"source_id": TEST_SOURCE_ID}))
        .await;
    resp.assert_status(StatusCode::OK);
    let body: serde_json::Value = resp.json();
    body["sync_run_id"].as_str().unwrap().to_string()
}

async fn seed_source(pool: &sqlx::PgPool, source_type: &str, is_active: bool) -> String {
    let id = shared::utils::generate_ulid();
    let user_id = "01JGF7V3E0Y2R1X8P5Q7W9T4N6";
    sqlx::query(
        r#"
        INSERT INTO sources (id, name, source_type, scope, config, is_active, created_by, created_at, updated_at)
        VALUES ($1, 'Extra Source', $2, 'org', '{}', $3, $4, NOW(), NOW())
        "#,
    )
    .bind(&id)
    .bind(source_type)
    .bind(is_active)
    .bind(user_id)
    .execute(pool)
    .await
    .unwrap();
    id
}

async fn allow_write_tools(pool: &sqlx::PgPool, source_id: &str) {
    sqlx::query("UPDATE sources SET config = config || '{\"read_only\": false}' WHERE id = $1")
        .bind(source_id)
        .execute(pool)
        .await
        .unwrap();
}

async fn create_running_sync(pool: &sqlx::PgPool, source_id: &str) -> String {
    let repo = SyncRunRepository::new(pool);
    let sync_run = repo
        .create(source_id, shared::models::SyncType::Full, "manual")
        .await
        .unwrap();
    sync_run.id
}

async fn set_source_checkpoint(pool: &sqlx::PgPool, checkpoint: serde_json::Value) {
    sqlx::query("UPDATE sources SET checkpoint = $1 WHERE id = $2")
        .bind(checkpoint)
        .bind(TEST_SOURCE_ID)
        .execute(pool)
        .await
        .unwrap();
}

async fn get_source_checkpoint(pool: &sqlx::PgPool) -> Option<serde_json::Value> {
    sqlx::query_scalar("SELECT checkpoint FROM sources WHERE id = $1")
        .bind(TEST_SOURCE_ID)
        .fetch_one(pool)
        .await
        .unwrap()
}

// ============================================================================
// 1. test_sync_lifecycle — golden-path end-to-end
// ============================================================================
#[tokio::test]
async fn test_sync_lifecycle() {
    let fixture = common::setup_test_fixture().await.unwrap();
    let server = test_server(&fixture);
    let pool = fixture.state.db_pool.pool();
    let sync_run_repo = SyncRunRepository::new(pool);

    // Trigger sync
    let sync_run_id = trigger_sync(&server).await;

    let run = sync_run_repo
        .find_by_id(&sync_run_id)
        .await
        .unwrap()
        .unwrap();
    assert_eq!(run.status, SyncStatus::Running);

    let requests = fixture.mock_connector.get_sync_requests();
    assert_eq!(requests.len(), 1);
    assert_eq!(requests[0].source_id, TEST_SOURCE_ID);

    // SDK heartbeat
    server
        .post(&format!("/sdk/sync/{}/heartbeat", sync_run_id))
        .await
        .assert_status(StatusCode::OK);

    // SDK increment_scanned
    server
        .post(&format!("/sdk/sync/{}/scanned", sync_run_id))
        .json(&json!({"count": 5}))
        .await
        .assert_status(StatusCode::OK);
    server
        .post(&format!("/sdk/sync/{}/scanned", sync_run_id))
        .json(&json!({"count": 3}))
        .await
        .assert_status(StatusCode::OK);

    let run = sync_run_repo
        .find_by_id(&sync_run_id)
        .await
        .unwrap()
        .unwrap();
    assert_eq!(run.documents_scanned, 8);

    // Save run checkpoint — it is promoted to the source on successful complete.
    server
        .put(&format!("/sdk/sync/{}/checkpoint", sync_run_id))
        .json(&json!({"cursor": "abc"}))
        .await
        .assert_status(StatusCode::OK);

    // SDK complete atomically flips status and publishes the checkpoint.
    server
        .post(&format!("/sdk/sync/{}/complete", sync_run_id))
        .await
        .assert_status(StatusCode::OK);

    let run = sync_run_repo
        .find_by_id(&sync_run_id)
        .await
        .unwrap()
        .unwrap();
    assert_eq!(run.status, SyncStatus::Completed);
    assert_eq!(run.documents_scanned, 8);
    assert_eq!(run.documents_updated, 0);

    let source_row: (Option<serde_json::Value>,) =
        sqlx::query_as("SELECT checkpoint FROM sources WHERE id = $1")
            .bind(TEST_SOURCE_ID)
            .fetch_one(pool)
            .await
            .unwrap();
    assert_eq!(source_row.0.unwrap()["cursor"].as_str(), Some("abc"));
}

// ============================================================================
// 2. test_sync_trigger_guards — rejection paths
// ============================================================================
#[tokio::test]
async fn test_sync_trigger_guards() {
    let fixture = common::setup_test_fixture().await.unwrap();
    let server = test_server_no_expect(&fixture);
    let pool = fixture.state.db_pool.pool();

    // Nonexistent source → 404
    let resp = server
        .post("/sync")
        .json(&json!({"source_id": "nonexistent_source_id_00000"}))
        .await;
    resp.assert_status(StatusCode::NOT_FOUND);

    // Inactive source → 400
    let inactive_id = seed_source(pool, "local_files", false).await;
    let resp = server
        .post("/sync")
        .json(&json!({"source_id": inactive_id}))
        .await;
    resp.assert_status(StatusCode::BAD_REQUEST);
    let body: serde_json::Value = resp.json();
    assert!(
        body["error"]
            .as_str()
            .unwrap()
            .to_lowercase()
            .contains("inactive")
    );

    // Already running → 409
    let resp = server
        .post("/sync")
        .json(&json!({"source_id": TEST_SOURCE_ID}))
        .await;
    resp.assert_status(StatusCode::OK);

    let resp = server
        .post("/sync")
        .json(&json!({"source_id": TEST_SOURCE_ID}))
        .await;
    resp.assert_status(StatusCode::CONFLICT);
    let body: serde_json::Value = resp.json();
    assert!(
        body["error"]
            .as_str()
            .unwrap()
            .to_lowercase()
            .contains("already running")
    );

    // Concurrency limit (max_concurrent_syncs=2)
    let source2 = seed_source(pool, "local_files", true).await;
    let _run2 = create_running_sync(pool, &source2).await;
    // Now 2 running (TEST_SOURCE_ID + source2) → third rejected
    let source3 = seed_source(pool, "local_files", true).await;
    let resp = server
        .post("/sync")
        .json(&json!({"source_id": source3}))
        .await;
    resp.assert_status(StatusCode::CONFLICT);
    let body: serde_json::Value = resp.json();
    assert!(
        body["error"]
            .as_str()
            .unwrap()
            .to_lowercase()
            .contains("concurrency")
    );

    // Mock connector received exactly 1 sync request
    let requests = fixture.mock_connector.get_sync_requests();
    assert_eq!(requests.len(), 1);
}

// ============================================================================
// 3. test_sync_connector_failure — connector /sync returns 500
// ============================================================================
#[tokio::test]
async fn test_sync_connector_failure() {
    let fixture = common::setup_test_fixture().await.unwrap();
    let pool = fixture.state.db_pool.pool();

    fixture
        .mock_connector
        .set_sync_response(StatusCode::INTERNAL_SERVER_ERROR, json!({"error": "boom"}));

    let server = test_server_no_expect(&fixture);

    let resp = server
        .post("/sync")
        .json(&json!({"source_id": TEST_SOURCE_ID}))
        .await;
    resp.assert_status(StatusCode::INTERNAL_SERVER_ERROR);

    let repo = SyncRunRepository::new(pool);
    let runs = repo.find_all_running().await.unwrap();
    assert!(runs.is_empty());
}

#[tokio::test]
async fn test_realtime_unavailable_is_not_failed() {
    let fixture = common::setup_test_fixture().await.unwrap();
    let pool = fixture.state.db_pool.pool();

    fixture
        .mock_connector
        .set_sync_response(StatusCode::NOT_FOUND, json!({"error": "not available"}));

    let server = test_server_no_expect(&fixture);
    let resp = server
        .post("/sync")
        .json(&json!({"source_id": TEST_SOURCE_ID, "sync_mode": "realtime"}))
        .await;
    resp.assert_status(StatusCode::BAD_REQUEST);

    let repo = SyncRunRepository::new(pool);
    let runs = repo
        .list_runs_for_sync_types(&[TEST_SOURCE_ID.to_string()], &[SyncType::Realtime], 1)
        .await
        .unwrap();
    assert_eq!(runs.len(), 1);
    assert_eq!(runs[0].status, SyncStatus::Cancelled);
    assert_eq!(
        runs[0].error_message.as_deref(),
        Some("Realtime sync not available for this source")
    );
    assert!(repo.find_all_running().await.unwrap().is_empty());
}

// ============================================================================
// 4. test_cancel_sync — cancel flow + double-cancel error
// ============================================================================
#[tokio::test]
async fn test_cancel_sync() {
    let fixture = common::setup_test_fixture().await.unwrap();
    let server = test_server(&fixture);
    let pool = fixture.state.db_pool.pool();
    let sync_run_repo = SyncRunRepository::new(pool);

    let sync_run_id = trigger_sync(&server).await;

    server
        .post(&format!("/sync/{}/cancel", sync_run_id))
        .await
        .assert_status(StatusCode::OK);

    let run = sync_run_repo
        .find_by_id(&sync_run_id)
        .await
        .unwrap()
        .unwrap();
    assert_eq!(run.status, SyncStatus::Cancelled);

    let cancel_requests = fixture.mock_connector.get_cancel_requests();
    assert_eq!(cancel_requests.len(), 1);
    assert_eq!(cancel_requests[0].sync_run_id, sync_run_id);

    // Double-cancel → 400
    let server2 = test_server_no_expect(&fixture);
    let resp = server2.post(&format!("/sync/{}/cancel", sync_run_id)).await;
    resp.assert_status(StatusCode::BAD_REQUEST);
    let body: serde_json::Value = resp.json();
    assert!(
        body["error"]
            .as_str()
            .unwrap()
            .to_lowercase()
            .contains("not running")
    );
}

// ============================================================================
// 5. test_sync_failure_via_sdk — connector reports failure
// ============================================================================
#[tokio::test]
async fn test_sync_failure_via_sdk() {
    let fixture = common::setup_test_fixture().await.unwrap();
    let server = test_server(&fixture);
    let pool = fixture.state.db_pool.pool();
    let sync_run_repo = SyncRunRepository::new(pool);

    let sync_run_id = trigger_sync(&server).await;

    server
        .post(&format!("/sdk/sync/{}/fail", sync_run_id))
        .json(&json!({"error": "Out of memory"}))
        .await
        .assert_status(StatusCode::OK);

    let run = sync_run_repo
        .find_by_id(&sync_run_id)
        .await
        .unwrap()
        .unwrap();
    assert_eq!(run.status, SyncStatus::Failed);
    assert_eq!(run.error_message.as_deref(), Some("Out of memory"));
}

// ============================================================================
// 6. test_sdk_event_and_content — data-flow SDK endpoints
// ============================================================================
#[tokio::test]
async fn test_sdk_event_and_content() {
    let fixture = common::setup_test_fixture().await.unwrap();
    let server = test_server(&fixture);
    let pool = fixture.state.db_pool.pool();

    let sync_run_id = trigger_sync(&server).await;

    // Emit event
    let event = ConnectorEvent::DocumentCreated {
        sync_run_id: sync_run_id.clone(),
        source_id: TEST_SOURCE_ID.to_string(),
        document_id: "doc_001".to_string(),
        content_id: "content_001".to_string(),
        metadata: DocumentMetadata {
            title: Some("Test Doc".to_string()),
            author: None,
            created_at: None,
            updated_at: None,
            content_type: None,
            mime_type: Some("text/plain".to_string()),
            size: Some("100".to_string()),
            url: None,
            path: None,
            extra: None,
        },
        permissions: DocumentPermissions {
            public: true,
            users: vec![],
            groups: vec![],
        },
        attributes: None,
    };

    server
        .post("/sdk/events")
        .json(&json!({
            "sync_run_id": sync_run_id,
            "source_id": TEST_SOURCE_ID,
            "event": event
        }))
        .await
        .assert_status(StatusCode::OK);

    let event_queue = EventQueue::new(pool.clone());
    let stats = event_queue.get_queue_stats().await.unwrap();
    assert!(
        stats.pending >= 1,
        "Expected at least 1 pending event, got {}",
        stats.pending
    );

    // Store content
    let resp = server
        .post("/sdk/content")
        .json(&json!({
            "sync_run_id": sync_run_id,
            "content": "Hello World"
        }))
        .await;
    resp.assert_status(StatusCode::OK);
    let body: serde_json::Value = resp.json();
    let content_id = body["content_id"].as_str().unwrap();
    assert!(!content_id.is_empty());

    let stored = fixture
        .state
        .content_storage
        .get_text(content_id)
        .await
        .unwrap();
    assert_eq!(stored, "Hello World");
}

// ============================================================================
// 7. test_stale_sync_detection — verifies cancel is sent and next sync unblocked
// ============================================================================
#[tokio::test]
async fn test_stale_sync_detection() {
    let fixture = common::setup_test_fixture().await.unwrap();
    let server = test_server(&fixture);
    let pool = fixture.state.db_pool.pool();
    let sync_run_repo = SyncRunRepository::new(pool);

    // 1. Trigger sync via API — mock connector tracks source as active
    let sync_run_id = trigger_sync(&server).await;

    // 2. Backdate last_activity_at beyond the 1-minute timeout
    sqlx::query(
        "UPDATE sync_runs SET last_activity_at = NOW() - INTERVAL '10 minutes', started_at = NOW() - INTERVAL '10 minutes' WHERE id = $1",
    )
    .bind(&sync_run_id)
    .execute(pool)
    .await
    .unwrap();

    // 3. detect_stale_syncs should cancel on connector then mark failed
    let stale = fixture
        .state
        .sync_manager
        .detect_stale_syncs()
        .await
        .unwrap();
    assert!(
        stale.contains(&sync_run_id),
        "Expected stale sync_run_id in result"
    );

    // 4. Assert cancel request was received by mock connector
    let cancel_requests = fixture.mock_connector.get_cancel_requests();
    assert_eq!(
        cancel_requests.len(),
        1,
        "Expected exactly 1 cancel request"
    );
    assert_eq!(cancel_requests[0].sync_run_id, sync_run_id);

    // 5. Assert sync run is marked as failed
    let run = sync_run_repo
        .find_by_id(&sync_run_id)
        .await
        .unwrap()
        .unwrap();
    assert_eq!(run.status, SyncStatus::Failed);
    assert!(
        run.error_message
            .as_deref()
            .unwrap_or("")
            .contains("timed out"),
        "Expected 'timed out' in error, got: {:?}",
        run.error_message
    );

    // 6. Trigger another sync for the same source — must succeed, not 409
    let server2 = test_server_no_expect(&fixture);
    let resp = server2
        .post("/sync")
        .json(&json!({"source_id": TEST_SOURCE_ID}))
        .await;
    resp.assert_status(StatusCode::OK);
}

// ============================================================================
// 8. test_monitor_resumes_lost_sync — connector restart mid-sync
// ============================================================================
#[tokio::test]
async fn test_monitor_resumes_lost_sync() {
    let fixture = common::setup_test_fixture().await.unwrap();
    let server = test_server(&fixture);
    let pool = fixture.state.db_pool.pool();
    let sync_run_repo = SyncRunRepository::new(pool);

    let sync_run_id = trigger_sync(&server).await;
    assert_eq!(fixture.mock_connector.get_sync_requests().len(), 1);

    // Simulate connector crash + restart: kills the HTTP server, rebinds on
    // the same port, drops in-memory active_syncs. Recorded history is kept.
    fixture.mock_connector.restart().await.unwrap();

    fixture
        .state
        .sync_manager
        .monitor_running_syncs()
        .await
        .unwrap();

    // Existing row should still be running (not failed), and the connector
    // should have received a second /sync for the same sync_run_id.
    let run = sync_run_repo
        .find_by_id(&sync_run_id)
        .await
        .unwrap()
        .unwrap();
    assert_eq!(run.status, SyncStatus::Running);

    let requests = fixture.mock_connector.get_sync_requests();
    assert_eq!(requests.len(), 2, "expected an auto-resume /sync call");
    assert_eq!(requests[1].sync_run_id, sync_run_id);
    assert_eq!(requests[1].source_id, TEST_SOURCE_ID);
}

// ============================================================================
// 9. test_monitor_gives_up_after_max_resume_attempts
// ============================================================================
#[tokio::test]
async fn test_monitor_gives_up_after_max_resume_attempts() {
    let fixture = common::setup_test_fixture().await.unwrap();
    let server = test_server(&fixture);
    let pool = fixture.state.db_pool.pool();
    let sync_run_repo = SyncRunRepository::new(pool);

    let sync_run_id = trigger_sync(&server).await;

    // Each restart drops active_syncs, so every monitor pass sees
    // running=false and attempts a resume. After 3 resumes, the 4th pass
    // should mark the row failed.
    for _ in 0..4 {
        fixture.mock_connector.restart().await.unwrap();
        fixture
            .state
            .sync_manager
            .monitor_running_syncs()
            .await
            .unwrap();
    }

    let run = sync_run_repo
        .find_by_id(&sync_run_id)
        .await
        .unwrap()
        .unwrap();
    assert_eq!(run.status, SyncStatus::Failed);
    assert!(
        run.error_message
            .as_deref()
            .unwrap_or("")
            .contains("auto-resume gave up"),
        "unexpected error message: {:?}",
        run.error_message
    );

    // 3 successful resume attempts + 1 original trigger = 4 /sync calls.
    let requests = fixture.mock_connector.get_sync_requests();
    assert_eq!(requests.len(), 4);
}

// ============================================================================
// 10. test_monitor_noop_when_connector_reports_running
// ============================================================================
#[tokio::test]
async fn test_monitor_noop_when_connector_reports_running() {
    let fixture = common::setup_test_fixture().await.unwrap();
    let server = test_server(&fixture);
    let pool = fixture.state.db_pool.pool();
    let sync_run_repo = SyncRunRepository::new(pool);

    let sync_run_id = trigger_sync(&server).await;

    fixture
        .state
        .sync_manager
        .monitor_running_syncs()
        .await
        .unwrap();

    let run = sync_run_repo
        .find_by_id(&sync_run_id)
        .await
        .unwrap()
        .unwrap();
    assert_eq!(run.status, SyncStatus::Running);
    assert_eq!(
        fixture.mock_connector.get_sync_requests().len(),
        1,
        "monitor must not re-trigger when connector says sync is running"
    );
}

// ============================================================================
// 11. test_monitor_tolerates_404_status_endpoint
// ============================================================================
#[tokio::test]
async fn test_monitor_tolerates_404_status_endpoint() {
    let fixture = common::setup_test_fixture().await.unwrap();
    let server = test_server(&fixture);
    let pool = fixture.state.db_pool.pool();
    let sync_run_repo = SyncRunRepository::new(pool);

    let sync_run_id = trigger_sync(&server).await;

    // Simulates a connector that doesn't implement GET /sync/{id}
    // (current Rust connectors). Monitor must treat 404 as a no-op and
    // leave the row alone.
    fixture.mock_connector.set_status_endpoint_enabled(false);

    fixture
        .state
        .sync_manager
        .monitor_running_syncs()
        .await
        .unwrap();

    let run = sync_run_repo
        .find_by_id(&sync_run_id)
        .await
        .unwrap()
        .unwrap();
    assert_eq!(run.status, SyncStatus::Running);
    assert_eq!(fixture.mock_connector.get_sync_requests().len(), 1);
}

// ============================================================================
// 12. test_monitor_marks_failed_when_connector_unregistered
// ============================================================================
#[tokio::test]
async fn test_monitor_marks_failed_when_connector_unregistered() {
    let fixture = common::setup_test_fixture().await.unwrap();
    let server = test_server(&fixture);
    let pool = fixture.state.db_pool.pool();
    let sync_run_repo = SyncRunRepository::new(pool);

    let sync_run_id = trigger_sync(&server).await;

    // Simulate the Redis registration TTL expiring: the connector has been
    // down long enough that the manager no longer knows its URL.
    let mut redis_conn = fixture
        .state
        .redis_client
        .get_multiplexed_async_connection()
        .await
        .unwrap();
    let _: () = redis_conn
        .del("connector:manifest:filesystem")
        .await
        .unwrap();

    // The first pass is a grace period. After it, MAX_RESUME_ATTEMPTS = 3, so
    // the fifth pass exceeds the cap and marks the row failed.
    for pass in 1..=5 {
        let run = sync_run_repo
            .find_by_id(&sync_run_id)
            .await
            .unwrap()
            .unwrap();
        assert_eq!(run.status, SyncStatus::Running, "before pass {pass}");
        fixture
            .state
            .sync_manager
            .monitor_running_syncs()
            .await
            .unwrap();
    }

    let run = sync_run_repo
        .find_by_id(&sync_run_id)
        .await
        .unwrap()
        .unwrap();
    assert_eq!(run.status, SyncStatus::Failed);
    assert!(
        run.error_message
            .as_deref()
            .unwrap_or("")
            .contains("auto-resume gave up"),
        "unexpected error: {:?}",
        run.error_message
    );
}

// ============================================================================
// 13. test_monitor_treats_unreachable_connector_as_lost
// ============================================================================
#[tokio::test]
async fn test_monitor_treats_unreachable_connector_as_lost() {
    let fixture = common::setup_test_fixture().await.unwrap();
    let server = test_server(&fixture);
    let pool = fixture.state.db_pool.pool();
    let sync_run_repo = SyncRunRepository::new(pool);

    let sync_run_id = trigger_sync(&server).await;

    // Connector is down but its Redis registration is still present — the
    // situation during the first 90s of a connector outage.
    fixture.mock_connector.stop().await;

    for _ in 0..4 {
        fixture
            .state
            .sync_manager
            .monitor_running_syncs()
            .await
            .unwrap();
    }

    let run = sync_run_repo
        .find_by_id(&sync_run_id)
        .await
        .unwrap()
        .unwrap();
    assert_eq!(run.status, SyncStatus::Failed);
    assert!(
        run.error_message
            .as_deref()
            .unwrap_or("")
            .contains("auto-resume gave up"),
        "unexpected error: {:?}",
        run.error_message
    );
}

// ============================================================================
// 14. test_source_cleanup — deleted source document + row cleanup
// ============================================================================

async fn seed_deleted_source_with_documents(
    pool: &sqlx::PgPool,
    doc_count: usize,
) -> (String, Vec<String>) {
    let source_id = shared::utils::generate_ulid();
    let user_id = "01JGF7V3E0Y2R1X8P5Q7W9T4N6";

    sqlx::query(
        r#"
        INSERT INTO sources (id, name, source_type, config, is_active, is_deleted, created_by, created_at, updated_at)
        VALUES ($1, 'Deleted Source', 'local_files', '{}', false, true, $2, NOW(), NOW())
        "#,
    )
    .bind(&source_id)
    .bind(user_id)
    .execute(pool)
    .await
    .unwrap();

    let mut doc_ids = Vec::with_capacity(doc_count);
    for i in 0..doc_count {
        let doc_id = shared::utils::generate_ulid();
        sqlx::query(
            r#"
            INSERT INTO documents (id, source_id, external_id, title, metadata, permissions, created_at, updated_at, last_indexed_at)
            VALUES ($1, $2, $3, $4, '{}', '[]', NOW(), NOW(), NOW())
            "#,
        )
        .bind(&doc_id)
        .bind(&source_id)
        .bind(format!("ext_{}", i))
        .bind(format!("Doc {}", i))
        .execute(pool)
        .await
        .unwrap();
        doc_ids.push(doc_id);
    }

    (source_id, doc_ids)
}

#[tokio::test]
async fn test_source_cleanup_queues_people_deactivation_before_source_deletion() {
    let fixture = common::setup_test_fixture().await.unwrap();
    let pool = fixture.state.db_pool.pool();
    let (source_id, _) = seed_deleted_source_with_documents(pool, 0).await;
    let person_id = shared::utils::generate_ulid();
    sqlx::query(
        "INSERT INTO people (id,email,is_active,source_data) VALUES ($1,'cleanup@example.com',true,jsonb_build_object($2::text,jsonb_build_object('external_id','EMP')))",
    )
    .bind(&person_id)
    .bind(&source_id)
    .execute(pool)
    .await
    .unwrap();

    let ordinary_run = create_running_sync(pool, &source_id).await;
    EventQueue::new(pool.clone())
        .enqueue(
            &source_id,
            &ConnectorEvent::PersonSync {
                sync_run_id: ordinary_run.clone(),
                source_id: source_id.clone(),
                person: PersonSyncRecord {
                    external_id: "LATE".into(),
                    email: "late@example.com".into(),
                    display_name: None,
                    given_name: None,
                    middle_name: None,
                    surname: None,
                    job_title: None,
                    department: None,
                    division: None,
                    company_name: None,
                    office_location: None,
                    work_country: None,
                    employee_id: None,
                    employee_type: None,
                    cost_center: None,
                    grade: None,
                    band: None,
                    confirmation_status: None,
                    employment_start_date: None,
                    employment_end_date: None,
                    phone: None,
                    is_active: None,
                    top_department: None,
                    manager_external_id: None,
                    source_updated_at: None,
                    directory_tier: None,
                },
            },
        )
        .await
        .unwrap();

    SourceCleanup::cleanup_deleted_sources(pool).await;
    let ordinary_pending: i64 = sqlx::query_scalar(
        "SELECT count(*) FROM connector_events_queue WHERE source_id=$1 AND event_type='person_sync' AND status='pending'",
    )
    .bind(&source_id)
    .fetch_one(pool)
    .await
    .unwrap();
    assert_eq!(ordinary_pending, 1);
    let cleanup_events: i64 = sqlx::query_scalar(
        "SELECT count(*) FROM connector_events_queue WHERE source_id=$1 AND event_type='person_deleted'",
    )
    .bind(&source_id)
    .fetch_one(pool)
    .await
    .unwrap();
    assert_eq!(
        cleanup_events, 0,
        "ordinary person mutation must quiesce first"
    );

    sqlx::query("UPDATE connector_events_queue SET status='completed' WHERE sync_run_id=$1")
        .bind(&ordinary_run)
        .execute(pool)
        .await
        .unwrap();
    sqlx::query(
        "INSERT INTO people (id,email,is_active,source_data) VALUES ($1,'late@example.com',true,jsonb_build_object($2::text,jsonb_build_object('external_id','LATE')))",
    )
    .bind(shared::utils::generate_ulid())
    .bind(&source_id)
    .execute(pool)
    .await
    .unwrap();
    SourceCleanup::cleanup_deleted_sources(pool).await;

    let source_count: i64 = sqlx::query_scalar("SELECT count(*) FROM sources WHERE id=$1")
        .bind(&source_id)
        .fetch_one(pool)
        .await
        .unwrap();
    assert_eq!(source_count, 1);
    let queued: i64 = sqlx::query_scalar(
        "SELECT count(*) FROM connector_events_queue q JOIN sync_runs r ON r.id=q.sync_run_id WHERE q.source_id=$1 AND q.event_type='person_deleted' AND q.status='pending' AND r.trigger_type='source_cleanup' AND q.payload->>'email' IN ('cleanup@example.com','late@example.com')",
    )
    .bind(&source_id)
    .fetch_one(pool)
    .await
    .unwrap();
    assert_eq!(
        queued, 2,
        "cleanup must include data from the ordinary mutation"
    );

    SourceCleanup::cleanup_deleted_sources(pool).await;
    let cleanup_events: i64 = sqlx::query_scalar(
        "SELECT count(*) FROM connector_events_queue WHERE source_id=$1 AND event_type='person_deleted'",
    )
    .bind(&source_id).fetch_one(pool).await.unwrap();
    assert_eq!(cleanup_events, 2, "pending cleanup must be idempotent");

    sqlx::query("UPDATE connector_events_queue SET status='completed' WHERE source_id=$1 AND event_type='person_deleted'")
        .bind(&source_id).execute(pool).await.unwrap();
    sqlx::query(
        "UPDATE people SET source_data=source_data-$1, is_active=false WHERE source_data ? $1",
    )
    .bind(&source_id)
    .execute(pool)
    .await
    .unwrap();
    SourceCleanup::cleanup_deleted_sources(pool).await;
    let source_count: i64 = sqlx::query_scalar("SELECT count(*) FROM sources WHERE id=$1")
        .bind(&source_id)
        .fetch_one(pool)
        .await
        .unwrap();
    assert_eq!(
        source_count, 0,
        "reconciled source should be physically deleted"
    );
}

#[tokio::test]
async fn test_source_cleanup() {
    let fixture = common::setup_test_fixture().await.unwrap();
    let pool = fixture.state.db_pool.pool();

    let (source_id, _doc_ids) = seed_deleted_source_with_documents(pool, 3).await;

    // Verify setup: 3 documents exist
    let (doc_count,): (i64,) =
        sqlx::query_as("SELECT COUNT(*) FROM documents WHERE source_id = $1")
            .bind(&source_id)
            .fetch_one(pool)
            .await
            .unwrap();
    assert_eq!(doc_count, 3);

    // First call: deletes documents, source row remains
    SourceCleanup::cleanup_deleted_sources(pool).await;

    let (doc_count,): (i64,) =
        sqlx::query_as("SELECT COUNT(*) FROM documents WHERE source_id = $1")
            .bind(&source_id)
            .fetch_one(pool)
            .await
            .unwrap();
    assert_eq!(
        doc_count, 0,
        "All documents should be deleted after first cleanup call"
    );

    let (source_count,): (i64,) = sqlx::query_as("SELECT COUNT(*) FROM sources WHERE id = $1")
        .bind(&source_id)
        .fetch_one(pool)
        .await
        .unwrap();
    assert_eq!(
        source_count, 1,
        "Source row should still exist after first cleanup call"
    );

    // Second call: no documents remain, so source row is deleted
    SourceCleanup::cleanup_deleted_sources(pool).await;

    let (source_count,): (i64,) = sqlx::query_as("SELECT COUNT(*) FROM sources WHERE id = $1")
        .bind(&source_id)
        .fetch_one(pool)
        .await
        .unwrap();
    assert_eq!(
        source_count, 0,
        "Source row should be deleted after second cleanup call"
    );
}

#[tokio::test]
async fn test_source_cleanup_pending_non_person_event_blocks_source_deletion() {
    let fixture = common::setup_test_fixture().await.unwrap();
    let pool = fixture.state.db_pool.pool();
    let (source_id, _) = seed_deleted_source_with_documents(pool, 0).await;

    fn doc_event(sync_run_id: &str, source_id: &str, document_id: &str) -> ConnectorEvent {
        ConnectorEvent::DocumentCreated {
            sync_run_id: sync_run_id.to_string(),
            source_id: source_id.to_string(),
            document_id: document_id.to_string(),
            content_id: format!("{document_id}-content"),
            metadata: DocumentMetadata::default(),
            permissions: DocumentPermissions {
                public: false,
                users: vec![],
                groups: vec![],
            },
            attributes: None,
        }
    }

    // A document already written by a settled event.
    sqlx::query(
        r#"
        INSERT INTO documents (id, source_id, external_id, title, metadata, permissions, created_at, updated_at, last_indexed_at)
        VALUES ($1, $2, 'ext-existing', 'Existing', '{}', '[]', NOW(), NOW(), NOW())
        "#,
    )
    .bind(shared::utils::generate_ulid())
    .bind(&source_id)
    .execute(pool)
    .await
    .unwrap();

    // An already-admitted (pending) document event must quiesce before any
    // document deletion or source deletion — otherwise a processing event's
    // document write could land after the cleanup DELETE and be orphaned by
    // the physical source deletion.
    let run_id = create_running_sync(pool, &source_id).await;
    let pending_id = EventQueue::new(pool.clone())
        .enqueue(&source_id, &doc_event(&run_id, &source_id, "doc-1"))
        .await
        .unwrap();

    // A failed event simulates a processing -> failed transition that the
    // cleanup pass cannot observe atomically. It must be dead-lettered under
    // the lock, and the dead-letter must survive the early return (commit, not
    // rollback) so it can never be retried behind a deleted source.
    let failed_id = EventQueue::new(pool.clone())
        .enqueue(&source_id, &doc_event(&run_id, &source_id, "doc-2"))
        .await
        .unwrap();
    sqlx::query("UPDATE connector_events_queue SET status='failed' WHERE id=$1")
        .bind(&failed_id)
        .execute(pool)
        .await
        .unwrap();

    SourceCleanup::cleanup_deleted_sources(pool).await;

    // Unresolved events block document deletion AND source deletion: the
    // settled document must survive this pass untouched.
    let (doc_count,): (i64,) = sqlx::query_as("SELECT count(*) FROM documents WHERE source_id=$1")
        .bind(&source_id)
        .fetch_one(pool)
        .await
        .unwrap();
    assert_eq!(
        doc_count, 1,
        "documents must not be deleted while events are unresolved"
    );
    let (source_count,): (i64,) = sqlx::query_as("SELECT count(*) FROM sources WHERE id=$1")
        .bind(&source_id)
        .fetch_one(pool)
        .await
        .unwrap();
    assert_eq!(
        source_count, 1,
        "pending non-person event must prevent physical source deletion"
    );
    let (pending,): (i64,) = sqlx::query_as(
        "SELECT count(*) FROM connector_events_queue WHERE id=$1 AND status='pending'",
    )
    .bind(&pending_id)
    .fetch_one(pool)
    .await
    .unwrap();
    assert_eq!(pending, 1, "pending document event must remain pending");
    let (dead,): (i64,) = sqlx::query_as(
        "SELECT count(*) FROM connector_events_queue WHERE id=$1 AND status='dead_letter'",
    )
    .bind(&failed_id)
    .fetch_one(pool)
    .await
    .unwrap();
    assert_eq!(
        dead, 1,
        "failed non-person event must be dead-lettered under the lock and stay dead-lettered across the early return"
    );

    // Once the pending event settles, the next pass deletes the documents
    // (bounded batch), then a final pass removes the source row.
    sqlx::query("UPDATE connector_events_queue SET status='completed' WHERE id=$1")
        .bind(&pending_id)
        .execute(pool)
        .await
        .unwrap();
    SourceCleanup::cleanup_deleted_sources(pool).await;
    let (doc_count,): (i64,) = sqlx::query_as("SELECT count(*) FROM documents WHERE source_id=$1")
        .bind(&source_id)
        .fetch_one(pool)
        .await
        .unwrap();
    assert_eq!(
        doc_count, 0,
        "documents must be deleted only after all admitted events settle"
    );
    let (source_count,): (i64,) = sqlx::query_as("SELECT count(*) FROM sources WHERE id=$1")
        .bind(&source_id)
        .fetch_one(pool)
        .await
        .unwrap();
    assert_eq!(
        source_count, 1,
        "source must outlive the bounded document deletion pass"
    );

    SourceCleanup::cleanup_deleted_sources(pool).await;
    let (source_count,): (i64,) = sqlx::query_as("SELECT count(*) FROM sources WHERE id=$1")
        .bind(&source_id)
        .fetch_one(pool)
        .await
        .unwrap();
    assert_eq!(
        source_count, 0,
        "source must be deleted once all admitted events settle"
    );
}

// ============================================================================
// Checkpoint regression coverage
// ============================================================================
#[tokio::test]
async fn test_initial_sync_request_uses_latest_successful_source_checkpoint() {
    let fixture = common::setup_test_fixture().await.unwrap();
    let server = test_server(&fixture);
    let pool = fixture.state.db_pool.pool();

    set_source_checkpoint(pool, json!({"cursor": "last-success"})).await;

    let sync_run_id = trigger_sync(&server).await;
    let requests = fixture.mock_connector.get_sync_requests();
    assert_eq!(requests.len(), 1);
    assert_eq!(requests[0].sync_run_id, sync_run_id);
    assert!(!requests[0].is_resume);
    assert_eq!(
        requests[0].checkpoint.as_ref().unwrap()["cursor"].as_str(),
        Some("last-success")
    );
}

#[tokio::test]
async fn test_full_sync_resume_prefers_run_checkpoint_over_source_checkpoint() {
    let fixture = common::setup_test_fixture().await.unwrap();
    let server = test_server(&fixture);
    let pool = fixture.state.db_pool.pool();

    set_source_checkpoint(pool, json!({"cursor": "previous-success"})).await;
    let sync_run_id = trigger_sync(&server).await;

    server
        .put(&format!("/sdk/sync/{}/checkpoint", sync_run_id))
        .json(&json!({"cursor": "current-run"}))
        .await
        .assert_status(StatusCode::OK);

    fixture.mock_connector.restart().await.unwrap();
    fixture
        .state
        .sync_manager
        .monitor_running_syncs()
        .await
        .unwrap();

    let requests = fixture.mock_connector.get_sync_requests();
    assert_eq!(requests.len(), 2, "expected resume /sync call");
    assert!(requests[1].is_resume);
    assert_eq!(
        requests[1].checkpoint.as_ref().unwrap()["cursor"].as_str(),
        Some("current-run")
    );
}

#[tokio::test]
async fn test_resume_falls_back_to_source_checkpoint_before_first_run_checkpoint() {
    let fixture = common::setup_test_fixture().await.unwrap();
    let server = test_server(&fixture);
    let pool = fixture.state.db_pool.pool();

    set_source_checkpoint(pool, json!({"cursor": "last-success"})).await;
    let sync_run_id = trigger_sync(&server).await;

    fixture.mock_connector.restart().await.unwrap();
    fixture
        .state
        .sync_manager
        .monitor_running_syncs()
        .await
        .unwrap();

    let requests = fixture.mock_connector.get_sync_requests();
    assert_eq!(requests.len(), 2);
    assert_eq!(requests[1].sync_run_id, sync_run_id);
    assert!(requests[1].is_resume);
    assert_eq!(
        requests[1].checkpoint.as_ref().unwrap()["cursor"].as_str(),
        Some("last-success")
    );
}

#[tokio::test]
async fn test_failed_or_cancelled_run_checkpoint_is_not_promoted() {
    let fixture = common::setup_test_fixture().await.unwrap();
    let server = test_server(&fixture);
    let pool = fixture.state.db_pool.pool();

    set_source_checkpoint(pool, json!({"cursor": "previous-success"})).await;
    let sync_run_id = trigger_sync(&server).await;

    server
        .put(&format!("/sdk/sync/{}/checkpoint", sync_run_id))
        .json(&json!({"cursor": "failed-run"}))
        .await
        .assert_status(StatusCode::OK);
    server
        .post(&format!("/sdk/sync/{}/fail", sync_run_id))
        .json(&json!({"error": "boom"}))
        .await
        .assert_status(StatusCode::OK);

    let checkpoint = get_source_checkpoint(pool).await.unwrap();
    assert_eq!(checkpoint["cursor"].as_str(), Some("previous-success"));
}

#[tokio::test]
async fn test_completion_promotes_checkpoint_and_preserves_connector_metadata() {
    let fixture = common::setup_test_fixture().await.unwrap();
    let server = test_server(&fixture);
    let pool = fixture.state.db_pool.pool();

    sqlx::query("UPDATE sources SET connector_state = $1 WHERE id = $2")
        .bind(json!({"webhook_id": "wh-1"}))
        .bind(TEST_SOURCE_ID)
        .execute(pool)
        .await
        .unwrap();

    let sync_run_id = trigger_sync(&server).await;
    let before: time::OffsetDateTime =
        sqlx::query_scalar("SELECT updated_at FROM sources WHERE id = $1")
            .bind(TEST_SOURCE_ID)
            .fetch_one(pool)
            .await
            .unwrap();

    server
        .put(&format!("/sdk/sync/{}/checkpoint", sync_run_id))
        .json(&json!({"cursor": "completed"}))
        .await
        .assert_status(StatusCode::OK);
    server
        .post(&format!("/sdk/sync/{}/complete", sync_run_id))
        .await
        .assert_status(StatusCode::OK);

    let row: (
        Option<serde_json::Value>,
        Option<serde_json::Value>,
        time::OffsetDateTime,
    ) = sqlx::query_as("SELECT checkpoint, connector_state, updated_at FROM sources WHERE id = $1")
        .bind(TEST_SOURCE_ID)
        .fetch_one(pool)
        .await
        .unwrap();
    assert_eq!(row.0.unwrap()["cursor"].as_str(), Some("completed"));
    assert_eq!(row.1.unwrap()["webhook_id"].as_str(), Some("wh-1"));
    assert!(row.2 >= before);
}

#[tokio::test]
async fn test_incremental_after_failed_sync_starts_from_previous_successful_checkpoint() {
    let fixture = common::setup_test_fixture().await.unwrap();
    let server = test_server(&fixture);
    let pool = fixture.state.db_pool.pool();
    let sync_run_repo = SyncRunRepository::new(pool);

    let completed = sync_run_repo
        .create(TEST_SOURCE_ID, SyncType::Full, "manual")
        .await
        .unwrap();
    sync_run_repo
        .update_checkpoint(&completed.id, json!({"cursor": "successful"}))
        .await
        .unwrap();
    sync_run_repo
        .complete_and_publish_checkpoint(&completed.id)
        .await
        .unwrap();

    let failed = sync_run_repo
        .create(TEST_SOURCE_ID, SyncType::Incremental, "manual")
        .await
        .unwrap();
    sync_run_repo
        .update_checkpoint(&failed.id, json!({"cursor": "failed"}))
        .await
        .unwrap();
    sync_run_repo.mark_failed(&failed.id, "boom").await.unwrap();

    let resp = server
        .post("/sync")
        .json(&json!({"source_id": TEST_SOURCE_ID, "sync_mode": "incremental"}))
        .await;
    resp.assert_status(StatusCode::OK);

    let requests = fixture.mock_connector.get_sync_requests();
    assert_eq!(requests.len(), 1);
    assert_eq!(requests[0].sync_mode, "incremental");
    assert_eq!(
        requests[0].checkpoint.as_ref().unwrap()["cursor"].as_str(),
        Some("successful")
    );
}

fn person_event(run: &str, source: &str, email: &str) -> ConnectorEvent {
    ConnectorEvent::PersonDeleted {
        sync_run_id: run.into(),
        source_id: source.into(),
        email: email.into(),
    }
}

#[tokio::test]
async fn sdk_event_rejects_mismatched_event_context_and_run_ownership() {
    let fixture = common::setup_test_fixture().await.unwrap();
    let server = test_server_no_expect(&fixture);
    let pool = fixture.state.db_pool.pool();
    let run = create_running_sync(pool, TEST_SOURCE_ID).await;
    let other_source = seed_source(pool, "local_files", true).await;
    let response = server
        .post("/sdk/events")
        .json(&json!({
            "sync_run_id": run, "source_id": TEST_SOURCE_ID,
            "event": person_event(&run, &other_source, "01J00000000000000000000001")
        }))
        .await;
    response.assert_status(StatusCode::BAD_REQUEST);

    let response = server
        .post("/sdk/events")
        .json(&json!({
            "sync_run_id": run, "source_id": other_source,
            "event": person_event(&run, &other_source, "01J00000000000000000000001")
        }))
        .await;
    response.assert_status(StatusCode::BAD_REQUEST);

    sqlx::query("UPDATE sync_runs SET status = 'completed' WHERE id = $1")
        .bind(&run)
        .execute(pool)
        .await
        .unwrap();
    let response = server
        .post("/sdk/events")
        .json(&json!({
            "sync_run_id": run, "source_id": TEST_SOURCE_ID,
            "event": person_event(&run, TEST_SOURCE_ID, "01J00000000000000000000002")
        }))
        .await;
    response.assert_status(StatusCode::BAD_REQUEST);
    response.assert_text_contains("running sync run");
}

#[tokio::test]
async fn sdk_event_rejects_deleted_source_before_enqueue() {
    let fixture = common::setup_test_fixture().await.unwrap();
    let server = test_server_no_expect(&fixture);
    let pool = fixture.state.db_pool.pool();
    let run = create_running_sync(pool, TEST_SOURCE_ID).await;
    sqlx::query("UPDATE sources SET is_deleted=true WHERE id=$1")
        .bind(TEST_SOURCE_ID)
        .execute(pool)
        .await
        .unwrap();
    let before: i64 = sqlx::query_scalar("SELECT count(*) FROM connector_events_queue")
        .fetch_one(pool)
        .await
        .unwrap();

    let response = server
        .post("/sdk/events")
        .json(&json!({
            "sync_run_id": run, "source_id": TEST_SOURCE_ID,
            "event": person_event(&run, TEST_SOURCE_ID, "deleted@example.com")
        }))
        .await;
    response.assert_status(StatusCode::BAD_REQUEST);
    response.assert_text_contains("deleted source");

    let after: i64 = sqlx::query_scalar("SELECT count(*) FROM connector_events_queue")
        .fetch_one(pool)
        .await
        .unwrap();
    assert_eq!(before, after);
}

#[tokio::test]
async fn sdk_batch_rejects_mixed_context_atomically() {
    let fixture = common::setup_test_fixture().await.unwrap();
    let server = test_server_no_expect(&fixture);
    let pool = fixture.state.db_pool.pool();
    let run = create_running_sync(pool, TEST_SOURCE_ID).await;
    let before: i64 = sqlx::query_scalar("SELECT count(*) FROM connector_events_queue")
        .fetch_one(pool)
        .await
        .unwrap();
    let response = server
        .post("/sdk/events/batch")
        .json(&json!({
            "sync_run_id": run, "source_id": TEST_SOURCE_ID,
            "events": [
                person_event(&run, TEST_SOURCE_ID, "01J00000000000000000000001"),
                person_event("wrong-run", TEST_SOURCE_ID, "01J00000000000000000000002")
            ]
        }))
        .await;
    response.assert_status(StatusCode::BAD_REQUEST);
    let after: i64 = sqlx::query_scalar("SELECT count(*) FROM connector_events_queue")
        .fetch_one(pool)
        .await
        .unwrap();
    assert_eq!(before, after);
}

async fn wait_for_person_queue(
    pool: &sqlx::PgPool,
    sync_run_ids: &[&str],
    expected: i64,
    timeout: std::time::Duration,
) {
    let start = std::time::Instant::now();
    loop {
        let completed: i64 = sqlx::query_scalar(
            "SELECT count(*) FROM connector_events_queue WHERE sync_run_id=ANY($1) AND status='completed'",
        )
        .bind(sync_run_ids)
        .fetch_one(pool)
        .await
        .unwrap();
        if completed == expected {
            return;
        }
        if start.elapsed() > timeout {
            let details: Vec<(String, String, Option<String>)> = sqlx::query_as(
                "SELECT event_type, status, substring(error_message from 1 for 200) FROM connector_events_queue WHERE sync_run_id=ANY($1) AND status<>'completed' ORDER BY id",
            )
            .bind(sync_run_ids)
            .fetch_all(pool)
            .await
            .unwrap();
            let incomplete: i64 = details.len() as i64;
            let detail_str: String = details
                .iter()
                .map(|(et, st, err)| format!("  {} status={} err={:?}", et, st, err))
                .collect::<Vec<_>>()
                .join("\n");
            panic!(
                "Person sync test timed out after {:.1}s: completed={}, incomplete={}\n{}completed events:\n{}",
                timeout.as_secs_f64(),
                completed,
                incomplete,
                detail_str,
                {
                    let completed_details: Vec<(String, String)> = sqlx::query_as(
                        "SELECT event_type, status FROM connector_events_queue WHERE sync_run_id=ANY($1) AND status='completed' ORDER BY id"
                    )
                    .bind(sync_run_ids)
                    .fetch_all(pool)
                    .await
                    .unwrap();
                    completed_details
                        .iter()
                        .map(|(et, st)| format!("  {} status={}", et, st))
                        .collect::<Vec<_>>()
                        .join("\n")
                }
            );
        }
        tokio::time::sleep(std::time::Duration::from_millis(100)).await;
    }
}

async fn wait_for_people_rows(pool: &sqlx::PgPool, source_id: &str) {
    let start = std::time::Instant::now();
    loop {
        let ready: bool = sqlx::query_scalar(
            r#"
            SELECT
                (SELECT count(*) FROM people) = 3
                AND EXISTS (
                    SELECT 1 FROM people
                    WHERE email='shared@example.com' AND source_data ? $1
                )
                AND EXISTS (
                    SELECT 1 FROM people
                    WHERE email='doc-only@example.com'
                )
            "#,
        )
        .bind(source_id)
        .fetch_one(pool)
        .await
        .unwrap();
        if ready {
            return;
        }
        assert!(
            start.elapsed() <= std::time::Duration::from_secs(15),
            "timed out waiting for implicit and explicit people writes"
        );
        tokio::time::sleep(std::time::Duration::from_millis(100)).await;
    }
}

#[tokio::test]
async fn person_sync_and_document_extraction_merge_correctly() {
    use shared::models::{DocumentMetadata, DocumentPermissions, PersonSyncRecord};

    let fixture = common::setup_test_fixture().await.unwrap();
    let server = test_server(&fixture);
    let pool = fixture.state.db_pool.pool();
    let user_id = "01JGF7V3E0Y2R1X8P5Q7W9T4N6";

    // Seed two sources
    let source_a = shared::utils::generate_ulid();
    let source_b = shared::utils::generate_ulid();
    sqlx::query(
        "INSERT INTO sources (id,name,source_type,config,is_active,created_by,created_at,updated_at) VALUES ($1,'PersonSync Source','darwinbox','{}',true,$2,NOW(),NOW())",
    )
    .bind(&source_a)
    .bind(user_id)
    .execute(pool)
    .await
    .unwrap();
    sqlx::query(
        "INSERT INTO sources (id,name,source_type,config,is_active,created_by,created_at,updated_at) VALUES ($1,'Document Source','local_files','{}',true,$2,NOW(),NOW())",
    )
    .bind(&source_b)
    .bind(user_id)
    .execute(pool)
    .await
    .unwrap();

    // Create running sync runs for both
    let run_a = create_running_sync(pool, &source_a).await;
    let run_b = create_running_sync(pool, &source_b).await;

    // Start indexer QueueProcessor in background
    let indexer_state = fixture.indexer_state();
    let processor = omni_indexer::QueueProcessor::new(indexer_state)
        .with_poll_interval(std::time::Duration::from_millis(100))
        .with_batch_size(1)
        .with_full_batch_size(1)
        .with_full_max_age_secs(1);
    let processor_handle = tokio::spawn(async move {
        let _ = processor.start().await;
    });
    tokio::time::sleep(std::time::Duration::from_millis(300)).await;

    // Store content for the document event
    let content_id = fixture
        .state
        .content_storage
        .store_content(b"test document for person extraction", None)
        .await
        .unwrap();

    // ── Emit PersonSync events for source_a (authoritative) ──
    let emitter_a = DummyConnectorEmitter {
        connector_id: "darwinbox",
        server: &server,
        source_id: source_a.clone(),
        sync_run_id: run_a.clone(),
    };

    // PersonSync for shared@example.com (case variant to test normalization)
    emitter_a
        .emit(ConnectorEvent::PersonSync {
            sync_run_id: run_a.clone(),
            source_id: source_a.clone(),
            person: PersonSyncRecord {
                external_id: "EMP-001".to_string(),
                email: "Shared@Example.com".to_string(),
                display_name: Some("Alice Authority".to_string()),
                given_name: Some("Alice".to_string()),
                middle_name: None,
                surname: None,
                job_title: None,
                department: Some("Engineering".to_string()),
                division: None,
                company_name: None,
                office_location: None,
                work_country: None,
                employee_id: Some("EMP-001".to_string()),
                employee_type: None,
                cost_center: None,
                grade: None,
                band: None,
                confirmation_status: None,
                employment_start_date: None,
                employment_end_date: None,
                phone: None,
                is_active: None,
                top_department: None,
                manager_external_id: None,
                source_updated_at: None,
                directory_tier: None,
            },
        })
        .await;

    // PersonSync for another-only@example.com (only authoritative, no doc mention)
    emitter_a
        .emit(ConnectorEvent::PersonSync {
            sync_run_id: run_a.clone(),
            source_id: source_a.clone(),
            person: PersonSyncRecord {
                external_id: "EMP-002".to_string(),
                email: "another-only@example.com".to_string(),
                display_name: Some("Bob Only".to_string()),
                given_name: None,
                middle_name: None,
                surname: None,
                job_title: None,
                department: None,
                division: None,
                company_name: None,
                office_location: None,
                work_country: None,
                employee_id: Some("EMP-002".to_string()),
                employee_type: None,
                cost_center: None,
                grade: None,
                band: None,
                confirmation_status: None,
                employment_start_date: None,
                employment_end_date: None,
                phone: None,
                is_active: None,
                top_department: None,
                manager_external_id: None,
                source_updated_at: None,
                directory_tier: None,
            },
        })
        .await;

    // ── Emit DocumentCreated for source_b with people references ──
    let emitter_b = DummyConnectorEmitter {
        connector_id: "filesystem",
        server: &server,
        source_id: source_b.clone(),
        sync_run_id: run_b.clone(),
    };
    emitter_b
        .emit(ConnectorEvent::DocumentCreated {
            sync_run_id: run_b.clone(),
            source_id: source_b.clone(),
            document_id: "doc-1".to_string(),
            content_id,
            metadata: DocumentMetadata {
                title: Some("Test Doc".to_string()),
                author: Some("doc-only@example.com".to_string()),
                ..Default::default()
            },
            permissions: DocumentPermissions {
                public: false,
                users: vec![
                    "Shared@Example.com".to_string(),
                    "doc-only@example.com".to_string(),
                ],
                groups: vec![],
            },
            attributes: None,
        })
        .await;

    // Wait for the exact test events and for implicit extraction, which runs
    // immediately after the document event is marked completed.
    wait_for_person_queue(
        pool,
        &[run_a.as_str(), run_b.as_str()],
        3,
        std::time::Duration::from_secs(15),
    )
    .await;
    wait_for_people_rows(pool, &source_a).await;

    // ── Assertions ──

    // 1. shared@example.com: one merged row, authoritative fields from PersonSync,
    //    source_data contains source_a entry
    let shared_row: (String, Option<String>, Option<String>, bool) = sqlx::query_as(
        "SELECT email, display_name, department, source_data ? $1 FROM people WHERE lower(email)='shared@example.com'",
    )
    .bind(&source_a)
    .fetch_one(pool)
    .await
    .unwrap();
    assert_eq!(
        shared_row.0, "shared@example.com",
        "email should be normalized to lowercase"
    );
    assert_eq!(
        shared_row.1.as_deref(),
        Some("Alice Authority"),
        "display_name must come from authoritative PersonSync"
    );
    assert_eq!(shared_row.2.as_deref(), Some("Engineering"));
    assert!(shared_row.3, "source_a must have an entry in source_data");

    // 2. doc-only@example.com: one row, display_name is null (weak extraction
    //    provides no name), source_data is empty
    let doc_only_row: (String, Option<String>, bool, bool) = sqlx::query_as(
        "SELECT email, display_name, is_active, source_data = '{}'::jsonb FROM people WHERE lower(email)='doc-only@example.com'",
    )
    .fetch_one(pool)
    .await
    .unwrap();
    assert_eq!(doc_only_row.0, "doc-only@example.com");
    assert!(
        doc_only_row.1.is_none(),
        "weak document extraction should not set a display_name"
    );
    assert!(doc_only_row.2, "doc-only person should be active");
    assert!(
        doc_only_row.3,
        "source_data should be empty for doc-only people"
    );

    // 3. another-only@example.com: only from PersonSync, has display_name and source_data
    let another_row: (String, Option<String>) = sqlx::query_as(
        "SELECT email, display_name FROM people WHERE lower(email)='another-only@example.com'",
    )
    .fetch_one(pool)
    .await
    .unwrap();
    assert_eq!(another_row.0, "another-only@example.com");
    assert_eq!(
        another_row.1.as_deref(),
        Some("Bob Only"),
        "PersonSync display_name must be stored"
    );

    // 4. Exactly 3 people rows, no duplicates
    let total: i64 = sqlx::query_scalar("SELECT count(*) FROM people")
        .fetch_one(pool)
        .await
        .unwrap();
    assert_eq!(total, 3, "must have exactly 3 distinct canonical people");

    // 5. No person duplicates by email
    let dup_count: i64 =
        sqlx::query_scalar("SELECT count(*) - count(DISTINCT lower(email)) FROM people")
            .fetch_one(pool)
            .await
            .unwrap();
    assert_eq!(dup_count, 0, "no duplicate email rows");

    processor_handle.abort();
    // Give the processor a moment to shut down cleanly
    tokio::time::sleep(std::time::Duration::from_millis(100)).await;
}

// ============================================================================
// Credential resolution for /action: org-only connectors vs per-user OAuth
// ============================================================================

/// Register a manifest with a single read action for the given source type.
/// `oauth` mirrors what the connector SDK declares: connectors with a
/// per-user OAuth flow populate it; org-credential connectors leave it None.
async fn register_action_manifest(
    fixture: &common::TestFixture,
    connector_id: &str,
    source_type: &str,
    oauth: Option<serde_json::Value>,
    credential_scope: ActionCredentialScope,
    admin_only: bool,
    mode: ActionMode,
    actor_scoped: bool,
) {
    let mut redis_conn = fixture
        .state
        .redis_client
        .get_multiplexed_async_connection()
        .await
        .unwrap();
    let manifest = ConnectorManifest {
        name: connector_id.to_string(),
        display_name: connector_id.to_string(),
        version: "1.0.0".to_string(),
        sync_modes: vec![SyncType::Full],
        connector_id: connector_id.to_string(),
        connector_url: fixture.mock_connector.base_url.clone(),
        integration_type: IntegrationType::Connector,
        source_types: vec![source_type.to_string()],
        description: None,
        actions: vec![ActionDefinition {
            name: "test_action".to_string(),
            description: "test action".to_string(),
            input_schema: json!({}),
            mode,
            credential_scope,
            required_scopes: None,
            source_types: vec![source_type.to_string()],
            admin_only,
            hidden: false,
            actor_scoped,
            origin: ActionOrigin::Native,
        }],
        source_type_aliases: vec![],
        search_operators: vec![],
        read_only: false,
        extra_schema: None,
        attributes_schema: None,
        mcp_enabled: false,
        mcp_catalog_loaded: false,
        prompts: vec![],
        skills: vec![],
        source_capabilities: vec![],
        resources: vec![],
        oauth,
        access_modes: vec![],
        user_login: None,
        action_credential_settings: vec![],
    };
    let manifest_json = serde_json::to_string(&manifest).unwrap();
    let _: () = redis_conn
        .set_ex(
            format!("connector:manifest:{connector_id}"),
            &manifest_json,
            600,
        )
        .await
        .unwrap();
}

/// Insert an org-wide credential row (user_id NULL) for a source.
async fn seed_org_credential(pool: &sqlx::PgPool, source_id: &str) -> String {
    let repo = ServiceCredentialsRepo::new(pool.clone()).unwrap();
    let id = shared::utils::generate_ulid();
    repo.create(ServiceCredential {
        id: id.clone(),
        source_id: source_id.to_string(),
        user_id: None,
        provider: "darwinbox".to_string(),
        auth_type: AuthType::ApiKey,
        principal_email: Some("org@example.com".to_string()),
        credentials: json!({"token": "org-token"}),
        config: json!({}),
        expires_at: None,
        last_validated_at: None,
        created_at: OffsetDateTime::now_utc(),
        updated_at: OffsetDateTime::now_utc(),
    })
    .await
    .unwrap();
    id
}

/// Insert a per-user credential row alongside the org credential. Tests use
/// different tokens to prove that the action policy selected the expected row.
async fn seed_user_credential(pool: &sqlx::PgPool, source_id: &str) -> String {
    let repo = ServiceCredentialsRepo::new(pool.clone()).unwrap();
    let id = shared::utils::generate_ulid();
    repo.create(ServiceCredential {
        id: id.clone(),
        source_id: source_id.to_string(),
        user_id: Some("01JGF7V3E0Y2R1X8P5Q7W9T4N6".to_string()),
        provider: "darwinbox".to_string(),
        auth_type: AuthType::ApiKey,
        principal_email: Some("user@example.com".to_string()),
        credentials: json!({"token": "user-token"}),
        config: json!({}),
        expires_at: None,
        last_validated_at: None,
        created_at: OffsetDateTime::now_utc(),
        updated_at: OffsetDateTime::now_utc(),
    })
    .await
    .unwrap();
    id
}

/// Connectors with an org-only credential model (no per-user OAuth, e.g.
/// Darwinbox) must use the org credential when a user invokes an action
/// without a per-user row — needs_user_auth would be a dead end since no
/// per-user OAuth flow exists to complete. The actor identity still travels
/// to the connector, whose own gates enforce participation.
#[tokio::test]
async fn test_action_org_only_connector_uses_org_credential_with_user_id() {
    let fixture = common::setup_test_fixture().await.unwrap();
    let server = test_server(&fixture);
    let pool = fixture.state.db_pool.pool();

    // Darwinbox-style connector: org-only credential model, no per-user OAuth.
    register_action_manifest(
        &fixture,
        "darwinbox",
        "darwinbox",
        None,
        ActionCredentialScope::User,
        false,
        ActionMode::Read,
        false,
    )
    .await;
    let source_id = seed_source(pool, "darwinbox", true).await;
    allow_write_tools(pool, &source_id).await;
    seed_org_credential(pool, &source_id).await;

    let resp = server
        .post("/action")
        .json(&json!({
            "source_id": source_id,
            "user_id": "01JGF7V3E0Y2R1X8P5Q7W9T4N6",
            "action": "test_action",
            "params": {},
        }))
        .await;
    resp.assert_status(StatusCode::OK);

    let recorded = fixture.mock_connector.get_action_requests();
    assert_eq!(
        recorded.len(),
        1,
        "action must reach the connector (no needs_user_auth dead end)"
    );
    let req = &recorded[0];
    assert_eq!(req.action, "test_action");
    let creds = req.credentials.as_ref().expect("org credential forwarded");
    assert_eq!(
        creds["credentials"]["token"], "org-token",
        "org credential must be used for an org-only connector invoked by a user"
    );
    assert_eq!(
        req.actor_email.as_deref(),
        Some("test@example.com"),
        "actor email must still resolve from the caller-supplied user_id"
    );
}

async fn register_manifest_wanting_domain(fixture: &common::TestFixture) {
    register_action_manifest(
        fixture,
        "atlassian",
        "jira",
        Some(json!({"provider": "atlassian"})),
        ActionCredentialScope::User,
        false,
        ActionMode::Read,
        false,
    )
    .await;
    let mut redis_conn = fixture
        .state
        .redis_client
        .get_multiplexed_async_connection()
        .await
        .unwrap();
    let key = "connector:manifest:atlassian";
    let stored: String = redis_conn.get(key).await.unwrap();
    let mut manifest: ConnectorManifest = serde_json::from_str(&stored).unwrap();
    manifest.action_credential_settings = vec!["domain".to_string()];
    let _: () = redis_conn
        .set_ex(key, serde_json::to_string(&manifest).unwrap(), 600)
        .await
        .unwrap();
}

async fn seed_atlassian_credential(
    pool: &sqlx::PgPool,
    source_id: &str,
    user_id: Option<&str>,
    auth_type: AuthType,
    credentials: serde_json::Value,
    config: serde_json::Value,
) {
    ServiceCredentialsRepo::new(pool.clone())
        .unwrap()
        .create(ServiceCredential {
            id: shared::utils::generate_ulid(),
            source_id: source_id.to_string(),
            user_id: user_id.map(str::to_string),
            provider: "atlassian".to_string(),
            auth_type,
            principal_email: Some("someone@example.com".to_string()),
            credentials,
            config,
            expires_at: None,
            last_validated_at: None,
            created_at: OffsetDateTime::now_utc(),
            updated_at: OffsetDateTime::now_utc(),
        })
        .await
        .unwrap();
}

async fn run_test_action(server: &TestServer, source_id: &str) -> TestResponse {
    server
        .post("/action")
        .json(&json!({
            "source_id": source_id,
            "user_id": ACTING_USER_ID,
            "action": "test_action",
            "params": {},
        }))
        .await
}

/// A connector can't read a source's login during an action, so it names the
/// admin credential settings it needs and connector-manager sends just those,
/// next to the user's own login. The admin's token goes nowhere, and nothing
/// from either credential is added to what the AI service gets back.
#[tokio::test]
async fn test_action_sends_only_the_named_admin_credential_settings() {
    let fixture = common::setup_test_fixture().await.unwrap();
    let server = test_server(&fixture);
    let pool = fixture.state.db_pool.pool();
    register_manifest_wanting_domain(&fixture).await;
    let source_id = seed_source(pool, "jira", true).await;
    seed_atlassian_credential(
        pool,
        &source_id,
        None,
        AuthType::ApiKey,
        json!({"api_token": "admin-secret-token"}),
        json!({"domain": "acme.atlassian.net", "other": "not asked for"}),
    )
    .await;
    seed_atlassian_credential(
        pool,
        &source_id,
        Some(ACTING_USER_ID),
        AuthType::OAuth,
        json!({"access_token": "user-oauth-token"}),
        json!({"granted_scopes": ["read:jira-work"]}),
    )
    .await;

    let resp = run_test_action(&server, &source_id).await;
    resp.assert_status(StatusCode::OK);

    let recorded = fixture.mock_connector.get_action_requests();
    let [request] = recorded.as_slice() else {
        panic!("expected one action request, got {}", recorded.len());
    };
    assert_eq!(
        request.credential_settings,
        HashMap::from([("domain".to_string(), json!("acme.atlassian.net"))])
    );
    let sent = serde_json::to_string(request.credentials.as_ref().unwrap()).unwrap();
    assert!(sent.contains("user-oauth-token"));
    assert!(!sent.contains("admin-secret-token"));

    // What the AI service sees: the connector's own reply, unchanged, and a
    // manifest that holds setting names only.
    assert_eq!(resp.json::<serde_json::Value>(), json!({"ok": true}));
    let connectors = server.get("/connectors").await.text();
    assert!(!connectors.contains("admin-secret-token"));
    assert!(!connectors.contains("user-oauth-token"));
    assert!(!connectors.contains("acme.atlassian.net"));
}

#[tokio::test]
async fn test_action_without_an_admin_credential_sends_no_settings() {
    let fixture = common::setup_test_fixture().await.unwrap();
    let server = test_server(&fixture);
    let pool = fixture.state.db_pool.pool();
    register_manifest_wanting_domain(&fixture).await;
    let source_id = seed_source(pool, "jira", true).await;
    seed_atlassian_credential(
        pool,
        &source_id,
        Some(ACTING_USER_ID),
        AuthType::OAuth,
        json!({"access_token": "user-oauth-token"}),
        json!({}),
    )
    .await;

    run_test_action(&server, &source_id)
        .await
        .assert_status(StatusCode::OK);

    let recorded = fixture.mock_connector.get_action_requests();
    let [request] = recorded.as_slice() else {
        panic!("expected one action request, got {}", recorded.len());
    };
    assert!(request.credential_settings.is_empty());
}

/// OAuth connectors keep the current behavior: a user invoking an action
/// without a per-user credential row gets the needs_user_auth 412 so the UI
/// can drive the per-user OAuth flow. The connector must never be called.
#[tokio::test]
async fn test_action_oauth_connector_requires_user_oauth_without_per_user_cred() {
    let fixture = common::setup_test_fixture().await.unwrap();
    let server = test_server_no_expect(&fixture);
    let pool = fixture.state.db_pool.pool();

    // Google-style connector: per-user OAuth declared in the manifest.
    register_action_manifest(
        &fixture,
        "gmail",
        "gmail",
        Some(json!({"provider": "google"})),
        ActionCredentialScope::User,
        false,
        ActionMode::Read,
        false,
    )
    .await;
    let source_id = seed_source(pool, "gmail", true).await;
    seed_org_credential(pool, &source_id).await;

    let resp = server
        .post("/action")
        .json(&json!({
            "source_id": source_id,
            "user_id": "01JGF7V3E0Y2R1X8P5Q7W9T4N6",
            "action": "test_action",
            "params": {},
        }))
        .await;
    resp.assert_status(StatusCode::PRECONDITION_FAILED);
    let body: serde_json::Value = resp.json();
    assert_eq!(body["error"], "needs_user_auth");
    assert!(
        body["oauth_start_url"].as_str().is_some(),
        "needs_user_auth must include the oauth_start_url CTA"
    );
    assert!(
        fixture.mock_connector.get_action_requests().is_empty(),
        "connector must not be reached while per-user OAuth is missing"
    );
}

/// An explicitly org-scoped action must use the org credential even when a
/// per-user credential exists for the same source.
#[tokio::test]
async fn test_action_org_scope_never_uses_user_credential() {
    let fixture = common::setup_test_fixture().await.unwrap();
    let server = test_server(&fixture);
    let pool = fixture.state.db_pool.pool();

    register_action_manifest(
        &fixture,
        "darwinbox",
        "darwinbox",
        None,
        ActionCredentialScope::Org,
        false,
        ActionMode::Read,
        false,
    )
    .await;
    let source_id = seed_source(pool, "darwinbox", true).await;
    allow_write_tools(pool, &source_id).await;
    seed_org_credential(pool, &source_id).await;
    seed_user_credential(pool, &source_id).await;

    server
        .post("/action")
        .json(&json!({
            "source_id": source_id,
            "user_id": "01JGF7V3E0Y2R1X8P5Q7W9T4N6",
            "action": "test_action",
            "params": {},
        }))
        .await
        .assert_status(StatusCode::OK);

    let recorded = fixture.mock_connector.get_action_requests();
    assert_eq!(recorded.len(), 1);
    assert_eq!(
        recorded[0].credentials.as_ref().expect("credentials")["credentials"]["token"],
        "org-token"
    );
}

/// Admin-only actions require an admin caller and, once authorized, use the
/// org credential rather than a caller's per-user credential.
#[tokio::test]
async fn test_action_admin_only_requires_admin_and_uses_org_credential() {
    let fixture = common::setup_test_fixture().await.unwrap();
    let server = test_server_no_expect(&fixture);
    let pool = fixture.state.db_pool.pool();

    register_action_manifest(
        &fixture,
        "darwinbox",
        "darwinbox",
        None,
        ActionCredentialScope::User,
        true,
        ActionMode::Read,
        false,
    )
    .await;
    let source_id = seed_source(pool, "darwinbox", true).await;
    allow_write_tools(pool, &source_id).await;
    seed_org_credential(pool, &source_id).await;
    seed_user_credential(pool, &source_id).await;

    let rejected = server
        .post("/action")
        .json(&json!({
            "source_id": source_id,
            "user_id": "01JGF7V3E0Y2R1X8P5Q7W9T4N6",
            "action": "test_action",
            "params": {},
        }))
        .await;
    rejected.assert_status(StatusCode::BAD_REQUEST);
    assert!(fixture.mock_connector.get_action_requests().is_empty());

    sqlx::query("UPDATE users SET role = 'admin' WHERE id = $1")
        .bind("01JGF7V3E0Y2R1X8P5Q7W9T4N6")
        .execute(pool)
        .await
        .unwrap();

    server
        .post("/action")
        .json(&json!({
            "source_id": source_id,
            "user_id": "01JGF7V3E0Y2R1X8P5Q7W9T4N6",
            "action": "test_action",
            "params": {},
        }))
        .await
        .assert_status(StatusCode::OK);

    let recorded = fixture.mock_connector.get_action_requests();
    assert_eq!(recorded.len(), 1);
    assert_eq!(
        recorded[0].credentials.as_ref().expect("credentials")["credentials"]["token"],
        "org-token"
    );
}

/// User-facing actions on a per-user-OAuth connector require the caller's
/// own credential even when the action does not declare an explicit scope:
/// the org credential is never substituted for end-user actions.
#[tokio::test]
async fn test_action_default_scope_on_oauth_connector_requires_user_oauth() {
    let fixture = common::setup_test_fixture().await.unwrap();
    let server = test_server_no_expect(&fixture);
    let pool = fixture.state.db_pool.pool();

    register_action_manifest(
        &fixture,
        "gmail",
        "gmail",
        Some(json!({"provider": "google"})),
        ActionCredentialScope::User,
        false,
        ActionMode::Read,
        false,
    )
    .await;
    let source_id = seed_source(pool, "gmail", true).await;
    seed_org_credential(pool, &source_id).await;

    let resp = server
        .post("/action")
        .json(&json!({
            "source_id": source_id,
            "user_id": "01JGF7V3E0Y2R1X8P5Q7W9T4N6",
            "action": "test_action",
            "params": {},
        }))
        .await;
    resp.assert_status(StatusCode::PRECONDITION_FAILED);
    let body: serde_json::Value = resp.json();
    assert_eq!(body["error"], "needs_user_auth");
    assert!(
        fixture.mock_connector.get_action_requests().is_empty(),
        "connector must not be reached while per-user OAuth is missing"
    );
}

/// A user-facing action invoked without an acting user is rejected: end
/// users always resolve identity before an action may run.
#[tokio::test]
async fn test_action_user_facing_without_user_id_is_rejected() {
    let fixture = common::setup_test_fixture().await.unwrap();
    let server = test_server_no_expect(&fixture);
    let pool = fixture.state.db_pool.pool();

    register_action_manifest(
        &fixture,
        "gmail",
        "gmail",
        Some(json!({"provider": "google"})),
        ActionCredentialScope::User,
        false,
        ActionMode::Read,
        false,
    )
    .await;
    let source_id = seed_source(pool, "gmail", true).await;
    // On a personal source, the missing user would already fail the owner check.
    sqlx::query("UPDATE sources SET scope = 'org' WHERE id = $1")
        .bind(&source_id)
        .execute(pool)
        .await
        .unwrap();
    seed_org_credential(pool, &source_id).await;

    server
        .post("/action")
        .json(&json!({
            "source_id": source_id,
            "action": "test_action",
            "params": {},
        }))
        .await
        .assert_status(StatusCode::BAD_REQUEST);
    assert!(fixture.mock_connector.get_action_requests().is_empty());
}

/// Writes on the org-credential path (no per-user OAuth) are admin-role-only
/// unless the connector declares the write server-side actor-scoped. A
/// regular user's write must never execute with the org credential.
#[tokio::test]
async fn test_action_org_credential_write_requires_admin_role() {
    let fixture = common::setup_test_fixture().await.unwrap();
    let server = test_server_no_expect(&fixture);
    let pool = fixture.state.db_pool.pool();

    register_action_manifest(
        &fixture,
        "darwinbox",
        "darwinbox",
        None,
        ActionCredentialScope::User,
        false,
        ActionMode::Write,
        false,
    )
    .await;
    let source_id = seed_source(pool, "darwinbox", true).await;
    allow_write_tools(pool, &source_id).await;
    seed_org_credential(pool, &source_id).await;

    // Regular user: write must be refused before any connector call.
    let rejected = server
        .post("/action")
        .json(&json!({
            "source_id": source_id,
            "user_id": "01JGF7V3E0Y2R1X8P5Q7W9T4N6",
            "action": "test_action",
            "params": {},
        }))
        .await;
    rejected.assert_status(StatusCode::BAD_REQUEST);
    let body: serde_json::Value = rejected.json();
    assert!(
        body["error"].as_str().unwrap_or_default().contains("admin"),
        "rejection must cite admin authorization: {body}"
    );
    assert!(fixture.mock_connector.get_action_requests().is_empty());

    // Admin caller: the org credential is used.
    sqlx::query("UPDATE users SET role = 'admin' WHERE id = $1")
        .bind("01JGF7V3E0Y2R1X8P5Q7W9T4N6")
        .execute(pool)
        .await
        .unwrap();

    server
        .post("/action")
        .json(&json!({
            "source_id": source_id,
            "user_id": "01JGF7V3E0Y2R1X8P5Q7W9T4N6",
            "action": "test_action",
            "params": {},
        }))
        .await
        .assert_status(StatusCode::OK);

    let recorded = fixture.mock_connector.get_action_requests();
    assert_eq!(recorded.len(), 1);
    assert_eq!(
        recorded[0].credentials.as_ref().expect("credentials")["credentials"]["token"],
        "org-token"
    );
}

/// Connector-declared actor-scoped writes (e.g. Darwinbox self-service) are
/// the sanctioned exception: they run on the org credential for regular
/// users because the connector bounds the write to the caller's own
/// authority server-side.
#[tokio::test]
async fn test_action_actor_scoped_write_allowed_for_regular_users() {
    let fixture = common::setup_test_fixture().await.unwrap();
    let server = test_server(&fixture);
    let pool = fixture.state.db_pool.pool();

    register_action_manifest(
        &fixture,
        "darwinbox",
        "darwinbox",
        None,
        ActionCredentialScope::User,
        false,
        ActionMode::Write,
        true,
    )
    .await;
    let source_id = seed_source(pool, "darwinbox", true).await;
    allow_write_tools(pool, &source_id).await;
    seed_org_credential(pool, &source_id).await;

    server
        .post("/action")
        .json(&json!({
            "source_id": source_id,
            "user_id": "01JGF7V3E0Y2R1X8P5Q7W9T4N6",
            "action": "test_action",
            "params": {},
        }))
        .await
        .assert_status(StatusCode::OK);

    let recorded = fixture.mock_connector.get_action_requests();
    assert_eq!(recorded.len(), 1);
    let req = &recorded[0];
    assert_eq!(
        req.credentials.as_ref().expect("credentials")["credentials"]["token"],
        "org-token",
        "actor-scoped writes run on the org credential"
    );
    assert_eq!(
        req.actor_email.as_deref(),
        Some("test@example.com"),
        "actor identity must reach the connector for server-side scoping"
    );
}

const ACTING_USER_ID: &str = "01JGF7V3E0Y2R1X8P5Q7W9T4N6";

/// Register an MCP-backed connector with per-user Google OAuth: one MCP
/// write tool and one MCP prompt skill.
async fn register_oauth_mcp_manifest(fixture: &common::TestFixture) {
    let mut redis_conn = fixture
        .state
        .redis_client
        .get_multiplexed_async_connection()
        .await
        .unwrap();
    let manifest = ConnectorManifest {
        name: "gmail".to_string(),
        display_name: "gmail".to_string(),
        version: "1.0.0".to_string(),
        sync_modes: vec![SyncType::Full],
        connector_id: "gmail".to_string(),
        connector_url: fixture.mock_connector.base_url.clone(),
        integration_type: IntegrationType::Connector,
        source_types: vec!["gmail".to_string()],
        source_type_aliases: vec![],
        description: None,
        actions: vec![ActionDefinition {
            name: "mcp_write_tool".to_string(),
            description: "MCP write tool".to_string(),
            input_schema: json!({}),
            mode: ActionMode::Write,
            credential_scope: ActionCredentialScope::User,
            required_scopes: None,
            source_types: vec!["gmail".to_string()],
            admin_only: false,
            hidden: false,
            actor_scoped: false,
            origin: ActionOrigin::Mcp,
        }],
        search_operators: vec![],
        read_only: false,
        extra_schema: None,
        attributes_schema: None,
        mcp_enabled: true,
        mcp_catalog_loaded: true,
        prompts: vec![],
        skills: vec![shared::models::ConnectorSkillDefinition {
            id: "mcp:triage".to_string(),
            title: "triage".to_string(),
            description: None,
            source_types: vec![],
            content: None,
            mcp_prompt: Some("triage".to_string()),
        }],
        source_capabilities: vec![],
        resources: vec![],
        oauth: Some(json!({"provider": "google"})),
        access_modes: vec![],
        user_login: None,
        action_credential_settings: vec![],
    };
    let _: () = redis_conn
        .set_ex(
            "connector:manifest:gmail",
            serde_json::to_string(&manifest).unwrap(),
            600,
        )
        .await
        .unwrap();
}

async fn seed_writable_source(pool: &sqlx::PgPool) -> String {
    let source_id = seed_source(pool, "gmail", true).await;
    sqlx::query("UPDATE sources SET config = '{\"read_only\": false}' WHERE id = $1")
        .bind(&source_id)
        .execute(pool)
        .await
        .unwrap();
    source_id
}

async fn seed_user_oauth_credential(pool: &sqlx::PgPool, source_id: &str) {
    ServiceCredentialsRepo::new(pool.clone())
        .unwrap()
        .create(ServiceCredential {
            id: shared::utils::generate_ulid(),
            source_id: source_id.to_string(),
            user_id: Some(ACTING_USER_ID.to_string()),
            provider: "google".to_string(),
            auth_type: AuthType::OAuth,
            principal_email: Some("user@example.com".to_string()),
            credentials: json!({"access_token": "user-oauth-token"}),
            config: json!({}),
            expires_at: None,
            last_validated_at: None,
            created_at: OffsetDateTime::now_utc(),
            updated_at: OffsetDateTime::now_utc(),
        })
        .await
        .unwrap();
}

/// A user without their own credential gets the connect prompt for an MCP
/// write tool; the org credential is never used on their behalf.
#[tokio::test]
async fn test_mcp_write_on_oauth_connector_never_uses_org_credential() {
    let fixture = common::setup_test_fixture().await.unwrap();
    let server = test_server_no_expect(&fixture);
    let pool = fixture.state.db_pool.pool();

    register_oauth_mcp_manifest(&fixture).await;
    let source_id = seed_writable_source(pool).await;
    seed_org_credential(pool, &source_id).await;

    let resp = server
        .post("/action")
        .json(&json!({
            "source_id": source_id,
            "user_id": ACTING_USER_ID,
            "action": "mcp_write_tool",
            "params": {},
        }))
        .await;
    resp.assert_status(StatusCode::PRECONDITION_FAILED);
    let body: serde_json::Value = resp.json();
    assert_eq!(body["error"], "needs_user_auth");
    assert_eq!(body["source_id"], source_id.as_str());
    assert!(
        fixture.mock_connector.get_action_requests().is_empty(),
        "an MCP write must not reach the connector on the org credential"
    );
}

/// Once the user has connected, the MCP write runs on their own credential.
#[tokio::test]
async fn test_mcp_write_on_oauth_connector_uses_user_credential() {
    let fixture = common::setup_test_fixture().await.unwrap();
    let server = test_server(&fixture);
    let pool = fixture.state.db_pool.pool();

    register_oauth_mcp_manifest(&fixture).await;
    let source_id = seed_writable_source(pool).await;
    seed_org_credential(pool, &source_id).await;
    seed_user_oauth_credential(pool, &source_id).await;

    server
        .post("/action")
        .json(&json!({
            "source_id": source_id,
            "user_id": ACTING_USER_ID,
            "action": "mcp_write_tool",
            "params": {},
        }))
        .await
        .assert_status(StatusCode::OK);

    let recorded = fixture.mock_connector.get_action_requests();
    assert_eq!(recorded.len(), 1);
    let creds = recorded[0].credentials.as_ref().expect("credentials");
    assert_eq!(creds["credentials"]["access_token"], "user-oauth-token");
    assert!(
        creds["credentials"].get("token").is_none(),
        "org credential fields must not be merged into the user's credential"
    );
}

/// MCP prompt skills resolve credentials per user the same way.
#[tokio::test]
async fn test_mcp_skill_on_oauth_connector_requires_user_oauth() {
    let fixture = common::setup_test_fixture().await.unwrap();
    let server = test_server_no_expect(&fixture);
    let pool = fixture.state.db_pool.pool();

    register_oauth_mcp_manifest(&fixture).await;
    let source_id = seed_writable_source(pool).await;
    seed_org_credential(pool, &source_id).await;

    let resp = server
        .post("/skill")
        .json(&json!({
            "skill_id": "mcp:triage",
            "source_id": source_id,
            "user_id": ACTING_USER_ID,
        }))
        .await;
    resp.assert_status(StatusCode::PRECONDITION_FAILED);
    let body: serde_json::Value = resp.json();
    assert_eq!(body["error"], "needs_user_auth");
}

#[tokio::test]
async fn concurrent_manifest_registrations_cannot_claim_the_same_source_type() {
    let fixture = common::setup_test_fixture().await.unwrap();
    let make_manifest = |connector_id: &str, integration_type| ConnectorManifest {
        name: connector_id.to_string(),
        display_name: connector_id.to_string(),
        version: "1.0.0".to_string(),
        sync_modes: vec![SyncType::Full],
        connector_id: connector_id.to_string(),
        connector_url: fixture.mock_connector.base_url.clone(),
        integration_type,
        source_types: vec!["shared_registry_test".to_string()],
        source_type_aliases: vec![],
        description: None,
        actions: vec![],
        search_operators: vec![],
        read_only: false,
        extra_schema: None,
        attributes_schema: None,
        mcp_enabled: false,
        mcp_catalog_loaded: false,
        prompts: vec![],
        skills: vec![],
        source_capabilities: vec![],
        resources: vec![],
        oauth: None,
        access_modes: vec![],
        user_login: None,
        action_credential_settings: vec![],
    };
    let native = make_manifest("registry-test-native", IntegrationType::Connector);
    let remote = make_manifest(
        "remote_mcp:shared_registry_test",
        IntegrationType::RemoteMcp,
    );
    let (native_result, remote_result) = tokio::join!(
        omni_connector_manager::manifest_registry::publish_manifest(
            &fixture.state.db_pool,
            &fixture.state.redis_client,
            &native,
            60,
        ),
        omni_connector_manager::manifest_registry::publish_manifest(
            &fixture.state.db_pool,
            &fixture.state.redis_client,
            &remote,
            60,
        ),
    );
    let (winner, loser) = match (native_result, remote_result) {
        (Ok(()), Err(error)) => (&native, error),
        (Err(error), Ok(())) => (&remote, error),
        other => panic!("expected one registration conflict, got {other:?}"),
    };
    assert!(matches!(
        loser,
        omni_connector_manager::manifest_registry::ManifestRegistryError::Invalid(message)
            if message.contains("is owned by")
    ));
    omni_connector_manager::manifest_registry::publish_manifest(
        &fixture.state.db_pool,
        &fixture.state.redis_client,
        winner,
        60,
    )
    .await
    .expect("refresh of the winning registration should succeed");
}

#[tokio::test]
async fn a_lapsed_connector_keeps_its_source_types() {
    let fixture = common::setup_test_fixture().await.unwrap();
    let manifest = |connector_id: &str| ConnectorManifest {
        name: connector_id.to_string(),
        display_name: connector_id.to_string(),
        version: "1.0.0".to_string(),
        sync_modes: vec![SyncType::Full],
        connector_id: connector_id.to_string(),
        connector_url: fixture.mock_connector.base_url.clone(),
        integration_type: IntegrationType::Connector,
        source_types: vec!["owned_type_test".to_string()],
        source_type_aliases: vec![],
        description: None,
        actions: vec![],
        search_operators: vec![],
        read_only: false,
        extra_schema: None,
        attributes_schema: None,
        mcp_enabled: false,
        mcp_catalog_loaded: false,
        prompts: vec![],
        skills: vec![],
        source_capabilities: vec![],
        resources: vec![],
        oauth: None,
        access_modes: vec![],
        user_login: None,
        action_credential_settings: vec![],
    };
    let owner = manifest("owner-connector");
    omni_connector_manager::manifest_registry::publish_manifest(
        &fixture.state.db_pool,
        &fixture.state.redis_client,
        &owner,
        60,
    )
    .await
    .unwrap();

    // The owner's Redis entry expires; nobody else can claim the slug.
    let mut conn = fixture
        .state
        .redis_client
        .get_multiplexed_async_connection()
        .await
        .unwrap();
    let _: () = redis::AsyncCommands::del(&mut conn, "connector:manifest:owner-connector")
        .await
        .unwrap();
    let squatter = manifest("squatter-connector");
    let result = omni_connector_manager::manifest_registry::publish_manifest(
        &fixture.state.db_pool,
        &fixture.state.redis_client,
        &squatter,
        60,
    )
    .await;
    assert!(matches!(
        result,
        Err(omni_connector_manager::manifest_registry::ManifestRegistryError::Invalid(message))
            if message.contains("owner-connector")
    ));
}

// ============================================================================
// Pushed sources: no registered connector, events pushed through the SDK
// ============================================================================

// A push connector owns this type, as enterprise registers one for SCIM.
const PUSHED_SOURCE_TYPE: &str = "test_push";

async fn register_push_connector(pool: &sqlx::PgPool) {
    ConnectorRegistryRepository::new(pool.clone())
        .register(&ConnectorRegistration {
            id: PUSHED_SOURCE_TYPE.to_string(),
            display_name: "Test push".to_string(),
            description: None,
            origin: Some(ConnectorOrigin::Enterprise),
            delivery_mode: DeliveryMode::Push,
            source_types: vec![SourceTypeRegistration {
                slug: PUSHED_SOURCE_TYPE.to_string(),
                aliases: vec![],
                default_sync_interval_seconds: None,
            }],
        })
        .await
        .unwrap();
}

fn directory_person(external_id: &str, email: &str) -> PersonSyncRecord {
    PersonSyncRecord {
        external_id: external_id.into(),
        email: email.into(),
        display_name: Some("Ada Lovelace".into()),
        given_name: None,
        middle_name: None,
        surname: None,
        job_title: None,
        department: Some("Engineering".into()),
        division: None,
        company_name: None,
        office_location: None,
        work_country: None,
        employee_id: None,
        employee_type: None,
        cost_center: None,
        grade: None,
        band: None,
        confirmation_status: None,
        employment_start_date: None,
        employment_end_date: None,
        phone: None,
        is_active: None,
        top_department: None,
        manager_external_id: None,
        source_updated_at: None,
        directory_tier: Some(shared::models::DirectoryTier::IdentityProvider),
    }
}

async fn person_has_source_entry(pool: &sqlx::PgPool, email: &str, source_id: &str) -> bool {
    sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM people WHERE lower(email) = $1 AND source_data ? $2)",
    )
    .bind(email)
    .bind(source_id)
    .fetch_one(pool)
    .await
    .unwrap()
}

async fn wait_for_source_entry(pool: &sqlx::PgPool, email: &str, source_id: &str, present: bool) {
    let start = std::time::Instant::now();
    while person_has_source_entry(pool, email, source_id).await != present {
        assert!(
            start.elapsed() <= std::time::Duration::from_secs(20),
            "timed out waiting for {email} entry of {source_id} to be present={present}"
        );
        tokio::time::sleep(std::time::Duration::from_millis(100)).await;
    }
}

/// Opens a run, sends one batch and completes the run, the way an extension
/// pushes changes into its source.
async fn push_batch(server: &TestServer, source_id: &str, events: Vec<ConnectorEvent>) -> String {
    let resp = server
        .post("/sdk/sync/create")
        .add_header(
            HeaderName::from_static(CALLER_SECRET_HEADER),
            HeaderValue::from_static(TEST_WEB_SECRET),
        )
        .json(&json!({"source_id": source_id, "sync_type": "incremental"}))
        .await;
    resp.assert_status(StatusCode::OK);
    let run_id = resp.json::<serde_json::Value>()["sync_run_id"]
        .as_str()
        .unwrap()
        .to_string();
    let events: Vec<ConnectorEvent> = events
        .into_iter()
        .map(|event| match event {
            ConnectorEvent::PersonSync { person, .. } => ConnectorEvent::PersonSync {
                sync_run_id: run_id.clone(),
                source_id: source_id.to_string(),
                person,
            },
            ConnectorEvent::PersonDeleted { email, .. } => ConnectorEvent::PersonDeleted {
                sync_run_id: run_id.clone(),
                source_id: source_id.to_string(),
                email,
            },
            other => other,
        })
        .collect();
    server
        .post("/sdk/events/batch")
        .add_header(
            HeaderName::from_static(CALLER_SECRET_HEADER),
            HeaderValue::from_static(TEST_WEB_SECRET),
        )
        .json(&json!({"sync_run_id": run_id, "source_id": source_id, "events": events}))
        .await
        .assert_status(StatusCode::OK);
    server
        .post(&format!("/sdk/sync/{run_id}/complete"))
        .add_header(
            HeaderName::from_static(CALLER_SECRET_HEADER),
            HeaderValue::from_static(TEST_WEB_SECRET),
        )
        .await
        .assert_status(StatusCode::OK);
    run_id
}

fn person_sync(person: PersonSyncRecord) -> ConnectorEvent {
    ConnectorEvent::PersonSync {
        sync_run_id: String::new(),
        source_id: String::new(),
        person,
    }
}

#[tokio::test]
async fn pushed_source_is_never_synced_and_its_person_events_land_in_people() {
    let fixture = common::setup_test_fixture().await.unwrap();
    let server = test_server_no_expect(&fixture);
    let pool = fixture.state.db_pool.pool();
    register_push_connector(pool).await;
    let source_id = seed_source(pool, PUSHED_SOURCE_TYPE, true).await;
    // A sync interval would make it due if anything could sync it.
    sqlx::query("UPDATE sources SET sync_interval_seconds = 60 WHERE id = $1")
        .bind(&source_id)
        .execute(pool)
        .await
        .unwrap();
    let scheduler = Scheduler::new(
        pool.clone(),
        fixture.state.redis_client.clone(),
        fixture.state.config.clone(),
        fixture.state.sync_manager.clone(),
    );
    let runs_for_source = || async {
        sqlx::query_scalar::<_, i64>("SELECT count(*) FROM sync_runs WHERE source_id = $1")
            .bind(&source_id)
            .fetch_one(pool)
            .await
            .unwrap()
    };

    scheduler.tick().await;
    assert_eq!(runs_for_source().await, 0, "the scheduler must not sync it");
    server
        .post("/sync")
        .json(&json!({"source_id": source_id}))
        .await
        .assert_status(StatusCode::BAD_REQUEST);
    server
        .post(&format!("/sync/{source_id}"))
        .await
        .assert_status_failure();
    assert_eq!(runs_for_source().await, 0, "a manual sync must not start");

    let processor = omni_indexer::QueueProcessor::new(fixture.indexer_state())
        .with_poll_interval(std::time::Duration::from_millis(100))
        .with_batch_size(1);
    let processor_handle = tokio::spawn(async move {
        let _ = processor.start().await;
    });

    push_batch(
        &server,
        &source_id,
        vec![
            person_sync(directory_person("ext-1", "ada@example.com")),
            person_sync(directory_person("ext-2", "grace@example.com")),
        ],
    )
    .await;
    wait_for_source_entry(pool, "ada@example.com", &source_id, true).await;
    wait_for_source_entry(pool, "grace@example.com", &source_id, true).await;

    push_batch(
        &server,
        &source_id,
        vec![ConnectorEvent::PersonDeleted {
            sync_run_id: String::new(),
            source_id: String::new(),
            email: "ada@example.com".into(),
        }],
    )
    .await;
    wait_for_source_entry(pool, "ada@example.com", &source_id, false).await;

    // Monitoring and stale cleanup leave completed push runs alone, and the
    // scheduler still never starts one of its own.
    fixture
        .state
        .sync_manager
        .monitor_running_syncs()
        .await
        .unwrap();
    scheduler.tick().await;
    let statuses: Vec<String> =
        sqlx::query_scalar("SELECT status FROM sync_runs WHERE source_id = $1")
            .bind(&source_id)
            .fetch_all(pool)
            .await
            .unwrap();
    assert_eq!(statuses, vec!["completed", "completed"]);

    // Deleting the source removes its people entries, then the source.
    sqlx::query("UPDATE sources SET is_deleted = true, is_active = false WHERE id = $1")
        .bind(&source_id)
        .execute(pool)
        .await
        .unwrap();
    let start = std::time::Instant::now();
    loop {
        SourceCleanup::cleanup_deleted_sources(pool).await;
        let remaining: i64 = sqlx::query_scalar("SELECT count(*) FROM sources WHERE id = $1")
            .bind(&source_id)
            .fetch_one(pool)
            .await
            .unwrap();
        if remaining == 0 {
            break;
        }
        assert!(
            start.elapsed() <= std::time::Duration::from_secs(30),
            "timed out waiting for pushed source cleanup"
        );
        tokio::time::sleep(std::time::Duration::from_millis(200)).await;
    }
    assert!(!person_has_source_entry(pool, "grace@example.com", &source_id).await);

    processor_handle.abort();
}

/// Write actions stay off until an admin turns on "Allow write tools", for
/// native actions as well as MCP tools.
#[tokio::test]
async fn test_native_write_refused_until_write_tools_allowed() {
    let fixture = common::setup_test_fixture().await.unwrap();
    let server = test_server_no_expect(&fixture);
    let pool = fixture.state.db_pool.pool();

    register_action_manifest(
        &fixture,
        "darwinbox",
        "darwinbox",
        None,
        ActionCredentialScope::User,
        false,
        ActionMode::Write,
        true,
    )
    .await;
    let source_id = seed_source(pool, "darwinbox", true).await;
    seed_org_credential(pool, &source_id).await;
    let request = json!({
        "source_id": source_id,
        "user_id": "01JGF7V3E0Y2R1X8P5Q7W9T4N6",
        "action": "test_action",
        "params": {},
    });

    let refused = server.post("/action").json(&request).await;
    refused.assert_status(StatusCode::BAD_REQUEST);
    let body: serde_json::Value = refused.json();
    assert!(
        body["error"]
            .as_str()
            .unwrap_or_default()
            .contains("read-only"),
        "refusal must say the source is read-only: {body}"
    );
    assert!(fixture.mock_connector.get_action_requests().is_empty());

    allow_write_tools(pool, &source_id).await;
    server
        .post("/action")
        .json(&request)
        .await
        .assert_status(StatusCode::OK);
    assert_eq!(fixture.mock_connector.get_action_requests().len(), 1);
}

/// The admin page shows "Allow write tools" only for connectors with writes.
#[tokio::test]
async fn test_source_detail_reports_write_tools() {
    let fixture = common::setup_test_fixture().await.unwrap();
    let server = test_server(&fixture);
    let pool = fixture.state.db_pool.pool();

    register_action_manifest(
        &fixture,
        "darwinbox",
        "darwinbox",
        None,
        ActionCredentialScope::User,
        false,
        ActionMode::Write,
        false,
    )
    .await;
    register_action_manifest(
        &fixture,
        "zendesk",
        "zendesk",
        None,
        ActionCredentialScope::User,
        false,
        ActionMode::Read,
        false,
    )
    .await;
    let writable = seed_source(pool, "darwinbox", true).await;
    let read_only = seed_source(pool, "zendesk", true).await;

    let body: serde_json::Value = server.get(&format!("/sources/{writable}")).await.json();
    assert_eq!(body["has_write_tools"], true);
    assert_eq!(body["source"]["id"], writable.as_str());

    let body: serde_json::Value = server.get(&format!("/sources/{read_only}")).await.json();
    assert_eq!(body["has_write_tools"], false);
}

#[tokio::test]
async fn test_routes_only_accept_their_own_callers() {
    let fixture = common::setup_test_fixture().await.unwrap();
    // The app without the secrets that the fixture adds.
    let server = TestServer::new(create_app(fixture.state.clone())).unwrap();
    let status = async |path: &str, secret: Option<&str>| {
        let mut request = server.get(path);
        if let Some(secret) = secret {
            request = request.add_header(CALLER_SECRET_HEADER, secret);
        }
        request.await.status_code()
    };

    assert_eq!(status("/health", None).await, StatusCode::OK);
    for (path, web, ai) in [
        ("/sources", StatusCode::OK, StatusCode::FORBIDDEN),
        ("/connectors/catalog", StatusCode::OK, StatusCode::FORBIDDEN),
        ("/sources/active", StatusCode::FORBIDDEN, StatusCode::OK),
        ("/skills", StatusCode::FORBIDDEN, StatusCode::OK),
        ("/connectors", StatusCode::OK, StatusCode::OK),
    ] {
        assert_eq!(status(path, None).await, StatusCode::UNAUTHORIZED, "{path}");
        assert_eq!(
            status(path, Some("not-a-secret")).await,
            StatusCode::UNAUTHORIZED,
            "{path}"
        );
        assert_eq!(status(path, Some(TEST_WEB_SECRET)).await, web, "{path}");
        assert_eq!(status(path, Some(TEST_AI_SECRET)).await, ai, "{path}");
    }
}

#[tokio::test]
async fn test_web_app_can_only_run_read_actions() {
    for (mode, expected) in [
        (ActionMode::Read, StatusCode::OK),
        (ActionMode::Write, StatusCode::FORBIDDEN),
    ] {
        let fixture = common::setup_test_fixture().await.unwrap();
        let server = test_server_no_expect(&fixture);
        let pool = fixture.state.db_pool.pool();
        register_action_manifest(
            &fixture,
            "darwinbox",
            "darwinbox",
            None,
            ActionCredentialScope::User,
            false,
            mode,
            true,
        )
        .await;
        let source_id = seed_source(pool, "darwinbox", true).await;
        seed_org_credential(pool, &source_id).await;

        let status = server
            .post("/action")
            .add_header(CALLER_SECRET_HEADER, TEST_WEB_SECRET)
            .json(&json!({
                "source_id": source_id,
                "user_id": "01JGF7V3E0Y2R1X8P5Q7W9T4N6",
                "action": "test_action",
                "params": {},
            }))
            .await
            .status_code();
        assert_eq!(status, expected);
        assert_eq!(
            fixture.mock_connector.get_action_requests().len(),
            usize::from(expected == StatusCode::OK)
        );
    }
}

const OWNER_EMAIL: &str = "owner@example.com";

/// A source of a new user with the address `OWNER_EMAIL`, and one credential of theirs.
async fn seed_personal_source(pool: &sqlx::PgPool, auth_type: AuthType) -> (String, String) {
    let user_id = shared::utils::generate_ulid();
    sqlx::query("INSERT INTO users (id, email, password_hash) VALUES ($1, $2, 'hash')")
        .bind(&user_id)
        .bind(OWNER_EMAIL)
        .execute(pool)
        .await
        .unwrap();
    let source_id = seed_source(pool, "local_files", true).await;
    sqlx::query(
        "UPDATE sources SET scope = 'user', created_by = $2, config = '{\"user_login\": true}' WHERE id = $1",
    )
        .bind(&source_id)
        .bind(&user_id)
        .execute(pool)
        .await
        .unwrap();
    ServiceCredentialsRepo::new(pool.clone())
        .unwrap()
        .create(ServiceCredential {
            id: shared::utils::generate_ulid(),
            source_id: source_id.clone(),
            user_id: Some(user_id.clone()),
            provider: "nextcloud".to_string(),
            auth_type,
            principal_email: None,
            credentials: json!({"username": "owner", "password": "own-login"}),
            config: json!({}),
            expires_at: None,
            last_validated_at: None,
            created_at: OffsetDateTime::now_utc(),
            updated_at: OffsetDateTime::now_utc(),
        })
        .await
        .unwrap();
    (source_id, user_id)
}

/// One event of every kind, with documents that are shared as widely as possible.
fn widely_shared_events(run: &str, source: &str) -> Vec<ConnectorEvent> {
    let permissions = DocumentPermissions {
        public: true,
        users: vec!["colleague@example.com".to_string()],
        groups: vec!["everyone".to_string()],
    };
    let metadata: DocumentMetadata = serde_json::from_value(json!({"title": "Notes"})).unwrap();
    let updated = |document_id: &str, permissions| ConnectorEvent::DocumentUpdated {
        sync_run_id: run.into(),
        source_id: source.into(),
        document_id: document_id.into(),
        content_id: "content".into(),
        metadata: metadata.clone(),
        permissions,
        attributes: None,
    };
    vec![
        ConnectorEvent::DocumentCreated {
            sync_run_id: run.into(),
            source_id: source.into(),
            document_id: "created".into(),
            content_id: "content".into(),
            metadata: metadata.clone(),
            permissions: permissions.clone(),
            attributes: None,
        },
        updated("updated", Some(permissions)),
        updated("updated-without-permissions", None),
        ConnectorEvent::DocumentDeleted {
            sync_run_id: run.into(),
            source_id: source.into(),
            document_id: "deleted".into(),
        },
        ConnectorEvent::GroupMembershipSync {
            sync_run_id: run.into(),
            source_id: source.into(),
            group_email: "everyone".into(),
            group_name: None,
            member_emails: vec!["colleague@example.com".into()],
        },
        ConnectorEvent::PersonSync {
            sync_run_id: run.into(),
            source_id: source.into(),
            person: serde_json::from_value(
                json!({"external_id": "1", "email": "colleague@example.com"}),
            )
            .unwrap(),
        },
        person_event(run, source, "colleague@example.com"),
    ]
}

async fn queued_events(
    pool: &sqlx::PgPool,
    source_id: &str,
) -> Vec<(String, Option<serde_json::Value>)> {
    sqlx::query_as(
        "SELECT event_type, payload->'permissions' FROM connector_events_queue WHERE source_id = $1 ORDER BY event_type, payload->>'document_id'",
    )
    .bind(source_id)
    .fetch_all(pool)
    .await
    .unwrap()
}

#[tokio::test]
async fn only_the_owner_may_read_what_their_own_login_syncs() {
    for batch in [false, true] {
        let fixture = common::setup_test_fixture().await.unwrap();
        let server = test_server(&fixture);
        let pool = fixture.state.db_pool.pool();
        let (source_id, _) = seed_personal_source(pool, AuthType::BasicAuth).await;
        // A later sync gets the same treatment as the first.
        for sync_type in [SyncType::Full, SyncType::Incremental] {
            sqlx::query("DELETE FROM connector_events_queue")
                .execute(pool)
                .await
                .unwrap();
            sqlx::query("UPDATE sync_runs SET status = 'completed'")
                .execute(pool)
                .await
                .unwrap();
            let run = SyncRunRepository::new(pool)
                .create(&source_id, sync_type, "manual")
                .await
                .unwrap()
                .id;
            let events = widely_shared_events(&run, &source_id);
            if batch {
                server
                    .post("/sdk/events/batch")
                    .json(&json!({"sync_run_id": run, "source_id": source_id, "events": events}))
                    .await;
            } else {
                for event in events {
                    server
                        .post("/sdk/events")
                        .json(&json!({"sync_run_id": run, "source_id": source_id, "event": event}))
                        .await;
                }
            }

            let only_owner = json!({"public": false, "users": [OWNER_EMAIL], "groups": []});
            let queued = queued_events(pool, &source_id).await;
            let kinds: Vec<_> = queued.iter().map(|(kind, _)| kind.as_str()).collect();
            assert_eq!(
                kinds,
                [
                    "document_created",
                    "document_deleted",
                    "document_updated",
                    "document_updated"
                ],
            );
            for (kind, permissions) in &queued {
                if kind != "document_deleted" {
                    assert_eq!(permissions.as_ref(), Some(&only_owner), "{kind}");
                }
            }
        }
    }
}

#[tokio::test]
async fn nothing_is_stored_for_an_owners_login_without_its_setting() {
    let fixture = common::setup_test_fixture().await.unwrap();
    let server = test_server_no_expect(&fixture);
    let pool = fixture.state.db_pool.pool();
    let (source_id, _) = seed_personal_source(pool, AuthType::BasicAuth).await;
    sqlx::query("UPDATE sources SET config = '{}' WHERE id = $1")
        .bind(&source_id)
        .execute(pool)
        .await
        .unwrap();
    let run = create_running_sync(pool, &source_id).await;
    let events = widely_shared_events(&run, &source_id);

    server
        .post("/sdk/events")
        .json(&json!({"sync_run_id": run, "source_id": source_id, "event": events[0]}))
        .await
        .assert_status(StatusCode::FORBIDDEN);
    server
        .post("/sdk/events/batch")
        .json(&json!({"sync_run_id": run, "source_id": source_id, "events": events}))
        .await
        .assert_status(StatusCode::FORBIDDEN);

    assert!(queued_events(pool, &source_id).await.is_empty());
}

#[tokio::test]
async fn a_user_login_without_its_setting_is_never_synced() {
    let fixture = common::setup_test_fixture().await.unwrap();
    let pool = fixture.state.db_pool.pool();
    let (source_id, _) = seed_personal_source(pool, AuthType::BasicAuth).await;
    register_action_manifest(
        &fixture,
        "filesystem",
        "local_files",
        None,
        ActionCredentialScope::Org,
        true,
        ActionMode::Read,
        false,
    )
    .await;
    let sync_with = |config: &'static str| {
        let (state, source_id) = (&fixture.state, &source_id);
        async move {
            sqlx::query("UPDATE sources SET config = $2::jsonb WHERE id = $1")
                .bind(source_id)
                .bind(config)
                .execute(pool)
                .await
                .unwrap();
            state
                .sync_manager
                .trigger_sync(source_id, SyncType::Full, TriggerType::Manual)
                .await
        }
    };

    let refused = sync_with("{}").await;
    assert!(
        matches!(refused, Err(SyncError::SourceDoesNotSync(_))),
        "{refused:?}"
    );
    assert!(fixture.mock_connector.get_sync_requests().is_empty());

    sync_with(r#"{"user_login": true}"#).await.unwrap();
    assert_eq!(fixture.mock_connector.get_sync_requests().len(), 1);
}

#[tokio::test]
async fn who_may_read_depends_on_how_the_source_is_connected() {
    let fixture = common::setup_test_fixture().await.unwrap();
    let pool = fixture.state.db_pool.pool();
    let readers =
        |id: String| async move { SourceRepository::new(pool).find_readers(&id).await.unwrap() };
    let owner = SourceReaders::Only(OWNER_EMAIL.to_string());

    assert_eq!(
        readers(TEST_SOURCE_ID.to_string()).await,
        SourceReaders::AsSent
    );
    let (source_id, _) = seed_personal_source(pool, AuthType::BasicAuth).await;
    assert_eq!(readers(source_id.clone()).await, owner);
    sqlx::query("DELETE FROM service_credentials WHERE source_id = $1")
        .bind(&source_id)
        .execute(pool)
        .await
        .unwrap();
    assert_eq!(readers(source_id.clone()).await, owner);

    sqlx::query("UPDATE sources SET config = '{}' WHERE id = $1")
        .bind(&source_id)
        .execute(pool)
        .await
        .unwrap();
    assert_eq!(readers(source_id).await, SourceReaders::AsSent);

    // Signing in with OAuth shares what the connector says.
    sqlx::query("UPDATE users SET email = 'first@example.com' WHERE email = $1")
        .bind(OWNER_EMAIL)
        .execute(pool)
        .await
        .unwrap();
    let (source_id, _) = seed_personal_source(pool, AuthType::OAuth).await;
    sqlx::query("UPDATE sources SET config = '{}' WHERE id = $1")
        .bind(&source_id)
        .execute(pool)
        .await
        .unwrap();
    assert_eq!(readers(source_id).await, SourceReaders::AsSent);
}

#[tokio::test]
async fn actions_on_a_personal_source_use_the_login_of_its_owner() {
    let fixture = common::setup_test_fixture().await.unwrap();
    let server = test_server_no_expect(&fixture);
    let pool = fixture.state.db_pool.pool();
    register_action_manifest(
        &fixture,
        "filesystem",
        "local_files",
        None,
        ActionCredentialScope::Org,
        true,
        ActionMode::Read,
        false,
    )
    .await;
    let (source_id, owner_id) = seed_personal_source(pool, AuthType::BasicAuth).await;
    let run = |user_id: String| {
        server.post("/action").json(&json!({
            "source_id": source_id, "user_id": user_id, "action": "test_action", "params": {},
        }))
    };

    run(owner_id).await.assert_status(StatusCode::OK);
    let requests = fixture.mock_connector.get_action_requests();
    let credentials = requests[0].credentials.as_ref().unwrap();
    assert_eq!(credentials["credentials"]["password"], "own-login");

    // Also refused for an admin.
    sqlx::query("UPDATE users SET role = 'admin' WHERE id = '01JGF7V3E0Y2R1X8P5Q7W9T4N6'")
        .execute(pool)
        .await
        .unwrap();
    run("01JGF7V3E0Y2R1X8P5Q7W9T4N6".to_string())
        .await
        .assert_status(StatusCode::UNAUTHORIZED);
    assert_eq!(fixture.mock_connector.get_action_requests().len(), 1);
}
