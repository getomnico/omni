//! What `remove_unseen` asks of the connector manager.

use axum::{
    Json, Router,
    extract::{Query, State},
    http::StatusCode,
    routing::{get, post},
};
use omni_connector_sdk::{
    ConnectorEvent, DocumentMetadata, DocumentPermissions, SdkClient, SyncContext, SyncType,
    UnseenRemoval,
};
use serde_json::{Value, json};
use std::collections::HashMap;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};

const PAGE: usize = 1_000;

#[derive(Default)]
struct Manager {
    documents: Vec<String>,
    decision: &'static str,
    waiting: bool,
    calls: Vec<&'static str>,
    unseen: Vec<String>,
    largest_request: usize,
    decided: Option<Value>,
    cancel_on_remove: Option<Arc<AtomicBool>>,
}

type Shared = Arc<Mutex<Manager>>;

fn page(ids: &mut Vec<String>) -> Json<Value> {
    let rest = ids.split_off(ids.len().min(PAGE));
    let page = std::mem::replace(ids, rest);
    Json(json!({"done": page.len() < PAGE, "document_ids": page}))
}

async fn list(
    State(manager): State<Shared>,
    Query(query): Query<HashMap<String, String>>,
) -> Json<Value> {
    let mut manager = manager.lock().unwrap();
    manager.calls.push("list");
    let after = query.get("after");
    page(
        &mut manager
            .documents
            .iter()
            .filter(|id| after.is_none_or(|after| *id > after))
            .cloned()
            .collect(),
    )
}

async fn add(State(manager): State<Shared>, Json(body): Json<Value>) -> Json<Value> {
    let mut manager = manager.lock().unwrap();
    let ids: Vec<String> = serde_json::from_value(body["document_ids"].clone()).unwrap();
    manager.calls.push("unseen");
    manager.largest_request = manager.largest_request.max(ids.len());
    manager.unseen.extend(ids);
    Json(json!({"status": "ok"}))
}

async fn decide(State(manager): State<Shared>, Json(body): Json<Value>) -> Json<Value> {
    let mut manager = manager.lock().unwrap();
    manager.calls.push("decide");
    manager.decided = Some(body);
    Json(json!({"decision": manager.decision, "waiting": manager.waiting}))
}

async fn remove(State(manager): State<Shared>) -> Json<Value> {
    let mut manager = manager.lock().unwrap();
    manager.calls.push("remove");
    if let Some(cancelled) = &manager.cancel_on_remove {
        cancelled.store(true, Ordering::SeqCst);
    }
    page(&mut manager.unseen)
}

async fn events(State(manager): State<Shared>) -> Json<Value> {
    manager.lock().unwrap().calls.push("events");
    Json(json!({"status": "ok"}))
}

fn names(range: std::ops::Range<usize>) -> Vec<String> {
    range.map(|n| format!("doc/{n:05}&x")).collect()
}

async fn start(documents: usize, decision: &'static str) -> (Shared, SdkClient) {
    let manager = Arc::new(Mutex::new(Manager {
        documents: names(0..documents),
        decision,
        ..Default::default()
    }));
    let app = Router::new()
        .route("/sdk/sync/run-1/documents", get(list))
        .route("/sdk/sync/run-1/unseen", post(add))
        .route("/sdk/sync/run-1/unseen/decide", post(decide))
        .route("/sdk/sync/run-1/unseen/remove", post(remove))
        .route("/sdk/events/batch", post(events))
        .with_state(manager.clone());
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address = listener.local_addr().unwrap();
    tokio::spawn(async move { axum::serve(listener, app).await.unwrap() });
    let client = SdkClient::new(
        &format!("http://{address}"),
        "test.connector-secret-0123456789abcdef",
    )
    .unwrap();
    (manager, client)
}

async fn context(
    client: SdkClient,
    mode: SyncType,
    is_resume: bool,
    cancelled: &Arc<AtomicBool>,
) -> SyncContext {
    client.register_sync("run-1", mode).await;
    SyncContext::new_with_resume(
        client,
        "run-1".to_string(),
        "source-1".to_string(),
        "test",
        mode,
        is_resume,
        cancelled.clone(),
    )
}

