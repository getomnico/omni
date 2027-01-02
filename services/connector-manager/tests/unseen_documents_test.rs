//! Removing documents that a complete sync no longer finds in the app.

mod common;

use axum::http::{HeaderName, StatusCode};
use axum_test::{TestRequest, TestResponse, TestServer};
use common::{TEST_SOURCE_ID, TestFixture, connector_header};
use omni_connector_manager::create_app;
use omni_connector_manager::unseen_documents::{
    DecideUnseenResponse, DocumentIdsResponse, UnseenDecision,
};
use serde_json::json;
use shared::callers::CALLER_SECRET_HEADER;
use shared::db::repositories::SyncRunRepository;
use shared::models::SyncType;
use sqlx::PgPool;
use std::collections::HashSet;

const OWNER: &str = "filesystem";

struct Manager {
    fixture: TestFixture,
    server: TestServer,
    caller: &'static str,
}

impl Manager {
    async fn start() -> Self {
        let fixture = common::setup_test_fixture().await.unwrap();
        let server = TestServer::new(create_app(fixture.state.clone())).unwrap();
        Self {
            fixture,
            server,
            caller: OWNER,
        }
    }

    fn pool(&self) -> &PgPool {
        self.fixture.state.db_pool.pool()
    }

    fn sign(&self, request: TestRequest) -> TestRequest {
        request.add_header(
            HeaderName::from_static(CALLER_SECRET_HEADER),
            connector_header(self.caller),
        )
    }

    /// Adds documents `first..=last` to the source, indexed an hour ago.
    async fn add_documents(&self, source_id: &str, first: i32, last: i32) {
        sqlx::query(
            r#"
            INSERT INTO documents (id, source_id, external_id, title, last_indexed_at)
            SELECT left(md5($1 || n), 26), $1, 'doc-' || lpad(n::text, 6, '0'), 'Title',
                   now() - interval '1 hour'
            FROM generate_series($2, $3) AS n
            "#,
        )
        .bind(source_id)
        .bind(first)
        .bind(last)
        .execute(self.pool())
        .await
        .unwrap();
    }

    /// Starts a sync, as if that happened this many minutes from now.
    async fn start_sync(&self, minutes_from_now: i32) -> String {
        let run = SyncRunRepository::new(self.pool())
            .create(TEST_SOURCE_ID, SyncType::Full, "manual")
            .await
            .unwrap()
            .id;
        sqlx::query(
            "UPDATE sync_runs SET started_at = now() + make_interval(mins => $2) WHERE id = $1",
        )
        .bind(&run)
        .bind(minutes_from_now)
        .execute(self.pool())
        .await
        .unwrap();
        run
    }

    async fn end_sync(&self, run: &str) {
        SyncRunRepository::new(self.pool())
            .mark_completed(run)
            .await
            .unwrap();
    }

    async fn list(&self, run: &str) -> Vec<String> {
        let mut all: Vec<String> = Vec::new();
        loop {
            let mut request = self.server.get(&format!("/sdk/sync/{run}/documents"));
            if let Some(after) = all.last() {
                request = request.add_query_param("after", after);
            }
            let page: DocumentIdsResponse = self.sign(request).await.json();
            all.extend(page.document_ids);
            if page.done {
                return all;
            }
        }
    }

    async fn send_unseen(&self, run: &str, ids: &[String]) {
        for page in ids.chunks(1_000) {
            self.post(run, "unseen", json!({"document_ids": page}))
                .await
                .assert_status_ok();
        }
    }

    async fn post(&self, run: &str, step: &str, body: serde_json::Value) -> TestResponse {
        self.sign(
            self.server
                .post(&format!("/sdk/sync/{run}/{step}"))
                .json(&body),
        )
        .await
    }

    async fn decide(&self, run: &str, seen: usize, unseen: usize) -> UnseenDecision {
        self.decide_fully(run, seen, unseen).await.decision
    }

    async fn decide_fully(&self, run: &str, seen: usize, unseen: usize) -> DecideUnseenResponse {
        let response = self
            .post(
                run,
                "unseen/decide",
                json!({"seen": seen, "unseen": unseen}),
            )
            .await;
        response.assert_status_ok();
        response.json()
    }

