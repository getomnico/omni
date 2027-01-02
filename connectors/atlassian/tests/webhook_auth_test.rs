mod common;

use std::sync::Arc;
use std::time::Duration;

use anyhow::Result;
use axum::http::StatusCode;
use axum_test::TestServer;
use common::{
    TEST_CLOUD_ID, TEST_DOMAIN, TEST_SA_TOKEN, TestFixture, get_queued_events_by_type,
    setup_test_fixture,
};
use omni_atlassian_connector::auth::AtlassianCredentials;
use omni_atlassian_connector::routes::build_router;
use omni_atlassian_connector::sync::SyncManager;
use serde_json::json;
use sqlx::PgPool;

const SOURCE_ID: &str = "01JGF7V3E0Y2R1X8P5Q7W9T4N7";

fn sync_manager(fixture: &TestFixture) -> Arc<SyncManager> {
    Arc::new(SyncManager::with_client(
        fixture.mock_api.clone(),
        fixture.sdk_client.clone(),
        Some("https://omni.example.com/webhook/atlassian".to_string()),
    ))
}

async fn register(fixture: &TestFixture, manager: &SyncManager, webhook_id: u64) -> Result<String> {
    *fixture.mock_api.webhook_register_result.lock().unwrap() = Some(webhook_id);
    let credentials = AtlassianCredentials::new(
        TEST_DOMAIN.to_string(),
        TEST_CLOUD_ID.to_string(),
        TEST_SA_TOKEN.to_string(),
    );
    manager
        .ensure_webhook_registered(SOURCE_ID, &credentials)
        .await?;
    let calls = fixture.mock_api.get_calls_for("register_webhook");
    let url = calls.last().unwrap().args[0].clone();
    Ok(url.split_once("&token=").unwrap().1.to_string())
}

fn deleted_issue() -> serde_json::Value {
    json!({
        "webhookEvent": "jira:issue_deleted",
        "issue": {"id": "1", "key": "PROJ-1", "fields": {"project": {"key": "PROJ"}}}
    })
}

async fn send(server: &TestServer, query: &str) -> StatusCode {
    server
        .post(&format!("/webhook?{query}"))
        .json(&deleted_issue())
        .await
        .status_code()
}

async fn sync_runs(pool: &PgPool) -> Result<i64> {
    Ok(sqlx::query_scalar("SELECT COUNT(*) FROM sync_runs")
        .fetch_one(pool)
        .await?)
}

#[tokio::test]
async fn only_events_with_the_token_are_handled() -> Result<()> {
    let fixture = setup_test_fixture("jira".to_string()).await?;
    let manager = sync_manager(&fixture);
    let token = register(&fixture, &manager, 42).await?;
    let state = fixture
        .sdk_client
        .get_connector_state(SOURCE_ID)
        .await?
        .unwrap();
    assert!(!state.to_string().contains(&token));

    let server = TestServer::new(build_router(manager))?;
    for query in [
        format!("source_id={SOURCE_ID}"),
        format!("source_id={SOURCE_ID}&token="),
        format!("source_id={SOURCE_ID}&token=wrong"),
        format!("source_id=01JTEST0UNKNOWN0SOURCE0001&token={token}"),
    ] {
        assert_eq!(send(&server, &query).await, StatusCode::UNAUTHORIZED);
    }
    tokio::time::sleep(Duration::from_millis(300)).await;
    assert_eq!(sync_runs(&fixture.pool).await?, 0);

    let query = format!("source_id={SOURCE_ID}&token={token}");
    assert_eq!(send(&server, &query).await, StatusCode::OK);
    for _ in 0..50 {
        fixture.sdk_client.flush_all().await?;
        let deleted = get_queued_events_by_type(&fixture.pool, "document_deleted").await?;
        if !deleted.is_empty() {
            assert_eq!(deleted[0]["document_id"], "jira_issue_PROJ_PROJ-1");
            return Ok(());
        }
        tokio::time::sleep(Duration::from_millis(100)).await;
    }
    panic!("the event with the token was not handled");
}

#[tokio::test]
async fn a_webhook_without_a_token_only_starts_a_sync_and_is_replaced() -> Result<()> {
    let fixture = setup_test_fixture("jira".to_string()).await?;
    fixture
        .sdk_client
        .save_connector_state(SOURCE_ID, json!({"webhook_id": 7}))
        .await?;
    *fixture.mock_api.webhook_exists.lock().unwrap() = true;
    let manager = sync_manager(&fixture);
    let server = TestServer::new(build_router(manager.clone()))?;

    let old_address = format!("source_id={SOURCE_ID}");
    assert_eq!(send(&server, &old_address).await, StatusCode::OK);
    let mut started = 0;
    for _ in 0..50 {
        started = sync_runs(&fixture.pool).await?;
        if started > 0 {
            break;
        }
        tokio::time::sleep(Duration::from_millis(100)).await;
    }
    assert_eq!(started, 1);
    fixture.sdk_client.flush_all().await?;
    assert!(
        get_queued_events_by_type(&fixture.pool, "document_deleted")
            .await?
            .is_empty()
    );

    register(&fixture, &manager, 8).await?;
    let deleted = fixture.mock_api.get_calls_for("delete_webhook");
    assert_eq!(deleted.len(), 1);
    assert_eq!(deleted[0].args[0], "7");
    assert_eq!(send(&server, &old_address).await, StatusCode::UNAUTHORIZED);
    Ok(())
}
