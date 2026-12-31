//! The connector manager merges a caller's params over the source's config, so this checks the
//! whole path from the manager's `/action` route.

mod common;

use std::sync::Arc;

use common::Fixture;
use omni_connector_sdk::{SdkClient, create_router};
use omni_nextcloud_connector::connector::NextcloudConnector;
use serde_json::{Value as JsonValue, json};
use shared::callers::CALLER_SECRET_HEADER;
use shared::db::repositories::ServiceCredentialsRepo;
use shared::test_utils::{TEST_AI_SECRET, TEST_CALLER_SECRET};
use tokio::net::TcpListener;
use wiremock::matchers::method;
use wiremock::{Mock, MockServer, ResponseTemplate};

#[tokio::test]
async fn the_manager_cannot_be_used_to_redirect_the_login() {
    let fixture = Fixture::new().await.unwrap();
    let saved = MockServer::start().await;
    let caller = MockServer::start().await;
    for server in [&saved, &caller] {
        Mock::given(method("PROPFIND"))
            .respond_with(
                ResponseTemplate::new(207).set_body_string(r#"<d:multistatus xmlns:d="DAV:"/>"#),
            )
            .mount(server)
            .await;
    }

    let source_id = fixture.seed_source(&saved.uri()).await.unwrap();
    sqlx::query("UPDATE sources SET scope = 'org' WHERE id = $1")
        .bind(&source_id)
        .execute(fixture.pool())
        .await
        .unwrap();
    let user_id = shared::utils::generate_ulid();
    sqlx::query("INSERT INTO users (id, email, full_name, role, password_hash) VALUES ($1, $2, 'Member', 'user', 'x')")
        .bind(&user_id)
        .bind(format!("{user_id}@example.com"))
        .execute(fixture.pool())
        .await
        .unwrap();
    ServiceCredentialsRepo::new(fixture.pool().clone())
        .unwrap()
        .create(
            serde_json::from_value(json!({
                "id": shared::utils::generate_ulid(),
                "source_id": source_id,
                "provider": "nextcloud",
                "auth_type": "basic_auth",
                "credentials": { "username": "alice", "password": "secret" },
                "config": {},
                "expires_at": null,
                "last_validated_at": null,
                "created_at": "2026-01-01T00:00:00Z",
                "updated_at": "2026-01-01T00:00:00Z",
            }))
            .unwrap(),
        )
        .await
        .unwrap();

    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let connector_url = format!("http://{}", listener.local_addr().unwrap());
    let router = create_router(
        Arc::new(NextcloudConnector::new()),
        SdkClient::new(&fixture.manager_url, TEST_CALLER_SECRET).unwrap(),
        connector_url.clone(),
    );
    tokio::spawn(async move { axum::serve(listener, router).await });

    let http = reqwest::Client::new();
    let manifest: JsonValue = http
        .get(format!("{connector_url}/manifest"))
        .send()
        .await
        .unwrap()
        .json()
        .await
        .unwrap();
    let registered = http
        .post(format!("{}/sdk/register", fixture.manager_url))
        .header(CALLER_SECRET_HEADER, &fixture.connector_secret)
        .json(&manifest)
        .send()
        .await
        .unwrap();
    assert!(registered.status().is_success(), "{registered:?}");

    let response = http
        .post(format!("{}/action", fixture.manager_url))
        .header(CALLER_SECRET_HEADER, TEST_AI_SECRET)
        .json(&json!({
            "source_id": source_id,
            "user_id": user_id,
            "action": "validate_credentials",
            "params": { "server_url": caller.uri() },
        }))
        .send()
        .await
        .unwrap();
    assert_eq!(response.status(), 200, "{}", response.text().await.unwrap());

    let leaked: Vec<_> = caller
        .received_requests()
        .await
        .unwrap()
        .iter()
        .map(|request| request.headers.get("authorization").cloned())
        .collect();
    assert!(leaked.is_empty(), "the caller's server received {leaked:?}");
    assert_eq!(saved.received_requests().await.unwrap().len(), 1);
}
