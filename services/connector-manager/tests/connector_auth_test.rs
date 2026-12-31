//! Which callers may use the `/sdk` routes, and what each may touch.

mod common;

use axum::http::{HeaderName, HeaderValue, StatusCode};
use axum_test::{TestRequest, TestServer};
use common::{TEST_SOURCE_ID, TestFixture, connector_header};
use omni_connector_manager::create_app;
use serde_json::{Value, json};
use shared::callers::CALLER_SECRET_HEADER;
use shared::db::repositories::{ConnectorConfigRepository, SyncRunRepository};
use shared::encryption::EncryptionService;
use shared::models::SyncType;
use shared::test_utils::{TEST_AI_SECRET, TEST_WEB_SECRET};

const OWNER: &str = "filesystem";

struct Caller(HeaderValue);

impl Caller {
    fn connector(id: &str) -> Self {
        Self(connector_header(id))
    }

    fn secret(secret: &'static str) -> Self {
        Self(HeaderValue::from_static(secret))
    }

    fn sign(&self, request: TestRequest) -> TestRequest {
        request.add_header(
            HeaderName::from_static(CALLER_SECRET_HEADER),
            self.0.clone(),
        )
    }
}

async fn server() -> (TestFixture, TestServer) {
    let fixture = common::setup_test_fixture().await.unwrap();
    let server = TestServer::new(create_app(fixture.state.clone())).unwrap();
    (fixture, server)
}

async fn start_sync(fixture: &TestFixture) -> String {
    SyncRunRepository::new(fixture.state.db_pool.pool())
        .create(TEST_SOURCE_ID, SyncType::Full, "manual")
        .await
        .unwrap()
        .id
}

#[tokio::test]
async fn sdk_routes_refuse_unknown_callers() {
    let (_fixture, server) = server().await;
    let path = format!("/sdk/source/{TEST_SOURCE_ID}");

    server
        .get(&path)
        .await
        .assert_status(StatusCode::UNAUTHORIZED);
    Caller::secret("slack.0000000000000000000000000000000000000000")
        .sign(server.get(&path))
        .await
        .assert_status(StatusCode::UNAUTHORIZED);
    for secret in [TEST_WEB_SECRET, TEST_AI_SECRET] {
        Caller::secret(secret)
            .sign(server.get(&path))
            .await
            .assert_status(StatusCode::FORBIDDEN);
    }
    Caller::connector(OWNER)
        .sign(server.get(&path))
        .await
        .assert_status(StatusCode::OK);
}

#[tokio::test]
async fn a_connector_registers_only_under_its_own_name() {
    let (fixture, server) = server().await;
    let manifest = json!({
        "name": "slack", "display_name": "Slack", "version": "1.0.0",
        "sync_modes": ["full"], "connector_id": "slack",
        "connector_url": fixture.mock_connector.base_url,
        "source_types": ["slack"],
    });
    fixture.mock_connector.set_manifest(manifest.clone());
    let register =
        |id: &str| Caller::connector(id).sign(server.post("/sdk/register").json(&manifest));
    register("web").await.assert_status(StatusCode::FORBIDDEN);
    register("slack").await.assert_status(StatusCode::OK);
}

#[tokio::test]
async fn logins_need_the_owning_connector_and_a_running_sync() {
    let (fixture, server) = server().await;
    let credentials = format!("/sdk/credentials/{TEST_SOURCE_ID}");
    let sync_config = format!("/sdk/source/{TEST_SOURCE_ID}/sync-config");
    let owner = Caller::connector(OWNER);
    let other = Caller::connector("slack");

    for path in [&credentials, &sync_config] {
        owner
            .sign(server.get(path))
            .await
            .assert_status(StatusCode::CONFLICT);
    }

    let run = start_sync(&fixture).await;
    owner
        .sign(server.get(&sync_config))
        .await
        .assert_status(StatusCode::OK);
    // This source has no login, so the request got past the caller checks.
    let response = owner.sign(server.get(&credentials)).await;
    response.assert_status(StatusCode::NOT_FOUND);
    response.assert_text_contains("redentials");
    for path in [&credentials, &sync_config] {
        let response = other.sign(server.get(path)).await;
        response.assert_status(StatusCode::NOT_FOUND);
        response.assert_text_contains("Source not found");
    }

    SyncRunRepository::new(fixture.state.db_pool.pool())
        .mark_completed(&run)
        .await
        .unwrap();
    owner
        .sign(server.get(&credentials))
        .await
        .assert_status(StatusCode::CONFLICT);
}

