//! Connectors' extraction requests, which the connector manager passes on to
//! the AI service.

mod common;

use shared::test_utils::TEST_CALLER_SECRET;
use std::collections::HashMap;

use axum::{
    Json, Router,
    extract::Multipart,
    http::{HeaderName, StatusCode, header},
    response::{IntoResponse, Response},
    routing::post,
};
use axum_test::TestServer;
use axum_test::multipart::{MultipartForm, Part};
use omni_connector_manager::create_app;
use serde_json::{Value, json};
use shared::AIClient;
use shared::callers::CALLER_SECRET_HEADER;
use tokio::net::TcpListener;

/// The AI service's /extract: answers with the fields it was sent, 429 for
/// application/x-busy, 503 for application/x-interrupted and 422 for
/// application/x-broken.
async fn extract(mut multipart: Multipart) -> Response {
    let mut fields = HashMap::new();
    while let Some(field) = multipart.next_field().await.unwrap() {
        let name = field.name().unwrap().to_string();
        let value = String::from_utf8(field.bytes().await.unwrap().to_vec()).unwrap();
        fields.insert(name, value);
    }
    match fields["mime_type"].as_str() {
        "application/x-busy" => (
            StatusCode::TOO_MANY_REQUESTS,
            [(header::RETRY_AFTER, "17")],
            Json(json!({"detail": "Document conversion service is overloaded."})),
        )
            .into_response(),
        "application/x-interrupted" => (
            StatusCode::SERVICE_UNAVAILABLE,
            [(header::RETRY_AFTER, "30")],
            Json(json!({"detail": "The extraction worker stopped unexpectedly."})),
        )
            .into_response(),
        "application/x-broken" => (
            StatusCode::UNPROCESSABLE_ENTITY,
            Json(json!({"detail": "Broken file"})),
        )
            .into_response(),
        mime_type => Json(json!({
            "text": format!(
                "{}  |  {}  |  {:?}  |  {}  |  {}",
                fields["file"],
                mime_type,
                fields.get("filename"),
                fields["max_spreadsheet_rows"],
                fields["max_text_bytes"]
            )
        }))
        .into_response(),
    }
}

async fn start_ai_service() -> String {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let url = format!("http://{}", listener.local_addr().unwrap());
    let app = Router::new().route("/extract", post(extract));
    tokio::spawn(async move { axum::serve(listener, app).await.unwrap() });
    url
}

/// A connector manager whose AI service is at `ai_service_url`.
async fn server(ai_service_url: String) -> (common::TestFixture, TestServer) {
    let fixture = common::setup_test_fixture().await.unwrap();
    let mut state = fixture.state.clone();
    state.ai_client = AIClient::new(ai_service_url, TEST_CALLER_SECRET.to_string());
    sqlx::query("INSERT INTO sync_runs (id, source_id, sync_type, status, trigger_type) VALUES ('sync-run-1', $1, 'full', 'running', 'manual')")
        .bind(common::TEST_SOURCE_ID)
        .execute(state.db_pool.pool())
        .await
        .unwrap();
    let mut server = TestServer::new(create_app(state)).unwrap();
    server.add_header(
        HeaderName::from_static(CALLER_SECRET_HEADER),
        common::connector_header("filesystem"),
    );
    (fixture, server)
}

fn file(data: &str, mime_type: &str) -> MultipartForm {
    MultipartForm::new()
        .add_text("sync_run_id", "sync-run-1")
        .add_text("mime_type", mime_type)
        .add_part("data", Part::bytes(data.as_bytes().to_vec()))
}

#[tokio::test]
async fn extract_text_passes_the_file_to_the_ai_service() {
    let (_fixture, server) = server(start_ai_service().await).await;
    let response = server
        .post("/sdk/extract-text")
        .multipart(file("Quarterly report", "application/pdf").add_text("filename", "q4.pdf"))
        .await;
    response.assert_status_ok();
    assert_eq!(
        response.json::<Value>()["text"],
        r#"Quarterly report | application/pdf | Some("q4.pdf") | 1000 | 5242880"#
    );
}

#[tokio::test]
async fn extract_content_stores_the_extracted_text() {
    let (fixture, server) = server(start_ai_service().await).await;
    let response = server
        .post("/sdk/extract-content")
        .multipart(file("Minutes", "text/plain"))
        .await;
    response.assert_status_ok();
    let content_id = response.json::<Value>()["content_id"]
        .as_str()
        .unwrap()
        .to_string();
    let stored = fixture
        .state
        .content_storage
        .get_text(&content_id)
        .await
        .unwrap();
    assert_eq!(stored, "Minutes | text/plain | None | 1000 | 5242880");
}

#[tokio::test]
async fn busy_ai_service_asks_connectors_to_retry_later() {
    let (_fixture, server) = server(start_ai_service().await).await;
    let response = server
        .post("/sdk/extract-text")
        .multipart(file("data", "application/x-busy"))
        .await;
    response.assert_status(StatusCode::TOO_MANY_REQUESTS);
    assert_eq!(response.header(header::RETRY_AFTER), "17");
}

#[tokio::test]
async fn interrupted_extraction_asks_connectors_to_retry_later() {
    let (_fixture, server) = server(start_ai_service().await).await;
    let response = server
        .post("/sdk/extract-text")
        .multipart(file("data", "application/x-interrupted"))
        .await;
    response.assert_status(StatusCode::TOO_MANY_REQUESTS);
    assert_eq!(response.header(header::RETRY_AFTER), "30");
}

#[tokio::test]
async fn unreachable_ai_service_asks_connectors_to_retry_later() {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let closed_url = format!("http://{}", listener.local_addr().unwrap());
    drop(listener);
    let (fixture, server) = server(closed_url).await;
    let response = server
        .post("/sdk/extract-text")
        .multipart(file("data", "text/plain"))
        .await;
    response.assert_status(StatusCode::TOO_MANY_REQUESTS);
    assert_eq!(
        response.header(header::RETRY_AFTER),
        fixture
            .state
            .config
            .extraction_retry_after_seconds
            .to_string()
    );
}

#[tokio::test]
async fn unreadable_file_fails_the_request() {
    let (_fixture, server) = server(start_ai_service().await).await;
    let response = server
        .post("/sdk/extract-text")
        .multipart(file("data", "application/x-broken"))
        .await;
    response.assert_status(StatusCode::UNPROCESSABLE_ENTITY);
    assert!(
        response.json::<Value>()["error"]
            .as_str()
            .unwrap()
            .contains("Unreadable file: Broken file")
    );
}
