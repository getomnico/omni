//! A caller must not be able to choose the server that the stored login is sent to.

use std::sync::Arc;
use std::time::Duration;

use axum::body::to_bytes;
use omni_connector_sdk::{Connector, ServiceCredential, Source};
use omni_imap_connector::connector::ImapConnector;
use omni_imap_connector::sync::SyncManager;
use serde_json::json;
use tokio::net::TcpListener;
use tokio::time::{Instant, timeout};

const NOW: &str = "2026-01-01T00:00:00Z";

fn source(port: u16) -> Source {
    serde_json::from_value(json!({
        "id": "src-1",
        "name": "IMAP",
        "source_type": "imap",
        "config": { "host": "127.0.0.1", "port": port },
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
        "provider": "imap",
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

#[tokio::test]
async fn actions_only_contact_the_saved_host() {
    for action in ["validate_credentials", "list_folders"] {
        let saved = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let caller = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let saved_source = source(saved.local_addr().unwrap().port());
        let params = json!({
            "host": "127.0.0.1",
            "port": caller.local_addr().unwrap().port(),
        });

        let connector = ImapConnector::new(Arc::new(SyncManager::new()));
        let run =
            connector.execute_action(action, params, Some(credential()), Some(saved_source), None);
        // Closing the connection straight away fails the TLS handshake, which ends the action.
        let accept = async { drop(saved.accept().await.unwrap()) };
        timeout(Duration::from_secs(10), async { tokio::join!(run, accept) })
            .await
            .expect("the saved host was not contacted")
            .0
            .unwrap();

        assert!(
            timeout(Duration::from_millis(100), caller.accept())
                .await
                .is_err(),
            "{action} contacted the caller's host"
        );
    }
}

#[tokio::test]
async fn credentials_check_reports_an_unreachable_server() {
    let saved = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let port = saved.local_addr().unwrap().port();
    drop(saved);

    let connector = ImapConnector::new(Arc::new(SyncManager::new()));
    let response = connector
        .execute_action(
            "validate_credentials",
            json!({}),
            Some(credential()),
            Some(source(port)),
            None,
        )
        .await
        .unwrap();
    let body = to_bytes(response.into_body(), usize::MAX).await.unwrap();
    let body: serde_json::Value = serde_json::from_slice(&body).unwrap();

    assert_eq!(
        body["result"],
        json!({ "authenticated": false, "reason": "server" })
    );
}

#[tokio::test(start_paused = true)]
async fn credentials_check_answers_before_the_connector_manager_gives_up() {
    // Connections are queued but never answered.
    let silent = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let port = silent.local_addr().unwrap().port();

    let connector = ImapConnector::new(Arc::new(SyncManager::new()));
    let started = Instant::now();
    connector
        .execute_action(
            "validate_credentials",
            json!({}),
            Some(credential()),
            Some(source(port)),
            None,
        )
        .await
        .unwrap();

    assert!(started.elapsed() < Duration::from_secs(30));
}