#[tokio::test]
async fn removes_only_what_was_neither_seen_nor_deleted() {
    let (manager, client) = start(4_000, "remove").await;
    let ctx = context(client, SyncType::Incremental, false, &Arc::default()).await;

    let ids = names(0..4_000);
    ctx.emit_event(ConnectorEvent::DocumentCreated {
        sync_run_id: "run-1".to_string(),
        source_id: "source-1".to_string(),
        document_id: ids[0].clone(),
        content_id: "content".to_string(),
        metadata: DocumentMetadata::default(),
        permissions: DocumentPermissions {
            public: false,
            users: vec![],
            groups: vec![],
        },
        attributes: None,
    })
    .await
    .unwrap();
    ctx.emit_event(ConnectorEvent::DocumentDeleted {
        sync_run_id: "run-1".to_string(),
        source_id: "source-1".to_string(),
        document_id: ids[1].clone(),
    })
    .await
    .unwrap();
    ctx.mark_seen(&ids[2..1_500]);

    let result = ctx.remove_unseen().await.unwrap();
    assert_eq!(result.removed, ids[1_500..]);
    assert!(result.complete);
    let manager = manager.lock().unwrap();
    assert_eq!(manager.calls[0], "events");
    assert_eq!(manager.largest_request, 1_000);
    assert_eq!(
        manager.decided,
        Some(json!({"seen": 1_499, "unseen": 2_500}))
    );
}

#[tokio::test]
async fn removes_nothing_unless_the_manager_says_so() {
    let (manager, client) = start(10, "wait").await;
    let ctx = context(client, SyncType::Full, false, &Arc::default()).await;
    assert_eq!(ctx.remove_unseen().await.unwrap(), UnseenRemoval::default());
    assert_eq!(manager.lock().unwrap().calls, ["list", "unseen", "decide"]);
}

#[tokio::test]
async fn resumed_cancelled_and_realtime_syncs_ask_for_nothing() {
    for (mode, is_resume, is_cancelled) in [
        (SyncType::Full, true, false),
        (SyncType::Full, false, true),
        (SyncType::Realtime, false, false),
    ] {
        let (manager, client) = start(10, "remove").await;
        let cancelled = Arc::new(AtomicBool::new(is_cancelled));
        let ctx = context(client, mode, is_resume, &cancelled).await;
        ctx.mark_seen(["doc/00000&x"]);
        assert_eq!(ctx.remove_unseen().await.unwrap(), UnseenRemoval::default());
        assert!(manager.lock().unwrap().calls.is_empty());
    }
}

#[tokio::test]
async fn cancelling_stops_the_removal_and_returns_what_was_removed() {
    let (manager, client) = start(3_000, "remove").await;
    let cancelled = Arc::<AtomicBool>::default();
    manager.lock().unwrap().cancel_on_remove = Some(cancelled.clone());
    let ctx = context(client, SyncType::Full, false, &cancelled).await;
    ctx.mark_seen(["another"]);
    let result = ctx.remove_unseen().await.unwrap();
    assert_eq!(result.removed, names(0..1_000));
    assert!(!result.complete);
}

#[tokio::test]
async fn is_not_complete_while_documents_wait() {
    let (manager, client) = start(10, "remove").await;
    manager.lock().unwrap().waiting = true;
    let ctx = context(client, SyncType::Full, false, &Arc::default()).await;
    let result = ctx.remove_unseen().await.unwrap();
    assert_eq!(result.removed, names(0..10));
    assert!(!result.complete);
}

async fn remove_unseen_with(app: Router) -> anyhow::Result<UnseenRemoval> {
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await?;
    let url = format!("http://{}", listener.local_addr()?);
    tokio::spawn(async move { axum::serve(listener, app).await.unwrap() });
    let client = SdkClient::new(&url, "test.connector-secret-0123456789abcdef")?;
    context(client, SyncType::Full, false, &Arc::default())
        .await
        .remove_unseen()
        .await
}

#[tokio::test]
async fn removes_nothing_when_the_manager_is_too_old_but_fails_on_other_errors() {
    let removal = remove_unseen_with(Router::new()).await.unwrap();
    assert_eq!(removal, UnseenRemoval::default());

    for status in [StatusCode::NOT_FOUND, StatusCode::INTERNAL_SERVER_ERROR] {
        let answer = (status, Json(json!({"error": "Sync run not found: run-1"})));
        let app = Router::new().route("/sdk/sync/run-1/documents", get(|| async move { answer }));
        assert!(remove_unseen_with(app).await.is_err());
    }
}