    async fn remove(&self, run: &str) -> Vec<String> {
        let mut removed = Vec::new();
        loop {
            let response = self.post(run, "unseen/remove", json!({})).await;
            response.assert_status_ok();
            let page: DocumentIdsResponse = response.json();
            removed.extend(page.document_ids);
            if page.done {
                removed.sort();
                return removed;
            }
        }
    }

    /// A whole sync that no longer finds `missing`.
    async fn sync_without(
        &self,
        minutes_from_now: i32,
        missing: std::ops::RangeInclusive<i32>,
    ) -> (UnseenDecision, Vec<String>) {
        let run = self.start_sync(minutes_from_now).await;
        let missing = names(missing);
        self.send_unseen(&run, &missing).await;
        let decision = self.decide(&run, 1, missing.len()).await;
        let removed = self.remove(&run).await;
        self.end_sync(&run).await;
        (decision, removed)
    }

    async fn queued_removals(&self) -> Vec<(String, String)> {
        sqlx::query_as(
            r#"
            SELECT source_id, payload->>'document_id' FROM connector_events_queue
            WHERE event_type = 'document_deleted' ORDER BY 1, 2
            "#,
        )
        .fetch_all(self.pool())
        .await
        .unwrap()
    }
}

fn names(numbers: std::ops::RangeInclusive<i32>) -> Vec<String> {
    numbers.map(|n| format!("doc-{n:06}")).collect()
}

#[tokio::test]
async fn documents_that_a_sync_no_longer_finds_are_removed() {
    let manager = Manager::start().await;
    manager.add_documents(TEST_SOURCE_ID, 1, 20).await;
    let run = manager.start_sync(0).await;

    assert_eq!(manager.list(&run).await, names(1..=20));
    manager.send_unseen(&run, &names(4..=6)).await;
    assert_eq!(manager.decide(&run, 17, 3).await, UnseenDecision::Remove);
    assert_eq!(manager.remove(&run).await, names(4..=6));
    assert!(manager.remove(&run).await.is_empty());

    let expected: Vec<_> = names(4..=6)
        .into_iter()
        .map(|id| (TEST_SOURCE_ID.to_string(), id))
        .collect();
    assert_eq!(manager.queued_removals().await, expected);
}

#[tokio::test]
async fn a_large_source_is_handled_in_pages() {
    let manager = Manager::start().await;
    manager.add_documents(TEST_SOURCE_ID, 1, 100_000).await;
    let run = manager.start_sync(0).await;

    let held: Vec<String> = manager.list(&run).await;
    assert_eq!(held, names(1..=100_000));
    let missing = &held[..15_000];
    manager.send_unseen(&run, missing).await;
    assert_eq!(
        manager.decide(&run, 85_000, missing.len()).await,
        UnseenDecision::Remove
    );
    assert_eq!(manager.remove(&run).await, missing);
    let queued: HashSet<_> = manager.queued_removals().await.into_iter().collect();
    assert_eq!(queued.len(), 15_000);
}

#[tokio::test]
async fn documents_indexed_since_the_sync_started_stay() {
    let manager = Manager::start().await;
    manager.add_documents(TEST_SOURCE_ID, 1, 3).await;
    let run = manager.start_sync(-5).await;
    let index_now = |id: &'static str| {
        sqlx::query("UPDATE documents SET last_indexed_at = now() WHERE external_id = $1")
            .bind(id)
            .execute(manager.pool())
    };

    index_now("doc-000001").await.unwrap();
    assert_eq!(manager.list(&run).await, names(2..=3));
    manager.send_unseen(&run, &names(2..=3)).await;
    assert_eq!(manager.decide(&run, 1, 2).await, UnseenDecision::Remove);
    index_now("doc-000002").await.unwrap();
    assert_eq!(manager.remove(&run).await, names(3..=3));
}

