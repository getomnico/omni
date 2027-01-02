//! A caller must not be able to choose the server that the stored login is sent to.

use omni_connector_sdk::{Connector, ServiceCredential, Source, SourceScope};
use omni_nextcloud_connector::client::NextcloudClient;
use omni_nextcloud_connector::connector::NextcloudConnector;
use serde_json::{Value as JsonValue, json};
use wiremock::matchers::{method, path};
use wiremock::{Mock, MockServer, ResponseTemplate};

const NOW: &str = "2026-01-01T00:00:00Z";
const EMPTY_LISTING: &str = r#"<?xml version="1.0"?><d:multistatus xmlns:d="DAV:"/>"#;

fn source(server_url: &str) -> Source {
    serde_json::from_value(json!({
        "id": "src-1",
        "name": "Nextcloud",
        "source_type": "nextcloud",
        "config": { "server_url": server_url },
        "is_active": true,
        "is_deleted": false,
        "scope": "org",
        "user_filter_mode": "all",
        "created_at": NOW,
        "updated_at": NOW,
        "created_by": "user-1",
    }))
    .unwrap()
}

fn credential() -> ServiceCredential {
    serde_json::from_value(json!({
        "id": "cred-1",
        "source_id": "src-1",
        "provider": "nextcloud",
        "auth_type": "basic_auth",
        "credentials": { "username": "alice", "password": "secret" },
        "config": {},
        "expires_at": null,
        "last_validated_at": null,
        "created_at": NOW,
        "updated_at": NOW,
    }))
    .unwrap()
}

async fn run(action: &str, params: JsonValue, source: Option<Source>) -> anyhow::Result<u16> {
    NextcloudConnector::new()
        .execute_action(action, params, Some(credential()), source, None)
        .await
        .map(|response| response.status().as_u16())
}

#[tokio::test]
async fn actions_only_contact_the_saved_server() {
    let saved = MockServer::start().await;
    let caller = MockServer::start().await;
    Mock::given(method("PROPFIND"))
        .respond_with(ResponseTemplate::new(207).set_body_string(EMPTY_LISTING))
        .expect(1)
        .mount(&saved)
        .await;
    Mock::given(method("GET"))
        .and(path("/remote.php/dav/files/alice/a.txt"))
        .respond_with(ResponseTemplate::new(200).set_body_string("hello"))
        .expect(1)
        .mount(&saved)
        .await;

    let status = run(
        "validate_credentials",
        json!({ "server_url": caller.uri() }),
        Some(source(&saved.uri())),
    )
    .await
    .unwrap();
    assert_eq!(status, 200);

    let status = run(
        "fetch_file",
        json!({
            "server_url": caller.uri(),
            "file_id": "nextcloud:src-1:%2Fremote.php%2Fdav%2Ffiles%2Falice%2Fa.txt",
        }),
        Some(source(&saved.uri())),
    )
    .await
    .unwrap();
    assert_eq!(status, 200);

    assert!(caller.received_requests().await.unwrap().is_empty());
}

#[tokio::test]
async fn an_action_without_a_saved_source_is_refused() {
    let caller = MockServer::start().await;
    let result = run(
        "validate_credentials",
        json!({ "server_url": caller.uri() }),
        None,
    )
    .await;

    assert!(result.is_err());
    assert!(caller.received_requests().await.unwrap().is_empty());
}

#[tokio::test]
async fn a_users_own_login_never_goes_to_this_machine() {
    let server = MockServer::start().await;
    let mut personal = source(&server.uri());
    personal.scope = SourceScope::User;
    let saved = run("validate_credentials", json!({}), Some(personal)).await;
    assert!(saved.is_err());

    // Before the source exists, the server comes with the login.
    let mut login = credential();
    login.config = json!({ "server_url": server.uri() });
    let check = NextcloudConnector::new()
        .execute_action("validate_credentials", json!({}), Some(login), None, None)
        .await;
    assert!(check.is_err());

    assert!(server.received_requests().await.unwrap().is_empty());
}

#[tokio::test]
async fn only_a_refusal_counts_as_a_wrong_login() {
    for (status, accepted) in [
        (207, Some(true)),
        (401, Some(false)),
        (404, Some(false)),
        (429, None),
        (503, None),
    ] {
        let server = MockServer::start().await;
        Mock::given(method("PROPFIND"))
            .respond_with(ResponseTemplate::new(status))
            .mount(&server)
            .await;
        let client = NextcloudClient::new("alice", "secret");
        let result = client.validate_credentials(&server.uri()).await;
        assert_eq!(result.ok(), accepted, "{status}");
    }
}
