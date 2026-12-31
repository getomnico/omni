use serde_json::{Value, json};
use shared::test_environment::TestEnvironment;
use sqlx::{PgPool, query, query_as};
use std::collections::BTreeMap;
use ulid::Ulid;

const MIGRATION: &str = include_str!("../../services/migrations/147_linear_document_access.sql");

async fn add_source(pool: &PgPool, source_type: &str) -> String {
    let id = Ulid::new().to_string();
    let checkpoint = json!({"last_sync_at": "2026-12-01T09:00:00.000Z"});
    query(
        r#"INSERT INTO sources (id, name, source_type, config, created_by, checkpoint)
           SELECT $1, $2, $2, '{}', id, $3 FROM users LIMIT 1"#,
    )
    .bind(&id)
    .bind(source_type)
    .bind(&checkpoint)
    .execute(pool)
    .await
    .unwrap();
    query(
        r#"INSERT INTO sync_runs (id, source_id, sync_type, status, checkpoint)
           VALUES ($1, $1, 'incremental', 'running', $2)"#,
    )
    .bind(&id)
    .bind(&checkpoint)
    .execute(pool)
    .await
    .unwrap();
    for (name, permissions) in [
        ("open", json!({"public": true, "users": [], "groups": []})),
        (
            "team",
            json!({"public": false, "users": [], "groups": ["team"]}),
        ),
        ("bare", json!({})),
    ] {
        let name = format!("{source_type} {name}");
        query(
            r#"INSERT INTO documents (id, source_id, external_id, title, permissions)
               VALUES ($1, $2, $3, $3, $4)"#,
        )
        .bind(Ulid::new().to_string())
        .bind(&id)
        .bind(&name)
        .bind(&permissions)
        .execute(pool)
        .await
        .unwrap();
        query(
            r#"INSERT INTO connector_events_queue (id, sync_run_id, source_id, event_type, payload, status)
               VALUES ($1, $2, $2, 'test', $3, 'pending')"#,
        )
        .bind(Ulid::new().to_string())
        .bind(&id)
        .bind(json!({"document_id": name, "permissions": permissions}))
        .execute(pool)
        .await
        .unwrap();
    }
    id
}

#[tokio::test]
async fn open_linear_documents_are_hidden_until_the_next_sync_fetches_them() {
    let env = TestEnvironment::new().await.unwrap();
    let pool = env.db_pool.pool();
    let linear = add_source(pool, "linear").await;
    let other = add_source(pool, "google_drive").await;

    sqlx::raw_sql(MIGRATION)
        .execute(&mut env.admin_connection().await.unwrap())
        .await
        .unwrap();

    let expected = BTreeMap::from(
        [
            (
                "linear open",
                json!({"public": false, "users": [], "groups": []}),
            ),
            (
                "linear team",
                json!({"public": false, "users": [], "groups": ["team"]}),
            ),
            ("linear bare", json!({})),
            (
                "google_drive open",
                json!({"public": true, "users": [], "groups": []}),
            ),
            (
                "google_drive team",
                json!({"public": false, "users": [], "groups": ["team"]}),
            ),
            ("google_drive bare", json!({})),
        ]
        .map(|(name, permissions)| (name.to_string(), permissions)),
    );
    for permissions in [
        "SELECT title, permissions FROM documents",
        "SELECT payload->>'document_id', payload->'permissions' FROM connector_events_queue",
    ] {
        let found: BTreeMap<String, Value> = query_as::<_, (String, Value)>(permissions)
            .fetch_all(pool)
            .await
            .unwrap()
            .into_iter()
            .collect();
        assert_eq!(found, expected);
    }

    let without_checkpoint: Vec<(String, bool)> = query_as(
        r#"SELECT s.id, s.checkpoint IS NULL AND r.checkpoint IS NULL
           FROM sources s JOIN sync_runs r ON r.source_id = s.id WHERE s.id = ANY($1) ORDER BY s.id"#,
    )
    .bind([&linear, &other].map(String::as_str))
    .fetch_all(pool)
    .await
    .unwrap();
    assert_eq!(without_checkpoint, vec![(linear, true), (other, false)]);
}