#[tokio::test]
async fn documents_of_another_source_are_never_listed_or_removed() {
    let manager = Manager::start().await;
    let other = shared::utils::generate_ulid();
    sqlx::query(
        r#"
        INSERT INTO sources (id, name, source_type, config, is_active, created_by, scope)
        SELECT $1, 'Personal', source_type, '{}', true, created_by, 'user'
        FROM sources WHERE id = $2
        "#,
    )
    .bind(&other)
    .bind(TEST_SOURCE_ID)
    .execute(manager.pool())
    .await
    .unwrap();
    // Both sources hold documents 2 and 3.
    manager.add_documents(TEST_SOURCE_ID, 1, 3).await;
    manager.add_documents(&other, 2, 5).await;
    let run = manager.start_sync(0).await;

    assert_eq!(manager.list(&run).await, names(1..=3));
    manager.send_unseen(&run, &names(3..=5)).await;
    assert_eq!(manager.decide(&run, 2, 3).await, UnseenDecision::Remove);
    assert_eq!(manager.remove(&run).await, names(3..=3));
    assert_eq!(
        manager.queued_removals().await,
        [(TEST_SOURCE_ID.to_string(), "doc-000003".to_string())]
    );
}

#[tokio::test]
async fn only_the_connector_running_the_sync_can_remove_documents() {
    let mut manager = Manager::start().await;
    manager.add_documents(TEST_SOURCE_ID, 1, 3).await;
    let run = manager.start_sync(0).await;
    manager.send_unseen(&run, &names(1..=1)).await;
    assert_eq!(manager.decide(&run, 2, 1).await, UnseenDecision::Remove);

    let steps = [
        ("unseen", json!({"document_ids": ["doc-000002"]})),
        ("unseen/decide", json!({"seen": 1, "unseen": 1})),
        ("unseen/remove", json!({})),
    ];
    let list = format!("/sdk/sync/{run}/documents");

    manager.caller = "slack";
    for (step, body) in &steps {
        manager
            .post(&run, step, body.clone())
            .await
            .assert_status(StatusCode::NOT_FOUND);
    }
    manager
        .sign(manager.server.get(&list))
        .await
        .assert_status(StatusCode::NOT_FOUND);

    manager.caller = OWNER;
    for end in ["cancelled", "failed", "completed"] {
        sqlx::query("UPDATE sync_runs SET status = $2 WHERE id = $1")
            .bind(&run)
            .bind(end)
            .execute(manager.pool())
            .await
            .unwrap();
        for (step, body) in &steps {
            manager
                .post(&run, step, body.clone())
                .await
                .assert_status(StatusCode::CONFLICT);
        }
        manager
            .sign(manager.server.get(&list))
            .await
            .assert_status(StatusCode::CONFLICT);
    }
    assert!(manager.queued_removals().await.is_empty());
}

#[tokio::test]
async fn finding_nothing_waits_for_a_second_sync_that_started_later() {
    let manager = Manager::start().await;
    manager.add_documents(TEST_SOURCE_ID, 1, 3).await;
    for (minutes, removed) in [(0, vec![]), (29, vec![]), (40, names(1..=3))] {
        let run = manager.start_sync(minutes).await;
        manager.send_unseen(&run, &names(1..=3)).await;
        let response = manager.decide_fully(&run, 0, 3).await;
        assert_eq!(response.waiting, removed.is_empty());
        assert_eq!(manager.remove(&run).await, removed);
        manager.end_sync(&run).await;
    }
}

#[tokio::test]
async fn a_sync_that_finds_documents_again_ends_the_wait_after_finding_nothing() {
    let manager = Manager::start().await;
    manager.add_documents(TEST_SOURCE_ID, 1, 3).await;
    for (minutes, seen) in [(0, 0), (40, 3), (80, 0)] {
        let run = manager.start_sync(minutes).await;
        let unseen = 3 - seen;
        manager.send_unseen(&run, &names(1..=unseen)).await;
        manager.decide(&run, seen as usize, unseen as usize).await;
        assert!(manager.remove(&run).await.is_empty());
        manager.end_sync(&run).await;
    }
}

