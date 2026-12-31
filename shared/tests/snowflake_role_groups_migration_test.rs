use serde_json::{Value, json};
use shared::test_environment::TestEnvironment;
use sqlx::{PgPool, query, query_as, query_scalar};
use std::collections::BTreeMap;
use ulid::Ulid;

const MIGRATION: &str =
    include_str!("../../services/migrations/146_snowflake_role_group_names.sql");

async fn add_source(pool: &PgPool, source_type: &str) -> String {
    let id = Ulid::new().to_string();
    query(
        r#"INSERT INTO sources (id, name, source_type, config, created_by)
           SELECT $1, $2, $2, '{}', id FROM users LIMIT 1"#,
    )
    .bind(&id)
    .bind(source_type)
    .execute(pool)
    .await
    .unwrap();
    id
}

async fn add_group(pool: &PgPool, source_id: &str, name: &str, member: &str) {
    let id = Ulid::new().to_string();
    query("INSERT INTO groups (id, source_id, email) VALUES ($1, $2, $3)")
        .bind(&id)
        .bind(source_id)
        .bind(name)
        .execute(pool)
        .await
        .unwrap();
    query("INSERT INTO group_memberships (id, group_id, member_email) VALUES ($1, $2, $3)")
        .bind(Ulid::new().to_string())
        .bind(&id)
        .bind(member)
        .execute(pool)
        .await
        .unwrap();
}

async fn add_document(pool: &PgPool, source_id: &str, name: &str, permissions: Value) {
    query(
        r#"INSERT INTO documents (id, source_id, external_id, title, permissions)
           VALUES ($1, $2, $3, $3, $4)"#,
    )
    .bind(Ulid::new().to_string())
    .bind(source_id)
    .bind(name)
    .bind(permissions)
    .execute(pool)
    .await
    .unwrap();
}

async fn add_event(pool: &PgPool, source_id: &str, status: &str, payload: Value) {
    query(
        r#"INSERT INTO connector_events_queue (id, sync_run_id, source_id, event_type, payload, status)
           VALUES ($1, $1, $2, 'test', $3, $4)"#,
    )
    .bind(Ulid::new().to_string())
    .bind(source_id)
    .bind(payload)
    .bind(status)
    .execute(pool)
    .await
    .unwrap();
}

#[tokio::test]
async fn existing_snowflake_groups_and_documents_get_the_new_names() {
    let env = TestEnvironment::new().await.unwrap();
    let pool = env.db_pool.pool();
    let one = add_source(pool, "snowflake").await;
    let two = add_source(pool, "snowflake").await;
    let other = add_source(pool, "google_drive").await;
    let shared_with =
        |groups: &[&str]| json!({"public": false, "users": ["x@orchard.test"], "groups": groups});

    add_group(pool, &one, "snowflake:role:analyst", "ana@orchard.test").await;
    add_group(pool, &two, "snowflake:role:analyst", "ben@orchard.test").await;
    add_group(pool, &other, "snowflake:role:analyst", "cara@orchard.test").await;
    add_document(pool, &one, "one", shared_with(&["snowflake:role:analyst"])).await;
    add_document(
        pool,
        &two,
        "two",
        shared_with(&["snowflake:role:sales:eu", "snowflake:role:analyst"]),
    )
    .await;
    add_document(
        pool,
        &two,
        "open",
        json!({"public": true, "users": [], "groups": []}),
    )
    .await;
    add_document(pool, &two, "bare", json!({})).await;
    add_document(
        pool,
        &other,
        "other",
        shared_with(&["snowflake:role:analyst"]),
    )
    .await;
    add_event(
        pool,
        &one,
        "pending",
        json!({"group_email": "snowflake:role:analyst", "member_emails": []}),
    )
    .await;
    add_event(
        pool,
        &one,
        "failed",
        json!({"permissions": shared_with(&["snowflake:role:analyst"])}),
    )
    .await;
    add_event(pool, &one, "pending", json!({"document_id": "deleted"})).await;

    // The second run changes nothing.
    for _ in 0..2 {
        sqlx::raw_sql(MIGRATION)
            .execute(&mut env.admin_connection().await.unwrap())
            .await
            .unwrap();

        let in_one = format!("snowflake:role:{one}:analyst");
        let in_two = format!("snowflake:role:{two}:analyst");
        let members: BTreeMap<String, String> = query_as::<_, (String, String)>(
            "SELECT m.member_email, g.email FROM groups g JOIN group_memberships m ON m.group_id = g.id",
        )
        .fetch_all(pool)
        .await
        .unwrap()
        .into_iter()
        .collect();
        assert_eq!(
            members,
            BTreeMap::from([
                ("ana@orchard.test".to_string(), in_one.clone()),
                ("ben@orchard.test".to_string(), in_two.clone()),
                (
                    "cara@orchard.test".to_string(),
                    "snowflake:role:analyst".to_string()
                ),
            ])
        );

        let documents: BTreeMap<String, Value> =
            query_as::<_, (String, Value)>("SELECT title, permissions FROM documents")
                .fetch_all(pool)
                .await
                .unwrap()
                .into_iter()
                .collect();
        assert_eq!(documents["one"], shared_with(&[&in_one]));
        assert_eq!(
            documents["two"],
            shared_with(&[&format!("snowflake:role:{two}:sales:eu"), &in_two])
        );
        assert_eq!(
            documents["open"],
            json!({"public": true, "users": [], "groups": []})
        );
        assert_eq!(documents["bare"], json!({}));
        assert_eq!(documents["other"], shared_with(&["snowflake:role:analyst"]));

        let found: Vec<String> =
            query_scalar("SELECT title FROM documents WHERE permissions @@@ $1")
                .bind(format!("groups:\"{in_one}\""))
                .fetch_all(pool)
                .await
                .unwrap();
        assert_eq!(found, vec!["one"]);

        let events: Vec<Value> =
            query_scalar("SELECT payload FROM connector_events_queue ORDER BY payload->>'document_id', payload->>'group_email'")
                .fetch_all(pool)
                .await
                .unwrap();
        assert_eq!(
            events,
            vec![
                json!({"document_id": "deleted"}),
                json!({"group_email": in_one, "member_emails": []}),
                json!({"permissions": shared_with(&[&in_one])}),
            ]
        );
    }
}