#[tokio::test]
async fn a_connector_cannot_touch_another_connectors_syncs_or_settings() {
    let (fixture, server) = server().await;
    let run = start_sync(&fixture).await;
    let other = Caller::connector("slack");

    let source = json!({"source_id": TEST_SOURCE_ID});
    let requests = [
        server.post(&format!("/sdk/sync/{run}/heartbeat")),
        server.post(&format!("/sdk/sync/{run}/complete")),
        server
            .post(&format!("/sdk/sync/{run}/fail"))
            .json(&json!({"error": "x"})),
        server
            .put(&format!("/sdk/sync/{run}/checkpoint"))
            .json(&json!({})),
        server
            .post("/sdk/sync/cancel")
            .json(&json!({"sync_run_id": run})),
        server
            .post("/sdk/sync/create")
            .json(&json!({"source_id": TEST_SOURCE_ID, "sync_type": "full"})),
        server
            .post("/sdk/content")
            .json(&json!({"sync_run_id": run, "content": "x", "content_type": "text/plain"})),
        server
            .post("/sdk/events/batch")
            .json(&json!({"sync_run_id": run, "source_id": TEST_SOURCE_ID, "events": []})),
        server
            .post("/sdk/webhook/notify")
            .json(&json!({"source_id": TEST_SOURCE_ID, "event_type": "x"})),
        server
            .post(&format!("/sdk/sync/{run}/scanned"))
            .json(&json!({"count": 1})),
        server
            .post(&format!("/sdk/sync/{run}/updated"))
            .json(&json!({"count": 1})),
        server.post("/sdk/events").json(&json!({
            "sync_run_id": run, "source_id": TEST_SOURCE_ID,
            "event": {
                "type": "document_deleted", "sync_run_id": run,
                "source_id": TEST_SOURCE_ID, "document_id": "doc-1",
            },
        })),
        server.get(&format!("/sdk/source/{TEST_SOURCE_ID}")),
        server.get(&format!("/sdk/source/{TEST_SOURCE_ID}/user-email")),
        server
            .put(&format!("/sdk/source/{TEST_SOURCE_ID}/connector-state"))
            .json(&source),
    ];
    for request in requests {
        other
            .sign(request)
            .await
            .assert_status(StatusCode::NOT_FOUND);
    }
    for path in [
        "/sdk/sources/by-type/local_files",
        "/sdk/connector-configs/google",
    ] {
        other
            .sign(server.get(path))
            .await
            .assert_status(StatusCode::FORBIDDEN);
    }

    let status: String = sqlx::query_scalar("SELECT status FROM sync_runs WHERE id = $1")
        .bind(&run)
        .fetch_one(fixture.state.db_pool.pool())
        .await
        .unwrap();
    assert_eq!(status, "running");
}

/// Older installs can have a remote MCP source named after a connector.
#[tokio::test]
async fn a_connector_does_not_own_remote_mcp_sources_with_its_name() {
    let (fixture, server) = server().await;
    let remote_source = shared::utils::generate_ulid();
    sqlx::query("INSERT INTO sources (id, name, source_type, integration_type, config, is_active, created_by) SELECT $1, 'Linear', 'linear', 'remote_mcp', '{}', true, created_by FROM sources WHERE id = $2")
        .bind(&remote_source)
        .bind(TEST_SOURCE_ID)
        .execute(fixture.state.db_pool.pool())
        .await
        .unwrap();
    let linear = Caller::connector("linear");

    linear
        .sign(server.get(&format!("/sdk/source/{remote_source}")))
        .await
        .assert_status(StatusCode::NOT_FOUND);
    let listed = linear.sign(server.get("/sdk/sources/by-type/linear")).await;
    listed.assert_status(StatusCode::OK);
    assert_eq!(listed.json::<Value>(), json!([]));
}

#[tokio::test]
async fn the_web_app_only_sends_data_for_sources_without_a_connector() {
    let (fixture, server) = server().await;
    let web = Caller::secret(TEST_WEB_SECRET);
    let create = |source_id: &str| {
        web.sign(
            server
                .post("/sdk/sync/create")
                .json(&json!({"source_id": source_id, "sync_type": "incremental"})),
        )
    };
    create(TEST_SOURCE_ID)
        .await
        .assert_status(StatusCode::NOT_FOUND);

    let pool = fixture.state.db_pool.pool();
    sqlx::query("INSERT INTO connectors (id, display_name, origin, delivery_mode) VALUES ('hr_push', 'HR', 'enterprise', 'push')")
        .execute(pool).await.unwrap();
    sqlx::query("INSERT INTO source_types (slug, connector_id) VALUES ('hr_push', 'hr_push')")
        .execute(pool)
        .await
        .unwrap();
    let push_source = shared::utils::generate_ulid();
    sqlx::query("INSERT INTO sources (id, name, source_type, integration_type, config, is_active, created_by) SELECT $1, 'HR', 'hr_push', 'connector', '{}', true, created_by FROM sources WHERE id = $2")
        .bind(&push_source).bind(TEST_SOURCE_ID).execute(pool).await.unwrap();

    let response = create(&push_source).await;
    response.assert_status(StatusCode::OK);
    let run = response.json::<Value>()["sync_run_id"]
        .as_str()
        .unwrap()
        .to_string();
    web.sign(server.post(&format!("/sdk/sync/{run}/heartbeat")))
        .await
        .assert_status(StatusCode::FORBIDDEN);
    web.sign(server.post(&format!("/sdk/sync/{run}/complete")))
        .await
        .assert_status(StatusCode::OK);
}

/// The web app saves the client secret encrypted; connectors need it in the clear.
#[tokio::test]
async fn a_connector_gets_its_client_secret_decrypted() {
    let (fixture, server) = server().await;
    let encrypted = EncryptionService::new()
        .unwrap()
        .encrypt_json(&json!({"value": "client-secret"}))
        .unwrap();
    ConnectorConfigRepository::new(fixture.state.db_pool.pool().clone())
        .upsert(
            "google",
            json!({
                "oauth_client_id": "client-id",
                "oauth_client_secret": {"encrypted_data": encrypted, "version": 1},
            }),
            None,
        )
        .await
        .unwrap();

    let response = Caller::connector("google")
        .sign(server.get("/sdk/connector-configs/google"))
        .await;

    response.assert_status(StatusCode::OK);
    response.assert_json(&json!({
        "oauth_client_id": "client-id",
        "oauth_client_secret": "client-secret",
    }));
}