#[tokio::test]
async fn nothing_is_removed_without_a_decision_or_when_ids_went_missing() {
    let manager = Manager::start().await;
    manager.add_documents(TEST_SOURCE_ID, 1, 10).await;
    let run = manager.start_sync(0).await;
    manager.send_unseen(&run, &names(1..=2)).await;
    assert!(manager.remove(&run).await.is_empty());

    manager
        .post(&run, "unseen/decide", json!({"seen": 7, "unseen": 3}))
        .await
        .assert_status(StatusCode::CONFLICT);
    assert!(manager.remove(&run).await.is_empty());
}

#[tokio::test]
async fn a_large_drop_waits_for_a_second_sync_that_started_later() {
    let manager = Manager::start().await;
    manager.add_documents(TEST_SOURCE_ID, 1, 200).await;

    let (decision, removed) = manager.sync_without(0, 1..=100).await;
    assert_eq!((decision, removed.len()), (UnseenDecision::Wait, 0));

    // Too soon after the first one.
    let (decision, removed) = manager.sync_without(20, 1..=100).await;
    assert_eq!((decision, removed.len()), (UnseenDecision::Wait, 0));

    // Documents 1 to 20 are back, and 101 to 120 are missing for the first time.
    let run = manager.start_sync(40).await;
    manager.send_unseen(&run, &names(21..=120)).await;
    let response = manager.decide_fully(&run, 100, 100).await;
    assert_eq!(response.decision, UnseenDecision::Remove);
    assert!(response.waiting);
    assert_eq!(manager.remove(&run).await, names(21..=100));
}

#[tokio::test]
async fn a_document_seen_in_between_has_to_be_missing_twice_again() {
    let manager = Manager::start().await;
    manager.add_documents(TEST_SOURCE_ID, 1, 200).await;

    for (minutes, missing) in [(0, 1..=100), (10, 11..=100)] {
        let (decision, _) = manager.sync_without(minutes, missing).await;
        assert_eq!(decision, UnseenDecision::Wait);
    }
    let (decision, removed) = manager.sync_without(40, 1..=100).await;
    assert_eq!(decision, UnseenDecision::Remove);
    assert_eq!(removed, names(11..=100));
}

#[tokio::test]
async fn documents_with_a_live_update_on_its_way_stay() {
    let manager = Manager::start().await;
    manager.add_documents(TEST_SOURCE_ID, 1, 10).await;
    let run = manager.start_sync(-5).await;
    let live = SyncRunRepository::new(manager.pool())
        .create(TEST_SOURCE_ID, SyncType::Realtime, "webhook")
        .await
        .unwrap()
        .id;
    for (sync_run, id, age) in [
        (&live, "doc-000001", "1 minute"),
        (&live, "doc-000002", "10 minutes"),
        (&run, "doc-000003", "1 minute"),
    ] {
        sqlx::query(
            r#"
            INSERT INTO connector_events_queue
                (id, sync_run_id, source_id, event_type, payload, created_at)
            VALUES ($1, $2, $3, 'document_updated', jsonb_build_object('document_id', $4::text),
                    now() - $5::interval)
            "#,
        )
        .bind(shared::utils::generate_ulid())
        .bind(sync_run)
        .bind(TEST_SOURCE_ID)
        .bind(id)
        .bind(age)
        .execute(manager.pool())
        .await
        .unwrap();
    }

    manager.send_unseen(&run, &names(1..=3)).await;
    assert_eq!(manager.decide(&run, 7, 3).await, UnseenDecision::Remove);
    assert_eq!(manager.remove(&run).await, names(2..=3));
}

#[tokio::test]
async fn a_normal_sync_ends_the_wait_after_a_large_drop() {
    let manager = Manager::start().await;
    manager.add_documents(TEST_SOURCE_ID, 1, 200).await;

    assert_eq!(
        manager.sync_without(0, 1..=100).await.0,
        UnseenDecision::Wait
    );
    assert_eq!(
        manager.sync_without(40, 1..=0).await,
        (UnseenDecision::Remove, vec![])
    );
    assert_eq!(
        manager.sync_without(80, 1..=100).await.0,
        UnseenDecision::Wait
    );
}
