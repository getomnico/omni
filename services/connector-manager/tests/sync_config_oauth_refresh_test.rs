//! The SDK sync-config endpoint must refresh an expired OAuth credential
//! before handing it to a connector; otherwise every sync fails at the
//! provider once the short-lived access token expires.

mod common;

use std::collections::HashMap;
use std::sync::Arc;

use axum::{
    Json, Router,
    extract::{Form, State},
    routing::post,
};
use axum_test::TestServer;
use common::{TEST_SOURCE_ID, setup_test_fixture};
use serde_json::{Value, json};
use shared::db::repositories::{ServiceCredentialsRepo, SyncRunRepository};
use shared::models::{AuthType, ServiceCredential, SyncType};
use shared::test_utils::TEST_USER_ID;
use time::OffsetDateTime;
use tokio::sync::Mutex as TokioMutex;

type CapturedForm = Arc<TokioMutex<Option<HashMap<String, String>>>>;

async fn spawn_token_server() -> (String, CapturedForm) {
    let captured: CapturedForm = Arc::new(TokioMutex::new(None));

    async fn handler(
        State(captured): State<CapturedForm>,
        Form(form): Form<HashMap<String, String>>,
    ) -> Json<Value> {
        *captured.lock().await = Some(form);
        Json(json!({
            "access_token": "new-token",
            "refresh_token": "new-refresh",
            "token_type": "Bearer",
            "expires_in": 3600,
        }))
    }

    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = listener.local_addr().unwrap();
    let app = Router::new()
        .route("/token", post(handler))
        .with_state(captured.clone());
    tokio::spawn(async move { axum::serve(listener, app).await.unwrap() });

    (format!("http://{addr}/token"), captured)
}

#[tokio::test]
async fn sync_config_refreshes_expired_oauth_credential() {
    let fixture = setup_test_fixture().await.unwrap();
    let server = TestServer::new(fixture.app.clone()).unwrap();
    let pool = fixture.state.db_pool.pool().clone();

    // The SDK only serves sync-config while a sync run is active.
    SyncRunRepository::new(&pool)
        .create(TEST_SOURCE_ID, SyncType::Full, "manual")
        .await
        .unwrap();

    let (token_url, captured) = spawn_token_server().await;
    let cred_id = shared::utils::generate_ulid();
    let now = OffsetDateTime::now_utc();
    let repo = ServiceCredentialsRepo::new(pool.clone()).unwrap();
    repo.create(ServiceCredential {
        id: cred_id.clone(),
        source_id: TEST_SOURCE_ID.to_string(),
        user_id: Some(TEST_USER_ID.to_string()),
        provider: "windshift".to_string(),
        auth_type: AuthType::OAuth,
        principal_email: None,
        credentials: json!({
            "access_token": "old-token",
            "refresh_token": "refresh-old",
            "client_id": "client-1",
            "token_uri": token_url,
        }),
        config: json!({}),
        expires_at: Some(now - time::Duration::seconds(60)),
        last_validated_at: None,
        created_at: now,
        updated_at: now,
    })
    .await
    .unwrap();

    let response = server
        .get(&format!("/sdk/source/{TEST_SOURCE_ID}/sync-config"))
        .await;
    response.assert_status_ok();
    let body: Value = response.json();
    assert_eq!(body["credentials"]["access_token"], "new-token");
    assert_eq!(body["credentials"]["refresh_token"], "new-refresh");

    let stored = repo.find_by_id(&cred_id).await.unwrap().unwrap();
    assert_eq!(stored.credentials["access_token"], "new-token");
    assert_eq!(stored.credentials["refresh_token"], "new-refresh");

    let form = captured.lock().await.clone().unwrap();
    assert_eq!(
        form.get("grant_type").map(String::as_str),
        Some("refresh_token")
    );
    assert_eq!(
        form.get("refresh_token").map(String::as_str),
        Some("refresh-old")
    );
    assert_eq!(form.get("client_id").map(String::as_str), Some("client-1"));
}
